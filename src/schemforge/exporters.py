"""Dataset Export Adapters for Industry Evaluation Standards, Harbor 0.25 & RLVR Post-Training.

Exports SchemForge audited datasets into:
  1. Hugging Face ImageFolder (`metadata.jsonl` + `README.md` Dataset Card)
  2. OpenAI Evals / Multimodal Chat-Completions JSONL
  3. Portable self-contained ZIP distribution archives (with offline Quiz Booklet HTML & CSV)
  4. Harbor 0.25 Evaluation Task Packages (`task.toml`, `instruction.md`, `tests/check.py`,
     `tests/test_outputs.py`, `solution/solve.sh` -> `/logs/verifier/reward.txt`)
  5. Grounded CoT / RLVR Post-Training Bundles (`rlvr_train.jsonl`, `sft_grounded_cot.jsonl`,
     optional `dpo_preferences.jsonl`, and standalone `schemforge_rlvr_reward.py` with IoU gating)
"""

from __future__ import annotations

import base64
import csv
import html
import io
import json
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any, Optional

from schemforge.netlist import TaskFamily, TaskPackage

_RLVR_REWARD_SOURCE = '''"""Zero-Dependency Standalone RLVR / GRPO Reward Verifier for SchemForge.

Implements `compute_score(data_source, solution_str, ground_truth, extra_info=None)`
with strict answer verification AND spatial `<box>[x1, y1, x2, y2]</box>` (0-1000 scale)
grounding IoU gating to prevent box-spraying and lucky-guess reward hacking.
"""

from __future__ import annotations

import re
from typing import Any, Optional

_BOX_RE = re.compile(
    r"<box>\\s*\\[\\s*(\\d+(?:\\.\\d+)?)\\s*,\\s*(\\d+(?:\\.\\d+)?)\\s*,\\s*(\\d+(?:\\.\\d+)?)\\s*,\\s*(\\d+(?:\\.\\d+)?)\\s*\\]\\s*</box>"
)
_ABSTAIN_TOKENS = (
    "CANNOT_DETERMINE",
    "CANNOT DETERMINE",
    "UNDETERMINED",
    "UNANSWERABLE",
    "INSUFFICIENT EVIDENCE",
)
_HEDGE_RE = re.compile(r"\\b(EITHER|NEITHER|MAYBE|POSSIBLY|UNCERTAIN|NOT\\s+SURE|WAIT|ACTUALLY)\\b")


def _extract_answer(solution_str: str) -> tuple[str, bool]:
    txt = (solution_str or "").strip()
    if not txt:
        return "", False
    m_tag = re.findall(r"<answer>(.*?)</answer>", txt, flags=re.IGNORECASE | re.DOTALL)
    if m_tag:
        return m_tag[-1].strip(), True
    stripped = re.sub(r"<think>.*?</think>", " ", txt, flags=re.IGNORECASE | re.DOTALL).strip()
    if re.search(r"<think>", stripped, flags=re.IGNORECASE):
        return "", False
    m_ans = re.findall(r"(?:FINAL\\s*ANSWER|ANSWER)\\s*[:\\-]\\s*([^\\n]+)", stripped, flags=re.IGNORECASE)
    if m_ans:
        return m_ans[-1].strip(), True
    m_box = re.findall(r"\\\\boxed\\{((?:[^{}]|\\{[^{}]*\\})*)\\}", stripped)
    if m_box:
        return m_box[-1].strip(), True
    lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
    return (lines[-1], False) if lines else ("", False)


def _normalize(candidate: str, answer_type: str) -> str:
    if not candidate:
        return "__UNSCORABLE__"
    c = re.sub(r"\\\\text\\{([^}]*)\\}", r" \\1 ", candidate)
    c_case = re.sub(r"[`*\\\"\'()$\\\\]", "", c).strip().rstrip(".").replace("—", " ").replace("–", " ")
    u = re.sub(r"\\s+", " ", c_case).strip().upper()
    if not u or u.endswith("?"):
        return "__UNSCORABLE__"
    u_sp = u.replace("-", " ").replace("_", " ")
    if any(tok.replace("_", " ") in u_sp for tok in _ABSTAIN_TOKENS):
        if re.search(r"\\b(OR|EITHER)\\b", u) and (re.search(r"\\b(ON|OFF|YES|NO)\\b", u) or re.search(r"\\d", u)):
            return "__UNSCORABLE__"
        return "CANNOT_DETERMINE"
    if _HEDGE_RE.search(u):
        return "__UNSCORABLE__"
    if answer_type == "binary":
        words = set(re.findall(r"\\b[A-Z]+\\b", u))
        if ("ON" in words and "OFF" in words) or ("YES" in words and "NO" in words):
            return "__UNSCORABLE__"
        for tok in ("ON", "OFF", "YES", "NO"):
            if tok in words:
                return tok
        return "__UNSCORABLE__"
    if answer_type == "mcq":
        if re.search(r"\\b(OR|BETWEEN)\\b", u):
            return "__UNSCORABLE__"
        m_vec = re.findall(r"L1\\s*=\\s*(ON|OFF)\\s*[,; ]+\\s*L2\\s*=\\s*(ON|OFF)", u)
        if m_vec:
            return f"L1={m_vec[-1][0]}, L2={m_vec[-1][1]}"
        m_tr = re.findall(r"\\b(ON|OFF)\\s*(?:->|TO)\\s*(ON|OFF)\\b", u)
        if m_tr:
            return f"{m_tr[-1][0]} -> {m_tr[-1][1]}"
        lamps = sorted(set(re.findall(r"\\b(L[1-4])\\b", u)))
        if lamps and not re.search(r"\\b[ABCD]\\s*[:\\.\\)]", c_case):
            return ", ".join(lamps)
        if u == "NONE":
            return "NONE"
        opts = list(dict.fromkeys(re.findall(r"\\b([ABCD])\\b", c_case)))
        return opts[0] if len(opts) == 1 else "__UNSCORABLE__"
    if answer_type == "numeric":
        if re.search(r"\\bOR\\b", u) and (len(re.findall(r"-?\\d+(?:\\.\\d+)?", u)) >= 2 or "OPEN" in u):
            return "__UNSCORABLE__"
        rhs = u.rsplit("=", 1)[-1].strip() if "=" in u else u
        if re.search(r"\\bOPEN\\b", rhs):
            return "__UNSCORABLE__" if re.search(r"\\d", rhs) else "OPEN"
        nums = re.findall(r"-?\\d+(?:\\.\\d+)?", rhs)
        if not nums:
            return "__UNSCORABLE__"
        val = float(nums[-1])
        ns = str(int(val)) if val.is_integer() else f"{val:g}"
        toks = set(re.findall(r"[A-Z]+", rhs))
        if "MA" in toks or "MILLIAMP" in rhs or "MILLIAMPS" in rhs:
            return f"{ns} mA"
        if "OHM" in rhs or "OHMS" in rhs or "Ω" in candidate.upper():
            return f"{ns} Ohm"
        return ns
    return u


def _answers_equal(pred: str, gt: str, answer_type: str) -> bool:
    if not pred or pred.startswith("__UNSCORABLE__"):
        return False
    pu, gu = pred.strip().upper(), gt.strip().upper()
    if gu == "CANNOT_DETERMINE" or pu == "CANNOT_DETERMINE":
        return pu == gu
    if answer_type == "numeric" and ("MA" in gu or "OHM" in gu):
        if ("MA" in pu and "OHM" in gu) or ("OHM" in pu and "MA" in gu):
            return False
        try:
            pf = float(pu.replace(" MA", "").replace(" OHM", "").strip())
            gf = float(gu.replace(" MA", "").replace(" OHM", "").strip())
            return abs(pf - gf) <= max(0.05, 0.005 * abs(gf))
        except ValueError:
            return False
    return pu == gu


def _box_iou(a: list[float], b: list[float]) -> float:
    ax1, ay1, ax2, ay2 = min(a[0], a[2]), min(a[1], a[3]), max(a[0], a[2]), max(a[1], a[3])
    bx1, by1, bx2, by2 = min(b[0], b[2]), min(b[1], b[3]), max(b[0], b[2]), max(b[1], b[3])
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter
    return (inter / union) if union > 0.0 else 0.0


def compute_score(
    data_source: str,
    solution_str: str,
    ground_truth: str,
    extra_info: Optional[dict[str, Any]] = None,
) -> float:
    """Compute grounded RLVR reward in [0.0, 1.0] with anti-box-spraying IoU gating."""
    info = extra_info or {}
    answer_type = str(info.get("answer_type", "binary"))
    cand, _ = _extract_answer(solution_str)
    pred = _normalize(cand, answer_type)
    if not _answers_equal(pred, ground_truth, answer_type):
        return 0.0

    expected_boxes: dict[str, list[float]] = info.get("expected_boxes") or {}
    if not expected_boxes:
        return 1.0

    pred_boxes: list[list[float]] = []
    for m in _BOX_RE.finditer(solution_str or ""):
        coords = [float(m.group(i)) for i in range(1, 5)]
        pred_boxes.append(coords)

    if not pred_boxes:
        # Lucky guess / ungrounded CoT: capped far below grounded visual reasoning
        return 0.35

    # Anti-box-spraying & giant-box reward-hacking guard
    max_allowed_boxes = max(8, int(round(2.5 * len(expected_boxes))))
    has_giant_box = any(abs(b[2] - b[0]) * abs(b[3] - b[1]) > 350000.0 for b in pred_boxes)
    if len(pred_boxes) > max_allowed_boxes or has_giant_box:
        return 0.15

    # Match each target component box against best predicted <box>
    best_ious = [max((_box_iou(pb, tb) for pb in pred_boxes), default=0.0) for tb in expected_boxes.values()]
    mean_iou = sum(best_ious) / len(best_ious)
    grounded_recall = sum(1 for v in best_ious if v >= 0.35) / len(best_ious)

    if grounded_recall < 0.35 and mean_iou < 0.30:
        # Wrong visual regions cited despite lucky answer
        return 0.35

    return round(0.70 + 0.30 * min(1.0, mean_iou), 4)
'''


_HARBOR_CHECK_TEMPLATE = '''"""Standalone Harbor 0.25 verifier for task {task_id}."""

from __future__ import annotations

import os
import re
from pathlib import Path

EXPECTED_ANSWER = {expected_answer!r}
ANSWER_TYPE = {answer_type!r}

_ABSTAIN = ("CANNOT_DETERMINE", "CANNOT DETERMINE", "UNDETERMINED", "UNANSWERABLE")
_HEDGE = re.compile(r"\\b(EITHER|NEITHER|MAYBE|POSSIBLY|UNCERTAIN|NOT\\s+SURE|WAIT|ACTUALLY)\\b")


def normalize_pred(raw: str, answer_type: str) -> str:
    txt = (raw or "").strip()
    if not txt:
        return "__UNSCORABLE__"
    txt = re.sub(r"<think>.*?</think>", " ", txt, flags=re.IGNORECASE | re.DOTALL).strip()
    m_ans = re.findall(r"(?:FINAL\\s*ANSWER|ANSWER)\\s*[:\\-]\\s*([^\\n]+)", txt, flags=re.IGNORECASE)
    cand = m_ans[-1].strip() if m_ans else ([ln.strip() for ln in txt.splitlines() if ln.strip()][-1] if txt.splitlines() else "")
    m_tag = re.findall(r"<answer>(.*?)</answer>", txt, flags=re.IGNORECASE | re.DOTALL)
    if m_tag:
        cand = m_tag[-1].strip()
    c_case = re.sub(r"[`*\\\"\'()$\\\\]", "", cand).strip().rstrip(".").replace("—", " ").replace("–", " ")
    u = re.sub(r"\\s+", " ", c_case).strip().upper()
    if not u or u.endswith("?"):
        return "__UNSCORABLE__"
    if any(tok in u.replace("_", " ") for tok in _ABSTAIN):
        return "CANNOT_DETERMINE"
    if _HEDGE.search(u):
        return "__UNSCORABLE__"
    if answer_type == "binary":
        words = set(re.findall(r"\\b[A-Z]+\\b", u))
        if ("ON" in words and "OFF" in words) or ("YES" in words and "NO" in words):
            return "__UNSCORABLE__"
        for tok in ("ON", "OFF", "YES", "NO"):
            if tok in words:
                return tok
        return "__UNSCORABLE__"
    if answer_type == "mcq":
        if re.search(r"\\b(OR|BETWEEN)\\b", u):
            return "__UNSCORABLE__"
        mv = re.findall(r"L1\\s*=\\s*(ON|OFF)\\s*[,; ]+\\s*L2\\s*=\\s*(ON|OFF)", u)
        if mv:
            return f"L1={{mv[-1][0]}}, L2={{mv[-1][1]}}"
        mt = re.findall(r"\\b(ON|OFF)\\s*(?:->|TO)\\s*(ON|OFF)\\b", u)
        if mt:
            return f"{{mt[-1][0]}} -> {{mt[-1][1]}}"
        lamps = sorted(set(re.findall(r"\\b(L[1-4])\\b", u)))
        if lamps and not re.search(r"\\b[ABCD]\\s*[:\\.\\)]", c_case):
            return ", ".join(lamps)
        if u == "NONE":
            return "NONE"
        opts = list(dict.fromkeys(re.findall(r"\\b([ABCD])\\b", c_case)))
        return opts[0] if len(opts) == 1 else "__UNSCORABLE__"
    if answer_type == "numeric":
        rhs = u.rsplit("=", 1)[-1].strip() if "=" in u else u
        if re.search(r"\\bOPEN\\b", rhs):
            return "OPEN"
        nums = re.findall(r"-?\\d+(?:\\.\\d+)?", rhs)
        if not nums:
            return "__UNSCORABLE__"
        val = float(nums[-1])
        ns = str(int(val)) if val.is_integer() else f"{{val:g}}"
        toks = set(re.findall(r"[A-Z]+", rhs))
        if "MA" in toks or "MILLIAMP" in rhs:
            return f"{{ns}} mA"
        if "OHM" in rhs or "OHMS" in rhs or "Ω" in cand.upper():
            return f"{{ns}} Ohm"
        return ns
    return u


def verify(answer_file: str | Path, reward_file: str | Path) -> float:
    ap = Path(answer_file)
    rp = Path(reward_file)
    rp.parent.mkdir(parents=True, exist_ok=True)
    reward = 0.0
    if ap.is_file():
        pred = normalize_pred(ap.read_text(encoding="utf-8"), ANSWER_TYPE)
        pu, gu = pred.strip().upper(), EXPECTED_ANSWER.strip().upper()
        if gu == "CANNOT_DETERMINE" or pu == "CANNOT_DETERMINE":
            reward = 1.0 if pu == gu else 0.0
        elif ANSWER_TYPE == "numeric" and ("MA" in gu or "OHM" in gu):
            if not (("MA" in pu and "OHM" in gu) or ("OHM" in pu and "MA" in gu)):
                try:
                    pf = float(pu.replace(" MA", "").replace(" OHM", "").strip())
                    gf = float(gu.replace(" MA", "").replace(" OHM", "").strip())
                    if abs(pf - gf) <= max(0.05, 0.005 * abs(gf)):
                        reward = 1.0
                except ValueError:
                    reward = 0.0
        elif pu == gu:
            reward = 1.0
    rp.write_text(f"{{reward}}\\n", encoding="utf-8")
    return reward


if __name__ == "__main__":
    ans_p = os.environ.get("HARBOR_ANSWER_FILE", "/app/answer.txt")
    rew_p = os.environ.get("HARBOR_REWARD_FILE", "/logs/verifier/reward.txt")
    verify(ans_p, rew_p)
'''


def _load_packages(dataset_jsonl: Path) -> list[TaskPackage]:
    return [
        TaskPackage.model_validate_json(ln)
        for ln in dataset_jsonl.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]


def export_huggingface_imagefolder(
    dataset_jsonl: str | Path, out_dir: str | Path
) -> dict:
    """Export dataset cleanly in Hugging Face `datasets` ImageFolder format."""
    ds_path = Path(dataset_jsonl).resolve()
    out_path = Path(out_dir).resolve()
    out_path.mkdir(parents=True, exist_ok=True)
    img_out = out_path / "data"
    img_out.mkdir(parents=True, exist_ok=True)

    tasks = _load_packages(ds_path)
    meta_rows: list[str] = []

    for t in tasks:
        src_img = Path(t.image_path)
        if not src_img.is_absolute() or not src_img.exists():
            src_img = (ds_path.parent / "images" / src_img.name).resolve()
        dst_rel = f"data/{src_img.name}"
        if src_img.exists():
            shutil.copy2(src_img, img_out / src_img.name)

        row = {
            "file_name": dst_rel,
            "task_id": t.task_id,
            "seed": t.seed,
            "family": t.family.value,
            "difficulty": t.difficulty.value,
            "theme": t.theme.value,
            "degradation": t.degradation.value,
            "label_mode": t.label_mode.value,
            "question": t.question,
            "answer": t.answer,
            "answer_type": t.answer_type,
            "choices": t.choices,
            "proof_steps": t.solver_proof.proof_steps,
            "mutation_description": t.mutation_description or "",
            "quality_passed": bool(t.quality_audit.passed) if t.quality_audit else True,
        }
        meta_rows.append(json.dumps(row))

    (out_path / "metadata.jsonl").write_text("\n".join(meta_rows) + "\n", encoding="utf-8")
    card = f"""---
task_categories:
- visual-question-answering
language:
- en
tags:
- engineering-schematics
- multimodal-evaluation
- synthetic-vqa
- schemforge
size_categories:
- n<1K
---

# SchemForge Synthetic Visual Reasoning Benchmark

Auto-exported benchmark containing **{len(tasks)}** formally solved and quality-audited IEEE/IEC electrical schematic visual reasoning tasks across 7 task families (`state_propagation`, `bridge_vs_junction`, `equivalent_resistance`, `fault_diagnosis`, `counterfactual_pair`, `component_audit`, `whole_system`).

Load locally via Hugging Face `datasets`:
```python
from datasets import load_dataset
ds = load_dataset("imagefolder", data_dir="{out_path.name}")
```
"""
    (out_path / "README.md").write_text(card, encoding="utf-8")
    return {"format": "huggingface_imagefolder", "count": len(tasks), "out_dir": str(out_path)}


def export_openai_evals_jsonl(
    dataset_jsonl: str | Path,
    out_file: str | Path,
    embed_base64: bool = False,
) -> dict:
    """Export standard Multimodal Eval JSONL compatible with OpenAI Evals / vLLM."""
    ds_path = Path(dataset_jsonl).resolve()
    out_path = Path(out_file).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tasks = _load_packages(ds_path)
    lines: list[str] = []

    for t in tasks:
        src_img = Path(t.image_path)
        if not src_img.is_absolute() or not src_img.exists():
            src_img = (ds_path.parent / "images" / src_img.name).resolve()
        if embed_base64 and src_img.exists():
            b64 = base64.b64encode(src_img.read_bytes()).decode("ascii")
            img_ref = f"data:image/png;base64,{b64}"
        else:
            img_ref = f"images/{src_img.name}"

        prompt_txt = t.question
        if t.choices:
            prompt_txt += f"\nChoices: {' | '.join(t.choices)}"

        record = {
            "id": t.task_id,
            "input": [
                {
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": prompt_txt},
                        {"type": "input_image", "image_url": img_ref},
                    ],
                }
            ],
            "ideal": t.answer,
            "metadata": {
                "family": t.family.value,
                "difficulty": t.difficulty.value,
                "degradation": t.degradation.value,
                "label_mode": t.label_mode.value,
                "answer_type": t.answer_type,
            },
        }
        lines.append(json.dumps(record))

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"format": "openai_evals_jsonl", "count": len(tasks), "out_file": str(out_path)}


def export_harbor_package(
    dataset_jsonl: str | Path,
    out_dir: str | Path,
    limit: Optional[int] = None,
) -> dict:
    """Export Harbor 0.25 task directories (`task.toml`, `instruction.md`, `solution/solve.sh`, `tests/check.py`)."""
    ds_path = Path(dataset_jsonl).resolve()
    out_path = Path(out_dir).resolve()
    out_path.mkdir(parents=True, exist_ok=True)
    tasks = _load_packages(ds_path)
    if limit is not None:
        tasks = tasks[:limit]

    exported_ids: list[str] = []
    for t in tasks:
        tdir = out_path / t.task_id
        env_dir = tdir / "environment"
        sol_dir = tdir / "solution"
        test_dir = tdir / "tests"
        for d in (env_dir, sol_dir, test_dir):
            d.mkdir(parents=True, exist_ok=True)

        src_img = Path(t.image_path)
        if not src_img.is_absolute() or not src_img.exists():
            src_img = (ds_path.parent / "images" / src_img.name).resolve()
        if src_img.exists():
            shutil.copy2(src_img, env_dir / "schematic.png")

        (env_dir / "Dockerfile").write_text(
            "FROM python:3.12-slim\nWORKDIR /app\nCOPY schematic.png /app/schematic.png\n",
            encoding="utf-8",
        )

        (tdir / "task.toml").write_text(
            f'''version = "0.25"

[metadata]
task_id = "{t.task_id}"
family = "{t.family.value}"
difficulty = "{t.difficulty.value}"
theme = "{t.theme.value}"
degradation = "{t.degradation.value}"
label_mode = "{t.label_mode.value}"
answer_type = "{t.answer_type}"

[verifier]
timeout_sec = 60.0

[agent]
timeout_sec = 180.0
''',
            encoding="utf-8",
        )

        opts_line = ""
        if t.choices:
            opts = list(t.choices)
            if "CANNOT_DETERMINE" not in opts:
                opts.append("CANNOT_DETERMINE")
            opts_line = f"\nValid options: `[{' | '.join(opts)}]`.\n"

        (tdir / "instruction.md").write_text(
            f"""# SchemForge Visual Reasoning Task: `{t.task_id}`

Inspect the electrical schematic image at `/app/schematic.png` (copied into `environment/schematic.png`).

## Question
{t.question}
{opts_line}
If decisive visual evidence is obscured, cropped, or unreadable due to glare/occlusion, reply with `CANNOT_DETERMINE`.

## Deliverable
Write your final answer line (`ANSWER: <your exact answer>`) to `/app/answer.txt`.
""",
            encoding="utf-8",
        )

        safe_ans = t.answer.replace("'", "'\\''")
        (sol_dir / "solve.sh").write_text(
            f"""#!/usr/bin/env bash
set -euo pipefail
TARGET="${{HARBOR_ANSWER_FILE:-/app/answer.txt}}"
mkdir -p "$(dirname "$TARGET")"
printf 'ANSWER: %s\\n' '{safe_ans}' > "$TARGET"
""",
            encoding="utf-8",
        )

        (test_dir / "check.py").write_text(
            _HARBOR_CHECK_TEMPLATE.format(
                task_id=t.task_id,
                expected_answer=t.answer,
                answer_type=t.answer_type,
            ),
            encoding="utf-8",
        )
        (test_dir / "test_outputs.py").write_text(
            """\"\"\"Pytest entrypoint compatible with Harbor 0.25 verifier runner.\"\"\"

import os
from pathlib import Path
from check import verify


def test_harbor_output_reward() -> None:
    ans_p = os.environ.get("HARBOR_ANSWER_FILE", "/app/answer.txt")
    rew_p = os.environ.get("HARBOR_REWARD_FILE", "/logs/verifier/reward.txt")
    reward = verify(ans_p, rew_p)
    assert Path(rew_p).is_file()
    assert reward == 1.0, f"Expected reward 1.0, got {reward}"
""",
            encoding="utf-8",
        )
        (test_dir / "test.sh").write_text(
            "#!/usr/bin/env bash\nset -euo pipefail\npython3 /tests/check.py\n",
            encoding="utf-8",
        )
        exported_ids.append(t.task_id)

    manifest = {
        "format": "harbor_0.25",
        "harbor_version": "0.25",
        "count": len(exported_ids),
        "task_ids": exported_ids,
    }
    (out_path / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {**manifest, "out_dir": str(out_path)}


def _normalize_boxes_1000(t: TaskPackage) -> dict[str, list[int]]:
    """Convert pixel rendered_bboxes into normalized [x1, y1, x2, y2] (0-1000 scale)."""
    if t.family == TaskFamily.COUNTERFACTUAL_PAIR:
        cw, ch = 1600.0, 760.0
    else:
        cw, ch = 1280.0, 800.0
    out: dict[str, list[int]] = {}
    for k, bb in t.rendered_bboxes.items():
        if not k.startswith("comp:") or k == "comp:title_block":
            continue
        cid = k.split(":", 1)[1]
        x1 = max(0, min(1000, int(round(bb.x1 / cw * 1000.0))))
        y1 = max(0, min(1000, int(round(bb.y1 / ch * 1000.0))))
        x2 = max(0, min(1000, int(round(bb.x2 / cw * 1000.0))))
        y2 = max(0, min(1000, int(round(bb.y2 / ch * 1000.0))))
        out[cid] = [x1, y1, x2, y2]
    return out


def _build_grounded_cot(t: TaskPackage, boxes_1000: dict[str, list[int]]) -> tuple[str, dict[str, list[int]]]:
    """Build grounded <think> CoT referencing exact normalized <box>[x1,y1,x2,y2]</box> citations."""
    cited_boxes: dict[str, list[int]] = {}
    grounded_steps: list[str] = []
    sorted_ids = sorted(boxes_1000.keys(), key=len, reverse=True)

    for step in (t.solver_proof.proof_steps or []):
        annotated = step
        for cid in sorted_ids:
            # Match component ID word boundary (or stripped A_/B_ prefix in dual-panel)
            bare_id = cid[2:] if cid.startswith(("A_", "B_")) else cid
            if re.search(rf"\b{re.escape(bare_id)}\b", annotated):
                box = boxes_1000[cid]
                cited_boxes[cid] = box
                if f"<box>{box}</box>" not in annotated:
                    annotated = re.sub(
                        rf"\b({re.escape(bare_id)})\b",
                        rf"\1 <box>[{box[0]}, {box[1]}, {box[2]}, {box[3]}]</box>",
                        annotated,
                        count=1,
                    )
        grounded_steps.append(annotated)

    # Ensure at least 1 component box is cited when boxes exist
    if not cited_boxes and boxes_1000:
        first_id = sorted(boxes_1000.keys())[0]
        box = boxes_1000[first_id]
        cited_boxes[first_id] = box
        grounded_steps.insert(0, f"Inspecting {first_id} <box>[{box[0]}, {box[1]}, {box[2]}, {box[3]}]</box>.")

    cot = "<think>\n" + "\n".join(f"- {s}" for s in grounded_steps) + f"\n</think>\n<answer>{t.answer}</answer>"
    return cot, cited_boxes


def export_posttrain_rlvr(
    dataset_jsonl: str | Path,
    out_dir: str | Path,
    eval_reports: Optional[list[dict[str, Any]]] = None,
) -> dict:
    """Export grounded CoT SFT, RLVR train JSONL, optional DPO pairs & standalone reward scorer."""
    ds_path = Path(dataset_jsonl).resolve()
    out_path = Path(out_dir).resolve()
    out_path.mkdir(parents=True, exist_ok=True)
    tasks = _load_packages(ds_path)

    rlvr_rows: list[str] = []
    sft_rows: list[str] = []
    grounded_by_id: dict[str, tuple[str, dict[str, list[int]], TaskPackage]] = {}

    for t in tasks:
        boxes_1000 = _normalize_boxes_1000(t)
        cot_str, expected_boxes = _build_grounded_cot(t, boxes_1000)
        grounded_by_id[t.task_id] = (cot_str, expected_boxes, t)

        src_img = Path(t.image_path)
        if not src_img.is_absolute() or not src_img.exists():
            src_img = (ds_path.parent / "images" / src_img.name).resolve()

        prompt_txt = t.question
        if t.choices:
            opts = list(t.choices)
            if "CANNOT_DETERMINE" not in opts:
                opts.append("CANNOT_DETERMINE")
            prompt_txt += f"\nValid options: [{' | '.join(opts)}]."
        prompt_txt += "\nCite relevant component coordinates using <box>[x1, y1, x2, y2]</box> (0-1000 scale) inside <think>...</think> and give <answer>...</answer>."

        rlvr_rows.append(
            json.dumps({
                "data_source": "schemforge",
                "task_id": t.task_id,
                "prompt": [{"role": "user", "content": prompt_txt}],
                "image_path": str(src_img),
                "ground_truth": t.answer,
                "solution": cot_str,
                "ability": "visual_schematic_reasoning",
                "extra_info": {
                    "task_id": t.task_id,
                    "family": t.family.value,
                    "difficulty": t.difficulty.value,
                    "degradation": t.degradation.value,
                    "answer_type": t.answer_type,
                    "expected_boxes": expected_boxes,
                },
            })
        )
        sft_rows.append(
            json.dumps({
                "task_id": t.task_id,
                "image": str(src_img),
                "messages": [
                    {"role": "user", "content": prompt_txt},
                    {"role": "assistant", "content": cot_str},
                ],
                "metadata": {
                    "family": t.family.value,
                    "difficulty": t.difficulty.value,
                    "answer": t.answer,
                    "expected_boxes": expected_boxes,
                },
            })
        )

    (out_path / "rlvr_train.jsonl").write_text("\n".join(rlvr_rows) + ("\n" if rlvr_rows else ""), encoding="utf-8")
    (out_path / "sft_grounded_cot.jsonl").write_text("\n".join(sft_rows) + ("\n" if sft_rows else ""), encoding="utf-8")
    (out_path / "schemforge_rlvr_reward.py").write_text(_RLVR_REWARD_SOURCE, encoding="utf-8")

    dpo_rows: list[str] = []
    if eval_reports:
        for rep in eval_reports:
            model_lbl = rep.get("model_label", "unknown")
            for rec in rep.get("records", []):
                if rec.get("correct") or rec.get("error"):
                    continue
                tid = rec.get("task_id")
                if tid not in grounded_by_id:
                    continue
                chosen_cot, exp_boxes, t_obj = grounded_by_id[tid]
                rejected_raw = rec.get("raw_response") or rec.get("normalized_prediction") or ""
                if not rejected_raw.strip():
                    continue
                dpo_rows.append(
                    json.dumps({
                        "task_id": tid,
                        "image_path": t_obj.image_path,
                        "prompt": t_obj.question,
                        "chosen": chosen_cot,
                        "rejected": rejected_raw,
                        "rejected_model": model_lbl,
                        "error_category": rec.get("error_category"),
                        "expected_boxes": exp_boxes,
                    })
                )

    dpo_path = out_path / "dpo_preferences.jsonl"
    if dpo_rows:
        dpo_path.write_text("\n".join(dpo_rows) + "\n", encoding="utf-8")

    return {
        "format": "posttrain_rlvr",
        "count": len(tasks),
        "rlvr_file": str(out_path / "rlvr_train.jsonl"),
        "sft_file": str(out_path / "sft_grounded_cot.jsonl"),
        "reward_module": str(out_path / "schemforge_rlvr_reward.py"),
        "dpo_pairs": len(dpo_rows),
        "dpo_file": str(dpo_path) if dpo_rows else None,
        "out_dir": str(out_path),
    }


_EXPORT_TOPIC_NAMES = {
    "state_propagation": "Switches & Logic Gates",
    "bridge_vs_junction": "Crossing Wires (Bridge vs Dot)",
    "equivalent_resistance": "Total Resistance (Ohms)",
    "fault_diagnosis": "Find the Broken Part",
    "counterfactual_pair": "Spot the Difference (A vs B)",
    "component_audit": "Count & Read Parts",
    "whole_system": "Full System (Power + Gates + Ohms)",
}


def export_human_quiz_files(
    dataset_jsonl: str | Path,
    batch_dir: str | Path,
    max_html_cards: int = 200,
) -> None:
    """Write human-friendly CSV, printable offline HTML Quiz Booklet, and README inside batch_dir."""
    ds_path = Path(dataset_jsonl).resolve()
    root_dir = Path(batch_dir).resolve()
    tasks = _load_packages(ds_path)

    csv_buf = io.StringIO()
    writer = csv.writer(csv_buf)
    writer.writerow([
        "Question #",
        "Question ID",
        "Topic",
        "Difficulty",
        "Paper Style",
        "Question",
        "Correct Answer",
        "Choices",
        "Step-by-Step Solution",
        "Image File",
    ])
    for idx, t in enumerate(tasks, start=1):
        rel_img = f"images/{Path(t.image_path).name}"
        has_img = (root_dir / rel_img).exists()
        steps_txt = " | ".join(t.solver_proof.proof_steps) if t.solver_proof else ""
        writer.writerow([
            idx,
            t.task_id,
            _EXPORT_TOPIC_NAMES.get(t.family.value, t.family.value),
            t.difficulty.value.title(),
            t.theme.value,
            t.question,
            t.answer,
            ", ".join(t.choices) if t.choices else "",
            steps_txt,
            rel_img if has_img else "(on-demand in web viewer)",
        ])
    (root_dir / "questions_and_answers.csv").write_text("\ufeff" + csv_buf.getvalue(), encoding="utf-8")

    mat_count = sum(1 for t in tasks if (root_dir / "images" / Path(t.image_path).name).exists())
    readme = (
        f"SchemForge Question Set Export ({len(tasks)} Questions)\n"
        + "=" * 54
        + "\n\n"
        "What is inside this ZIP folder:\n"
        "  1. OPEN_ME_QUIZ_BOOKLET.html  -- Double-click to open an offline quiz & answer key in Chrome/Safari.\n"
        "                                   Includes interactive Show/Hide Answers and Print/Save as PDF.\n"
        "  2. questions_and_answers.csv  -- Open in Excel, Numbers, or Google Sheets for all questions & solutions.\n"
        f"  3. images/                    -- Circuit diagram PNG images ({mat_count} pre-rendered in this archive).\n"
        "  4. dataset.jsonl / exports/   -- Standard AI benchmark formats (Hugging Face ImageFolder & OpenAI Evals).\n"
    )
    (root_dir / "README_WHAT_IS_INSIDE.txt").write_text(readme, encoding="utf-8")

    cards_html: list[str] = []
    shown = 0
    for idx, t in enumerate(tasks, start=1):
        img_name = Path(t.image_path).name
        rel_img = f"images/{img_name}"
        if not (root_dir / rel_img).exists():
            continue
        if shown >= max_html_cards:
            break
        shown += 1
        topic = html.escape(_EXPORT_TOPIC_NAMES.get(t.family.value, t.family.value))
        diff = html.escape(t.difficulty.value.title())
        q_txt = html.escape(t.question)
        ans_txt = html.escape(t.answer)
        steps_li = "".join(f"<li>{html.escape(s)}</li>" for s in (t.solver_proof.proof_steps if t.solver_proof else []))
        choices_html = ""
        if t.choices:
            choices_html = '<div class="choices">' + "".join(
                f'<span class="choice">{html.escape(c)}</span>' for c in t.choices
            ) + "</div>"
        cards_html.append(
            f'<div class="card">'
            f'<div class="card-head"><b>Question #{idx}</b> &middot; <span>{topic}</span> &middot; <span>{diff}</span></div>'
            f'<img src="{html.escape(rel_img)}" alt="{html.escape(t.task_id)}" />'
            f'<p class="q">{q_txt}</p>'
            f'{choices_html}'
            f'<details class="ans"><summary>Show Verified Answer &amp; Steps</summary>'
            f'<div class="ans-box"><b>Answer: {ans_txt}</b><ol>{steps_li}</ol></div>'
            f'</details></div>'
        )

    note_banner = ""
    if len(tasks) > shown:
        note_banner = (
            f'<div class="note">Showing {shown} pre-rendered visual circuit sheets below out of {len(tasks)} total questions. '
            f'Every single question and answer (all {len(tasks)}) is included in <code>questions_and_answers.csv</code>.</div>'
        )

    booklet_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>SchemForge Printable Quiz Booklet ({len(tasks)} Questions)</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; max-width: 960px; margin: 24px auto; padding: 0 18px; color: #1c1917; background: #f8f6f0; }}
  .top {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; border-bottom: 2px solid #1c1917; padding-bottom: 12px; margin-bottom: 18px; }}
  button {{ padding: 8px 14px; font-weight: 600; cursor: pointer; border: 1.5px solid #1c1917; background: #fff; }}
  button.primary {{ background: #9a3412; color: #fff; }}
  .note {{ background: #fef3c7; border: 1.5px solid #1c1917; padding: 10px 14px; margin-bottom: 18px; font-size: 13.5px; }}
  .card {{ background: #fff; border: 1.5px solid #1c1917; padding: 16px; margin-bottom: 18px; page-break-inside: avoid; }}
  .card-head {{ font-size: 13px; color: #57534e; margin-bottom: 10px; border-bottom: 1px dashed #d6ceb8; padding-bottom: 6px; }}
  img {{ max-width: 100%; height: auto; border: 1px solid #d6ceb8; display: block; margin: 0 auto 12px auto; }}
  .q {{ font-size: 15px; line-height: 1.5; margin: 8px 0; }}
  .choices {{ display: flex; flex-wrap: wrap; gap: 8px; margin: 8px 0 12px 0; }}
  .choice {{ background: #eee8d8; border: 1px solid #1c1917; padding: 4px 10px; font-size: 13px; font-family: monospace; }}
  details.ans summary {{ cursor: pointer; font-weight: 700; color: #9a3412; margin-top: 8px; }}
  .ans-box {{ background: #dcfce7; border: 1px solid #15803d; padding: 10px 14px; margin-top: 8px; font-size: 13.5px; }}
  @media print {{ .no-print {{ display: none; }} body {{ background: #fff; }} }}
</style>
</head>
<body>
<div class="top">
  <div>
    <h1 style="margin:0; font-size:22px;">Circuit Quiz Booklet ({len(tasks)} Questions)</h1>
    <div style="font-size:13px; color:#57534e;">Verified answers &amp; step-by-step solutions included</div>
  </div>
  <div class="no-print" style="display:flex; gap:8px;">
    <button onclick="document.querySelectorAll('details.ans').forEach(d=>d.open=true)">Show All Answers</button>
    <button onclick="document.querySelectorAll('details.ans').forEach(d=>d.open=false)">Hide All Answers</button>
    <button class="primary" onclick="window.print()">Print / Save PDF</button>
  </div>
</div>
{note_banner}
{"".join(cards_html) if cards_html else '<div class="note">Open <code>questions_and_answers.csv</code> in Excel or use the web viewer to render images on demand.</div>'}
</body>
</html>
"""
    (root_dir / "OPEN_ME_QUIZ_BOOKLET.html").write_text(booklet_html, encoding="utf-8")


def create_batch_archive(
    batch_dir: str | Path,
    out_zip_path: Optional[str | Path] = None,
) -> Path:
    """Create a self-contained portable ZIP bundle of a dataset directory."""
    src_dir = Path(batch_dir).resolve()
    zip_path = Path(out_zip_path).resolve() if out_zip_path else src_dir.with_suffix(".zip")
    zip_path.parent.mkdir(parents=True, exist_ok=True)

    ds_jsonl = src_dir / "dataset.jsonl"
    if ds_jsonl.exists():
        export_human_quiz_files(ds_jsonl, src_dir)
        hf_dir = src_dir / "exports" / "huggingface"
        if not hf_dir.exists():
            export_huggingface_imagefolder(ds_jsonl, hf_dir)
        oai_file = src_dir / "exports" / "openai_evals.jsonl"
        if not oai_file.exists():
            export_openai_evals_jsonl(ds_jsonl, oai_file, embed_base64=False)

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(src_dir.rglob("*")):
            if p.is_file() and p != zip_path:
                zf.write(p, arcname=str(p.relative_to(src_dir)))
    return zip_path
