"""
Unit tests for PipelineGuard evaluation metrics module.
Verifies that scoring computes evaluation metrics from stored trace files without LLM calls.
"""

import json
import pytest
from pipeline_guard.eval.metrics import score_trace_records, EvaluationMetrics


def test_score_trace_records_reproducibility():
    """Verify metrics calculation is deterministic and accurate from fixed trace file."""
    fixed_trace_records = [
        {
            "scenario_id": "S01",
            "expected": {"verdict": "CAUSED_BY_CHANGE", "culprit_commit": "c101"},
            "report": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": "c101",
                "mechanism": "Broken CASE logic in stg_orders",
                "evidence_ids": ["EVID_01"],
                "remediation": "Revert commit c101",
                "confidence": 0.9,
                "engine": "ollama",
                "model": "qwen2.5:7b",
                "model_digest": "845dbda0ea48",
                "seed": 42,
                "temperature": 0.0,
                "tool_calls": 2,
            },
            "changelog": [{"commit_id": "c101", "message": "update stg_orders"}],
            "tool_outputs": [
                {"evidence_id": "EVID_01", "result": "30-day null rate 0.02"}
            ],
        },
        {
            "scenario_id": "S02",
            "expected": {"verdict": "NO_CHANGE_RESPONSIBLE", "culprit_commit": None},
            "report": {
                "verdict": "NO_CHANGE_RESPONSIBLE",
                "culprit_commit": None,
                "mechanism": "Normal Black Friday promo volume shift",
                "evidence_ids": ["EVID_02"],
                "remediation": None,
                "confidence": 0.8,
                "engine": "ollama",
                "model": "qwen2.5:7b",
                "model_digest": "845dbda0ea48",
                "seed": 42,
                "temperature": 0.0,
                "tool_calls": 1,
            },
            "changelog": [{"commit_id": "c202", "message": "promo config"}],
            "tool_outputs": [
                {
                    "evidence_id": "EVID_02",
                    "result": "Volume spike within expected bounds",
                }
            ],
        },
    ]

    metrics_run1 = score_trace_records(fixed_trace_records)
    metrics_run2 = score_trace_records(fixed_trace_records)

    # 1. Reproducibility test
    assert metrics_run1 == metrics_run2, (
        "Scoring module must be 100% deterministic on fixed traces"
    )

    # 2. Metric accuracy verification
    assert metrics_run1.total_scenarios == 2
    assert metrics_run1.verdict_accuracy == 1.0
    assert metrics_run1.culprit_accuracy == 1.0
    assert metrics_run1.false_cause_rate == 0.0
    assert metrics_run1.citation_validity_rate == 1.0
    assert metrics_run1.hallucinated_commit_count == 0


def test_score_hallucinated_commit_and_citation_failure():
    """Verify handling of hallucinated commit IDs and missing evidence citations."""
    bad_trace = [
        {
            "scenario_id": "S03",
            "expected": {"verdict": "CAUSED_BY_CHANGE", "culprit_commit": "c101"},
            "report": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": "c999_fake",  # Hallucinated!
                "mechanism": "Imaginary commit diff",
                "evidence_ids": ["EVID_MISSING"],  # Citation failure!
                "remediation": "None",
                "confidence": 0.5,
                "engine": "ollama",
                "model": "qwen2.5:7b",
                "model_digest": "845dbda0ea48",
                "seed": 42,
                "temperature": 0.0,
                "tool_calls": 1,
            },
            "changelog": [{"commit_id": "c101", "message": "real commit"}],
            "tool_outputs": [{"evidence_id": "EVID_REAL", "result": "some data"}],
        }
    ]

    metrics = score_trace_records(bad_trace)
    assert metrics.verdict_accuracy == 1.0  # verdict matched CAUSED_BY_CHANGE
    assert metrics.culprit_accuracy == 0.0  # culprit was c999_fake, expected c101
    assert metrics.hallucinated_commit_count == 1
    assert metrics.citation_validity_rate == 0.0
