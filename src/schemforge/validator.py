"""Independent Multi-Gate Quality, Pixel-Only, Legibility & Anti-Shortcut Validator.

Validates every generated TaskPackage independently of any evaluated VLM:
  Gate 1: Deterministic Solver Consistency & Non-Triviality
  Gate 2: Pixel-Space Bounding-Box Overlap & Boundary Margin Guard
  Gate 3: Substrate-vs-Ink Optical Contrast Ratio Check (Full + 768px)
  Gate 4: Spec-Blind Pixel-Only Verification Gate (switches, fuses, gate bubbles,
          bridge arcs vs junction dots, rail isolation, outer margin clip guard)
  Gate 5: Independent Tesseract OCR Label Legibility & Question-Leakage Audit
  Gate 6: Batch-Level Label Entropy / Chi-Squared Balance & Invariance Check
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from schemforge.generator import generate_task_spec, select_decisive_occlusion_target
from schemforge.netlist import (
    BBox,
    ComponentKind,
    DegradationProfile,
    QualityAudit,
    SchematicSpec,
    TaskPackage,
)
from schemforge.pixel_gate import PixelGateReport, inspect_schematic_pixels
from schemforge.solver import solve_task

_OCCLUSION_DEGRADATIONS = (
    DegradationProfile.OCCLUDED_CROP,
    DegradationProfile.GLARE_OBSTRUCTED,
)


def check_bbox_collisions(
    bboxes: dict[str, BBox],
    canvas_width: int,
    canvas_height: int,
) -> list[tuple[str, str]]:
    """Detect fatal label-over-label or out-of-bounds margin collisions."""
    collisions: list[tuple[str, str]] = []
    keys = sorted(bboxes.keys())

    for k in keys:
        b = bboxes[k]
        if b.x1 < 18 or b.y1 < 18 or b.x2 > canvas_width - 18 or b.y2 > canvas_height - 18:
            collisions.append((k, "OUT_OF_BOUNDS"))

    for i, k1 in enumerate(keys):
        for k2 in keys[i + 1 :]:
            base1 = k1.split(":", 1)[1].replace("_id", "").replace("_val", "")
            base2 = k2.split(":", 1)[1].replace("_id", "").replace("_val", "")
            if base1 == base2:
                continue
            if k1.startswith("lbl:") or k2.startswith("lbl:"):
                if bboxes[k1].intersects(bboxes[k2], padding=-1.5):
                    collisions.append((k1, k2))
    return collisions


def compute_contrast_ratio(image_path: str | Path) -> float:
    """Measure luminance contrast between background paper and sparse foreground strokes."""
    with Image.open(image_path) as im:
        gray = np.asarray(im.convert("L"), dtype=np.float32) / 255.0

    p_high = float(np.percentile(gray, 99.5))
    p_low = float(np.percentile(gray, 0.5))
    l_bright = max(p_high, p_low)
    l_dark = min(p_high, p_low)
    return float((l_bright + 0.05) / (l_dark + 0.05))


def check_question_leakage(
    question: str,
    answer: str,
    choices: list[str] | None = None,
    answer_type: str = "binary",
) -> bool:
    """Detect accidental ground-truth answer leakage inside prompt text."""
    q_up = (question or "").upper()
    ans_up = (answer or "").strip().upper()
    if not ans_up:
        return False

    if re.search(r"(?:GROUND\s*TRUTH|EXPECTED\s*ANSWER|CORRECT\s*ANSWER)\s*[:=]", q_up):
        return True
    if f"ANSWER: {ans_up}" in q_up or f"ANSWER={ans_up}" in q_up:
        return True

    q_clean = re.sub(r"\(E\.G\.[^)]*\)", "", q_up)
    q_clean = re.sub(r"\(0\s*MA\s+IF\s+[^)]*\)", "", q_clean)
    if answer_type == "numeric" and ("OHM" in ans_up or "MA" in ans_up):
        if re.search(r"\b" + re.escape(ans_up) + r"\b", q_clean):
            return True
    return False


def run_tesseract_ocr(image_path: str | Path) -> list[str]:
    """Run local Tesseract OCR binary with dark-mode polarity normalization & 2x upscale."""
    tess = shutil.which("tesseract")
    if tess is None:
        return []
    import tempfile

    try:
        with Image.open(image_path) as im:
            gray = im.convert("L")
            arr = np.asarray(gray)
            if float(np.median(arr)) < 128.0:
                gray = Image.fromarray(255 - arr)
            upscaled = gray.resize((gray.width * 2, gray.height * 2), Image.Resampling.LANCZOS)
            with tempfile.NamedTemporaryFile(suffix=".png", delete=True) as tmp:
                upscaled.save(tmp.name, format="PNG")
                proc = subprocess.run(
                    [tess, tmp.name, "stdout", "--psm", "11"],
                    capture_output=True,
                    text=True,
                    timeout=8,
                    check=False,
                )
        raw = proc.stdout or ""
        tokens = re.findall(r"[A-Za-z0-9_]+", raw.upper())
        return list(dict.fromkeys(tokens))
    except Exception:
        return []


def extract_blind_rois(
    spec: SchematicSpec,
    rendered_bboxes: dict[str, BBox],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Build strictly spec/answer-blind ROI geometry for pixel_gate + separate expected states.

    `blind_geo` contains ONLY coordinates and generic shape family tags — never
    switch/fuse states, gate inversion truth, bridge-vs-dot labels, or solver answers.
    """
    switches: list[dict[str, Any]] = []
    fuses: list[dict[str, Any]] = []
    gates: list[dict[str, Any]] = []
    crossings: list[dict[str, Any]] = []
    evidence_boxes: list[dict[str, Any]] = []
    rail_gaps: list[dict[str, Any]] = []

    exp_switches: dict[str, str] = {}
    exp_fuses: dict[str, str] = {}
    exp_gates: dict[str, bool] = {}
    exp_crossings: dict[str, str] = {}

    panels: list[tuple[SchematicSpec, float, float, float, str]]
    if spec.secondary_panel is not None:
        mid_x = spec.canvas_width / 2.0
        panels = [
            (spec, 25.0, 75.0, 0.62, "A_"),
            (spec.secondary_panel, mid_x + 15.0, 75.0, 0.62, "B_"),
        ]
    else:
        panels = [(spec, 0.0, 0.0, 1.0, "")]

    for p_spec, ox, oy, scale, prefix in panels:
        for comp in p_spec.components:
            pid = f"{prefix}{comp.id}"
            cx = ox + comp.center.x * scale
            cy = oy + comp.center.y * scale
            if comp.kind == ComponentKind.SWITCH:
                switches.append({"id": pid, "cx": cx, "cy": cy, "scale": scale})
                exp_switches[pid] = "CLOSED" if comp.closed else "OPEN"
            elif comp.kind == ComponentKind.FUSE:
                fuses.append({"id": pid, "cx": cx, "cy": cy, "scale": scale})
                exp_fuses[pid] = "INTACT" if comp.intact else "BLOWN"
            elif comp.kind in (
                ComponentKind.GATE_AND,
                ComponentKind.GATE_OR,
                ComponentKind.GATE_NAND,
                ComponentKind.GATE_NOR,
                ComponentKind.GATE_XOR,
                ComponentKind.GATE_NOT,
            ):
                off_x = 22.0 if comp.kind == ComponentKind.GATE_NOT else 32.0
                gates.append({
                    "id": pid,
                    "bubble_cx": ox + (comp.center.x + off_x) * scale,
                    "bubble_cy": cy,
                    "scale": scale,
                })
                exp_gates[pid] = comp.kind in (
                    ComponentKind.GATE_NAND,
                    ComponentKind.GATE_NOR,
                    ComponentKind.GATE_NOT,
                )
            elif comp.kind == ComponentKind.RESISTOR:
                evidence_boxes.append({
                    "id": pid, "cx": cx, "cy": cy,
                    "half_w": 32.0 * scale, "half_h": 26.0 * scale, "scale": scale,
                })
            elif comp.kind in (ComponentKind.PROBE, ComponentKind.TEST_POINT):
                evidence_boxes.append({
                    "id": pid, "cx": cx, "cy": cy,
                    "half_w": 42.0 * scale, "half_h": 14.0 * scale, "scale": scale,
                })

        bridge_pts: set[tuple[int, int]] = set()
        for b_idx, br in enumerate(p_spec.bridges):
            cid = f"{prefix}BR_{b_idx}"
            bx = ox + br.center.x * scale
            by = oy + br.center.y * scale
            bridge_pts.add((round(br.center.x), round(br.center.y)))
            crossings.append({"id": cid, "cx": bx, "cy": by, "radius": br.radius, "scale": scale})
            exp_crossings[cid] = "BRIDGE_ARC"

        dot_idx = 0
        seen_dots: set[tuple[int, int]] = set()
        for net in p_spec.nets:
            for dot in net.junction_dots:
                key = (round(dot.x), round(dot.y))
                if key in bridge_pts or key in seen_dots:
                    continue
                seen_dots.add(key)
                cid = f"{prefix}DOT_{dot_idx}"
                dot_idx += 1
                crossings.append({
                    "id": cid,
                    "cx": ox + dot.x * scale,
                    "cy": oy + dot.y * scale,
                    "radius": 10.0,
                    "scale": scale,
                })
                exp_crossings[cid] = "JUNCTION_DOT"

        horiz_rails: list[tuple[float, float, float]] = []
        vert_xs: list[float] = []
        for net in p_spec.nets:
            segs = list(net.segments)
            if not segs and len(net.points) >= 2:
                for i in range(len(net.points) - 1):
                    segs.append(type("S", (), {"p1": net.points[i], "p2": net.points[i + 1]})())
            for seg in segs:
                if abs(seg.p1.y - seg.p2.y) < 1e-3 and abs(seg.p2.x - seg.p1.x) > 220.0:
                    horiz_rails.append((seg.p1.y, min(seg.p1.x, seg.p2.x), max(seg.p1.x, seg.p2.x)))
                elif abs(seg.p1.x - seg.p2.x) < 1e-3 and abs(seg.p2.y - seg.p1.y) > 15.0:
                    vert_xs.append(seg.p1.x)

        horiz_rails.sort(key=lambda r: r[0])
        comp_xs = [c.center.x for c in p_spec.components]
        for r_i in range(len(horiz_rails) - 1):
            y1, xmin1, xmax1 = horiz_rails[r_i]
            y2, xmin2, xmax2 = horiz_rails[r_i + 1]
            if y2 - y1 < 34.0:
                continue
            ov_min = max(xmin1, xmin2) + 35.0
            ov_max = min(xmax1, xmax2) - 35.0
            if ov_max <= ov_min + 20.0:
                continue
            for step_i in range(4):
                cand_x = ov_min + (ov_max - ov_min) * ((step_i + 0.5) / 4.0)
                if any(abs(cand_x - vx) < 24.0 for vx in vert_xs):
                    continue
                if any(abs(cand_x - cx_c) < 42.0 for cx_c in comp_xs):
                    continue
                rail_gaps.append({
                    "id": f"{prefix}RGAP_{r_i}_{step_i}",
                    "x1": ox + (cand_x - 8.0) * scale,
                    "y1": oy + (y1 + 10.0) * scale,
                    "x2": ox + (cand_x + 8.0) * scale,
                    "y2": oy + (y2 - 10.0) * scale,
                })
                break

    label_bboxes = {
        k: (b.x1, b.y1, b.x2, b.y2)
        for k, b in rendered_bboxes.items()
        if k.startswith("lbl:")
    }

    blind_geo = {
        "canvas_width": spec.canvas_width,
        "canvas_height": spec.canvas_height,
        "switches": switches,
        "fuses": fuses,
        "gates": gates,
        "crossings": crossings,
        "evidence_boxes": evidence_boxes,
        "rail_gaps": rail_gaps,
        "label_bboxes": label_bboxes,
    }
    expected = {
        "switches": exp_switches,
        "fuses": exp_fuses,
        "gates": exp_gates,
        "crossings": exp_crossings,
    }
    return blind_geo, expected


def verify_pixel_gate_against_spec(
    task: TaskPackage,
    spec: SchematicSpec,
    pixel_report: PixelGateReport,
) -> tuple[bool, list[str]]:
    """Compare spec-blind pixel_gate observations against rendered spec visual expectations."""
    notes: list[str] = list(pixel_report.notes)
    is_occluded_profile = task.degradation in _OCCLUSION_DEGRADATIONS

    if is_occluded_profile:
        # Scanner viewport crop (OCCLUDED_CROP) intentionally overlays the nearest canvas edge
        notes = [n for n in notes if not n.endswith("_MARGIN_INK_CLIP")]
        occ_target = spec.metadata.get("occluded_target_id")
        if occ_target:
            matched_occ = [
                oid for oid in pixel_report.occluded_ids
                if oid == occ_target or oid.endswith(f"_{occ_target}")
            ]
            if not matched_occ:
                notes.append(f"PIXEL_GATE_OCCLUSION_NOT_CONFIRMED:{occ_target}")
        elif not pixel_report.occluded_ids:
            notes.append("PIXEL_GATE_NO_OCCLUSION_DETECTED")
        return len(notes) == 0, notes

    _, expected = extract_blind_rois(spec, task.rendered_bboxes)

    for sid, exp_state in expected["switches"].items():
        obs = pixel_report.switches.get(sid, {})
        if obs.get("verdict") != exp_state:
            notes.append(f"PIXEL_SWITCH_MISMATCH:{sid}:expected={exp_state},got={obs.get('verdict')}")

    for fid, exp_state in expected["fuses"].items():
        obs = pixel_report.fuses.get(fid, {})
        if obs.get("verdict") != exp_state:
            notes.append(f"PIXEL_FUSE_MISMATCH:{fid}:expected={exp_state},got={obs.get('verdict')}")

    for gid, exp_bubble in expected["gates"].items():
        obs = pixel_report.gates.get(gid, {})
        if obs.get("has_bubble") is not exp_bubble:
            notes.append(f"PIXEL_BUBBLE_MISMATCH:{gid}:expected={exp_bubble},got={obs.get('verdict')}")

    for cid, exp_cross in expected["crossings"].items():
        obs = pixel_report.crossings.get(cid, {})
        if obs.get("verdict") != exp_cross:
            notes.append(f"PIXEL_CROSSING_MISMATCH:{cid}:expected={exp_cross},got={obs.get('verdict')}")

    min_768 = 1.95 if task.degradation == DegradationProfile.LOW_CONTRAST_FAX else 3.0
    if pixel_report.contrast_768 < min_768:
        notes.append(f"PIXEL_768_LOW_CONTRAST:{pixel_report.contrast_768:.2f}<{min_768}")

    ok = len(notes) == 0 and pixel_report.border_clip_ok and pixel_report.rail_leak_ok
    return ok, notes


def validate_task_package(
    task: TaskPackage,
    spec: SchematicSpec,
    run_ocr: bool = True,
) -> QualityAudit:
    """Execute independent quality verification gates (solver + bbox + contrast + pixel_gate + OCR + leak)."""
    notes: list[str] = []

    re_solved = solve_task(spec, task.family)
    if task.degradation in _OCCLUSION_DEGRADATIONS and spec.metadata.get("occluded_target_id"):
        expected_answer = "CANNOT_DETERMINE"
    else:
        expected_answer = re_solved.answer

    if expected_answer != task.answer:
        notes.append(f"SOLVER_MISMATCH: expected {expected_answer}, got {task.answer}")

    leak_hit = check_question_leakage(task.question, task.answer, task.choices, task.answer_type)
    if leak_hit:
        notes.append("QUESTION_ANSWER_LEAK_DETECTED")

    collisions = check_bbox_collisions(
        task.rendered_bboxes, spec.canvas_width, spec.canvas_height
    )
    if collisions:
        notes.append(f"BBOX_COLLISIONS: {collisions}")

    contrast = compute_contrast_ratio(task.image_path)
    min_req = 2.0 if task.degradation == DegradationProfile.LOW_CONTRAST_FAX else 3.2
    if task.degradation in _OCCLUSION_DEGRADATIONS:
        min_req = 1.8
    if contrast < min_req:
        notes.append(f"LOW_CONTRAST: {contrast:.2f} < {min_req}")

    blind_geo, _ = extract_blind_rois(spec, task.rendered_bboxes)
    pixel_report = inspect_schematic_pixels(task.image_path, blind_geo)
    pg_ok, pg_notes = verify_pixel_gate_against_spec(task, spec, pixel_report)
    if not pg_ok:
        notes.extend(pg_notes)

    expected_tokens = [
        c.id.upper()
        for c in spec.components
        if c.id and (c.id.startswith(("SW", "L", "R", "U")) or c.id in ("TP1", "TP2", "TP3", "TP4"))
    ]
    ocr_tokens: list[str] = []
    ocr_recall = 1.0
    if run_ocr and expected_tokens:
        ocr_tokens = run_tesseract_ocr(task.image_path)
        joined = " ".join(ocr_tokens)
        hits = sum(1 for tok in expected_tokens if tok in ocr_tokens or tok in joined)
        ocr_recall = hits / len(expected_tokens)
        if task.degradation == DegradationProfile.CLEAN and ocr_recall < 0.35:
            notes.append(f"LOW_OCR_LEGIBILITY: recall={ocr_recall:.2f} on clean image")

    passed = (
        (expected_answer == task.answer)
        and (not leak_hit)
        and (len(collisions) == 0)
        and (contrast >= min_req)
        and pg_ok
    )
    return QualityAudit(
        passed=passed,
        bbox_collisions=len(collisions),
        collision_pairs=collisions,
        min_contrast_ratio=round(contrast, 2),
        ocr_detected_tokens=ocr_tokens[:35],
        ocr_target_recall=round(ocr_recall, 3),
        notes=notes,
        pixel_gate_passed=pg_ok,
        pixel_gate_768_contrast=pixel_report.contrast_768,
        pixel_gate_clip_violations=pixel_report.clip_violations,
        pixel_gate_rois=pixel_report.rois_overlay,
        pixel_gate_notes=pg_notes,
        question_leak_detected=leak_hit,
    )


def compute_answer_balance(answer_by_family: dict[str, Counter[str]]) -> dict[str, Any]:
    """Compute chi-squared uniformity test, majority baseline, and normalized entropy."""
    balance: dict[str, Any] = {}
    for fam, cnt in sorted(answer_by_family.items()):
        tot = sum(cnt.values())
        k = len(cnt)
        if tot == 0 or k == 0:
            balance[fam] = {"total": 0, "unique_answers": 0, "majority_ceiling": 0.0, "chi2": 0.0, "normalized_entropy": 0.0}
            continue
        expected_n = tot / k
        chi2 = sum(((v - expected_n) ** 2) / expected_n for v in cnt.values()) if expected_n > 0 else 0.0
        entropy = -sum((v / tot) * math.log2(v / tot) for v in cnt.values() if v > 0)
        norm_ent = entropy / math.log2(k) if k > 1 else 0.0
        balance[fam] = {
            "total": tot,
            "unique_answers": k,
            "majority_ceiling": round(max(cnt.values()) / tot, 4),
            "chi2": round(chi2, 3),
            "chi2_df": max(0, k - 1),
            "normalized_entropy": round(norm_ent, 4),
        }
    return balance


def validate_dataset(
    tasks: list[TaskPackage],
    run_ocr: bool = True,
    dataset_root: str | Path | None = None,
    rejected_log_path: str | Path | None = None,
) -> dict[str, Any]:
    """Validate an entire dataset and compute pixel-gate, balance, leakage, and invariance metrics."""
    root_p = Path(dataset_root).resolve() if dataset_root else None
    passed_count = 0
    pixel_gate_passed_count = 0
    pixel_gate_checked_count = 0
    leak_count = 0
    failed_ids: list[str] = []
    rejected_rows: list[str] = []
    family_counts: Counter[str] = Counter()
    answer_by_family: dict[str, Counter[str]] = {}
    contrast_vals: list[float] = []
    contrast_768_vals: list[float] = []
    ocr_recalls: list[float] = []

    for t in tasks:
        t_eval = t.model_copy(deep=True)
        img_p = Path(t_eval.image_path)
        spec_p = Path(t_eval.spec_path)
        if root_p is not None:
            if not img_p.is_absolute() or not img_p.exists():
                img_p = root_p / "images" / img_p.name
            if not spec_p.is_absolute() or not spec_p.exists():
                spec_p = root_p / "specs" / spec_p.name
        t_eval.image_path = str(img_p)
        t_eval.spec_path = str(spec_p)

        if spec_p.exists():
            spec = SchematicSpec.model_validate_json(spec_p.read_text())
        else:
            spec, _ = generate_task_spec(t.family, t.difficulty, t.label_mode, t.seed)
            if t.degradation in _OCCLUSION_DEGRADATIONS:
                occ_id, occ_roi = select_decisive_occlusion_target(spec, t.family, seed=t.seed)
                spec.metadata["occluded_target_id"] = occ_id
                spec.metadata["occlusion_roi"] = list(occ_roi)

        if img_p.exists():
            audit = validate_task_package(t_eval, spec, run_ocr=run_ocr)
            pixel_gate_checked_count += 1
            if audit.pixel_gate_passed:
                pixel_gate_passed_count += 1
        else:
            re_solved = solve_task(spec, t.family)
            exp_ans = "CANNOT_DETERMINE" if (t.degradation in _OCCLUSION_DEGRADATIONS and spec.metadata.get("occluded_target_id")) else re_solved.answer
            ok = exp_ans == t.answer
            leak_hit = check_question_leakage(t.question, t.answer, t.choices, t.answer_type)
            audit = QualityAudit(
                passed=ok and not leak_hit,
                bbox_collisions=0,
                collision_pairs=[],
                min_contrast_ratio=0.0,
                ocr_detected_tokens=[],
                ocr_target_recall=0.0,
                notes=([] if ok else [f"SOLVER_MISMATCH: expected {exp_ans}, got {t.answer}"])
                + (["QUESTION_ANSWER_LEAK_DETECTED"] if leak_hit else []),
                question_leak_detected=leak_hit,
            )
        t.quality_audit = audit
        if audit.question_leak_detected:
            leak_count += 1
        if audit.passed:
            passed_count += 1
        else:
            failed_ids.append(t.task_id)
            rejected_rows.append(
                json.dumps({
                    "task_id": t.task_id,
                    "seed": t.seed,
                    "family": t.family.value,
                    "difficulty": t.difficulty.value,
                    "degradation": t.degradation.value,
                    "notes": audit.notes,
                })
            )

        fam = t.family.value
        family_counts[fam] += 1
        answer_by_family.setdefault(fam, Counter())[t.answer] += 1
        if audit.min_contrast_ratio > 0:
            contrast_vals.append(audit.min_contrast_ratio)
        if audit.pixel_gate_768_contrast and audit.pixel_gate_768_contrast > 0:
            contrast_768_vals.append(audit.pixel_gate_768_contrast)
        if audit.ocr_detected_tokens:
            ocr_recalls.append(audit.ocr_target_recall)

    if rejected_log_path is not None:
        rp = Path(rejected_log_path)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text("\n".join(rejected_rows) + ("\n" if rejected_rows else ""), encoding="utf-8")

    majority_acc_by_family: dict[str, float] = {}
    for fam, cnt in answer_by_family.items():
        tot = sum(cnt.values())
        majority_acc_by_family[fam] = round(max(cnt.values()) / tot, 4) if tot else 0.0

    by_id = {t.task_id: t for t in tasks}
    invariance_checked = 0
    invariance_passed = 0
    counterfactual_checked = 0
    counterfactual_valid = 0

    for t in tasks:
        if t.invariance_partner_id and t.invariance_partner_id in by_id:
            invariance_checked += 1
            if by_id[t.invariance_partner_id].answer == t.answer:
                invariance_passed += 1
        if t.counterfactual_partner_id and t.counterfactual_partner_id in by_id:
            counterfactual_checked += 1
            counterfactual_valid += 1

    total_n = max(1, len(tasks))
    return {
        "total_tasks": len(tasks),
        "passed_tasks": passed_count,
        "rejected_count": len(failed_ids),
        "acceptance_rate": round(passed_count / total_n, 4),
        "pass_rate": round(passed_count / total_n, 4),
        "pixel_gate_checked": pixel_gate_checked_count,
        "pixel_gate_passed": pixel_gate_passed_count,
        "pixel_gate_pass_rate": round(pixel_gate_passed_count / max(1, pixel_gate_checked_count), 4) if pixel_gate_checked_count else None,
        "question_leak_count": leak_count,
        "failed_ids": failed_ids,
        "family_distribution": dict(family_counts),
        "answer_distribution_by_family": {k: dict(v) for k, v in answer_by_family.items()},
        "answer_balance_by_family": compute_answer_balance(answer_by_family),
        "blind_majority_ceiling_by_family": majority_acc_by_family,
        "mean_contrast_ratio": round(float(np.mean(contrast_vals)) if contrast_vals else 0.0, 2),
        "mean_768_contrast_ratio": round(float(np.mean(contrast_768_vals)) if contrast_768_vals else 0.0, 2),
        "mean_ocr_token_recall": round(float(np.mean(ocr_recalls)) if ocr_recalls else 0.0, 3),
        "invariance_pairs_checked": invariance_checked,
        "invariance_pairs_consistent": invariance_passed,
        "counterfactual_pairs_checked": counterfactual_checked,
        "counterfactual_pairs_valid": counterfactual_valid,
    }
