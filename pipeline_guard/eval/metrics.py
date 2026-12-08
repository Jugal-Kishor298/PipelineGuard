"""
Scoring module for PipelineGuard evaluation.
Computes exact benchmark metrics purely from stored JSONL traces.
Does NOT call any LLM or model during scoring.
"""

from typing import Dict, Any, List
from dataclasses import dataclass, asdict
from pipeline_guard.models.report import validate_report, RootCauseReport


@dataclass
class EvaluationMetrics:
    total_scenarios: int
    verdict_accuracy: float
    culprit_accuracy: float
    false_cause_rate: float
    citation_validity_rate: float
    hallucinated_commit_count: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def score_trace_records(trace_records: List[Dict[str, Any]]) -> EvaluationMetrics:
    """
    Computes evaluation metrics over a list of trace records.
    Each trace record structure:
    {
      "scenario_id": str,
      "expected": {
        "verdict": str,
        "culprit_commit": str | None
      },
      "report": dict (matching RootCauseReport schema or raw dict),
      "changelog": list[dict],
      "tool_outputs": list[dict] (each containing "evidence_id")
    }
    """
    total = len(trace_records)
    if total == 0:
        return EvaluationMetrics(
            total_scenarios=0,
            verdict_accuracy=0.0,
            culprit_accuracy=0.0,
            false_cause_rate=0.0,
            citation_validity_rate=0.0,
            hallucinated_commit_count=0
        )

    correct_verdicts = 0
    causal_scenarios_count = 0
    correct_culprits = 0
    negative_scenarios_count = 0
    false_causes_count = 0
    valid_citation_reports_count = 0
    hallucinated_commits_count = 0

    for record in trace_records:
        expected = record.get("expected", {})
        exp_verdict = expected.get("verdict")
        exp_culprit = expected.get("culprit_commit")

        raw_report = record.get("report")
        changelog = record.get("changelog", [])
        tool_outputs = record.get("tool_outputs", [])

        if not raw_report:
            # Invalid or missing report counts as failed trace
            continue

        try:
            report = RootCauseReport(**raw_report) if isinstance(raw_report, dict) else raw_report
        except Exception:
            # Invalid schema report counts as failed
            continue

        # Extract evidence IDs from tool outputs
        valid_evidence_ids = []
        for to in tool_outputs:
            if isinstance(to, dict) and "evidence_id" in to:
                valid_evidence_ids.append(to["evidence_id"])

        # 1. Verdict Accuracy
        if report.verdict == exp_verdict:
            correct_verdicts += 1

        # 2. Culprit Accuracy (only scored when expected verdict is CAUSED_BY_CHANGE)
        if exp_verdict == "CAUSED_BY_CHANGE":
            causal_scenarios_count += 1
            if report.verdict == "CAUSED_BY_CHANGE" and report.culprit_commit == exp_culprit:
                correct_culprits += 1

        # 3. False-Cause Rate (verdict CAUSED_BY_CHANGE on NO_CHANGE_RESPONSIBLE scenario)
        if exp_verdict == "NO_CHANGE_RESPONSIBLE":
            negative_scenarios_count += 1
            if report.verdict == "CAUSED_BY_CHANGE":
                false_causes_count += 1

        # 4. Citation Validity & Hallucinated Commits
        is_valid, errors = validate_report(report, changelog, valid_evidence_ids)
        if is_valid:
            valid_citation_reports_count += 1

        # Count hallucinated commits
        known_commits = {c.get("commit_id") for c in changelog if "commit_id" in c}
        if report.verdict == "CAUSED_BY_CHANGE" and report.culprit_commit:
            if report.culprit_commit not in known_commits:
                hallucinated_commits_count += 1

    verdict_acc = round(correct_verdicts / total, 4)
    culprit_acc = round(correct_culprits / causal_scenarios_count, 4) if causal_scenarios_count > 0 else 0.0
    false_cause_rate = round(false_causes_count / negative_scenarios_count, 4) if negative_scenarios_count > 0 else 0.0
    citation_val_rate = round(valid_citation_reports_count / total, 4)

    return EvaluationMetrics(
        total_scenarios=total,
        verdict_accuracy=verdict_acc,
        culprit_accuracy=culprit_acc,
        false_cause_rate=false_cause_rate,
        citation_validity_rate=citation_val_rate,
        hallucinated_commit_count=hallucinated_commits_count
    )
