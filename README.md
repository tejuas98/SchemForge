# <picture><source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg" /><source media="(prefers-color-scheme: light)" srcset="assets/logo-light.svg" /><img src="assets/logo-dark.svg" alt="SchemForge" width="30" height="30" align="absmiddle" /></picture> SchemForge

Seeded visual circuit generator, exact mathematical solver, and Vision AI benchmark studio.

[![Live Studio](https://img.shields.io/badge/Live_Studio-Render_Online-238636?style=flat-square&labelColor=1f242c&logo=render&logoColor=46e3b7)](https://schemforge-visual-task-factory.onrender.com)
[![CI](https://github.com/tejuas98/SchemForge/actions/workflows/ci.yml/badge.svg)](https://github.com/tejuas98/SchemForge/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-316dca?style=flat-square&labelColor=1f242c&logo=python&logoColor=white)](https://www.python.org/)
[![Docker](https://img.shields.io/badge/Docker-Ready-1f6feb?style=flat-square&labelColor=1f242c&logo=docker&logoColor=white)](Dockerfile)

## Verified Benchmark Snapshot

<!-- SYNC:BENCHMARK_SNAPSHOT_START -->
| Benchmark / Verification Artifact | Exact Committed Result | Scope |
| :--- | :---: | :--- |
| Showcase Quality & Pixel-Gate Validation | **35/35 (100.0%)** | `showcase/validation_report.json` |
| Planted Bug Mutation Kill Suite | **18/18 (100.0%)** | `showcase/mutation_report.json` |
| Adversarial Grader Trust Audit | **56/56 (100.0%)** | `showcase/trust_audit_report.json` |
| Oracle Formal Solver | **100.00%** (35/35) | `errs=0` |
| Tesseract OCR Heuristic | **20.00%** (7/35) | `errs=0` |
| Blind Random Baseline | **31.43%** (11/35) | `errs=0` |
| Gemini 3.5 Flash-Lite (cached 14 med/hard) | **85.71%** (12/14) | `errs=0` |
| Gemini 3.1 Flash-Lite (cached 14 easy) | **85.71%** (12/14) | `errs=0` |
| OpenRouter Nemotron-3.5-Super-VL (cached 14 easy) | **57.14%** (8/14) | `errs=0` |
| Local Ollama Qwen2.5-VL-3B (showcase 35) | **17.14%** (6/35) | `errs=0` |
| Frontier Study: `blind_random` | **23.81%** (35/147) | `eval_frontier_blind_random.json` |
| Frontier Study: `ocr_tesseract_heuristic` | **21.77%** (32/147) | `eval_frontier_ocr_heuristic.json` |
| Frontier Study: `oracle_solver` | **100.00%** (147/147) | `eval_frontier_oracle_solver.json` |
<!-- SYNC:BENCHMARK_SNAPSHOT_END -->

## Live Walkthrough

![SchemForge Live Interactive Walkthrough](assets/schemforge-demo.gif)

---

## Visual Tour Across All Studio Tabs

<table>
  <tr>
    <td width="50%" align="center">
      <strong>1. Browse Questions &amp; Verified Steps</strong><br />
      <img src="assets/tab1-browse-questions.png" alt="Browse Questions Studio" width="100%" />
    </td>
    <td width="50%" align="center">
      <strong>2. Question Bank Library &amp; <code>.ZIP</code> Builder</strong><br />
      <img src="assets/tab2-create-question-bank.png" alt="Create Question Bank Studio" width="100%" />
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <strong>3. Build Your Own Circuit (Live Arrow DSL)</strong><br />
      <img src="assets/tab3-custom-circuit-builder.png" alt="Build Your Own Circuit" width="100%" />
    </td>
    <td width="50%" align="center">
      <strong>4. AI Test Scores &amp; Model Comparison</strong><br />
      <img src="assets/tab4-live-result-summary.png" alt="Live AI Test Summary" width="100%" />
    </td>
  </tr>
</table>

---

## Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Backend &amp; API** | ![Python](https://img.shields.io/badge/Python-3776AB?style=flat-square&labelColor=161b22&logo=python&logoColor=ffd43b) ![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&labelColor=161b22&logo=fastapi&logoColor=2dd4bf) ![Pydantic](https://img.shields.io/badge/Pydantic_v2-E92063?style=flat-square&labelColor=161b22&logo=pydantic&logoColor=ff5c8a) ![Uvicorn](https://img.shields.io/badge/Uvicorn-4C566A?style=flat-square&labelColor=161b22&logo=gunicorn&logoColor=white) |
| **Solvers &amp; Vision QA** | ![NumPy](https://img.shields.io/badge/NumPy-013243?style=flat-square&labelColor=161b22&logo=numpy&logoColor=60a5fa) ![Pillow](https://img.shields.io/badge/Pillow_PIL-306998?style=flat-square&labelColor=161b22&logo=python&logoColor=ffd43b) ![Matplotlib](https://img.shields.io/badge/Matplotlib-11557C?style=flat-square&labelColor=161b22&logo=plotly&logoColor=38bdf8) ![Tesseract OCR](https://img.shields.io/badge/Tesseract_OCR-4285F4?style=flat-square&labelColor=161b22&logo=google&logoColor=60a5fa) |
| **Frontend Studio** | ![HTML5](https://img.shields.io/badge/HTML5-E34F26?style=flat-square&labelColor=161b22&logo=html5&logoColor=fb923c) ![CSS3](https://img.shields.io/badge/CSS3_Glass-1572B6?style=flat-square&labelColor=161b22&logo=css3&logoColor=38bdf8) ![JavaScript](https://img.shields.io/badge/JavaScript_ES6-F7DF1E?style=flat-square&labelColor=161b22&logo=javascript&logoColor=facc15) ![Web Audio API](https://img.shields.io/badge/Web_Audio_API-8A2BE2?style=flat-square&labelColor=161b22&logo=audiomack&logoColor=c084fc) |
| **AI Providers &amp; Infra** | ![Gemini](https://img.shields.io/badge/Google_Gemini-8E75B2?style=flat-square&labelColor=161b22&logo=googlegemini&logoColor=c4b5fd) ![OpenAI](https://img.shields.io/badge/OpenAI-412991?style=flat-square&labelColor=161b22&logo=openai&logoColor=a78bfa) ![Anthropic](https://img.shields.io/badge/Claude-191919?style=flat-square&labelColor=161b22&logo=anthropic&logoColor=f59e0b) ![OpenRouter](https://img.shields.io/badge/OpenRouter-6366F1?style=flat-square&labelColor=161b22&logo=openapiinitiative&logoColor=818cf8) ![Ollama](https://img.shields.io/badge/Local_Ollama-111111?style=flat-square&labelColor=161b22&logo=ollama&logoColor=ffffff) ![Hugging Face](https://img.shields.io/badge/Hugging_Face-FFD21E?style=flat-square&labelColor=161b22&logo=huggingface&logoColor=facc15) ![Pytest](https://img.shields.io/badge/Pytest-0A9EDC?style=flat-square&labelColor=161b22&logo=pytest&logoColor=38bdf8) ![Docker](https://img.shields.io/badge/Docker-2496ED?style=flat-square&labelColor=161b22&logo=docker&logoColor=60a5fa) ![Render](https://img.shields.io/badge/Render-46E3B7?style=flat-square&labelColor=161b22&logo=render&logoColor=46e3b7) ![GitHub Actions](https://img.shields.io/badge/GitHub_Actions-2088FF?style=flat-square&labelColor=161b22&logo=githubactions&logoColor=60a5fa) |

---

## Architecture & Pipeline

SchemForge computes ground-truth answers independently before drawing pixels so visual reasoning checks cannot shortcut via guessed labels:

```mermaid
flowchart LR
    A["Seed & Parameters"] --> B["Formal Netlist AST"]
    B --> C["Exact Circuit Solvers"]
    C --> D["Verified Answer & Proof"]
    B --> E["IEEE Schematic Renderer"]
    E --> F["Optical & Occlusion Profiles"]
    F --> G["6-Gate + Pixel-Gate QA"]
    D --> H["Audited Task & RLVR/Harbor Pack"]
    G --> H
```

### Core Modules ([`src/schemforge/`](src/schemforge/))

| Module | Responsibility |
| :--- | :--- |
| [`solver.py`](src/schemforge/solver.py) | Boolean DAG evaluation (including hypothetical switch flips), BFS wire reachability, exact `fractions.Fraction` impedance & Ohm's-law (`mA`), unique single-fault isolation |
| [`generator.py`](src/schemforge/generator.py) | Seeded circuit generation across 7 topics (`state_propagation`, `bridge_vs_junction`, `equivalent_resistance`, `fault_diagnosis`, `counterfactual_pair`, `component_audit`, `whole_system`), `FRONTIER` stress topologies & decisive occlusion targets |
| [`ingest.py`](src/schemforge/ingest.py) & [`netlist.py`](src/schemforge/netlist.py) | Compiles arbitrary circuit JSON schemas or arrow DSL (`VCC1(12V) -> SW1(CLOSED) -> U1(AND) -> L1`) into batch variations |
| [`renderer.py`](src/schemforge/renderer.py) & [`degradation.py`](src/schemforge/degradation.py) | Renders IEEE/IEC schematic symbols across 4 CAD styles plus clean, scanned, phone-photo, faded-print, cropped-occlusion & specular-glare (`CANNOT_DETERMINE`) profiles |
| [`pixel_gate.py`](src/schemforge/pixel_gate.py), [`validator.py`](src/schemforge/validator.py) & [`mutation.py`](src/schemforge/mutation.py) | Strictly spec-blind pixel verification (switch air-gaps, fuse breaks, gate bubbles, crossing arcs vs solder dots, 768px legibility), bounding-box/contrast/OCR checks, `rejected.jsonl` logging, and 18 AST + pixel-level mutant tests |
| [`attribution.py`](src/schemforge/attribution.py) & [`evaluator.py`](src/schemforge/evaluator.py) | Counterfactual solver error attribution (`ignored_nand_nor_bubble`, `shorted_bridge_as_junction`, `hallucinated_when_occluded`), strict normalizer + 56-case Grader Trust Audit, Wilson CIs, and `pass@1`/`pass^k` evals |
| [`exporters.py`](src/schemforge/exporters.py) & [`analytics.py`](src/schemforge/analytics.py) | Exports Harbor `0.25` bundles (`nop=0.0`/`oracle=1.0`), grounded `<box>` SFT/DPO/RLVR reward suites, Hugging Face ImageFolder, OpenAI Evals JSONL, `.zip` quiz packs, and 5 diagnostic charts |
| [`server.py`](src/schemforge/server.py) &amp; [`static/`](static/) | Async FastAPI service, zero-key offline benchmark replay, Pixel-Gate ROI inspector overlay, Judge's Challenge UI, host-protected config, and Liquid Glass studio frontend |

---

## How to Run

### Option A — Use Live Deployed Studio
Open **[https://schemforge-visual-task-factory.onrender.com](https://schemforge-visual-task-factory.onrender.com)** (first visit after inactivity may take ~30–50s to wake the free-tier container).

### Option B — Local Python Setup

```bash
git clone https://github.com/tejuas98/SchemForge.git
cd SchemForge

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Optional: configure API keys if running live cloud models locally (never committed)
cp .env.example .env

# Start the web studio
PYTHONPATH=src .venv/bin/python -m schemforge.cli serve --host 127.0.0.1 --port 8765
```

Or run `./start_studio.sh`, then open `http://127.0.0.1:8765`.

### Option C — Docker

```bash
docker compose up --build
```

Exposes port `8765` with `/healthz` and `/readyz` readiness probes.

### Run Automated Tests

```bash
PYTHONPATH=src .venv/bin/pytest -v
```

---

## CLI & API Quick Reference

### CLI Commands (`python -m schemforge.cli`)
- `serve` — Launch FastAPI Web Studio (`--host`, `--port`)
- `generate` — Create seeded schematic sets (`--count`, `--seed`, `--workers`, `--lazy-render`, `--include-frontier`, `--include-occluded`, `--out`)
- `from-netlist` — Compile custom JSON/DSL circuits into 1–25,000 unique variations (`--input`, `--count`, `--out`)
- `validate` / `mutate-test` / `trust-audit` — Run label-overlap, contrast, spec-blind pixel-gate, `18`-mutant kill suite, and `56`-case grader trust audit
- `export` — Export datasets as `harbor`, `posttrain-rlvr`, `huggingface`, `openai-evals`, or `zip`
- `evaluate` / `charts` — Run model/baseline checks (`--repeats` for `pass@1`/`pass^k`) with counterfactual error attribution and plot 5 diagnostic charts

### Core FastAPI Routes
- `GET /`, `/healthz`, `/readyz`, `/api/overview`, `/api/replay-study`
- `GET / POST / DELETE /api/batches`, `GET /api/batches/{batch_id}/download`
- `GET /api/tasks`, `/api/tasks/{task_id}/image`, `/api/tasks/{task_id}/spec`, `/api/tasks/{task_id}/pixel-gate`, `POST /api/check-answer`
- `POST /api/generate-live`, `/api/from-netlist`, `/api/from-netlist/dsl`, `/api/from-netlist/batch`
- `GET / POST / DELETE /api/providers/status`, `/api/providers/key`, `POST /api/evaluate-jobs`, `/api/mutate-test`, `/api/trust-audit`

---

## Repository Structure

| Path | Purpose |
| :--- | :--- |
| [`src/schemforge/`](src/schemforge/) | Core solvers, circuit generators, pixel-gate, attribution, exporters, CLI, and FastAPI server |
| [`static/`](static/) | Web Studio frontend (`index.html`, `styles.css`, `app.js`) |
| [`tests/test_schemforge.py`](tests/test_schemforge.py) | End-to-end unit, pixel-gate, trust-audit, Harbor/RLVR, and FastAPI test suite (`15` test cases) |
| [`assets/`](assets/) | Recorded live interactive GIF walkthrough and studio screenshots |
| [`docs/TECHNICAL_REPORT.md`](docs/TECHNICAL_REPORT.md) | Formal solver specifications, verification benchmarks, and failure taxonomy |
| [`examples/`](examples/) | Sample JSON circuit netlists for custom variation synthesis |
| [`showcase/`](showcase/) | Pre-built starter question packs, Hugging Face / OpenAI exports, and reports |
| [`Dockerfile`](Dockerfile) & [`docker-compose.yml`](docker-compose.yml) | Container image and Compose setup (`port 8765`, `/healthz`) |
| [`render.yaml`](render.yaml) | Render blueprint deployment configuration |
| [`.github/workflows/ci.yml`](.github/workflows/ci.yml) | Automated Pytest CI, mutation check, and GitHub Deployment tracking |

---

## Author & Technical Docs

- **Developed by:** **Tejas Jaware** · [GitHub Repository](https://github.com/tejuas98/SchemForge)
- **Live App:** [https://schemforge-visual-task-factory.onrender.com](https://schemforge-visual-task-factory.onrender.com)
- **Deep Dive:** [`docs/TECHNICAL_REPORT.md`](docs/TECHNICAL_REPORT.md)
