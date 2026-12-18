"""Deterministic Documentation Sync Guard for SchemForge.

Synchronizes markdown summary tables in README.md and docs/TECHNICAL_REPORT.md
directly from committed JSON artifacts under showcase/ and artifacts/.
Supports `--check` for CI enforcement of zero metric discrepancy and zero stale links.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

FORBIDDEN_PATTERNS: list[tuple[str, str]] = [
    (r"tejuas98/challng", "stale repository reference 'tejuas98/challng'"),
    (r":8766\b", "stale port reference ':8766' (canonical port is 8765)"),
]


def _wilson_ci(correct: int, total: int, z: float = 1.96) -> tuple[float, float]:
    if total <= 0:
        return (0.0, 0.0)
    p = correct / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _fmt_acc(rep: dict[str, Any] | None) -> str:
    if not rep:
        return "*(not run)*"
    total = int(rep.get("total_tasks", 0))
    records = rep.get("records")
    if isinstance(records, list) and len(records) == total:
        correct = sum(1 for r in records if r.get("correct"))
    else:
        correct = round(float(rep.get("overall_accuracy", 0.0)) * total)
    pct = (correct / total * 100.0) if total else 0.0
    lo, hi = _wilson_ci(correct, total)
    return f"**{pct:.2f}%** ({correct}/{total}, 95% CI [{lo*100:.1f}%, {hi*100:.1f}%])"


def _fmt_weakest_family(rep: dict[str, Any]) -> str:
    by_fam = rep.get("by_family") or {}
    if not by_fam:
        return "-"
    min_acc = min(float(v.get("accuracy", 1.0)) for v in by_fam.values())
    if min_acc >= 1.0:
        return "None (100% across all families)"
    weak = [
        f"`{fam}` (**{v['accuracy']*100:.1f}%**, {v['correct']}/{v['total']})"
        for fam, v in sorted(by_fam.items())
        if float(v.get("accuracy", 1.0)) == min_acc
    ]
    return ", ".join(weak[:2]) + (f" (+{len(weak)-2} more)" if len(weak) > 2 else "")


def _fmt_split_pair(bucket: dict[str, Any], keys: tuple[str, str]) -> str:
    parts = []
    for k in keys:
        if k in bucket and bucket[k].get("total", 0) > 0:
            parts.append(f"{bucket[k]['accuracy']*100:.1f}%")
        else:
            parts.append("-")
    return " / ".join(parts)


def _render_validation_table() -> str:
    art_val = _load_json(ROOT / "artifacts" / "validation_report.json")
    shw_val = _load_json(ROOT / "showcase" / "validation_report.json")
    fr_val = _load_json(ROOT / "showcase" / "validation_frontier_report.json")
    shw_mut = _load_json(ROOT / "showcase" / "mutation_report.json") or _load_json(ROOT / "artifacts" / "mutation_report.json")
    trust_rep = _load_json(ROOT / "showcase" / "trust_audit_report.json") or _load_json(ROOT / "artifacts" / "trust_audit_report.json")

    rows = [
        "| Verification Gate | Result | Evidence |",
        "| :--- | :---: | :--- |",
    ]
    if art_val:
        pg = art_val.get("pixel_gate_pass_rate")
        pg_note = f", `{pg*100:.1f}%` pixel-gate" if pg is not None else ""
        rej = art_val.get("rejected_count")
        rej_note = f", `{rej}` rejected" if rej is not None else ""
        rows.append(
            f"| Reference Suite Validation (`{art_val['total_tasks']}` Tasks / `{len(art_val.get('family_distribution', {}))}` Families) "
            f"| **{art_val['pass_rate']*100:.1f}% ({art_val['passed_tasks']}/{art_val['total_tasks']} Passed)** "
            f"| `failed_ids: {len(art_val.get('failed_ids', []))}`, `{art_val.get('mean_contrast_ratio', 0):.2f}x` mean contrast, "
            f"`{art_val.get('invariance_pairs_consistent', 0)}/{art_val.get('invariance_pairs_checked', 0)}` invariance twins{pg_note}{rej_note} |"
        )
    if shw_val:
        pg = shw_val.get("pixel_gate_pass_rate")
        pg_note = f", `{pg*100:.1f}%` pixel-gate" if pg is not None else ""
        rej = shw_val.get("rejected_count")
        rej_note = f", `{rej}` rejected" if rej is not None else ""
        rows.append(
            f"| Public Showcase Validation (`{shw_val['total_tasks']}` Tasks) "
            f"| **{shw_val['pass_rate']*100:.1f}% ({shw_val['passed_tasks']}/{shw_val['total_tasks']} Passed)** "
            f"| `failed_ids: {len(shw_val.get('failed_ids', []))}`, `{shw_val.get('mean_contrast_ratio', 0):.2f}x` mean contrast, "
            f"`{shw_val.get('invariance_pairs_consistent', 0)}/{shw_val.get('invariance_pairs_checked', 0)}` invariance twins{pg_note}{rej_note} |"
        )
    if fr_val:
        pg = fr_val.get("pixel_gate_pass_rate")
        pg_note = f", `{pg*100:.1f}%` pixel-gate" if pg is not None else ""
        rej = fr_val.get("rejected_count")
        rej_note = f", `{rej}` rejected" if rej is not None else ""
        rows.append(
            f"| Stratified Frontier + Occlusion Study (`{fr_val['total_tasks']}` Tasks) "
            f"| **{fr_val['pass_rate']*100:.1f}% ({fr_val['passed_tasks']}/{fr_val['total_tasks']} Passed)** "
            f"| `failed_ids: {len(fr_val.get('failed_ids', []))}`, `{fr_val.get('mean_768_contrast_ratio', fr_val.get('mean_contrast_ratio', 0)):.2f}x` 768px contrast, "
            f"`{fr_val.get('invariance_pairs_consistent', 0)}/{fr_val.get('invariance_pairs_checked', 0)}` invariance twins{pg_note}{rej_note} |"
        )
    if shw_mut:
        clean_frr = shw_mut.get("clean_control_false_rejection_rate")
        frr_txt = f" (clean-control FRR: `{clean_frr*100:.1f}%`)" if clean_frr is not None else ""
        rows.append(
            f"| Planted Bug Mutation Kill Suite (`{shw_mut['total_mutants']}` Mutants) "
            f"| **{shw_mut['mutants_killed']}/{shw_mut['total_mutants']} ({shw_mut['mutation_score']*100:.1f}%)** "
            f"| Kills solver, bbox, pixel-gate & question-leak faults{frr_txt} |"
        )
    if trust_rep:
        rows.append(
            f"| Grader Trust Audit (`{trust_rep['total_cases']}` Adversarial Strings) "
            f"| **{trust_rep['passed_cases']}/{trust_rep['total_cases']} ({trust_rep['pass_rate']*100:.1f}%)** "
            f"| `{trust_rep['false_passes']}` false passes on hedged/contradictory strings |"
        )
    return "\n".join(rows)


def _render_eval_summary() -> str:
    # Full reference / showcase dataset baselines
    shw_oracle = _load_json(ROOT / "showcase" / "eval_oracle_solver.json")
    shw_blind = _load_json(ROOT / "showcase" / "eval_blind_random.json")
    shw_ocr = _load_json(ROOT / "showcase" / "eval_ocr_heuristic.json")
    shw_ollama = _load_json(ROOT / "showcase" / "eval_ollama_qwen25vl.json")

    art_oracle = _load_json(ROOT / "artifacts" / "eval_oracle_solver.json")
    art_blind = _load_json(ROOT / "artifacts" / "eval_blind_random.json")
    art_ocr = _load_json(ROOT / "artifacts" / "eval_ocr_heuristic.json")

    lines: list[str] = []
    lines.append("### 5A. Full Reference & Multi-Tier Showcase Baselines (Zero API Errors)")
    lines.append("")
    lines.append("| Dataset Scope | `oracle_solver` | `blind_random` | `ocr_tesseract_heuristic` | Local `ollama:qwen2.5vl:3b` |")
    lines.append("| :--- | :---: | :---: | :---: | :---: |")
    if art_oracle or art_blind or art_ocr:
        n_art = (art_oracle or art_blind or art_ocr or {}).get("total_tasks", "?")
        lines.append(
            f"| **Reference Suite (`artifacts/`, {n_art} tasks)** | {_fmt_acc(art_oracle)} | {_fmt_acc(art_blind)} | {_fmt_acc(art_ocr)} | *(evaluated on showcase)* |"
        )
    if shw_oracle or shw_blind or shw_ocr or shw_ollama:
        n_shw = (shw_oracle or shw_blind or shw_ocr or {}).get("total_tasks", "?")
        lines.append(
            f"| **Public Showcase (`showcase/`, {n_shw} tasks)** | {_fmt_acc(shw_oracle)} | {_fmt_acc(shw_blind)} | {_fmt_acc(shw_ocr)} | {_fmt_acc(shw_ollama)} |"
        )

    # Check if a frozen frontier study exists
    frontier_files = sorted((ROOT / "showcase").glob("eval_frontier_*.json"))
    if frontier_files:
        lines.append("")
        lines.append("### 5B. Stratified Frontier + Occlusion Benchmark Study")
        lines.append("")
        lines.append("| Model / Baseline | Overall (95% Wilson CI) | `easy / med / hard / frontier` | `annotated / symbol_only` | `occluded / glare` | Weakest Family | Top Attributed Error | Latency |")
        lines.append("| :--- | :---: | :---: | :---: | :---: | :--- | :--- | :---: |")
        for fp in frontier_files:
            rep = _load_json(fp)
            if not rep:
                continue
            tot = int(rep.get("total_tasks", 0))
            recs = rep.get("records", [])
            ok = sum(1 for r in recs if r.get("correct")) if recs else round(rep["overall_accuracy"] * tot)
            lo, hi = _wilson_ci(ok, tot)
            bd = rep.get("by_difficulty", {})
            diff_str = " / ".join(
                f"{bd[d]['accuracy']*100:.0f}%" if d in bd else "-"
                for d in ("easy", "medium", "hard", "frontier")
            )
            lbl_str = _fmt_split_pair(rep.get("by_label_mode", {}), ("annotated", "symbol_only"))
            bdeg = rep.get("by_degradation", {})
            occ_str = _fmt_split_pair(bdeg, ("occluded_crop", "glare_obstructed"))
            attr = rep.get("attribution_summary") or {}
            top_attr = ", ".join(f"`{k}` ({v})" for k, v in list(attr.items())[:2]) if attr else "-"
            lines.append(
                f"| **{rep['model_label']}** | **{rep['overall_accuracy']*100:.2f}%** ({ok}/{tot}, [{lo*100:.1f}%, {hi*100:.1f}%]) "
                f"| {diff_str} | {lbl_str} | {occ_str} | {_fmt_weakest_family(rep)} | {top_attr} | {rep['mean_latency_ms']:.2f} ms |"
            )

    # Cached 14-task VLM runs (explicitly distinguishing exact difficulty split from JSONs!)
    vlm_candidates = [
        ROOT / "showcase" / "eval_oracle_solver_14.json",
        ROOT / "showcase" / "eval_gemini_35_flash_lite.json",
        ROOT / "showcase" / "eval_gemini_31_flash_lite.json",
        ROOT / "showcase" / "eval_openrouter_nemotron_free.json",
        ROOT / "showcase" / "eval_ocr_heuristic_14.json",
        ROOT / "showcase" / "eval_blind_random_14.json",
        ROOT / "showcase" / "eval_ollama_qwen25vl_14.json",
    ]
    vlm_reps = [(p.name, _load_json(p)) for p in vlm_candidates if p.is_file()]
    if vlm_reps:
        lines.append("")
        lines.append("### 5C. Cached 14-Task VLM & Baseline Comparison (Exact Split Metadata from JSON)")
        lines.append("")
        lines.append("| Model / System | Split Scope (`by_difficulty`) | Overall (95% Wilson CI) | `annotated / symbol_only` | Weakest Family Breakdown | Errors | Latency / Task |")
        lines.append("| :--- | :--- | :---: | :---: | :--- | :---: | :---: |")
        for fname, rep in vlm_reps:
            if not rep:
                continue
            tot = int(rep.get("total_tasks", 0))
            recs = rep.get("records", [])
            ok = sum(1 for r in recs if r.get("correct")) if recs else round(rep["overall_accuracy"] * tot)
            lo, hi = _wilson_ci(ok, tot)
            bd = rep.get("by_difficulty", {})
            scope_parts = [f"`{k}` ({v['correct']}/{v['total']})" for k, v in sorted(bd.items())]
            scope_str = ", ".join(scope_parts) if scope_parts else "-"
            lbl_str = _fmt_split_pair(rep.get("by_label_mode", {}), ("annotated", "symbol_only"))
            lines.append(
                f"| **{rep['model_label']}** (`{fname}`) | {scope_str} | **{rep['overall_accuracy']*100:.2f}%** ({ok}/{tot}, [{lo*100:.1f}%, {hi*100:.1f}%]) "
                f"| {lbl_str} | {_fmt_weakest_family(rep)} | {rep.get('error_count', 0)} | {rep['mean_latency_ms']:,.2f} ms |"
            )

    return "\n".join(lines)


def _render_readme_snapshot() -> str:
    shw_val = _load_json(ROOT / "showcase" / "validation_report.json")
    shw_mut = _load_json(ROOT / "showcase" / "mutation_report.json")
    trust_rep = _load_json(ROOT / "showcase" / "trust_audit_report.json")
    shw_oracle = _load_json(ROOT / "showcase" / "eval_oracle_solver.json")
    shw_ocr = _load_json(ROOT / "showcase" / "eval_ocr_heuristic.json")
    shw_blind = _load_json(ROOT / "showcase" / "eval_blind_random.json")
    g35 = _load_json(ROOT / "showcase" / "eval_gemini_35_flash_lite.json")
    g31 = _load_json(ROOT / "showcase" / "eval_gemini_31_flash_lite.json")
    nem = _load_json(ROOT / "showcase" / "eval_openrouter_nemotron_free.json")
    qwen = _load_json(ROOT / "showcase" / "eval_ollama_qwen25vl.json")

    rows = [
        "| Benchmark / Verification Artifact | Exact Committed Result | Scope |",
        "| :--- | :---: | :--- |",
    ]
    if shw_val:
        rows.append(
            f"| Showcase Quality & Pixel-Gate Validation | **{shw_val['passed_tasks']}/{shw_val['total_tasks']} ({shw_val['pass_rate']*100:.1f}%)** | `showcase/validation_report.json` |"
        )
    if shw_mut:
        rows.append(
            f"| Planted Bug Mutation Kill Suite | **{shw_mut['mutants_killed']}/{shw_mut['total_mutants']} ({shw_mut['mutation_score']*100:.1f}%)** | `showcase/mutation_report.json` |"
        )
    if trust_rep:
        rows.append(
            f"| Adversarial Grader Trust Audit | **{trust_rep['passed_cases']}/{trust_rep['total_cases']} ({trust_rep['pass_rate']*100:.1f}%)** | `showcase/trust_audit_report.json` |"
        )
    for rep, label_override in [
        (shw_oracle, "Oracle Formal Solver"),
        (shw_ocr, "Tesseract OCR Heuristic"),
        (shw_blind, "Blind Random Baseline"),
        (g35, "Gemini 3.5 Flash-Lite (cached 14 med/hard)"),
        (g31, "Gemini 3.1 Flash-Lite (cached 14 easy)"),
        (nem, "OpenRouter Nemotron-3.5-Super-VL (cached 14 easy)"),
        (qwen, "Local Ollama Qwen2.5-VL-3B (showcase 35)"),
    ]:
        if rep:
            tot = int(rep.get("total_tasks", 0))
            recs = rep.get("records", [])
            ok = sum(1 for r in recs if r.get("correct")) if recs else round(rep["overall_accuracy"] * tot)
            rows.append(f"| {label_override} | **{rep['overall_accuracy']*100:.2f}%** ({ok}/{tot}) | `errs={rep.get('error_count', 0)}` |")
    frontier_files = sorted((ROOT / "showcase").glob("eval_frontier_*.json"))
    for fp in frontier_files:
        rep = _load_json(fp)
        if rep:
            tot = int(rep.get("total_tasks", 0))
            recs = rep.get("records", [])
            ok = sum(1 for r in recs if r.get("correct")) if recs else round(rep["overall_accuracy"] * tot)
            rows.append(f"| Frontier Study: `{rep['model_label']}` | **{rep['overall_accuracy']*100:.2f}%** ({ok}/{tot}) | `{fp.name}` |")
    return "\n".join(rows)


def _replace_sync_block(text: str, name: str, body: str) -> str:
    start_tag = f"<!-- SYNC:{name}_START -->"
    end_tag = f"<!-- SYNC:{name}_END -->"
    pattern = re.compile(re.escape(start_tag) + r".*?" + re.escape(end_tag), flags=re.DOTALL)
    replacement = f"{start_tag}\n{body.rstrip()}\n{end_tag}"
    if not pattern.search(text):
        raise ValueError(f"Missing sync markers {start_tag} / {end_tag}")
    return pattern.sub(lambda _m: replacement, text, count=1)


def sync_all(check_only: bool = False) -> int:
    targets: dict[Path, list[tuple[str, str]]] = {
        ROOT / "docs" / "TECHNICAL_REPORT.md": [
            ("VALIDATION_SUMMARY", _render_validation_table()),
            ("EVAL_SUMMARY", _render_eval_summary()),
        ],
        ROOT / "README.md": [
            ("BENCHMARK_SNAPSHOT", _render_readme_snapshot()),
        ],
    }

    errors: list[str] = []
    for path, blocks in targets.items():
        if not path.is_file():
            errors.append(f"Missing doc file: {path}")
            continue
        orig = path.read_text(encoding="utf-8")
        updated = orig
        for name, body in blocks:
            try:
                updated = _replace_sync_block(updated, name, body)
            except ValueError as exc:
                errors.append(f"{path.relative_to(ROOT)}: {exc}")
        if check_only:
            if updated != orig:
                errors.append(f"{path.relative_to(ROOT)} is out of sync with committed JSON artifacts. Run: python scripts/sync_docs.py")
        else:
            if updated != orig:
                path.write_text(updated, encoding="utf-8", newline="\n")
                print(f"Updated {path.relative_to(ROOT)}")
            else:
                print(f"Already up to date: {path.relative_to(ROOT)}")

    scan_paths = [
        ROOT / "README.md",
        ROOT / "docs" / "TECHNICAL_REPORT.md",
        ROOT / "static" / "index.html",
    ]
    for sp in scan_paths:
        if not sp.is_file():
            continue
        txt = sp.read_text(encoding="utf-8")
        for pat, desc in FORBIDDEN_PATTERNS:
            if re.search(pat, txt):
                errors.append(f"{sp.relative_to(ROOT)} contains {desc}")

    if errors:
        for e in errors:
            print(f"[SYNC CHECK ERROR] {e}", file=sys.stderr)
        return 1
    print("Documentation sync verification passed (zero drift, zero stale links).")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync markdown docs from committed SchemForge JSON artifacts.")
    parser.add_argument("--check", action="store_true", help="Verify docs match JSON artifacts without editing files.")
    args = parser.parse_args()
    raise SystemExit(sync_all(check_only=args.check))


if __name__ == "__main__":
    main()
