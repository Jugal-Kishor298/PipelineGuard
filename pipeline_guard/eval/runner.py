"""
Evaluation runner for PipelineGuard.
Executes investigators over scenario sets, records raw JSONL traces,
and derives reproducible scores without re-running models.
"""

import os
import glob
import json
from datetime import datetime
from typing import Dict, Any, List, Tuple
from pipeline_guard.baseline.base import BaseInvestigator
from pipeline_guard.eval.metrics import score_trace_records, EvaluationMetrics


def load_scenarios(scenarios_dir: str) -> List[Dict[str, Any]]:
    """
    Loads and sorts all scenario JSON files in scenarios_dir.
    """
    files = [
        f
        for f in sorted(glob.glob(os.path.join(scenarios_dir, "*.json")))
        if not os.path.basename(f).startswith("manifest")
    ]
    scenarios = []
    for fp in files:
        with open(fp, "r", encoding="utf-8") as f:
            scenarios.append(json.load(f))
    return scenarios


def run_evaluation(
    investigator: BaseInvestigator,
    investigator_name: str,
    scenarios_dir: str = "eval/scenarios/dev",
    runs_base_dir: str = "eval/runs",
    split_name: str = "dev",
) -> Tuple[str, EvaluationMetrics, Dict[str, EvaluationMetrics]]:
    """
    Runs an investigator across all scenarios in scenarios_dir.
    Writes traces.jsonl, scores.json, and summary.md under eval/runs/<run_id>.
    Returns (run_dir, overall_metrics, category_metrics_dict).
    """
    scenarios = load_scenarios(scenarios_dir)
    if not scenarios:
        raise ValueError(f"No scenario files found in {scenarios_dir}")

    timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_id = f"{timestamp_str}_{investigator_name}_{split_name}"
    run_dir = os.path.join(runs_base_dir, run_id)
    os.makedirs(run_dir, exist_ok=True)

    trace_records: List[Dict[str, Any]] = []

    print(f"\n=======================================================")
    print(
        f"Running Benchmark: {investigator_name} on {split_name} ({len(scenarios)} scenarios)"
    )
    print(f"Run directory: {run_dir}")
    print(f"=======================================================")

    for idx, sc in enumerate(scenarios, start=1):
        s_id = sc["scenario_id"]
        category = sc.get("category", "unknown")
        anomaly = sc["anomaly"]
        changelog = sc.get("changelog", [])
        expected = sc.get("expected", {})

        # Execute investigation
        report, tool_outputs = investigator.investigate(anomaly, changelog)

        trace_entry = {
            "scenario_id": s_id,
            "category": category,
            "split": split_name,
            "anomaly": anomaly,
            "changelog": changelog,
            "expected": expected,
            "report": report.model_dump(),
            "tool_outputs": tool_outputs,
            "timestamp": datetime.now().isoformat(),
        }
        trace_records.append(trace_entry)

        status_sym = "[PASS]" if report.verdict == expected.get("verdict") else "[FAIL]"
        print(
            f"[{idx:02d}/{len(scenarios):02d}] {status_sym} {s_id:<32} Pred: {report.verdict:<22} Exp: {expected.get('verdict')}"
        )

    # Write traces.jsonl
    traces_path = os.path.join(run_dir, "traces.jsonl")
    with open(traces_path, "w", encoding="utf-8") as f:
        for t in trace_records:
            f.write(json.dumps(t) + "\n")

    # Score overall
    overall_metrics = score_trace_records(trace_records)

    # Score per category
    categories = sorted(list({t["category"] for t in trace_records}))
    category_metrics: Dict[str, EvaluationMetrics] = {}
    for cat in categories:
        cat_traces = [t for t in trace_records if t["category"] == cat]
        category_metrics[cat] = score_trace_records(cat_traces)

    # Save scores.json
    scores_data = {
        "run_id": run_id,
        "investigator": investigator_name,
        "split": split_name,
        "timestamp": timestamp_str,
        "overall": overall_metrics.to_dict(),
        "by_category": {cat: m.to_dict() for cat, m in category_metrics.items()},
    }
    scores_path = os.path.join(run_dir, "scores.json")
    with open(scores_path, "w", encoding="utf-8") as f:
        json.dump(scores_data, f, indent=2)

    # Save summary.md
    summary_path = os.path.join(run_dir, "summary.md")
    with open(summary_path, "w", encoding="utf-8") as f:
        f.write(f"# Benchmark Run: {investigator_name}\n\n")
        f.write(f"- **Split:** {split_name}\n")
        f.write(f"- **Total Scenarios:** {overall_metrics.total_scenarios}\n")
        f.write(f"- **Verdict Accuracy:** {overall_metrics.verdict_accuracy:.2%}\n")
        f.write(f"- **Culprit Accuracy:** {overall_metrics.culprit_accuracy:.2%}\n")
        f.write(f"- **False-Cause Rate:** {overall_metrics.false_cause_rate:.2%}\n")
        f.write(
            f"- **Citation Validity:** {overall_metrics.citation_validity_rate:.2%}\n"
        )
        f.write(
            f"- **Hallucinated Commits:** {overall_metrics.hallucinated_commit_count}\n\n"
        )
        f.write("## Category Breakdown\n\n")
        f.write(
            "| Category | Scenarios | Verdict Acc | Culprit Acc | False-Cause Rate |\n"
        )
        f.write("|---|---|---|---|---|\n")
        for cat, m in category_metrics.items():
            f.write(
                f"| {cat} | {m.total_scenarios} | {m.verdict_accuracy:.1%} | "
                f"{m.culprit_accuracy:.1%} | {m.false_cause_rate:.1%} |\n"
            )

    print(f"\n--- Benchmark Summary ({investigator_name}) ---")
    print(f"Verdict Accuracy:    {overall_metrics.verdict_accuracy:.2%}")
    print(f"Culprit Accuracy:    {overall_metrics.culprit_accuracy:.2%}")
    print(f"False-Cause Rate:    {overall_metrics.false_cause_rate:.2%}")
    print(f"Citation Validity:   {overall_metrics.citation_validity_rate:.2%}")
    print(f"Hallucinated Commits: {overall_metrics.hallucinated_commit_count}")

    return run_dir, overall_metrics, category_metrics
