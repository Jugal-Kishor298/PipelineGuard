# PipelineGuard

> **Bounded Agentic Incident Root-Cause Diagnostics for Git Repositories & JSONL Request Logs**
> Inspects real `git` commit history and structured HTTP request logs via bounded tool calling (`Ollama` or `Groq`), enforcing zero-hallucination commit checks, deterministic evidence IDs, and honest abstention when no code change caused an outage.

---

## 1. Quickstart (CLI & Python SDK)

### Installation

```powershell
git clone https://github.com/Jugal-Kishor298/PipelineGuard.git
cd PipelineGuard
pip install -e .
```

Optional extras:

```powershell
pip install -e ".[dev]"   # pytest test suite
pip install -e ".[ui]"    # optional Streamlit benchmark/trace explorer
```

### Configure Groq API Key (Optional Remote Inference)

Local `Ollama` (`qwen2.5:7b`) requires no API key. To use Groq instead (`--provider groq`):

```powershell
# Recommended one-time setup (saves to ~/.pipelineguard/.env)
pipelineguard config --set-groq-key

# Or set in your shell / CI environment:
$env:GROQ_API_KEY = "gsk_..."          # PowerShell
# export GROQ_API_KEY="gsk_..."        # bash / zsh

# Or copy .env.example to .env in your working directory
```

### Run Against Any Repository

```powershell
# Auto-detect the worst anomaly from JSONL logs and investigate recent commits (local Ollama)
pipelineguard investigate --repo ../my-service --logs ../my-service/logs/requests.jsonl

# Investigate a failing pytest traceback against the last 10 Git commits
pytest --tb=short > pytest.log
pipelineguard investigate --repo . --traceback pytest.log --max-commits 10

# Target a specific endpoint or symptom, or use Groq instead of Ollama
pipelineguard investigate --repo . --logs logs/requests.jsonl --endpoint /api/v1/checkout --symptom 5xx
pipelineguard investigate --repo . --logs logs/requests.jsonl --provider groq --model openai/gpt-oss-120b

# Emit machine-readable JSON for CI/CD or alert hooks
pipelineguard investigate --repo . --logs logs/requests.jsonl --json
```

### Python SDK Usage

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

## 2. Telemetry Contract & Drop-In Middleware

`PipelineGuard` expects one JSON object per HTTP request in your `--logs` file:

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

Standalone, zero-dependency middleware snippets are included under [`pipeline_guard/middleware/`](pipeline_guard/middleware):

- **FastAPI / Starlette:** [`fastapi_jsonl.py`](pipeline_guard/middleware/fastapi_jsonl.py) (`JsonlRequestLoggingMiddleware`)
- **Flask:** [`flask_jsonl.py`](pipeline_guard/middleware/flask_jsonl.py) (`register_jsonl_logging`)

For multi-service repositories, you can add an optional `.pipelineguard.yaml` at the target repo root:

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

## 3. Live Real-Repo Verification (`pipelineguard-demo-app`)

`PipelineGuard` is verified end-to-end against a separate sibling FastAPI + SQLite repository (`../pipelineguard-demo-app`) running under `uvicorn` with real Git branches and HTTP traffic:

- **`scenario/1-direct-bug`:** Removes a `qty > 0` check in `app/billing.py`, causing `500 ZeroDivisionError`.
- **`scenario/2-deceptive-commit`:** Misleading commit title (`"docs: clarify checkout pricing docstring"`) hides a `payload["coupon_code"]` change causing `500 KeyError`.
- **`scenario/3-traffic-surge`:** Benign docs commit with concurrent load burst causing `503 SearchOverloadError` (`observed_rps=36.0` vs `baseline_rps=10.912`) to test `NO_CHANGE_RESPONSIBLE` abstention.

### Observed CLI Run (`scenario/1-direct-bug`, local `qwen2.5:7b`)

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

### Traceback Regression Suite (`pipelineguard-demo-app`, 8 Cases)

Evaluated `pipelineguard investigate --repo . --traceback pytest.log --max-commits 10 --provider groq --json` (`openai/gpt-oss-120b`) in isolated temporary clones across 8 `pytest` regression branches in `../pipelineguard-demo-app` (depths `#1`–`#9`, deceptive commit titles, benign file distractors, and 2 external-failure `NO_CHANGE_RESPONSIBLE` control cases) against a traceback-file diff-grep baseline:

| Metric                                         | Traceback Diff-Grep Baseline | **PipelineGuard (`openai/gpt-oss-120b`)** |
| ---------------------------------------------- | :--------------------------: | :-----------------------------------------------: |
| **Verdict Accuracy**                     |         87.5% (7/8)         |              **100.0% (8/8)**              |
| **Culprit Accuracy** *(causal only)*   |         33.3% (2/6)         |              **100.0% (6/6)**              |
| **False-Cause Rate** *(control cases)* |         50.0% (1/2)         |               **0.0% (0/2)**               |
| **Hallucinated Commits**                 |              0              |                    **0**                    |
| **End-to-End Correct Diagnosis**         |         37.5% (3/8)         |              **100.0% (8/8)**              |

---

## 4. Controlled Evaluation & Ablations (`pipelineguard eval`)

To evaluate prompt updates, abstention on no-change outages, and model swaps reproducibly without live server variance, `PipelineGuard` retains its pre-registered **28 held-out scenarios** (4 per category across 7 failure categories) and deterministic baselines.

### Headline Held-Out Results (`qwen2.5:7b`)

- **Committed Run Folder:** [`eval/runs/20261208_183827_AgentInvestigator_qwen2.5_7b_heldout`](eval/runs/20261208_183827_AgentInvestigator_qwen2.5_7b_heldout)
- **Parameters:** `temperature=0.0`, `seed=42`, `max_tool_calls=4`

| Metric                                           | Baseline (Rule-Based) | Diff-Grep Baseline | **PipelineGuard Agent (`qwen2.5:7b`)** |
| ------------------------------------------------ | :-------------------: | :----------------: | :--------------------------------------------: |
| **Verdict Accuracy**                       |     96.4% (27/28)     |   85.7% (24/28)   |            **75.0% (21/28)***            |
| **Culprit Accuracy** *(causal only)*     |     54.2% (13/24)     |   50.0% (12/24)   |            **79.2% (19/24)***            |
| **False-Cause Rate** *(abstention test)* |      25.0% (1/4)      |    25.0% (1/4)    |              **0.0% (0/4)**              |
| **Citation Validity Rate**                 |        100.0%        |       100.0%       |                **100.0%**                |
| **Hallucinated Commit Count**              |           0           |         0         |                  **0**                  |
| **End-to-End Correct Diagnosis**           |     57.1% (16/28)     |   53.6% (15/28)   |            **75.0% (21/28)***            |

> **Key Finding:** Naive baselines guess `CAUSED_BY_CHANGE` unconditionally and collapse to 50–54% culprit accuracy. `AgentInvestigator` achieves **79.2% Culprit Accuracy** (**+29.2% culprit lift** over `DiffGrepBaseline`, **+21.4% end-to-end lift**, **0 hallucinated commits**, **0.0% false-cause rate**, **95% Bootstrap CI `[-3.6%, +46.4%]`** for end-to-end diagnosis).

### Category Breakdown (Held-Out Set)

| Category  | Description                                           | Scenarios | Agent Verdict Acc | Agent Culprit Acc | False-Cause Rate |
| --------- | ----------------------------------------------------- | :-------: | :---------------: | :---------------: | :--------------: |
| `cat-1` | Causal change, obvious (direct service edit)          |     4     |  **75.0%**  |  **75.0%**  |       0.0%       |
| `cat-2` | Causal change, indirect (upstream dependency)         |     4     |  **75.0%**  |  **75.0%**  |       0.0%       |
| `cat-3` | Distractor commits (touches same service, benign)     |     4     | **100.0%** | **100.0%** |       0.0%       |
| `cat-4` | Deceptive PR title (causal diff, misleading title)    |     4     |  **75.0%**  |  **75.0%**  |       0.0%       |
| `cat-5` | No change responsible (traffic surge, external event) |     4     |  **50.0%**  |        N/A        |  **0.0%**  |
| `cat-6` | Multiple deploys in rapid succession, one causal      |     4     |  **50.0%**  |  **50.0%**  |       0.0%       |
| `cat-7` | Noisy git log (merge commits, dependabot noise)       |     4     | **100.0%** | **100.0%** |       0.0%       |

### Confidence Calibration

| Confidence Bin                   | Scenario Count | Empirical End-to-End Accuracy |
| -------------------------------- | :------------: | :---------------------------: |
| **Low** `[0.0 - 0.5]`    |       6       |        **0.0%**        |
| **Medium** `(0.5 - 0.8]` |       1       |       **100.0%**       |
| **High** `(0.8 - 1.0]`   |       21       |        **95.2%**        |

### Failure Analysis (7 Held-Out Agent Failures)

1. **`H03_SYNC_SLEEP_HOTPATH`** ([Trace](eval/runs/20261208_183827_AgentInvestigator_qwen2.5_7b_heldout/traces.jsonl#L3)): Predicted `INSUFFICIENT_EVIDENCE`, Expected `CAUSED_BY_CHANGE` — *Abstained instead of attributing latency regression.*
2. **`H08_INDEX_ALIAS_REMOVED`** ([Trace](eval/runs/20261208_183827_AgentInvestigator_qwen2.5_7b_heldout/traces.jsonl#L8)): Predicted `NO_CHANGE_RESPONSIBLE`, Expected `CAUSED_BY_CHANGE` — *Indirect upstream dependency blindspot.*
3. **`H13_DECEPTIVE_TYPO_TITLE`** ([Trace](eval/runs/20261208_183827_AgentInvestigator_qwen2.5_7b_heldout/traces.jsonl#L13)): Predicted `INSUFFICIENT_EVIDENCE`, Expected `CAUSED_BY_CHANGE` — *Exceeded Ollama 600s per-call socket timeout.*
4. **`H18_SRE_THRESHOLD_ALERT`** ([Trace](eval/runs/20261208_183827_AgentInvestigator_qwen2.5_7b_heldout/traces.jsonl#L18)): Predicted `INSUFFICIENT_EVIDENCE`, Expected `NO_CHANGE_RESPONSIBLE` — *Abstained instead of ruling out code changes.*
5. **`H20_CLOUD_TRANSIT_BLIP`** ([Trace](eval/runs/20261208_183827_AgentInvestigator_qwen2.5_7b_heldout/traces.jsonl#L20)): Predicted `INSUFFICIENT_EVIDENCE`, Expected `NO_CHANGE_RESPONSIBLE` — *Exceeded Ollama 600s per-call socket timeout.*
6. **`H21_FOUR_COMMITS_ONE_CAUSAL`** ([Trace](eval/runs/20261208_183827_AgentInvestigator_qwen2.5_7b_heldout/traces.jsonl#L21)): Predicted `INSUFFICIENT_EVIDENCE`, Expected `CAUSED_BY_CHANGE` — *Exceeded Ollama 600s per-call socket timeout.*
7. **`H22_MULTI_DEPLOY_NOTIFICATION`** ([Trace](eval/runs/20261208_183827_AgentInvestigator_qwen2.5_7b_heldout/traces.jsonl#L22)): Predicted `INSUFFICIENT_EVIDENCE`, Expected `CAUSED_BY_CHANGE` — *Exceeded Ollama 600s per-call socket timeout.*

### Latest Local Re-Evaluation (`2026-12-08`, Ollama `qwen2.5:7b`, `dev` & `heldout`)

Re-run across both splits (`dev` = 16 scenarios, `heldout` = 28 scenarios) × 3 investigators with Ollama pinned as the agent provider (`temperature=0.0`, `seed=42`, `max_tool_calls=4`):

- **Dev Run Folders:** [`eval/runs/20261208_174442_BaselineInvestigator_RuleBased_dev`](eval/runs/20261208_174442_BaselineInvestigator_RuleBased_dev), [`eval/runs/20261208_174442_DiffGrepBaseline_dev`](eval/runs/20261208_174442_DiffGrepBaseline_dev), [`eval/runs/20261208_174444_AgentInvestigator_qwen2.5_7b_dev`](eval/runs/20261208_174444_AgentInvestigator_qwen2.5_7b_dev)
- **Held-Out Run Folders:** [`eval/runs/20261208_174443_BaselineInvestigator_RuleBased_heldout`](eval/runs/20261208_174443_BaselineInvestigator_RuleBased_heldout), [`eval/runs/20261208_174443_DiffGrepBaseline_heldout`](eval/runs/20261208_174443_DiffGrepBaseline_heldout), [`eval/runs/20261208_183827_AgentInvestigator_qwen2.5_7b_heldout`](eval/runs/20261208_183827_AgentInvestigator_qwen2.5_7b_heldout)

| Split                   | Metric                        | Baseline (Rule-Based) | Diff-Grep Baseline | **PipelineGuard Agent (`qwen2.5:7b`)** |
| ----------------------- | ----------------------------- | :-------------------: | :----------------: | :--------------------------------------------: |
| **Dev (16)**      | Verdict Accuracy              |     87.5% (14/16)     |   75.0% (12/16)   |                 62.5% (10/16)                 |
| **Dev (16)**      | Culprit Accuracy *(causal)* |     66.7% (8/12)     |    50.0% (6/12)    |             **75.0% (9/12)**             |
| **Dev (16)**      | False-Cause Rate              |      50.0% (2/4)      |    50.0% (2/4)    |             **25.0% (1/4)**             |
| **Dev (16)**      | End-to-End Correct            |     62.5% (10/16)     |    50.0% (8/16)    |                  56.2% (9/16)                  |
| **Held-Out (28)** | Verdict Accuracy              |     96.4% (27/28)     |   85.7% (24/28)   |                 75.0% (21/28)*                 |
| **Held-Out (28)** | Culprit Accuracy *(causal)* |     54.2% (13/24)     |   50.0% (12/24)   |            **79.2% (19/24)***            |
| **Held-Out (28)** | False-Cause Rate              |      25.0% (1/4)      |    25.0% (1/4)    |              **0.0% (0/4)**              |
| **Held-Out (28)** | End-to-End Correct            |     57.1% (16/28)     |   53.6% (15/28)   |            **75.0% (21/28)***            |

*\*Note:* All runs recorded **100.0%** citation validity and **0** hallucinated commits. During the `2026-12-08` `heldout` run, 4 scenarios (`H13`, `H20`, `H21`, `H22`) returned `INSUFFICIENT_EVIDENCE` after exceeding Ollama's 600s per-call socket timeout on local CPU/iGPU.

---

## 5. Verification, Tests & Optional UI

### Run Unit & Integration Tests

```powershell
python -m pytest tests/
```

### Verify Deterministic Benchmark Reproduction

```powershell
pipelineguard eval --reproduce
# Or run a specific benchmark split/mode:
pipelineguard eval --split heldout --mode baselines
pipelineguard eval --split heldout --mode agent --model qwen2.5:7b
pipelineguard eval --split heldout --mode ablations --ablation all
```

### Launch Optional Streamlit Trace & Benchmark Explorer

```powershell
pipelineguard ui
```

---

## 6. Hardware & Scope Notes

- **Evaluated Local Runtime:** Windows 11, 16 GB RAM, Intel integrated GPU (~2 GB shared VRAM), Ollama `qwen2.5:7b` (digest `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`).
- **Real-Repo Requirements:** Target repositories need Git history plus either structured JSONL request logs matching the schema in Section 2 (with optional `.pipelineguard.yaml` for monorepo/multi-service path mapping) or pytest/Python traceback output (`--traceback`).
- **Local Model Latency:** On CPU/integrated GPU, 7B local inference takes ~1–4+ minutes depending on tool-call count; pass `--provider groq` (with `GROQ_API_KEY`) for faster remote inference.
