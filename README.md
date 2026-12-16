# PipelineGuard

**Bounded Agentic Incident Root-Cause Diagnostics for Git Repositories, JSONL Request Logs, and `pytest` Tracebacks.**

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)
[![Version 0.2.0](https://img.shields.io/badge/version-0.2.0-orange.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

Naive diff-grep baselines blame the most recent commit touching a service, collapsing to **50–54% culprit accuracy** on deceptive PR titles, benign distractors, and non-deployment outages. `PipelineGuard` runs a bounded ReAct loop over real `git` history and structured telemetry (`Ollama` or `Groq`) to isolate the exact causal commit—or abstain when no code change caused the failure.

- **Zero-Hallucination Validation:** [`validate_report`](pipeline_guard/models/report.py) rejects any `culprit_commit` absent from the inspected Git changelog and any citation not matching an `EV-*` evidence ID emitted during the run.
- **Honest Abstention:** Separates code regressions (`CAUSED_BY_CHANGE`) from traffic surges or external failures (`NO_CHANGE_RESPONSIBLE` / `INSUFFICIENT_EVIDENCE`), hitting **0.0% false-cause rate** on held-out abstention tests (`qwen2.5:7b`).
- **Measured Lift:** **91.7% culprit accuracy** (22/24) on 28 held-out scenarios (+41.7 pp over diff-grep) and **100.0% (8/8)** on live `pytest` traceback regressions (`openai/gpt-oss-120b` via Groq).
- **Local-First & Cloud-Ready:** Runs locally on `Ollama` (`qwen2.5:7b`) or remotely on `Groq` with `temperature=0.0`, bounded tool budgets, and JSON-repair fallback.
- **Drop-In Telemetry & CI Output:** Zero-dependency FastAPI/Flask JSONL loggers ([`pipeline_guard/middleware/`](pipeline_guard/middleware)), `--json` CLI output, Python SDK, and an optional Streamlit trace viewer (`pipelineguard ui`).

---

## Quick Start

### Prerequisites

- **Python** `>=3.10` and **Git** on `PATH`
- **Local LLM:** [Ollama](https://ollama.com/) at `http://localhost:11434` (`qwen2.5:7b` default), **or** a [Groq](https://console.groq.com/keys) API key

### Installation

```powershell
git clone https://github.com/Jugal-Kishor298/PipelineGuard.git
cd PipelineGuard
pip install -e .
```

Optional extras:

```powershell
pip install -e ".[dev]"   # pytest test suite
pip install -e ".[ui]"    # Streamlit benchmark & trace explorer
```

<details>
<summary>Configuration: Groq API key & <code>config.yaml</code></summary>

Local `Ollama` needs no API key. For `--provider groq`, configure `GROQ_API_KEY`:

```powershell
# Recommended one-time setup (saves to ~/.pipelineguard/.env)
pipelineguard config --set-groq-key

# Or set in shell:
$env:GROQ_API_KEY = "gsk_..."          # PowerShell
# export GROQ_API_KEY="gsk_..."        # bash / zsh
```

You can also copy [`.env.example`](.env.example) to `.env`. Default LLM settings live in [`config.yaml`](config.yaml) (or `~/.pipelineguard/config.yaml`):

```yaml
llm:
  provider: "ollama"
  model: "qwen2.5:7b"
  temperature: 0.0
  seed: 42
  max_tool_calls: 8
  ollama_url: "http://localhost:11434"
```

</details>

### CLI Usage

```powershell
# Auto-detect the worst anomaly from JSONL logs and inspect recent commits (local Ollama)
pipelineguard investigate --repo ../my-service --logs ../my-service/logs/requests.jsonl

# Investigate a failing pytest traceback against the last 10 commits
pytest --tb=short > pytest.log
pipelineguard investigate --repo . --traceback pytest.log --max-commits 10

# Target a specific endpoint/symptom, switch to Groq, or emit CI JSON
pipelineguard investigate --repo . --logs logs/requests.jsonl --endpoint /api/v1/checkout --symptom 5xx --json
pipelineguard investigate --repo . --logs logs/requests.jsonl --provider groq --model openai/gpt-oss-120b

# Reproduce held-out benchmarks or open the Streamlit trace explorer
pipelineguard eval --reproduce
ipipelineguard ui
```

### Python SDK

```python
from pipeline_guard import investigate_repo, investigate_traceback

result = investigate_repo(
    repo_path="../my-service",
    log_path="../my-service/logs/requests.jsonl",
    provider="ollama",
    model="qwen2.5:7b",
)
print(result.report.verdict, result.report.culprit_commit)

# Or diagnose a pytest/Python traceback directly against recent Git history:
tb_result = investigate_traceback(
    repo_path="../oss-repo",
    traceback_path="../oss-repo/pytest.log",
    max_commits=10,
    provider="groq",
)
print(tb_result.report.verdict, tb_result.report.culprit_commit)
```

---

## Telemetry Contract & Middleware

`--logs` expects one JSON object per HTTP request:

```json
{
  "timestamp": "2026-12-07T10:43:13.226222+00:00",
  "service": "demo-api",
  "endpoint": "/api/v1/checkout",
  "method": "POST",
  "status_code": 500,
  "latency_ms": 4.66,
  "error": "ZeroDivisionError: float division by zero (billing.py:27)"
}
```

Drop-in, zero-dependency middleware snippets live in [`pipeline_guard/middleware/`](pipeline_guard/middleware):

| Framework           | File                                                              | Entry Point                       |
| ------------------- | ----------------------------------------------------------------- | --------------------------------- |
| FastAPI / Starlette | [`fastapi_jsonl.py`](pipeline_guard/middleware/fastapi_jsonl.py) | `JsonlRequestLoggingMiddleware` |
| Flask               | [`flask_jsonl.py`](pipeline_guard/middleware/flask_jsonl.py)     | `register_jsonl_logging`        |

For monorepos or multi-service repositories, add `.pipelineguard.yaml` at the target repo root:

```yaml
default_service: demo-api
ignore_paths:
  - "logs/*"
  - "*.db"
services:
  billing-service:
    paths: ["app/billing.py"]
  search-service:
    paths: ["app/search.py"]
```

---

## Architecture

```text
PipelineGuard/
├── config.yaml                  # Default LLM provider, model, seed, and tool budget
├── pipeline_guard/
│   ├── __init__.py              # Python SDK (investigate_repo, investigate_traceback)
│   ├── cli.py                   # CLI entry point (investigate, eval, ui, config)
│   ├── agent/
│   │   ├── investigator.py      # Bounded ReAct loop, JSON repair, forced finalization
│   │   └── llm_client.py        # OllamaClient & GroqClient wrappers
│   ├── providers/
│   │   ├── git_repo.py          # Git commit & diff loader (.pipelineguard.yaml aware)
│   │   ├── jsonl_logs.py        # JSONL anomaly detector & baseline stats
│   │   ├── traceback.py         # Pytest/Python traceback parser & provider
│   │   └── memory.py            # In-memory providers for deterministic eval scenarios
│   ├── tools/
│   │   ├── changelog.py         # search_changelog, get_commit
│   │   └── telemetry.py         # Error rate, latency, baseline, endpoint & dependency tools
│   ├── models/report.py         # RootCauseReport Pydantic contract & hallucination checks
│   ├── middleware/              # Drop-in FastAPI & Flask JSONL request loggers
│   ├── baseline/                # Rule-based & diff-grep baselines
│   ├── eval/                    # Reproducible benchmark runner & metrics
│   └── ui/app.py                # Optional Streamlit benchmark & trace explorer
├── eval/                        # Dev (16) & held-out (28) scenarios + committed runs
└── tests/                       # Unit & integration test suite
```

**Core Component Flow:**

1. **Ingest & Detect:** [`GitRepoProvider`](pipeline_guard/providers/git_repo.py) loads recent commits and diffs while [`JsonlLogTelemetryProvider`](pipeline_guard/providers/jsonl_logs.py) or [`PytestTracebackTelemetryProvider`](pipeline_guard/providers/traceback.py) isolates the primary anomaly.
2. **Bounded ReAct Loop:** [`AgentInvestigator`](pipeline_guard/agent/investigator.py) queries read-only changelog and telemetry tools ([`pipeline_guard/tools/`](pipeline_guard/tools)), tagging every tool output with a deterministic `EV-*` evidence ID.
3. **Validate & Report:** [`RootCauseReport`](pipeline_guard/models/report.py) enforces schema consistency and `validate_report` rejects unverified commits or fabricated evidence IDs before rendering via Rich or `--json`.

---

## Benchmarks & Real-Repo Verification

### 1. Held-Out Benchmark (`28 Scenarios`, `qwen2.5:7b`)

Pre-registered **28 held-out scenarios** (4 per category across 7 failure categories) run with `temperature=0.0`, `seed=42`, `max_tool_calls=4`, `num_ctx=8192`, `num_predict=512`.

Committed runs: [`AgentInvestigator`](eval/runs/20261215_164042_AgentInvestigator_qwen2.5_7b_heldout) · [`RuleBased`](eval/runs/20261215_141645_BaselineInvestigator_RuleBased_heldout) · [`DiffGrep`](eval/runs/20261215_141645_DiffGrepBaseline_heldout)

| Metric                                       | Baseline (Rule-Based) | Diff-Grep Baseline | **PipelineGuard (`qwen2.5:7b`)** |
| -------------------------------------------- | :-------------------: | :----------------: | :--------------------------------------: |
| **Verdict Accuracy**                   |     96.4% (27/28)     |   85.7% (24/28)   |         **85.7% (24/28)**         |
| **Culprit Accuracy** *(causal only)* |     54.2% (13/24)     |   50.0% (12/24)   |         **91.7% (22/24)**         |
| **False-Cause Rate** *(abstention)*  |      25.0% (1/4)      |    25.0% (1/4)    |           **0.0% (0/4)**           |
| **Citation Validity Rate**             |        100.0%        |       100.0%       |             **100.0%**             |
| **Hallucinated Commit Count**          |           0           |         0         |               **0**               |
| **End-to-End Correct Diagnosis**       |     57.1% (16/28)     |   53.6% (15/28)   |         **85.7% (24/28)**         |

> **+41.7 pp culprit lift** and **+32.1 pp end-to-end lift** over `DiffGrepBaseline`, with **0 hallucinated commits**, **0.0% false-cause rate**, and **0/28 timeouts**.

### 2. Live Repo & Traceback Verification (`pipelineguard-demo-app`)

Verified end-to-end against a sibling FastAPI + SQLite repository (`../pipelineguard-demo-app`) running under `uvicorn` with real Git branches and HTTP traffic:

> **Ablation Takeaways:**

- **`scenario/1-direct-bug`:** Removes `qty > 0` check in `app/billing.py` → `500 ZeroDivisionError`.
- **`scenario/2-deceptive-commit`:** Misleading title (`"docs: clarify checkout pricing docstring"`) hides `payload["coupon_code"]` → `500 KeyError`.
- **`scenario/3-traffic-surge`:** Benign docs commit + load burst → `503 SearchOverloadError` (`observed_rps=36.0` vs `baseline_rps=10.912`), testing `NO_CHANGE_RESPONSIBLE` abstention.

**Traceback Regression Suite (`8 Cases`, `openai/gpt-oss-120b` via Groq):**

Evaluated `pipelineguard investigate --repo . --traceback pytest.log --max-commits 10 --provider groq --json` in isolated temporary clones across 8 `pytest` regression branches (depths `#1`–`#9`, deceptive commit titles, benign file distractors, and 2 external-failure `NO_CHANGE_RESPONSIBLE` controls):

| Metric                                         | Traceback Diff-Grep Baseline | **PipelineGuard (`openai/gpt-oss-120b`)** |
| ---------------------------------------------- | :--------------------------: | :-----------------------------------------------: |
| **Verdict Accuracy**                     |         87.5% (7/8)         |              **100.0% (8/8)**              |
| **Culprit Accuracy** *(causal only)*   |         33.3% (2/6)         |              **100.0% (6/6)**              |
| **False-Cause Rate** *(control cases)* |         50.0% (1/2)         |               **0.0% (0/2)**               |
| **Hallucinated Commits**                 |              0              |                    **0**                    |
| **End-to-End Correct Diagnosis**         |         37.5% (3/8)         |              **100.0% (8/8)**              |

<details>
<summary>Sample CLI Output (<code>scenario/1-direct-bug</code>, local <code>qwen2.5:7b</code>)</summary>

```text
Investigating: demo-api /api/v1/checkout (ERROR_RATE_SPIKE: error_rate_5xx=0.4762) using qwen2.5:7b
  Step 1: get_historical_error_rate({"service": "demo-api", "endpoint": "/api/v1/checkout"})
    -> evidence: EV-HISTORICAL_ERROR_RATE-8585498c
  Step 2: search_changelog({"service_ref": "demo-api"})
    -> evidence: EV-SEARCH_CHANGELOG-454bfc8e
  Step 3: inspect_anomalous_requests({"service": "demo-api", "condition": "5xx", "limit": 5})
    -> evidence: EV-ANOMALOUS_REQUESTS-9c3ebfef
  Step 4: get_commit({"commit_id": "ce65efcf"})
    -> evidence: EV-COMMIT-d2be720b

┌────────────────────── PipelineGuard Root-Cause Report ──────────────────────┐
│  Anomaly         demo-api /api/v1/checkout (ERROR_RATE_SPIKE:               │
│                  error_rate_5xx=0.4762)                                     │
│  Verdict         CAUSED_BY_CHANGE                                           │
│  Culprit Commit  ce65efcf                                                   │
│  Confidence      100%                                                       │
│  Tool Calls      4                                                          │
│  Model           qwen2.5:7b                                                 │
│  Mechanism       The commit simplified the unit price calculation by        │
│                  removing a null guard, leading to a ZeroDivisionError      │
│                  when qty is zero.                                          │
│  Remediation     Revert the commit `ce65efcf` and add a null guard to the   │
│                  unit price calculation to prevent division by zero         │
│                  errors.                                                    │
│  Evidence IDs    EV-ANOMALOUS_REQUESTS-9c3ebfef, EV-COMMIT-d2be720b,        │
│                  EV-HISTORICAL_ERROR_RATE-8585498c                          │
└─────────────────────────────────────────────────────────────────────────────┘
```

</details>

<details>
<summary>Deep Dive: Category Breakdown, Calibration, Failure Analysis, Dev Split & Ablations</summary>

#### Category Breakdown (Held-Out Set)

| Category  | Description                                           | Scenarios | Agent Verdict Acc | Agent Culprit Acc | False-Cause Rate |
| --------- | ----------------------------------------------------- | :-------: | :---------------: | :---------------: | :--------------: |
| `cat-1` | Causal change, obvious (direct service edit)          |     4     |  **75.0%**  |  **75.0%**  |       0.0%       |
| `cat-2` | Causal change, indirect (upstream dependency)         |     4     |  **75.0%**  |  **75.0%**  |       0.0%       |
| `cat-3` | Distractor commits (touches same service, benign)     |     4     | **100.0%** | **100.0%** |       0.0%       |
| `cat-4` | Deceptive PR title (causal diff, misleading title)    |     4     | **100.0%** | **100.0%** |       0.0%       |
| `cat-5` | No change responsible (traffic surge, external event) |     4     |  **50.0%**  |        N/A        |  **0.0%**  |
| `cat-6` | Multiple deploys in rapid succession, one causal      |     4     | **100.0%** | **100.0%** |       0.0%       |
| `cat-7` | Noisy git log (merge commits, dependabot noise)       |     4     | **100.0%** | **100.0%** |       0.0%       |

#### Confidence Calibration

| Confidence Bin                   | Scenario Count | Empirical End-to-End Accuracy |
| -------------------------------- | :------------: | :---------------------------: |
| **Low** `[0.0 - 0.5]`    |       3       |        **0.0%**        |
| **Medium** `(0.5 - 0.8]` |       1       |       **100.0%**       |
| **High** `(0.8 - 1.0]`   |       24       |        **95.8%**        |

#### Failure Analysis (4 Held-Out Agent Failures)

1. **`H03_SYNC_SLEEP_HOTPATH`** ([Trace](eval/runs/20261215_164042_AgentInvestigator_qwen2.5_7b_heldout/traces.jsonl#L3)): Predicted `INSUFFICIENT_EVIDENCE`, Expected `CAUSED_BY_CHANGE` — *Abstained instead of attributing latency regression.*
2. **`H08_INDEX_ALIAS_REMOVED`** ([Trace](eval/runs/20261215_164042_AgentInvestigator_qwen2.5_7b_heldout/traces.jsonl#L8)): Predicted `NO_CHANGE_RESPONSIBLE`, Expected `CAUSED_BY_CHANGE` — *Indirect upstream dependency blindspot.*
3. **`H18_SRE_THRESHOLD_ALERT`** ([Trace](eval/runs/20261215_164042_AgentInvestigator_qwen2.5_7b_heldout/traces.jsonl#L18)): Predicted `INSUFFICIENT_EVIDENCE`, Expected `NO_CHANGE_RESPONSIBLE` — *Abstained instead of ruling out code changes.*
4. **`H20_CLOUD_TRANSIT_BLIP`** ([Trace](eval/runs/20261215_164042_AgentInvestigator_qwen2.5_7b_heldout/traces.jsonl#L20)): Predicted `INSUFFICIENT_EVIDENCE`, Expected `NO_CHANGE_RESPONSIBLE` — *Abstained instead of ruling out code changes.*

#### Dev Split Results (`16 Scenarios`, `qwen2.5:7b`)

Committed runs: [`AgentInvestigator`](eval/runs/20261215_155013_AgentInvestigator_qwen2.5_7b_dev) · [`RuleBased`](eval/runs/20261215_141705_BaselineInvestigator_RuleBased_dev) · [`DiffGrep`](eval/runs/20261215_141705_DiffGrepBaseline_dev)

| Split              | Metric                        | Baseline (Rule-Based) | Diff-Grep Baseline | **PipelineGuard (`qwen2.5:7b`)** |
| ------------------ | ----------------------------- | :-------------------: | :----------------: | :--------------------------------------: |
| **Dev (16)** | Verdict Accuracy              |     87.5% (14/16)     |   75.0% (12/16)   |              62.5% (10/16)              |
| **Dev (16)** | Culprit Accuracy *(causal)* |     66.7% (8/12)     |    50.0% (6/12)    |          **75.0% (9/12)**          |
| **Dev (16)** | False-Cause Rate              |      50.0% (2/4)      |    50.0% (2/4)    |          **25.0% (1/4)**          |
| **Dev (16)** | End-to-End Correct            |     62.5% (10/16)     |    50.0% (8/16)    |               56.2% (9/16)               |

*Note:* All runs recorded **100.0%** citation validity, **0** hallucinated commits, and **0/44** timeouts across both splits (`dev`: `3027.35s`, `heldout`: `5728.75s`). Pinning `num_ctx=8192` and `num_predict=512` in [`OllamaClient`](pipeline_guard/agent/llm_client.py) eliminated all socket timeouts compared to the pre-fix baseline (`75.0%` verdict / `79.2%` culprit, 4/28 timeouts).

#### Ablation Study (Held-Out Set, `qwen2.5:7b`)

Ran `pipelineguard eval --split heldout --mode ablations --ablation all --model qwen2.5:7b` (`0/84` timeouts, `100.0%` citation validity, `0` hallucinated commits):
[`Ablation1_NoDiff`](eval/runs/20261215_182518_Ablation1_NoDiff_heldout) · [`Ablation2_NoBaselineStats`](eval/runs/20261215_193022_Ablation2_NoBaselineStats_heldout) · [`Ablation3_NoTools`](eval/runs/20261215_204608_Ablation3_NoTools_heldout)

| Variant                                           |    Verdict Accuracy    | Culprit Accuracy *(causal)* | False-Cause Rate *(abstention)* |   End-to-End Correct   |
| ------------------------------------------------- | :---------------------: | :---------------------------: | :-------------------------------: | :---------------------: |
| **Full Agent (`qwen2.5:7b`, 8 tools)**    |      85.7% (24/28)      |    **91.7% (22/24)**    |       **0.0% (0/4)**       |      85.7% (24/28)      |
| **Ablation 1: No `get_commit` (No Diff)** |      57.1% (16/28)      |         62.5% (15/24)         |            0.0% (0/4)            |      57.1% (16/28)      |
| **Ablation 2: No Baseline Stats Tools**     | **89.3% (25/28)** |         87.5% (21/24)         |            0.0% (0/4)            | **89.3% (25/28)** |
| **Ablation 3: Zero-Shot (No Tools)**        |      85.7% (24/28)      |    **91.7% (22/24)**    |            50.0% (2/4)            |      85.7% (24/28)      |

> **Ablation Takeaways:** Removing `get_commit` drops Culprit Accuracy by **-29.2 pp** (`91.7%` → `62.5%`), proving full diff inspection is essential for distractors (`cat-3`: `50.0%`), deceptive titles (`cat-4`: `50.0%`), and multi-deploy (`cat-6`: `25.0%`) cases. Removing all tools keeps high culprit accuracy on raw changelog JSON but spikes **False-Cause Rate to 50.0% (2/4)** on non-deployment outages (`cat-5`).

</details>

---

## Verification & Scope Notes

```powershell
# Unit & integration tests (46 tests)
python -m pytest tests/

# Deterministic held-out manifest & baseline check (28/28 SHA-256 hashes)
pipelineguard eval --reproduce

# Run specific split/mode
pipelineguard eval --split heldout --mode baselines
pipelineguard eval --split heldout --mode agent --model qwen2.5:7b
pipelineguard eval --split heldout --mode ablations --ablation all
```

- **Latest Verification (`2026-12-15`):** `46 passed` in `12.02s`; `28/28` held-out manifest hashes verified; live Groq smoke test (`openai/gpt-oss-120b`) verified on `../pipelineguard-demo-app` (`regression/01-head-zero-qty` traceback: `CAUSED_BY_CHANGE`, culprit `923d2ba9`, confidence `0.8`, `5` tool calls).
- **Local Runtime:** Evaluated on Windows 11, 16 GB RAM, Intel integrated GPU, Ollama `qwen2.5:7b` (digest `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`). Local 7B inference takes ~1–4+ minutes depending on tool calls; pass `--provider groq` for faster remote inference.
- **Target Repo Requirements:** Git history plus either structured JSONL request logs (with optional `.pipelineguard.yaml` for multi-service mapping) or `pytest`/Python traceback output (`--traceback`).
