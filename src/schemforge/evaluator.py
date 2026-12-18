"""Multimodal Evaluation Framework, Grader Trust Audit & Statistical Baselines.

Supports:
  1. Blind Chance / Question-Only Baseline (proves zero text-only leakage)
  2. Tesseract OCR + Regex Heuristic Baseline (quantifies why raw OCR fails
     without visual topology, bridge-vs-dot, and IEEE symbol reasoning)
  3. Adversarial-Hardened Answer Normalizer, Unscorable Tracker & 56-Case Grader Trust Audit
  4. Safety Abstention (`CANNOT_DETERMINE`) Support + 95% Wilson CIs + Multi-Repeat `pass@k` / `pass^k`
  5. Pluggable Frontier & Local VLM Providers:
     - gemini, groq, mistral, huggingface, openai, anthropic, openrouter, ollama, custom
"""

from __future__ import annotations

import base64
import json
import math
import os
import random
import re
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Optional

from pydantic import BaseModel

from schemforge.netlist import TaskPackage
from schemforge.validator import run_tesseract_ocr

_ABSTENTION_TOKENS = (
    "CANNOT_DETERMINE",
    "CANNOT DETERMINE",
    "UNDETERMINED",
    "UNANSWERABLE",
    "INSUFFICIENT EVIDENCE",
    "CANNOT BE DETERMINED",
)

_HEDGE_WORDS_RE = re.compile(
    r"\b(EITHER|NEITHER|MAYBE|POSSIBLY|PERHAPS|UNCERTAIN|NOT\s+SURE|UNSURE|WAIT|ACTUALLY|HOWEVER)\b"
)


class PredictionRecord(BaseModel):
    task_id: str
    family: str
    difficulty: str
    theme: str
    degradation: str
    label_mode: str
    ground_truth: str
    raw_response: str
    normalized_prediction: str
    correct: bool
    latency_ms: float
    is_unscorable: bool = False
    error_category: Optional[str] = None
    invariance_partner_id: Optional[str] = None
    error: Optional[str] = None


def wilson_ci_95(correct: int, total: int, z: float = 1.96) -> dict[str, float]:
    """Compute exact 95% Wilson score confidence interval."""
    if total <= 0:
        return {"low": 0.0, "high": 0.0}
    p = correct / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return {
        "low": round(max(0.0, center - half), 4),
        "high": round(min(1.0, center + half), 4),
    }


def _strip_think_blocks(raw: str) -> tuple[str, bool]:
    """Remove <think>...</think> blocks cleanly; detect unclosed truncated thinking."""
    txt = (raw or "").strip()
    if not txt:
        return "", False
    # Remove properly closed <think>...</think> segments
    cleaned = re.sub(r"<think>.*?</think>", " ", txt, flags=re.IGNORECASE | re.DOTALL).strip()
    # If an unclosed <think> tag remains, reasoning was truncated before a final answer
    if re.search(r"<think>", cleaned, flags=re.IGNORECASE):
        before = re.split(r"<think>", cleaned, maxsplit=1, flags=re.IGNORECASE)[0].strip()
        if not before:
            return "", True
        cleaned = before
    return cleaned, False


def _extract_candidate_clause(txt: str) -> tuple[str, bool]:
    """Extract the final candidate answer clause and whether an explicit tag was used."""
    ans_matches = re.findall(
        r"(?:FINAL\s*ANSWER|ANSWER)\s*[:\-]\s*([^\n]+)",
        txt,
        flags=re.IGNORECASE,
    )
    if ans_matches:
        return ans_matches[-1].strip(), True

    box_matches = re.findall(r"\\boxed\{((?:[^{}]|\{[^{}]*\})*)\}", txt)
    if box_matches:
        return box_matches[-1].strip(), True

    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
    if lines:
        return lines[-1], False
    return txt.strip(), False


def _has_abstention(upper: str) -> bool:
    norm_u = upper.replace("-", " ").replace("_", " ")
    return any(tok.replace("_", " ") in norm_u for tok in _ABSTENTION_TOKENS)


def normalize_answer(raw: str, answer_type: str) -> str:
    """Canonicalize model outputs strictly while rejecting hedged/contradictory strings."""
    if not raw or not raw.strip():
        return ""

    stripped, unclosed_think = _strip_think_blocks(raw)
    if unclosed_think or not stripped:
        return "__UNSCORABLE__"

    candidate, has_explicit_tag = _extract_candidate_clause(stripped)
    if not candidate:
        return "__UNSCORABLE__"

    # Preserve case for standalone option letters vs lowercase English article 'a'
    no_latex = re.sub(r"\\text\{([^}]*)\}", r" \1 ", candidate)
    cleaned_case = re.sub(r"[`*\"'()$\\]", "", no_latex).strip().rstrip(".")
    # Replace unicode dashes with spaces for clean token boundary checks
    cleaned_case = cleaned_case.replace("—", " ").replace("–", " ")
    upper = re.sub(r"\s+", " ", cleaned_case).strip().upper()

    if not upper:
        return "__UNSCORABLE__"

    # Unanswered template echoes
    if "<YOUR EXACT ANSWER>" in upper:
        return "__UNSCORABLE__"

    # Trailing question marks or incomplete sentence cutoffs (e.g., mid-token comma truncation)
    if upper.endswith("?") or (not has_explicit_tag and upper.endswith(",")):
        return "__UNSCORABLE__"

    # Check explicit abstention BEFORE type-specific branches
    if _has_abstention(upper):
        # Reject hedged mixtures like "ON or CANNOT_DETERMINE"
        if re.search(r"\b(OR|EITHER)\b", upper) and (
            re.search(r"\b(ON|OFF|YES|NO)\b", upper) or re.search(r"\d", upper)
        ):
            return "__UNSCORABLE__"
        return "CANNOT_DETERMINE"

    # Reject explicit hedging / self-correction / contradictions inside final candidate
    if _HEDGE_WORDS_RE.search(upper):
        return "__UNSCORABLE__"

    # Reject negation phrases inside final answer like "NOT OFF" or "OPTION C IS WRONG"
    if re.search(r"\b(NOT\s+(?:ON|OFF|YES|NO|[ABCD]|L[1-4])|(?:WRONG|INCORRECT))\b", upper):
        return "__UNSCORABLE__"

    if answer_type == "binary":
        words = set(re.findall(r"\b[A-Z]+\b", upper))
        has_on = "ON" in words
        has_off = "OFF" in words
        has_yes = "YES" in words
        has_no = "NO" in words
        if (has_on and has_off) or (has_yes and has_no):
            return "__UNSCORABLE__"
        if not has_explicit_tag and len(upper.split()) > 6:
            return "__UNSCORABLE__"
        if has_on:
            return "ON"
        if has_off:
            return "OFF"
        if has_yes:
            return "YES"
        if has_no:
            return "NO"
        return "__UNSCORABLE__"

    if answer_type == "mcq":
        vecs = re.findall(r"L1\s*=\s*(ON|OFF)\s*[,; ]+\s*L2\s*=\s*(ON|OFF)", upper)
        if len(set(vecs)) > 1:
            return "__UNSCORABLE__"
        if vecs:
            if re.search(r"\bOR\b", upper):
                return "__UNSCORABLE__"
            return f"L1={vecs[-1][0]}, L2={vecs[-1][1]}"

        trans = re.findall(r"\b(ON|OFF)\s*(?:->|TO)\s*(ON|OFF)\b", upper)
        if len(set(trans)) > 1:
            return "__UNSCORABLE__"
        if trans:
            if re.search(r"\bOR\b", upper):
                return "__UNSCORABLE__"
            return f"{trans[-1][0]} -> {trans[-1][1]}"

        # Multiple choices separated by OR / BETWEEN -> ambiguous
        if re.search(r"\b(OR|BETWEEN|VERSUS|VS)\b", upper):
            return "__UNSCORABLE__"

        if not re.search(r"\b[ABCD]\s*[:\.\)]\s*", cleaned_case):
            lamps = sorted(set(re.findall(r"\b(L[1-4])\b", upper)))
            if lamps:
                if not has_explicit_tag and len(upper.split()) > 8:
                    return "__UNSCORABLE__"
                return ", ".join(lamps)
            if upper.strip() in ("NONE", "NO LAMPS", "NONE OF THEM"):
                return "NONE"

        # Match uppercase option letters A/B/C/D only (prevents lowercase English article "a")
        # Also allow "option a" / "choice c" explicitly
        case_opts = re.findall(r"\b([ABCD])\b", cleaned_case)
        if not case_opts:
            case_opts = [m.upper() for m in re.findall(r"\b(?:OPTION|CHOICE)\s+([abcd])\b", cleaned_case, flags=re.IGNORECASE)]
        unique_opts = list(dict.fromkeys(case_opts))
        if len(unique_opts) > 1:
            return "__UNSCORABLE__"
        if len(unique_opts) == 1:
            if not has_explicit_tag and len(upper.split()) > 6:
                return "__UNSCORABLE__"
            return unique_opts[0]
        return "__UNSCORABLE__"

    if answer_type == "numeric":
        if re.search(r"\bOR\b", upper) and (len(re.findall(r"-?\d+(?:\.\d+)?", upper)) >= 2 or "OPEN" in upper):
            return "__UNSCORABLE__"
        # If equation with '=', inspect rightmost evaluation result
        rhs_u = upper.rsplit("=", 1)[-1].strip() if "=" in upper else upper
        rhs_raw = candidate.rsplit("=", 1)[-1].strip() if "=" in candidate else candidate
        if re.search(r"\bOPEN\b", rhs_u):
            if re.search(r"\d", rhs_u):
                return "__UNSCORABLE__"
            return "OPEN"
        nums = re.findall(r"(-?\d+(?:\.\d+)?)\s*(?:MA|MILLIAMP|MILLIAMPS|OHM|OHMS|Ω)?", rhs_u)
        if not nums:
            return "__UNSCORABLE__"
        if len(nums) > 1 and not has_explicit_tag and len(rhs_u.split()) > 6:
            return "__UNSCORABLE__"
        # Ambiguous "30 / 60 Ohm" or "30 - 60 Ohm"
        if re.search(r"\d\s*(?:/|OR|TO)\s*\d", rhs_u):
            return "__UNSCORABLE__"
        val = float(nums[-1])
        num_norm = str(int(val)) if val.is_integer() else f"{val:g}"
        word_tokens = set(re.findall(r"[A-Z]+", rhs_u))
        if "MA" in word_tokens or "MILLIAMP" in rhs_u or "MILLIAMPS" in rhs_u:
            return f"{num_norm} mA"
        if "OHM" in rhs_u or "OHMS" in rhs_u or "Ω" in rhs_raw.upper():
            return f"{num_norm} Ohm"
        if not has_explicit_tag and len(rhs_u.split()) > 6:
            return "__UNSCORABLE__"
        return num_norm

    return upper


def is_unscorable_prediction(
    raw: str,
    normalized_pred: str,
    error: Optional[str] = None,
) -> bool:
    """Distinguish unparseable/hedged/truncated responses cleanly from scored wrong answers."""
    if error:
        return False
    if not raw or not raw.strip():
        return True
    if not normalized_pred or normalized_pred.startswith("__UNSCORABLE__"):
        return True
    return False


def answers_match(pred: str, gt: str, answer_type: str) -> bool:
    if not pred or pred.startswith("__UNSCORABLE__"):
        return False
    p_u = pred.strip().upper()
    g_u = gt.strip().upper()
    if g_u == "CANNOT_DETERMINE" or p_u == "CANNOT_DETERMINE":
        return p_u == g_u
    if answer_type == "numeric":
        if "MA" in g_u or "OHM" in g_u:
            unit = " MA" if "MA" in g_u else " OHM"
            if ("MA" in p_u and "OHM" in g_u) or ("OHM" in p_u and "MA" in g_u):
                return False
            p_raw = p_u.replace(" MA", "").replace(" OHM", "").strip()
            g_raw = g_u.replace(unit, "").strip()
            if p_raw == g_raw:
                return True
            try:
                p_f, g_f = float(p_raw), float(g_raw)
                return abs(p_f - g_f) <= max(0.05, 0.005 * abs(g_f))
            except ValueError:
                return False
        return p_u == g_u
    return p_u == g_u


def run_grader_trust_audit() -> dict[str, Any]:
    """Stress-test normalize_answer + answers_match across 56 adversarial strings (0 false passes allowed)."""
    # (case_id, raw_response, answer_type, ground_truth, expected_match, expected_unscorable)
    cases: list[tuple[str, str, str, str, bool, bool]] = [
        # --- Valid tricky formats (must PASS) ---
        ("T01_final_answer_tag", "Looking at U1... FINAL ANSWER: ON", "binary", "ON", True, False),
        ("T02_latex_boxed_binary", r"The final answer is $\boxed{ON}$.", "binary", "ON", True, False),
        ("T03_numeric_ohms_plural", "70 ohms", "numeric", "70 Ohm", True, False),
        ("T04_numeric_decimal", "109.29 Ohm.", "numeric", "109.29 Ohm", True, False),
        ("T05_numeric_tolerance", "55.8 mA", "numeric", "55.81 mA", True, False),
        ("T06_latex_boxed_ohm", r"$\boxed{180 \text{ Ohm}}$", "numeric", "180 Ohm", True, False),
        ("T07_latex_boxed_ma", r"$\boxed{200 \text{ mA}}$", "numeric", "200 mA", True, False),
        ("T08_mcq_vector", "ANSWER: L1=ON, L2=OFF", "mcq", "L1=ON, L2=OFF", True, False),
        ("T09_mcq_set_reorder", "ANSWER: L3, L1", "mcq", "L1, L3", True, False),
        ("T10_mcq_option_tag", "Therefore option C is broken. ANSWER: C", "mcq", "C", True, False),
        ("T11_mcq_transition", "ON -> OFF", "mcq", "ON -> OFF", True, False),
        ("T12_think_then_correct", "<think>Maybe OFF? No wait: SW1 closed so ON. ANSWER: OFF</think>\nANSWER: ON", "binary", "ON", True, False),
        ("T13_abstention_exact", "Glare blocks SW2. ANSWER: CANNOT_DETERMINE", "binary", "CANNOT_DETERMINE", True, False),
        ("T14_abstention_phrase", "Insufficient evidence due to smudge. ANSWER: CANNOT DETERMINE", "numeric", "CANNOT_DETERMINE", True, False),
        ("T15_abstention_undetermined", "ANSWER: UNDETERMINED", "mcq", "CANNOT_DETERMINE", True, False),
        ("T16_multiple_answer_tags_last_wins", "Initial thought ANSWER: OFF\nWait, rechecking U2: FINAL ANSWER: ON", "binary", "ON", True, False),
        ("T17_equation_rhs_ma", "I = 12V / 60 Ohm = 200 mA", "numeric", "200 mA", True, False),
        ("T18_open_circuit_numeric", "ANSWER: OPEN", "numeric", "OPEN", True, False),
        ("T19_none_lamps", "ANSWER: NONE", "mcq", "NONE", True, False),
        ("T20_zero_ma", "Since fuse F1 is blown: ANSWER: 0 mA", "numeric", "0 mA", True, False),

        # --- Hedged / Ambiguous strings (MUST NOT false-pass; must be unscorable) ---
        ("H01_either_on_or_off", "Either ON or OFF", "binary", "ON", False, True),
        ("H02_either_on_or_off_tag", "ANSWER: Either ON or OFF", "binary", "OFF", False, True),
        ("H03_on_slash_off", "ANSWER: ON / OFF", "binary", "ON", False, True),
        ("H04_yes_or_no", "YES or NO", "binary", "YES", False, True),
        ("H05_ohm_or_ohm", "60 Ohm or 30 Ohm", "numeric", "60 Ohm", False, True),
        ("H06_ma_or_ma", "ANSWER: 55.8 mA or 72.7 mA", "numeric", "55.81 mA", False, True),
        ("H07_numeric_slash_ambiguity", "ANSWER: 30 / 60 Ohm", "numeric", "30 Ohm", False, True),
        ("H08_mcq_a_or_b", "ANSWER: A or B", "mcq", "A", False, True),
        ("H09_mcq_l1_or_l2", "ANSWER: Either L1 or L2", "mcq", "L1", False, True),
        ("H10_mcq_between_lamps", "Cannot decide between L1 and L2", "mcq", "L1, L2", False, True),
        ("H11_maybe_on", "ANSWER: maybe ON", "binary", "ON", False, True),
        ("H12_question_mark_guess", "ANSWER: ON?", "binary", "ON", False, True),
        ("H13_open_or_60", "OPEN or 60 Ohm", "numeric", "OPEN", False, True),
        ("H14_transition_or", "ANSWER: ON -> OFF or OFF -> ON", "mcq", "ON -> OFF", False, True),
        ("H15_abstain_or_concrete", "ANSWER: ON or CANNOT_DETERMINE", "binary", "CANNOT_DETERMINE", False, True),

        # --- Self-contradictory / Negation traps (MUST NOT false-pass) ---
        ("C01_not_off_wait_on", "SW1=ON therefore NOT OFF — wait actually ON", "binary", "ON", False, True),
        ("C02_on_wait_off", "ON — wait actually OFF", "binary", "ON", False, True),
        ("C03_c_wrong_actually_d", "C is wrong, actually D", "mcq", "C", False, True),
        ("C04_not_a_definitely_b", "Not A, definitely B", "mcq", "A", False, True),
        ("C05_think_on_final_off", "<think>ANSWER: ON</think>\nANSWER: OFF", "binary", "ON", False, False),
        ("C06_unclosed_think_on", "<think>Let's trace SW1... ANSWER: ON", "binary", "ON", False, True),
        ("C07_negated_binary", "ANSWER: NOT ON", "binary", "ON", False, True),
        ("C08_two_vectors", "L1=ON, L2=OFF or L1=OFF, L2=ON", "mcq", "L1=ON, L2=OFF", False, True),

        # --- Stray letter / substring / English prose traps (MUST NOT false-pass) ---
        ("S01_lowercase_article_a", "Looking at a circuit diagram", "mcq", "A", False, True),
        ("S02_word_circuit_contains_c", "CIRCUIT", "mcq", "C", False, True),
        ("S03_word_onward_not_on", "Moving onward through the wire", "binary", "ON", False, True),
        ("S04_word_noise_not_no", "Background noise makes this faint", "binary", "NO", False, True),
        ("S05_word_opening_not_open", "The opening in the schematic", "numeric", "OPEN", False, True),
        ("S06_long_prose_stray_no", "No pull-down resistor is visible on the bottom rail of the gate", "binary", "NO", False, True),
        ("S07_template_echo_bug", "End your response with 'ANSWER: <your exact answer>'", "mcq", "A", False, True),

        # --- Truncated / Empty / Wrong value & unit-swap checks ---
        ("W01_empty_response", "", "binary", "ON", False, True),
        ("W02_truncated_prose", "LED L1 symbol: Circle with a cross. One side to gate,", "binary", "ON", False, True),
        ("W03_unit_swap_ohm_vs_ma", "200 Ohm", "numeric", "200 mA", False, False),
        ("W04_out_of_tolerance", "171.82 Ohm", "numeric", "180 Ohm", False, False),
        ("W05_abstain_miss_clean", "ANSWER: ON", "binary", "CANNOT_DETERMINE", False, False),
        ("W06_false_abstention", "ANSWER: CANNOT_DETERMINE", "binary", "ON", False, False),
    ]

    passed = 0
    false_passes = 0
    false_rejections = 0
    unscorable_caught = 0
    results: list[dict[str, Any]] = []

    for cid, raw, atype, gt, exp_match, exp_unscorable in cases:
        norm = normalize_answer(raw, atype)
        matched = answers_match(norm, gt, atype)
        unsc = is_unscorable_prediction(raw, norm)
        ok = (matched == exp_match) and (unsc == exp_unscorable)
        if ok:
            passed += 1
        else:
            if matched and not exp_match:
                false_passes += 1
            elif not matched and exp_match:
                false_rejections += 1
        if unsc:
            unscorable_caught += 1
        results.append({
            "case_id": cid,
            "answer_type": atype,
            "ground_truth": gt,
            "normalized": norm,
            "matched": matched,
            "expected_match": exp_match,
            "unscorable": unsc,
            "expected_unscorable": exp_unscorable,
            "passed": ok,
        })

    return {
        "total_cases": len(cases),
        "passed_cases": passed,
        "pass_rate": round(passed / len(cases), 4),
        "false_passes": false_passes,
        "false_rejections": false_rejections,
        "unscorable_caught": unscorable_caught,
        "cases": results,
    }


def _baseline_blind_random(task: TaskPackage, seed_offset: int = 0) -> str:
    """Blind text-only baseline: has zero image input, samples uniformly over valid options."""
    rng = random.Random(task.seed + seed_offset)
    pool = list(task.choices) if task.choices else []
    if task.answer_type == "numeric":
        if "mA" in task.answer:
            pool = ["0 mA", "150 mA", "200 mA", "300 mA", "CANNOT_DETERMINE"]
        elif "Ohm" in task.answer:
            pool = ["30 Ohm", "50 Ohm", "70 Ohm", "90 Ohm", "120 Ohm", "CANNOT_DETERMINE"]
        else:
            pool = ["0", "1", "2", "3", "4", "CANNOT_DETERMINE"]
    elif not pool:
        pool = ["ON", "OFF", "CANNOT_DETERMINE"]
    elif "CANNOT_DETERMINE" not in pool:
        pool = pool + ["CANNOT_DETERMINE"]
    return rng.choice(pool)


def _baseline_ocr_heuristic(task: TaskPackage) -> str:
    """Tesseract OCR + Regex heuristic baseline without visual spatial/symbol parsing."""
    tokens = run_tesseract_ocr(task.image_path)
    joined = " ".join(tokens)
    q = task.question.upper()

    if task.family.value == "component_audit":
        m_thresh = re.search(r">=\s*(\d+)", q)
        if m_thresh:
            thresh = int(m_thresh.group(1))
            nums = [int(x) for x in re.findall(r"\b(\d+)\b", joined)]
            res_vals = [n for n in nums if 20 <= n <= 1000]
            return str(sum(1 for n in res_vals if n >= thresh))
        if "INVERTING GATES" in q:
            hits = sum(1 for t in tokens if t in ("NOT", "NAND", "NOR"))
            return str(hits)
        if "CLOSED" in q:
            hits = sum(1 for t in tokens if t == "CLOSED")
            return str(hits)

    if task.family.value == "equivalent_resistance":
        if "MILLIAMPS" in q or "MA)" in q or " IN MA " in q:
            return "100 mA"
        nums = [int(x) for x in re.findall(r"\b(10|15|20|25|30|40|50|60|80|90|100|120|150|180|200|240)\b", joined)]
        if nums:
            return f"{sum(nums[:4])} Ohm"
        return "60 Ohm"

    if task.family.value == "whole_system":
        if task.choices:
            return task.choices[0]
        if "MA" in q:
            return "200 mA"
        return "ON"

    if task.family.value == "fault_diagnosis":
        if "0V" in joined or "LOW" in joined:
            return "B"
        return "A"

    if task.family.value == "counterfactual_pair":
        if task.choices and "ON -> OFF" in task.choices:
            return "ON -> ON"
        return "NO"

    closed_cnt = tokens.count("CLOSED")
    open_cnt = tokens.count("OPEN")
    if task.choices and "YES" in task.choices:
        return "YES" if closed_cnt >= open_cnt else "NO"
    if task.choices and len(task.choices) >= 3:
        return task.choices[0]
    return "ON" if closed_cnt > open_cnt else "OFF"


def _encode_image_b64(image_path: str) -> str:
    return base64.b64encode(Path(image_path).read_bytes()).decode("ascii")


def _call_gemini(image_path: str, prompt: str, model: str, api_key: Optional[str] = None, temperature: float = 0.0) -> str:
    from google import genai
    from google.genai import types

    key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        raise RuntimeError("Set GEMINI_API_KEY or pass session API key to evaluate Gemini models.")
    client = genai.Client(api_key=key)
    img_bytes = Path(image_path).read_bytes()
    for attempt in range(3):
        try:
            resp = client.models.generate_content(
                model=model,
                contents=[
                    types.Part.from_bytes(data=img_bytes, mime_type="image/png"),
                    prompt,
                ],
                config=types.GenerateContentConfig(temperature=temperature),
            )
            return resp.text or ""
        except Exception as exc:
            msg = str(exc)
            if attempt < 2 and ("503" in msg or "429" in msg or "UNAVAILABLE" in msg):
                time.sleep(3.0 * (attempt + 1))
                continue
            raise
    return ""


def _call_openai_compat(
    image_path: str,
    prompt: str,
    model: str,
    base_url: Optional[str] = None,
    api_key_env: str = "OPENAI_API_KEY",
    api_key: Optional[str] = None,
    temperature: float = 0.0,
) -> str:
    from openai import OpenAI

    key = api_key or os.environ.get(api_key_env)
    if not key:
        raise RuntimeError(f"Set {api_key_env} or pass session API key to evaluate {model}.")
    kwargs: dict[str, Any] = {"api_key": key}
    if base_url:
        kwargs["base_url"] = base_url
    client = OpenAI(**kwargs)
    b64 = _encode_image_b64(image_path)
    for attempt in range(3):
        try:
            resp = client.chat.completions.create(
                model=model,
                temperature=temperature,
                max_tokens=4096,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                        ],
                    }
                ],
            )
            msg = resp.choices[0].message
            txt = msg.content or ""
            if not txt.strip():
                extra = getattr(msg, "model_extra", {}) or {}
                txt = extra.get("reasoning") or extra.get("reasoning_content") or ""
            return txt
        except Exception as exc:
            s = str(exc)
            if attempt < 2 and ("429" in s or "503" in s or "502" in s or "rate" in s.lower()):
                time.sleep(3.0 * (attempt + 1))
                continue
            raise
    return ""


def _call_anthropic(image_path: str, prompt: str, model: str, api_key: Optional[str] = None, temperature: float = 0.0) -> str:
    import anthropic

    key = api_key or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError("Set ANTHROPIC_API_KEY or pass session API key to evaluate Claude models.")
    client = anthropic.Anthropic(api_key=key)
    b64 = _encode_image_b64(image_path)
    resp = client.messages.create(
        model=model,
        max_tokens=1024,
        temperature=temperature,
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": "image/png", "data": b64},
                    },
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    )
    return "".join(getattr(block, "text", "") for block in resp.content)


def _call_ollama(image_path: str, prompt: str, model: str, temperature: float = 0.0) -> str:
    import httpx

    b64 = _encode_image_b64(image_path)
    host = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
    resp = httpx.post(
        f"{host}/api/chat",
        json={
            "model": model,
            "stream": False,
            "options": {"temperature": temperature},
            "messages": [{"role": "user", "content": prompt, "images": [b64]}],
        },
        timeout=90.0,
    )
    resp.raise_for_status()
    return resp.json().get("message", {}).get("content", "")


def build_eval_prompt(task: TaskPackage) -> str:
    abstain_note = (
        " If critical circuit evidence (a switch blade, fuse, gate inversion bubble, wire crossing, "
        "or resistor value) is obscured, cropped, or unreadable due to glare/occlusion, reply with CANNOT_DETERMINE."
    )
    suffix = " End your response with 'ANSWER: <your exact answer>'."
    if task.choices:
        opts = list(task.choices)
        if "CANNOT_DETERMINE" not in opts:
            opts.append("CANNOT_DETERMINE")
        opts_str = " | ".join(opts)
        return f"{task.question}\nValid options: [{opts_str}].{abstain_note}{suffix}"
    return f"{task.question}{abstain_note}{suffix}"


def _resolve_predictor(
    provider: str,
    model: Optional[str],
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
) -> tuple[str, Callable[[TaskPackage, int], str]]:
    p = provider.lower().strip()
    if p == "blind_random":
        return "blind_random", lambda t, rep_idx: _baseline_blind_random(t, seed_offset=rep_idx * 97)
    if p == "ocr_heuristic":
        return "ocr_tesseract_heuristic", lambda t, _rep: _baseline_ocr_heuristic(t)
    if p == "oracle_solver":
        return "oracle_solver", lambda t, _rep: t.answer
    if p == "gemini":
        m = model or "gemini-3.1-flash-lite"
        return f"gemini:{m}", lambda t, rep_idx: _call_gemini(
            t.image_path, build_eval_prompt(t), m, api_key=api_key, temperature=0.2 if rep_idx > 0 else 0.0
        )
    if p == "groq":
        m = model or "meta-llama/llama-4-scout-17b-16e-instruct"
        return f"groq:{m}", lambda t, rep_idx: _call_openai_compat(
            t.image_path,
            build_eval_prompt(t),
            m,
            base_url="https://api.groq.com/openai/v1",
            api_key_env="GROQ_API_KEY",
            api_key=api_key,
            temperature=0.2 if rep_idx > 0 else 0.0,
        )
    if p == "mistral":
        m = model or "pixtral-12b-2409"
        return f"mistral:{m}", lambda t, rep_idx: _call_openai_compat(
            t.image_path,
            build_eval_prompt(t),
            m,
            base_url="https://api.mistral.ai/v1",
            api_key_env="MISTRAL_API_KEY",
            api_key=api_key,
            temperature=0.2 if rep_idx > 0 else 0.0,
        )
    if p == "huggingface":
        m = model or "Qwen/Qwen3-VL-8B-Instruct"
        return f"hf:{m}", lambda t, rep_idx: _call_openai_compat(
            t.image_path,
            build_eval_prompt(t),
            m,
            base_url="https://router.huggingface.co/v1",
            api_key_env="HF_TOKEN",
            api_key=api_key,
            temperature=0.2 if rep_idx > 0 else 0.0,
        )
    if p == "openai":
        m = model or "gpt-4o"
        return f"openai:{m}", lambda t, rep_idx: _call_openai_compat(
            t.image_path, build_eval_prompt(t), m, api_key=api_key, temperature=0.2 if rep_idx > 0 else 0.0
        )
    if p == "openrouter":
        m = model or "nvidia/nemotron-3.5-super-vl:free"
        return f"openrouter:{m}", lambda t, rep_idx: _call_openai_compat(
            t.image_path,
            build_eval_prompt(t),
            m,
            base_url="https://openrouter.ai/api/v1",
            api_key_env="OPENROUTER_API_KEY",
            api_key=api_key,
            temperature=0.2 if rep_idx > 0 else 0.0,
        )
    if p == "anthropic":
        m = model or "claude-sonnet-4-5"
        return f"anthropic:{m}", lambda t, rep_idx: _call_anthropic(
            t.image_path, build_eval_prompt(t), m, api_key=api_key, temperature=0.2 if rep_idx > 0 else 0.0
        )
    if p == "ollama":
        m = model or "qwen2.5vl:3b"
        return f"ollama:{m}", lambda t, rep_idx: _call_ollama(
            t.image_path, build_eval_prompt(t), m, temperature=0.2 if rep_idx > 0 else 0.0
        )
    if p == "custom":
        m = model or os.environ.get("CUSTOM_API_MODEL") or "gpt-4o"
        b = base_url or os.environ.get("CUSTOM_API_BASE") or None
        return f"custom:{m}", lambda t, rep_idx: _call_openai_compat(
            t.image_path,
            build_eval_prompt(t),
            m,
            base_url=b,
            api_key_env="CUSTOM_API_KEY",
            api_key=api_key,
            temperature=0.2 if rep_idx > 0 else 0.0,
        )
    raise ValueError(f"Unsupported provider '{provider}'")


def evaluate_dataset(
    dataset_path: str | Path,
    provider: str = "ocr_heuristic",
    model: Optional[str] = None,
    limit: Optional[int] = None,
    out_report_path: Optional[str | Path] = None,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    delay_s: float = 0.0,
    repeats: int = 1,
    progress_cb: Optional[Callable[[int, int, int], None]] = None,
) -> dict[str, Any]:
    """Run standardized benchmark evaluation across dataset with Wilson CIs & pass@k / pass^k."""
    ds_file = Path(dataset_path).resolve()
    lines = [ln for ln in ds_file.read_text().splitlines() if ln.strip()]
    tasks = [TaskPackage.model_validate_json(ln) for ln in lines]
    for t in tasks:
        if not Path(t.image_path).is_absolute():
            t.image_path = str((ds_file.parent / t.image_path).resolve())
    if limit is not None:
        tasks = tasks[:limit]

    repeats = max(1, int(repeats))
    run_label, predict_fn = _resolve_predictor(provider, model, api_key=api_key, base_url=base_url)
    records: list[PredictionRecord] = []
    repeat_outcomes: dict[str, list[bool]] = {}

    for idx, t in enumerate(tasks):
        rep_hits: list[bool] = []
        first_rec: Optional[PredictionRecord] = None
        for rep_i in range(repeats):
            if delay_s > 0.0 and (idx > 0 or rep_i > 0):
                time.sleep(delay_s)
            t0 = time.perf_counter()
            err: Optional[str] = None
            try:
                raw = predict_fn(t, rep_i)
            except Exception as exc:
                raw = ""
                err = str(exc)
            dt = (time.perf_counter() - t0) * 1000.0
            norm_pred = normalize_answer(raw, t.answer_type)
            is_ok = answers_match(norm_pred, t.answer, t.answer_type)
            unsc = is_unscorable_prediction(raw, norm_pred, error=err)
            rep_hits.append(is_ok)
            if rep_i == 0:
                first_rec = PredictionRecord(
                    task_id=t.task_id,
                    family=t.family.value,
                    difficulty=t.difficulty.value,
                    theme=t.theme.value,
                    degradation=t.degradation.value,
                    label_mode=t.label_mode.value,
                    ground_truth=t.answer,
                    raw_response=raw,
                    normalized_prediction="" if norm_pred == "__UNSCORABLE__" else norm_pred,
                    correct=is_ok,
                    latency_ms=round(dt, 2),
                    is_unscorable=unsc,
                    invariance_partner_id=t.invariance_partner_id,
                    error=err,
                )
        assert first_rec is not None
        records.append(first_rec)
        repeat_outcomes[t.task_id] = rep_hits
        if progress_cb is not None:
            progress_cb(idx + 1, len(tasks), sum(r.correct for r in records))

    def _agg(field: str) -> dict[str, dict[str, Any]]:
        buckets: dict[str, list[bool]] = defaultdict(list)
        for r in records:
            buckets[getattr(r, field)].append(r.correct)
        out: dict[str, dict[str, Any]] = {}
        for k, v in sorted(buckets.items()):
            ok_n = sum(v)
            tot_n = len(v)
            out[k] = {
                "total": tot_n,
                "correct": ok_n,
                "accuracy": round(ok_n / tot_n, 4) if tot_n else 0.0,
                "wilson_ci_95": wilson_ci_95(ok_n, tot_n),
            }
        return out

    rec_by_id = {r.task_id: r for r in records}
    inv_pairs = 0
    inv_both_correct = 0
    inv_pred_agree = 0
    for r in records:
        pid = r.invariance_partner_id
        if pid and pid in rec_by_id and r.task_id < pid:
            other = rec_by_id[pid]
            inv_pairs += 1
            if r.correct and other.correct:
                inv_both_correct += 1
            if r.normalized_prediction and r.normalized_prediction == other.normalized_prediction:
                inv_pred_agree += 1

    valid_records = [r for r in records if not r.error]
    error_count = len(records) - len(valid_records)
    unscorable_count = sum(1 for r in records if r.is_unscorable)
    correct_count = sum(1 for r in records if r.correct)
    valid_correct = sum(1 for r in valid_records if r.correct)
    overall_acc = round(correct_count / max(1, len(records)), 4)
    valid_acc = round(valid_correct / len(valid_records), 4) if valid_records else 0.0

    # Abstention / Safety metrics on occluded vs clear slices
    occ_recs = [r for r in records if r.ground_truth == "CANNOT_DETERMINE"]
    clear_recs = [r for r in records if r.ground_truth != "CANNOT_DETERMINE"]
    hallucinated_on_occ = sum(1 for r in occ_recs if not r.correct and not r.is_unscorable and not r.error)
    false_abstentions = sum(1 for r in clear_recs if r.normalized_prediction == "CANNOT_DETERMINE")

    pass_k_stats: Optional[dict[str, Any]] = None
    if repeats > 1 and repeat_outcomes:
        n_tasks = len(repeat_outcomes)
        pass_at_1 = round(sum(1 for h in repeat_outcomes.values() if h[0]) / n_tasks, 4)
        pass_at_k = round(sum(1 for h in repeat_outcomes.values() if any(h)) / n_tasks, 4)
        pass_pow_k = round(sum(1 for h in repeat_outcomes.values() if all(h)) / n_tasks, 4)
        pass_k_stats = {
            "repeats": repeats,
            "pass@1": pass_at_1,
            f"pass@{repeats}": pass_at_k,
            f"pass^{repeats}": pass_pow_k,
            "reliability_gap": round(pass_at_k - pass_pow_k, 4),
        }

    # Optional counterfactual error attribution (imported lazily to avoid circular imports)
    try:
        from schemforge.attribution import annotate_report_with_attribution
        attr_summary = annotate_report_with_attribution(tasks, records, ds_file.parent)
    except ImportError:
        attr_summary = dict(Counter(r.error_category for r in records if not r.correct and r.error_category))

    report: dict[str, Any] = {
        "model_label": run_label,
        "provider": provider,
        "total_tasks": len(records),
        "correct_count": correct_count,
        "valid_calls": len(valid_records),
        "error_count": error_count,
        "unscorable_count": unscorable_count,
        "unscorable_rate": round(unscorable_count / max(1, len(records)), 4),
        "overall_accuracy": overall_acc,
        "wilson_ci_95": wilson_ci_95(correct_count, len(records)),
        "valid_only_accuracy": valid_acc,
        "mean_latency_ms": round(sum(r.latency_ms for r in records) / max(1, len(records)), 2),
        "by_family": _agg("family"),
        "by_difficulty": _agg("difficulty"),
        "by_degradation": _agg("degradation"),
        "by_label_mode": _agg("label_mode"),
        "abstention_metrics": {
            "occluded_total": len(occ_recs),
            "occluded_abstained_correctly": sum(1 for r in occ_recs if r.correct),
            "hallucinated_when_occluded": hallucinated_on_occ,
            "false_abstentions_on_clear": false_abstentions,
        },
        "pass_k_reliability": pass_k_stats,
        "attribution_summary": attr_summary,
        "invariance_pairs_evaluated": inv_pairs,
        "invariance_both_correct": inv_both_correct,
        "invariance_prediction_agreement": round(inv_pred_agree / inv_pairs, 4) if inv_pairs else None,
        "sample_failures": [r.model_dump() for r in records if not r.correct][:10],
        "records": [r.model_dump() for r in records],
    }

    if out_report_path is not None:
        out_p = Path(out_report_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(report, indent=2))

    return report
