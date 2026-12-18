# SchemForge: Technical Architecture, Validation Proof & System Findings

**Version:** 0.3.0 (`Pixel-Gate, Frontier & RLVR Release`)  
**Repository:** [tejuas98/SchemForge](https://github.com/tejuas98/SchemForge)

---

## 1. Domain Selection & Practical Impact

**Application Problem:** Automated Visual Understanding of IEEE/IEC Electrical & Digital Logic Schematics.  
In PCB fabrication QA, industrial PLC automation, power-grid control rooms, and hardware field service, technicians and automated optical inspection tools routinely interpret multi-stage schematics captured under imperfect real-world conditions (scanned PDFs, faded blueprints, overhead phone photos).

**Why Visual Errors Matter:** Unlike consumer bar charts where misreading a bar color is benign, a single visual failure in an engineering schematic causes critical operational faults:
- Confusing a **curved wire bridge jump** with a **solid solder junction dot** creates short circuits across independent voltage buses.
- Missing a small **IEEE output inversion bubble** on a `NAND`, `NOR`, or `NOT` gate inverts safety-interlock logic.
- Failing to spot a single **OPEN mechanical switch blade** includes dead resistor limbs in Ohm's-law load calculations.

---

## 2. Independent Ground-Truth Architecture (Zero VLM Circularity)

SchemForge strictly isolates answer synthesis from vision or language models:

```text
Seed + 6 Axes --> Formal SchematicSpec (Netlist + Coordinates) --> Deterministic Exact Solver / Occlusion Target --> Ground Truth + Proof
                          |                                                                                                         |
                          v                                                                                                         v
               IEEE Vector CAD Renderer --> Optical / Occlusion Profile --> Spec-Blind Pixel-Gate + Multi-Gate Audit --> Audited Task / RLVR / Harbor
```

1. **Spec-Blind Pixel-Only Verification Gate ([`src/schemforge/pixel_gate.py`](../src/schemforge/pixel_gate.py)):**
   Import-isolated (`0` imports from `solver.py`, `generator.py`, or ground-truth netlists). Inspects rendered PNG pixels + safe geometric ROI coordinates after border deskewing to verify: (a) OPEN switch air gaps vs CLOSED continuous blades, (b) blown fuse gaps vs intact filaments, (c) NAND/NOR/NOT inversion bubble stroke rings & paper cores vs plain wire stems, (d) curved bridge arcs vs solid solder junction dots + inter-rail isolation, (e) `768px` model-input contrast & outer margin clip guards, and (f) decisive glare/crop occlusion (`CANNOT_DETERMINE` safety abstention). Quarantined candidates log transparently to `rejected.jsonl`.
2. **Formal Netlist & Multi-Domain Solvers ([`src/schemforge/solver.py`](../src/schemforge/solver.py)):**
   - **Boolean DAG Evaluator (`solve_logic_network`):** Traverses explicit port-level connections across `5V`/`12V`/`24V` sources, switches, fuses, and IEEE logic gates (`AND`, `OR`, `NAND`, `NOR`, `XOR`, `NOT`) with memoized recursion, cycle guards, fault injection, and hypothetical single-switch toggle perturbations (`switch_toggle_override`).
   - **Conductivity BFS (`solve_conductivity_graph`):** Computes energized rails and multi-lamp power subsets (`L1, L2`, `L2, L3`, `NONE`) over active edges; unjoined orthogonal crossing arcs remain isolated unless connected topology links them.
   - **Exact Rational Impedance & Ohm's Law Solver (`eval_resistance_tree` / `solve_equivalent_resistance`):** Uses Python `fractions.Fraction` over recursive Series/Parallel switch-gated resistor subtrees to output exact Ohms (`35 Ohm`, `109.29 Ohm`) and powered DC load current in milliamps (`120 mA`, `55.81 mA`, `0 mA`).
   - **Whole-System Electromechanical Solver (`solve_whole_system`):** Couples upstream power rail, main protection fuse `F1`, interlock switches, and multi-gate digital logic directly into downstream parallel/series resistor load banks (`200 mA` vs. `0 mA` when disabled), combined dual-LED state vectors (`L1=ON, L2=OFF`), and single-switch perturbation queries on one complete industrial board.
   - **Unique Single-Fault Isolator (`solve_fault_diagnosis`):** Exhaustively simulates every candidate single-component fault against visible on-canvas bench probes (`TP1`, `TP2`, `TP3`) and enforces mathematical uniqueness (`len(matching) == 1`).
   - **Counterfactual Delta Verifier:** Solves Baseline Panel A and Mutated Panel B independently from identical layout ASTs with 1 surgical mutation (switch blade flip, gate inversion bubble swap, or inline fuse blow).

2. **Cross-Net Wire Crossing Verification (`compute_wire_topology`):**
   Whenever orthogonal segments from distinct electrical `net_id`s cross in pixel interior space inside [`src/schemforge/generator.py`](../src/schemforge/generator.py) or [`src/schemforge/ingest.py`](../src/schemforge/ingest.py), `compute_wire_topology` automatically inserts a semicircular `BridgeJump` (`r = 10px`) deterministically.

---

## 3. Seven Task Families & Meaningful Six-Axis Variation Strategy

Rather than tweaking chart colors or repeating one template, SchemForge generates genuine visual variety across **7 distinct schematic families**, **4 difficulty tiers** (`EASY`, `MEDIUM`, `HARD`, `FRONTIER`), **4 CAD themes**, **6 optical/occlusion profiles** (`CLEAN`, `OFFICE_SCAN`, `MOBILE_PHOTO`, `LOW_CONTRAST_FAX`, `OCCLUDED_CROP`, `GLARE_OBSTRUCTED`), **2 label modes**, and **semantic-preserving invariance pairs**:

1. `state_propagation`: Multi-hop boolean circuits (`SW1..SW4`, inline fuse `F1`, `U_NOT`, `U1..U3`) plus genuinely unscripted multi-layer arbitrary procedural DAGs (`_generate_arbitrary_dag_core`), single-LED states, 4-way combined dual-LED vectors (`L1=..., L2=...`), and hypothetical switch-flip what-if questions.
2. `bridge_vs_junction`: 2-bus and 3-bus distribution grids with explicit solder dots, bridge jumps, and fuses querying multi-lamp energized subsets (`L2, L3`, `L1, L2`, `NONE`) and single-lamp reachability.
3. `equivalent_resistance`: Both passive terminal impedance (`Ohm`) and powered `12V`/`24V` Ohm's Law series-parallel switched load networks (`mA`).
4. `fault_diagnosis`: On-sheet probe badges (`5V HIGH` / `0V LOW`) paired with mathematically unique single-fault candidate banners.
5. `counterfactual_pair`: Dual-panel (`Panel A` vs `Panel B`) surgical single-edit comparisons across switch blades, IEEE gate inversion bubbles, and inline fuses.
6. `component_audit`: Dense multi-row mixed schematics verifying visual compliance (`R >= N Ohm`, IEEE inverting gate count, closed switch blades, open switch blades).
7. `whole_system`: End-to-end electromechanical + digital logic + switched resistor load boards asking cross-domain load currents (`mA`), hypothetical switch perturbations, and combined LED state vectors on a complete circuit sheet.

---

## 4. Validation Evidence & Mutation Testing Proof

Verified directly from committed JSON reports ([`artifacts/validation_report.json`](../artifacts/validation_report.json), [`showcase/validation_report.json`](../showcase/validation_report.json), [`showcase/validation_frontier_report.json`](../showcase/validation_frontier_report.json), [`showcase/mutation_report.json`](../showcase/mutation_report.json), [`showcase/trust_audit_report.json`](../showcase/trust_audit_report.json), [`showcase/validation_test_log.txt`](../showcase/validation_test_log.txt)):

<!-- SYNC:VALIDATION_SUMMARY_START -->
| Verification Gate | Result | Evidence |
| :--- | :---: | :--- |
| Reference Suite Validation (`70` Tasks / `7` Families) | **100.0% (70/70 Passed)** | `failed_ids: 0`, `8.32x` mean contrast, `14/14` invariance twins |
| Public Showcase Validation (`35` Tasks) | **100.0% (35/35 Passed)** | `failed_ids: 0`, `7.14x` mean contrast, `14/14` invariance twins, `100.0%` pixel-gate, `0` rejected |
| Stratified Frontier + Occlusion Study (`147` Tasks) | **100.0% (147/147 Passed)** | `failed_ids: 0`, `10.72x` 768px contrast, `14/14` invariance twins, `100.0%` pixel-gate, `0` rejected |
| Planted Bug Mutation Kill Suite (`18` Mutants) | **18/18 (100.0%)** | Kills solver, bbox, pixel-gate & question-leak faults (clean-control FRR: `0.0%`) |
| Grader Trust Audit (`56` Adversarial Strings) | **56/56 (100.0%)** | `0` false passes on hedged/contradictory strings |
<!-- SYNC:VALIDATION_SUMMARY_END -->

### Planted Software, Pixel-Gate & Leak Mutants Killed (18 / 18) + Clean FRR (0.0%)
- `M01_DROP_NAND_BUBBLE`: Dropping IEEE inversion bubble on `(1, 1)` NAND gate caught (`OFF` vs `ON`).
- `M02_IGNORE_OPEN_SWITCH`: Conducting through open switch caught via netlist state delta.
- `M03_IGNORE_BLOWN_FUSE`: Conducting across blown fuse caught (`TP1/L1` delta).
- `M04_SHORT_BRIDGE_JUMP`: Shorting bridge wire crossings altered lamp reachability.
- `M05_PARALLEL_AS_SERIES`: Summing `60 || 60` as `120 Ohm` instead of `30 Ohm` caught.
- `M06_LEAK_OPEN_BRANCH_RES`: Including open branch (`30 Ohm` vs `60 Ohm`) caught.
- `M07_AMBIGUOUS_FAULT_DIAG`: Injecting duplicate fault signature raised deterministic ambiguity guard error.
- `M08_OVERLAPPING_LABELS`: Overlapping `SW1` and `U1` label bounding boxes caught.
- `M09_OUT_OF_BOUNDS_LABEL`: Clipped canvas margin label (`x2 > 1262`) caught.
- `M10_COUNTERFACTUAL_COLLAPSE`: Distinguishes active counterfactual edits from invariant zero-diff controls.
- `M11_WHOLE_SYSTEM_LOGIC_OHM_COUPLING`: Caught decoupled Ohm's-law mutant when blown fuse `F1` disables whole-system load bank (`0 mA`).
- `M12_SWITCH_TOGGLE_WHATIF`: Caught mutant ignoring single-switch perturbation (`base=ON -> toggled=OFF`).
- `M13_PIXEL_ERASE_NAND_BUBBLE`: Pixel mutant erasing rendered NAND bubble pixels into plain wire stem caught (`PIXEL_BUBBLE_MISMATCH`).
- `M14_PIXEL_BRIDGE_OPEN_SWITCH`: Pixel mutant bridging OPEN switch air gap with ink caught (`PIXEL_SWITCH_MISMATCH`).
- `M15_PIXEL_WELD_BLOWN_FUSE`: Pixel mutant welding blown fuse gap shut caught (`PIXEL_FUSE_MISMATCH`).
- `M16_PIXEL_SMUDGE_CROSSING_DOT`: Pixel mutant smudging bridge arc into filled solder dot caught (`PIXEL_CROSSING_MISMATCH`).
- `M17_PIXEL_CLIP_MARGIN`: Pixel mutant clipping ink across outer canvas margin caught (`TOP_MARGIN_INK_CLIP`).
- `M18_QUESTION_ANSWER_LEAK`: Prompt leakage injector caught (`question_leak_detected=True`).
- **Grader Trust Audit (`56` Adversarial Prediction Strings):** `100.0%` (`56/56` passed, `0` false passes) rejecting `"Either ON or OFF"`, `"SW1=ON therefore NOT OFF"`, `"60 Ohm or 30 Ohm"`, `"C"` inside words like `"CIRCUIT"`, contradictory `<think>` vs answer blocks, unclosed `<think>` tags, and truncated prose (`unscorable_count` tracked separately from wrong answers).
- **Post-Training & Harbor `0.25` Ecosystem ([`src/schemforge/exporters.py`](../src/schemforge/exporters.py)):** Exports Harbor `0.25` agent evaluation tasks (`nop=0.0`, `oracle=1.0`), grounded `<box>` `[0..1000]` Chain-of-Thought SFT/DPO datasets, and a zero-dependency RLVR verifier (`schemforge_rlvr_reward.py` with IoU grounding gating against box-spraying and lucky guesses).

### 4.1 Documented Pipeline Failure Cases & Engineering Fixes

1. **Sparse-Ink Contrast Underestimation (`compute_contrast_ratio` in `validator.py`):** Schematic lines cover only ~1–3% of pixels; measuring `99.5`th vs `0.5`th grayscale luminance percentiles accurately separates ink strokes from paper (`8.32x` mean ratio).
2. **Dark-Mode Blueprint OCR Failures (`run_tesseract_ocr` in `validator.py`):** Inverted dark substrates (`np.median(arr) < 128.0`) and applied `2x` `Image.Resampling.LANCZOS` upscaling before `--psm 11`, lifting OCR legibility recall to `0.633`.
3. **Title-Block vs. Rule-Banner Gutter Overlap (`render_schematic` in `renderer.py`):** Enforced a `16px` horizontal gutter (`banner_w = max(200, tb_x - 48 - 16)`), responsive `textwrap` wrapping, and `lbl:rule_banner` BBox collision checking (`0` collisions across all `70` + `35` sheets).
4. **Cross-Net Orthogonal Crossing Drift (`compute_wire_topology` in `generator.py`):** Automatically intersects orthogonal wire segments from distinct `net_id`s in geometry space to place semicircular `BridgeJump` arcs cleanly, eliminating hardcoded jump drift.
5. **Decimal & Unit Normalization Bugs (`normalize_answer` & `answers_match` in `evaluator.py`):** Fixed early decimal-period stripping (`109.29 Ohm` previously parsed as `10929 Ohm`), added LaTeX `\boxed{...}` unwrapping (nested braces like `\boxed{200 \text{ mA}}`), added `0.5%` floating-decimal rounding tolerance strictly within matching units (`55.8 mA` matching `55.81 mA` while blocking `Ohm` vs `mA` swaps), and normalized multi-lamp sets (`"L3, L1"` -> `"L1, L3"`) and LED vectors (`L1=ON, L2=OFF`).
6. **API Transient & Quota Error Isolation (`_call_gemini`, `evaluate_dataset` in `evaluator.py`):** Added 3-attempt transient backoff (`3s`/`6s`), `--delay` pacing flag in CLI, and separate `valid_calls`, `error_count`, and `valid_only_accuracy` tracking so quota/network errors are never conflated with visual reasoning scores.

---

## 5. Empirical Evaluation Findings (Deterministic Baselines + Live VLMs)

<!-- SYNC:EVAL_SUMMARY_START -->
### 5A. Full Reference & Multi-Tier Showcase Baselines (Zero API Errors)

| Dataset Scope | `oracle_solver` | `blind_random` | `ocr_tesseract_heuristic` | Local `ollama:qwen2.5vl:3b` |
| :--- | :---: | :---: | :---: | :---: |
| **Reference Suite (`artifacts/`, 70 tasks)** | **100.00%** (70/70, 95% CI [94.8%, 100.0%]) | **27.14%** (19/70, 95% CI [18.1%, 38.5%]) | **20.00%** (14/70, 95% CI [12.3%, 30.8%]) | *(evaluated on showcase)* |
| **Public Showcase (`showcase/`, 35 tasks)** | **100.00%** (35/35, 95% CI [90.1%, 100.0%]) | **31.43%** (11/35, 95% CI [18.6%, 48.0%]) | **20.00%** (7/35, 95% CI [10.0%, 35.9%]) | **17.14%** (6/35, 95% CI [8.1%, 32.7%]) |

### 5B. Stratified Frontier + Occlusion Benchmark Study

| Model / Baseline | Overall (95% Wilson CI) | `easy / med / hard / frontier` | `annotated / symbol_only` | `occluded / glare` | Weakest Family | Top Attributed Error | Latency |
| :--- | :---: | :---: | :---: | :---: | :--- | :--- | :---: |
| **blind_random** | **23.81%** (35/147, [17.6%, 31.3%]) | 20% / 20% / 32% / 23% | 33.3% / 21.1% | 15.8% / 21.7% | `equivalent_resistance` (**9.5%**, 2/21) | `hallucinated_when_occluded` (34), `false_abstention` (24) | 0.03 ms |
| **ocr_tesseract_heuristic** | **21.77%** (32/147, [15.9%, 29.1%]) | 18% / 11% / 24% / 34% | 24.2% / 21.1% | 0.0% / 0.0% | `equivalent_resistance` (**0.0%**, 0/21) | `hallucinated_when_occluded` (39), `other_reasoning_error` (30) | 6.20 ms |
| **oracle_solver** | **100.00%** (147/147, [97.5%, 100.0%]) | 100% / 100% / 100% / 100% | 100.0% / 100.0% | 100.0% / 100.0% | None (100% across all families) | - | 0.00 ms |

### 5C. Cached 14-Task VLM & Baseline Comparison (Exact Split Metadata from JSON)

| Model / System | Split Scope (`by_difficulty`) | Overall (95% Wilson CI) | `annotated / symbol_only` | Weakest Family Breakdown | Errors | Latency / Task |
| :--- | :--- | :---: | :---: | :--- | :---: | :---: |
| **oracle_solver** (`eval_oracle_solver_14.json`) | `hard` (7/7), `medium` (7/7) | **100.00%** (14/14, [78.5%, 100.0%]) | 100.0% / 100.0% | None (100% across all families) | 0 | 0.00 ms |
| **gemini:gemini-3.5-flash-lite** (`eval_gemini_35_flash_lite.json`) | `hard` (5/7), `medium` (7/7) | **85.71%** (12/14, [60.1%, 96.0%]) | 100.0% / 80.0% | `counterfactual_pair` (**50.0%**, 1/2), `equivalent_resistance` (**50.0%**, 1/2) | 0 | 4,008.05 ms |
| **gemini:gemini-3.1-flash-lite** (`eval_gemini_31_flash_lite.json`) | `easy` (12/14) | **85.71%** (12/14, [60.1%, 96.0%]) | 100.0% / 83.3% | `whole_system` (**0.0%**, 0/2) | 0 | 6,446.09 ms |
| **openrouter:nvidia/nemotron-3.5-super-vl:free** (`eval_openrouter_nemotron_free.json`) | `easy` (8/14) | **57.14%** (8/14, [32.6%, 78.6%]) | 100.0% / 50.0% | `whole_system` (**0.0%**, 0/2) | 0 | 24,560.36 ms |
| **ocr_tesseract_heuristic** (`eval_ocr_heuristic_14.json`) | `hard` (3/7), `medium` (4/7) | **50.00%** (7/14, [26.8%, 73.2%]) | 50.0% / 50.0% | `equivalent_resistance` (**0.0%**, 0/2), `fault_diagnosis` (**0.0%**, 0/2) | 0 | 309.33 ms |
| **blind_random** (`eval_blind_random_14.json`) | `hard` (2/7), `medium` (4/7) | **42.86%** (6/14, [21.4%, 67.4%]) | 25.0% / 50.0% | `equivalent_resistance` (**0.0%**, 0/2), `state_propagation` (**0.0%**, 0/2) | 0 | 0.01 ms |
| **ollama:qwen2.5vl:3b (14 med/hard)** (`eval_ollama_qwen25vl_14.json`) | `hard` (1/7), `medium` (2/7) | **21.43%** (3/14, [7.6%, 47.6%]) | 0.0% / 30.0% | `bridge_vs_junction` (**0.0%**, 0/2), `equivalent_resistance` (**0.0%**, 0/2) (+2 more) | 0 | 11,834.15 ms |
<!-- SYNC:EVAL_SUMMARY_END -->

*(Note: Full evaluation reports saved cleanly in [`showcase/eval_gemini_31_flash_lite.json`](../showcase/eval_gemini_31_flash_lite.json), [`showcase/eval_gemini_35_flash_lite.json`](../showcase/eval_gemini_35_flash_lite.json), [`showcase/eval_openrouter_nemotron_free.json`](../showcase/eval_openrouter_nemotron_free.json), [`showcase/eval_ollama_qwen25vl.json`](../showcase/eval_ollama_qwen25vl.json), [`showcase/eval_ocr_heuristic.json`](../showcase/eval_ocr_heuristic.json), [`showcase/eval_blind_random.json`](../showcase/eval_blind_random.json), and [`artifacts/`](../artifacts/); matched charts in [`showcase/charts/`](../showcase/charts/).)*

### Observed Visual & Counterfactual Attributed Failure Modes Across Evaluated Models

1. **Gemini 3.1 Flash-Lite (`12/14`, `85.71%` on `easy`) — `ignored_logic_interlock_gate` (`2/2` whole_system errors):**
   Scored `100%` on the 6 single-domain `easy` pairs yet scored `0/2` (`0.0%`) on `whole_system`, outputting `400 mA` instead of `0 mA` by computing the load resistor bank current without verifying that open switches kept `L1 = OFF`.
2. **Gemini 3.5 Flash-Lite (`12/14`, `85.71%` on `medium + hard`) — `ignored_open_switch` + `ignored_nand_nor_bubble` (`task_0023_equiva_har` & `task_0025_counte_har`):**
   On the hard 3-stage `12V` Ohm's Law ladder (`task_0023_equiva_har`), switch `SW2` was drawn tilted **OPEN** (`R4 = 100 Ohm` alone in Stage 2, total `215 Ohm -> 55.81 mA`), yet `gemini-3.5-flash-lite` misread `SW2` as **CLOSED** (`100 || 100 = 50 Ohm -> 165 Ohm -> 72.73 mA`). On the hard `office_scan` twin-panel counterfactual sheet (`task_0025_counte_har`), Panel B removed the output inversion bubble on gate `U2` (`NOR` -> `OR`, changing `L2` from `OFF` to `ON`), yet `gemini-3.5-flash-lite` hallucinated *"Panel B: U2 has a bubble at its output (NOR gate)... ANSWER: OFF -> OFF"* (`OFF -> ON` missed).
3. **OpenRouter `nvidia/nemotron-3.5-super-vl:free` (`8/14`, `57.14%` on `easy`) — `unscorable_format` (`5/14` responses):**
   Counterfactual attribution + strict trust-audit normalization flagged `5` unparseable outputs (truncated reasoning mid-sentence or literal placeholder echoes) alongside `1` reasoning miss.
4. **Local Edge VLM `Qwen2.5-VL-3B` — Multi-Domain & Bubble Drop Breakdown (`17.14%` on 35 tasks, `21.43%` on 14 `medium+hard`):**
   Achieved **0.0%** on `whole_system` (`0/5`), **0.0%** on `fault_diagnosis` (`0/5`), and **0.0%** on `low_contrast_fax` (`0/10`), dropping `9` `ignored_nand_nor_bubble` predictions on `35` tasks and achieving only **28.57%** invariance agreement (`2/7` pairs consistent).
5. **Stratified `147`-Task Frontier + Occlusion Study (Deterministic Baselines + Zero-Key Replay):**
   Includes `35` `FRONTIER` sheets and `42` decisive-evidence occlusion sheets (`CANNOT_DETERMINE`). `oracle_solver` solves `147/147` (`100.0%`, `42/42` abstained cleanly), while `blind_random` (`repeats=3`) scores `23.81%` (`pass@1 = 23.81%`, `pass@3 = 44.90%`, `pass^3 = 2.04%`, `reliability_gap = 42.86%`, `34/42` hallucinated guesses when occluded) and `ocr_tesseract_heuristic` scores `21.77%` (`39/42` hallucinated when occluded). *(No external VLM API keys or local Ollama daemon were configured in the verification host; run the CLI command below with `.env` keys to score frontier VLMs on `showcase/frontier_study/dataset.jsonl`.)*

---

## 6. Declared Tools, Models & Reproduction Commands

- **Evaluated Vision-Language Models:**
  - **Google Gemini 3.1 Flash-Lite (`gemini:gemini-3.1-flash-lite`)** & **Gemini 3.5 Flash-Lite (`gemini:gemini-3.5-flash-lite`)** via `google-genai` SDK (`GEMINI_API_KEY` supplied exclusively via runtime environment variables; never saved in repo files).
  - **OpenRouter Nemotron-3.5-Super-VL (`openrouter:nvidia/nemotron-3.5-super-vl:free`)** via OpenAI-compatible OpenRouter endpoint.
  - **Qwen2.5-VL-3B (`ollama:qwen2.5vl:3b`)** via local Ollama inference (`http://127.0.0.1:11434/api/chat`).
- **Verification & Engineering Stack:** Python 3.10+, Pydantic v2, `fractions.Fraction`, NumPy + Pillow CAD/optical degradation & spec-blind `pixel_gate`, Tesseract OCR (`--psm 11`), `pytest`, `18`-mutant kill suite (`schemforge.mutation`), `56`-case grader trust audit (`schemforge.evaluator`), counterfactual attribution (`schemforge.attribution`), Harbor `0.25` & RLVR exporter (`schemforge.exporters`), FastAPI + `uvicorn` Drafting Bench (`http://127.0.0.1:8765`).
- **AI Assistance Disclosure:** An AI coding assistant collaborated on software refactoring, UI styling, and report drafting; every circuit solver proof, pixel-gate verification, mutation run, grader trust audit, and model evaluation metric was deterministically executed and logged directly in repository outputs.

```bash
# 1. Run tests, 18/18 mutation suite, 56/56 trust audit, and frozen 147-task Frontier + Occlusion benchmark
PYTHONPATH=src .venv/bin/pytest -v
PYTHONPATH=src .venv/bin/python -m schemforge.cli generate --count 140 --seed 2026 --workers 2 --out showcase/frontier_study --no-ocr --include-frontier --include-occluded
PYTHONPATH=src .venv/bin/python -m schemforge.cli validate --dataset showcase/frontier_study/dataset.jsonl --out showcase/validation_frontier_report.json --no-ocr
PYTHONPATH=src .venv/bin/python -m schemforge.cli mutate-test --out showcase/mutation_report.json
PYTHONPATH=src .venv/bin/python -m schemforge.cli trust-audit --out showcase/trust_audit_report.json
python scripts/sync_docs.py --check

# 2. Evaluate Frontier + Occlusion baselines & live cloud/local VLMs
PYTHONPATH=src .venv/bin/python -m schemforge.cli evaluate --dataset showcase/frontier_study/dataset.jsonl --provider blind_random --repeats 3 --out showcase/eval_frontier_blind_random.json
GEMINI_API_KEY="your_key" PYTHONPATH=src .venv/bin/python -m schemforge.cli evaluate --dataset showcase/frontier_study/dataset.jsonl --provider gemini --model gemini-3.1-flash-lite --delay 4.2 --out showcase/eval_frontier_gemini.json
```
