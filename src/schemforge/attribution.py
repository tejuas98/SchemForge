"""Counterfactual Diagnostic Error Attribution for Wrong VLM Predictions.

Rather than merely recording 'accuracy = X%', re-runs deterministic formal solvers
under plausible visual mistake hypotheses to identify *why* a model failed:
  - hallucinated_when_occluded / false_abstention
  - unscorable_format / api_error
  - ignored_nand_nor_bubble
  - shorted_bridge_as_junction / missed_junction_dot
  - ignored_open_switch / misread_closed_switch_as_open
  - ignored_blown_fuse
  - series_instead_of_parallel
  - ignored_logic_interlock_gate
  - read_panel_a_instead_of_b
"""

from __future__ import annotations

import copy
from collections import Counter
from pathlib import Path
from typing import Any, Optional

from schemforge.generator import INVERT_TWIN_MAP, generate_task_spec
from schemforge.netlist import ComponentKind, SchematicSpec, TaskFamily, TaskPackage
from schemforge.solver import (
    _format_fraction_unit,
    eval_resistance_tree,
    solve_logic_network,
    solve_task,
)


def _match_pred(pred: str, cand: str, answer_type: str) -> bool:
    from schemforge.evaluator import answers_match, normalize_answer

    p_norm = normalize_answer(pred, answer_type) if pred else ""
    if not p_norm or p_norm.startswith("__UNSCORABLE__"):
        return False
    return answers_match(p_norm, cand, answer_type)


def _eval_resistance_tree_series_bug(tree: dict[str, Any], switch_states: dict[str, bool]):
    """Counterfactual buggy evaluator that sums parallel resistors as if in series."""
    from fractions import Fraction

    def _eval(node: dict[str, Any]):
        ntype = node["type"]
        if ntype == "resistor":
            sw = node.get("switch")
            if sw is not None and not switch_states.get(sw, True):
                return None
            return Fraction(int(node["ohm"]))
        if ntype in ("series", "parallel"):
            total = Fraction(0)
            active = 0
            for child in node["children"]:
                v = _eval(child)
                if v is not None:
                    total += v
                    active += 1
                elif ntype == "series":
                    return None
            return total if active > 0 else None
        return None

    return _eval(tree)


def _load_spec_for_task(task: TaskPackage, dataset_root: Optional[Path]) -> Optional[SchematicSpec]:
    sp = Path(task.spec_path)
    if dataset_root and (not sp.is_absolute() or not sp.exists()):
        cand = dataset_root / "specs" / sp.name
        if cand.exists():
            sp = cand
    if sp.exists():
        try:
            return SchematicSpec.model_validate_json(sp.read_text(encoding="utf-8"))
        except Exception:
            pass
    try:
        spec, _ = generate_task_spec(task.family, task.difficulty, task.label_mode, task.seed)
        return spec
    except Exception:
        return None


def attribute_prediction_failure(
    task: TaskPackage,
    pred: str,
    spec: Optional[SchematicSpec] = None,
    is_unscorable: bool = False,
    error: Optional[str] = None,
) -> str:
    """Identify the most plausible visual/reasoning mistake explaining a wrong prediction."""
    if error:
        return "api_error"
    if task.answer == "CANNOT_DETERMINE":
        if is_unscorable:
            return "unscorable_format"
        if pred.strip().upper() != "CANNOT_DETERMINE":
            return "hallucinated_when_occluded"
    if pred.strip().upper() == "CANNOT_DETERMINE" and task.answer != "CANNOT_DETERMINE":
        return "false_abstention"
    if is_unscorable:
        return "unscorable_format"
    if spec is None:
        return "other_reasoning_error"

    fam = task.family
    atype = task.answer_type

    # 1. Counterfactual Panel B mistakes (missed gate bubble / switch / fuse vs copied Panel A)
    if fam == TaskFamily.COUNTERFACTUAL_PAIR and spec.secondary_panel is not None:
        # First check if Panel B gate inversion bubble was misread
        for comp in spec.secondary_panel.components:
            if comp.kind in INVERT_TWIN_MAP:
                mut = copy.deepcopy(spec)
                assert mut.secondary_panel is not None
                for c in mut.secondary_panel.components:
                    if c.id == comp.id:
                        c.kind = INVERT_TWIN_MAP[c.kind]
                try:
                    if _match_pred(pred, solve_task(mut, fam).answer, atype):
                        return "ignored_nand_nor_bubble"
                except Exception:
                    pass

        target = spec.metadata.get("target_led")
        try:
            pa = solve_logic_network(spec, target_led_id=target).answer
            if spec.metadata.get("ask_panel_b_state"):
                if _match_pred(pred, f"{pa} -> {pa}", atype):
                    return "read_panel_a_instead_of_b"
            elif _match_pred(pred, "NO", atype):
                return "read_panel_a_instead_of_b"
        except Exception:
            pass

    # 2. Whole-system logic interlock ignored (computed R-bank mA even though L1=OFF / F1 blown)
    if fam == TaskFamily.WHOLE_SYSTEM and spec.metadata.get("question_variant", "system_current_ma") == "system_current_ma":
        if task.answer == "0 mA" and spec.metadata.get("resistance_tree"):
            try:
                supply_v = int(spec.metadata.get("supply_volts", 12))
                req, _ = eval_resistance_tree(spec.metadata["resistance_tree"], {})
                if req and req > 0:
                    from fractions import Fraction

                    enabled_ma = _format_fraction_unit(Fraction(supply_v * 1000, 1) / req, "mA")
                    if _match_pred(pred, enabled_ma, atype):
                        # Check if upstream blown fuse or open switches caused L1=OFF
                        fuses_blown = any(c.kind == ComponentKind.FUSE and not c.intact for c in spec.components)
                        if fuses_blown:
                            return "ignored_blown_fuse"
                        return "ignored_logic_interlock_gate"
            except Exception:
                pass

    # 3. Ignored blown fuse (treating blown fuse as intact)
    blown_fuses = [c.id for c in spec.components if c.kind == ComponentKind.FUSE and not c.intact]
    if blown_fuses:
        mut = copy.deepcopy(spec)
        for c in mut.components:
            if c.kind == ComponentKind.FUSE:
                c.intact = True
        try:
            if _match_pred(pred, solve_task(mut, fam).answer, atype):
                return "ignored_blown_fuse"
        except Exception:
            pass

    # 4. Ignored open switch (treating open switch as closed) or misread closed switch as open
    open_sws = [c.id for c in spec.components if c.kind == ComponentKind.SWITCH and not c.closed]
    for sid in open_sws:
        mut = copy.deepcopy(spec)
        for c in mut.components:
            if c.id == sid:
                c.closed = True
        try:
            if _match_pred(pred, solve_task(mut, fam).answer, atype):
                return "ignored_open_switch"
        except Exception:
            pass
    if len(open_sws) > 1:
        mut = copy.deepcopy(spec)
        for c in mut.components:
            if c.kind == ComponentKind.SWITCH:
                c.closed = True
        try:
            if _match_pred(pred, solve_task(mut, fam).answer, atype):
                return "ignored_open_switch"
        except Exception:
            pass

    closed_sws = [c.id for c in spec.components if c.kind == ComponentKind.SWITCH and c.closed]
    for sid in closed_sws:
        mut = copy.deepcopy(spec)
        for c in mut.components:
            if c.id == sid:
                c.closed = False
        try:
            if _match_pred(pred, solve_task(mut, fam).answer, atype):
                return "misread_closed_switch_as_open"
        except Exception:
            pass

    # 5. Ignored IEEE inversion bubble on NAND / NOR / NOT gates
    inv_gates = [
        c.id for c in spec.components
        if c.kind in (ComponentKind.GATE_NAND, ComponentKind.GATE_NOR, ComponentKind.GATE_AND, ComponentKind.GATE_OR)
    ]
    for gid in inv_gates:
        mut = copy.deepcopy(spec)
        for c in mut.components:
            if c.id == gid and c.kind in INVERT_TWIN_MAP:
                c.kind = INVERT_TWIN_MAP[c.kind]
        try:
            if _match_pred(pred, solve_task(mut, fam).answer, atype):
                return "ignored_nand_nor_bubble"
        except Exception:
            pass
    # Also swap all NAND/NOR at once (dropped every bubble)
    if any(c.kind in (ComponentKind.GATE_NAND, ComponentKind.GATE_NOR) for c in spec.components):
        mut = copy.deepcopy(spec)
        for c in mut.components:
            if c.kind == ComponentKind.GATE_NAND:
                c.kind = ComponentKind.GATE_AND
            elif c.kind == ComponentKind.GATE_NOR:
                c.kind = ComponentKind.GATE_OR
        try:
            if _match_pred(pred, solve_task(mut, fam).answer, atype):
                return "ignored_nand_nor_bubble"
        except Exception:
            pass
    if fam == TaskFamily.COMPONENT_AUDIT and spec.metadata.get("audit_query", {}).get("type") == "count_inverting_gates":
        return "ignored_nand_nor_bubble"

    # 6. Series instead of parallel resistor math
    if fam in (TaskFamily.EQUIVALENT_RESISTANCE, TaskFamily.WHOLE_SYSTEM) and spec.metadata.get("resistance_tree"):
        tree = spec.metadata["resistance_tree"]
        sw_states = {c.id: bool(c.closed) for c in spec.components if c.kind == ComponentKind.SWITCH}
        try:
            bug_req = _eval_resistance_tree_series_bug(tree, sw_states)
            if bug_req is not None:
                if spec.metadata.get("question_variant") in ("current_ma", "system_current_ma"):
                    from fractions import Fraction

                    sv = int(spec.metadata.get("supply_volts", 12))
                    if bug_req > 0 and _match_pred(pred, _format_fraction_unit(Fraction(sv * 1000, 1) / bug_req, "mA"), atype):
                        return "series_instead_of_parallel"
                elif _match_pred(pred, _format_fraction_unit(bug_req, "Ohm"), atype):
                    return "series_instead_of_parallel"
        except Exception:
            pass

    # 7. Bridge crossing treated as solder junction vs missed junction dot
    if fam == TaskFamily.BRIDGE_VS_JUNCTION:
        lamps = sorted(c.id for c in spec.components if c.kind == ComponentKind.LED)
        # Hypothesis: shorted bridge (extra lamps energized or YES instead of NO)
        if spec.metadata.get("target_lamp"):
            if task.answer == "NO" and _match_pred(pred, "YES", atype):
                return "shorted_bridge_as_junction"
            if task.answer == "YES" and _match_pred(pred, "NO", atype):
                return "missed_junction_dot"
        else:
            gt_lamps = set(x.strip() for x in task.answer.split(",") if x.strip() and x.strip() != "NONE")
            p_lamps = set(x.strip() for x in pred.upper().split(",") if x.strip() and x.strip() in set(lamps))
            if len(p_lamps) > len(gt_lamps) or (pred.strip().upper() == ", ".join(lamps) and task.answer != pred.strip().upper()):
                return "shorted_bridge_as_junction"
            if len(p_lamps) < len(gt_lamps) or (pred.strip().upper() == "NONE" and gt_lamps):
                return "missed_junction_dot"

    return "other_reasoning_error"


def annotate_report_with_attribution(
    tasks: list[TaskPackage],
    records: list[Any],
    dataset_root: Optional[Path] = None,
) -> dict[str, int]:
    """Attach counterfactual `error_category` to every wrong record and return summary counts."""
    task_map = {t.task_id: t for t in tasks}
    counts: Counter[str] = Counter()
    for rec in records:
        if rec.correct:
            rec.error_category = None
            continue
        t = task_map.get(rec.task_id)
        if t is None:
            cat = "api_error" if rec.error else ("unscorable_format" if rec.is_unscorable else "other_reasoning_error")
        else:
            spec = _load_spec_for_task(t, dataset_root)
            cat = attribute_prediction_failure(
                t,
                rec.normalized_prediction or rec.raw_response,
                spec=spec,
                is_unscorable=bool(getattr(rec, "is_unscorable", False)),
                error=rec.error,
            )
        rec.error_category = cat
        counts[cat] += 1
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def attribute_saved_eval_report(
    report: dict[str, Any],
    dataset_jsonl: str | Path,
) -> dict[str, Any]:
    """Run counterfactual attribution over an already-saved evaluation JSON report."""
    from schemforge.evaluator import PredictionRecord, is_unscorable_prediction, normalize_answer

    ds_file = Path(dataset_jsonl).resolve()
    tasks = [
        TaskPackage.model_validate_json(ln)
        for ln in ds_file.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    task_map = {t.task_id: t for t in tasks}
    counts: Counter[str] = Counter()
    updated_records: list[dict[str, Any]] = []
    for raw_r in report.get("records", []):
        r_dict = dict(raw_r)
        if not r_dict.get("correct"):
            t = task_map.get(r_dict["task_id"])
            raw_txt = r_dict.get("raw_response", "")
            norm_p = r_dict.get("normalized_prediction", "")
            err = r_dict.get("error")
            unsc = r_dict.get("is_unscorable")
            if unsc is None and t is not None:
                re_norm = normalize_answer(raw_txt, t.answer_type)
                unsc = is_unscorable_prediction(raw_txt, re_norm, error=err)
            if t is not None:
                spec = _load_spec_for_task(t, ds_file.parent)
                cat = attribute_prediction_failure(t, norm_p or raw_txt, spec=spec, is_unscorable=bool(unsc), error=err)
            else:
                cat = "other_reasoning_error"
            r_dict["error_category"] = cat
            counts[cat] += 1
        else:
            r_dict["error_category"] = None
        updated_records.append(r_dict)
    out = dict(report)
    out["records"] = updated_records
    out["sample_failures"] = [r for r in updated_records if not r.get("correct")][:10]
    out["attribution_summary"] = dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))
    return out
