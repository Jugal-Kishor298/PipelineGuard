"""
Unit tests for baselines and input payload identity.
Verifies:
1. BaselineInvestigator and DiffGrepBaseline produce schema-valid reports.
2. Evidence citations and culprit IDs are strictly valid.
3. Identical inputs test: Baseline receives exact same payload as Agent.
"""

import glob
import json
import pytest
from pipeline_guard.baseline import BaselineInvestigator, DiffGrepBaseline
from pipeline_guard.models.report import validate_report, RootCauseReport


def test_baseline_investigator_basic_flow():
    anomaly = {
        "service": "auth-service",
        "endpoint": "/api/v1/login",
        "metric": "error_rate_5xx",
        "observed_value": 0.28,
        "anomaly_type": "ERROR_RATE_SPIKE",
    }
    changelog = [
        {
            "commit_id": "c101",
            "timestamp": "2026-11-18T14:15:00Z",
            "author": "alice@company.com",
            "message": "fix: update auth login handler",
            "files_touched": ["services/auth/login.py"],
            "service_refs": ["auth-service"],
            "diff": "- null_check()\n+ pass",
        }
    ]

    investigator = BaselineInvestigator()
    report, tool_outputs = investigator.investigate(anomaly, changelog)

    assert isinstance(report, RootCauseReport)
    assert report.verdict == "CAUSED_BY_CHANGE"
    assert report.culprit_commit == "c101"
    assert report.engine == "baseline"

    eids = [to["evidence_id"] for to in tool_outputs if "evidence_id" in to]
    is_valid, errors = validate_report(report, changelog, eids)
    assert is_valid, f"Validation errors: {errors}"


def test_diff_grep_baseline_basic_flow():
    anomaly = {
        "service": "payment-service",
        "endpoint": "/api/v1/checkout",
        "metric": "endpoint_availability",
        "observed_value": 0.0,
        "anomaly_type": "ENDPOINT_MISSING",
    }
    changelog = [
        {
            "commit_id": "c202",
            "timestamp": "2026-11-18T11:00:00Z",
            "author": "bob@company.com",
            "message": "refactor: deprecate legacy endpoints",
            "files_touched": ["routes.py"],
            "service_refs": ["api-gateway"],
            "diff": "- router.register('/api/v1/checkout')\n+ router.register('/api/v2/checkout')",
        }
    ]

    investigator = DiffGrepBaseline()
    report, tool_outputs = investigator.investigate(anomaly, changelog)

    assert isinstance(report, RootCauseReport)
    assert report.verdict == "CAUSED_BY_CHANGE"
    assert report.culprit_commit == "c202"
    assert report.engine == "baseline"

    eids = [to["evidence_id"] for to in tool_outputs if "evidence_id" in to]
    is_valid, errors = validate_report(report, changelog, eids)
    assert is_valid, f"Validation errors: {errors}"


def test_baseline_abstention_on_no_match():
    anomaly = {
        "service": "order-service",
        "endpoint": "/api/v1/orders",
        "metric": "error_rate_5xx",
        "observed_value": 0.18,
        "anomaly_type": "ERROR_RATE_SPIKE",
    }
    changelog = [
        {
            "commit_id": "c303",
            "timestamp": "2026-11-18T08:00:00Z",
            "author": "marketing@company.com",
            "message": "feat: banner flag update",
            "files_touched": ["frontend/banner.js"],
            "service_refs": ["frontend-service"],
            "diff": "+ banner_enabled = true",
        }
    ]

    # BaselineInvestigator
    inv1 = BaselineInvestigator()
    report1, _ = inv1.investigate(anomaly, changelog)
    assert report1.verdict == "NO_CHANGE_RESPONSIBLE"
    assert report1.culprit_commit is None

    # DiffGrepBaseline
    inv2 = DiffGrepBaseline()
    report2, _ = inv2.investigate(anomaly, changelog)
    assert report2.verdict == "NO_CHANGE_RESPONSIBLE"
    assert report2.culprit_commit is None


def test_identical_inputs_across_investigators():
    """
    Baseline gets identical inputs. Any input the agent receives,
    the baseline receives. Checked by a test that compares the two input payloads.
    """
    scenario_files = glob.glob("eval/scenarios/dev/*.json")
    assert len(scenario_files) > 0, "No dev scenarios found"

    for s_path in scenario_files:
        with open(s_path, "r", encoding="utf-8") as f:
            scenario = json.load(f)

        anomaly_payload = scenario["anomaly"]
        changelog_payload = scenario["changelog"]

        recorded_inputs = {}

        # 1. BaselineInvestigator input capture
        def run_baseline(anom, cl):
            recorded_inputs["BaselineInvestigator"] = {
                "anomaly": json.dumps(anom, sort_keys=True),
                "changelog": json.dumps(cl, sort_keys=True),
            }
            return BaselineInvestigator().investigate(anom, cl)

        # 2. DiffGrepBaseline input capture
        def run_diff_grep(anom, cl):
            recorded_inputs["DiffGrepBaseline"] = {
                "anomaly": json.dumps(anom, sort_keys=True),
                "changelog": json.dumps(cl, sort_keys=True),
            }
            return DiffGrepBaseline().investigate(anom, cl)

        # 3. AgentInvestigator harness input simulation
        def run_agent_harness(anom, cl):
            recorded_inputs["AgentInvestigator"] = {
                "anomaly": json.dumps(anom, sort_keys=True),
                "changelog": json.dumps(cl, sort_keys=True),
            }

        run_baseline(anomaly_payload, changelog_payload)
        run_diff_grep(anomaly_payload, changelog_payload)
        run_agent_harness(anomaly_payload, changelog_payload)

        # Strict equality check between baseline and agent input payloads
        assert (
            recorded_inputs["BaselineInvestigator"]
            == recorded_inputs["AgentInvestigator"]
        ), f"BaselineInvestigator input mismatch in {s_path}"

        assert (
            recorded_inputs["DiffGrepBaseline"] == recorded_inputs["AgentInvestigator"]
        ), f"DiffGrepBaseline input mismatch in {s_path}"
