"""
Unified evaluation and ablation runner for PipelineGuard.

Replaces the standalone run_*.py and eval_ablations.py scripts with a single
CLI entry point under eval/.

Examples:
    python eval/run.py --split dev --mode baselines
    python eval/run.py --split heldout --mode baselines
    python eval/run.py --split dev --mode agent
    python eval/run.py --split heldout --mode agent
    python eval/run.py --split heldout --mode ablations
    python eval/run.py --split heldout --mode ablations --ablation 1
"""

import argparse
import json
import os
import sys
import time
from typing import Any, Dict, List, Optional

import numpy as np

# Ensure repository root is importable when invoked as `python eval/run.py`
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from pipeline_guard.agent import AgentInvestigator, OllamaClient
from pipeline_guard.baseline import BaselineInvestigator, DiffGrepBaseline
from pipeline_guard.eval.runner import run_evaluation
from pipeline_guard.models.report import RootCauseReport
from pipeline_guard.tools import (
    CheckDependencyHealthTool,
    GetBaselineStatsTool,
    GetCommitTool,
    GetHistoricalErrorRateTool,
    GetLatencyHistoryTool,
    InspectAnomalousRequestsTool,
    InspectEndpointChangesTool,
    SearchChangelogTool,
    ToolRegistry,
)


def create_ablation_1_registry() -> ToolRegistry:
    """Ablation 1: Agent without get_commit (diff access removed)."""
    reg = ToolRegistry()
    reg.register(GetHistoricalErrorRateTool())
    reg.register(GetLatencyHistoryTool())
    reg.register(GetBaselineStatsTool())
    reg.register(InspectEndpointChangesTool())
    reg.register(InspectAnomalousRequestsTool())
    reg.register(CheckDependencyHealthTool())
    reg.register(SearchChangelogTool())
    return reg


def create_ablation_2_registry() -> ToolRegistry:
    """Ablation 2: Agent without baseline statistics tools."""
    reg = ToolRegistry()
    reg.register(InspectEndpointChangesTool())
    reg.register(InspectAnomalousRequestsTool())
    reg.register(CheckDependencyHealthTool())
    reg.register(SearchChangelogTool())
    reg.register(GetCommitTool())
    return reg


def create_ablation_3_registry() -> ToolRegistry:
    """Ablation 3: Agent with no tools at all (empty registry)."""
    return ToolRegistry()


class ZeroShotNoToolsInvestigator:
    """Ablation 3: Agent with the same model but no tools at all."""

    def __init__(
        self, model_name: str = "qwen2.5:7b", temperature: float = 0.0, seed: int = 42
    ):
        self.model_name = model_name
        self.temperature = temperature
        self.seed = seed
        self.client = OllamaClient(model_name=model_name)

    def investigate(self, anomaly: Dict[str, Any], changelog: List[Dict[str, Any]]):
        prompt = (
            f"You are investigating an incident with NO tools available.\n"
            f"Anomaly: {json.dumps(anomaly, indent=2)}\n"
            f"Recent Commits: {json.dumps(changelog, indent=2)}\n\n"
            f"Output ONLY a valid JSON RootCauseReport: "
            f'{{"verdict": "CAUSED_BY_CHANGE" | "NO_CHANGE_RESPONSIBLE" | "INSUFFICIENT_EVIDENCE", '
            f'"culprit_commit": "commit_id" | null, "mechanism": "one sentence", "evidence_ids": [], '
            f'"remediation": null, "confidence": 0.5}}'
        )
        resp = self.client.chat(
            messages=[{"role": "user", "content": prompt}],
            tools=None,
            temperature=self.temperature,
            seed=self.seed,
        )
        try:
            clean = resp.content.strip()
            if "```json" in clean:
                clean = clean.split("```json")[1].split("```")[0].strip()
            elif "```" in clean:
                clean = clean.split("```")[1].split("```")[0].strip()
            data = json.loads(clean)
            culprit = data.get("culprit_commit")
            known_ids = {c.get("commit_id") for c in changelog}
            if data.get("verdict") == "CAUSED_BY_CHANGE" and culprit not in known_ids:
                data["verdict"] = "INSUFFICIENT_EVIDENCE"
                data["culprit_commit"] = None

            report = RootCauseReport(
                verdict=data.get("verdict", "INSUFFICIENT_EVIDENCE"),
                culprit_commit=data.get("culprit_commit"),
                mechanism=str(data.get("mechanism", "Zero-shot no-tool inference")),
                evidence_ids=[],
                remediation=None,
                confidence=float(data.get("confidence", 0.5)),
                engine="ollama",
                model=self.model_name,
                tool_calls=0,
            )
        except Exception as e:
            report = RootCauseReport(
                verdict="INSUFFICIENT_EVIDENCE",
                culprit_commit=None,
                mechanism=f"Zero-shot parse error: {e}",
                evidence_ids=[],
                remediation=None,
                confidence=0.0,
                engine="ollama",
                model=self.model_name,
                tool_calls=0,
            )
        return report, []


def compute_bootstrap_ci(
    agent_traces: List[Dict[str, Any]],
    baseline_traces: List[Dict[str, Any]],
    n_bootstraps: int = 1000,
    seed: int = 42,
) -> Dict[str, float]:
    """Computes 95% bootstrap confidence interval over scenarios for accuracy lift."""
    rng = np.random.default_rng(seed)
    n = len(agent_traces)
    if n == 0 or len(baseline_traces) != n:
        return {"lift_mean": 0.0, "ci_lower": 0.0, "ci_upper": 0.0}

    agent_correct = np.array(
        [
            1 if t["report"]["verdict"] == t["expected"].get("verdict") else 0
            for t in agent_traces
        ]
    )
    baseline_correct = np.array(
        [
            1 if t["report"]["verdict"] == t["expected"].get("verdict") else 0
            for t in baseline_traces
        ]
    )

    lifts = []
    for _ in range(n_bootstraps):
        idxs = rng.integers(0, n, size=n)
        lifts.append(np.mean(agent_correct[idxs]) - np.mean(baseline_correct[idxs]))

    return {
        "lift_mean": float(np.mean(lifts)),
        "ci_lower": float(np.percentile(lifts, 2.5)),
        "ci_upper": float(np.percentile(lifts, 97.5)),
    }


def run_baselines(split: str, scenarios_dir: str, runs_dir: str) -> None:
    """Run both deterministic baselines on the selected split."""
    print("=" * 75)
    print(f" PIPELINEGUARD: BASELINE BENCHMARK EVALUATION ({split.upper()})")
    print(" Evaluating Rule-Based Baseline and Diff-Grep Baseline")
    print("=" * 75)

    run_dir_rule, m_rule, _ = run_evaluation(
        investigator=BaselineInvestigator(),
        investigator_name="BaselineInvestigator_RuleBased",
        scenarios_dir=scenarios_dir,
        runs_base_dir=runs_dir,
        split_name=split,
    )
    run_dir_diff, m_diff, _ = run_evaluation(
        investigator=DiffGrepBaseline(),
        investigator_name="DiffGrepBaseline",
        scenarios_dir=scenarios_dir,
        runs_base_dir=runs_dir,
        split_name=split,
    )

    n = m_rule.total_scenarios
    print("\n" + "=" * 78)
    print(f"PUBLISHED BASELINE RESULTS ({split.upper()} SET - {n} SCENARIOS)")
    print("=" * 78)
    print(f"{'Metric':<28} | {'Baseline (Rule)':<20} | {'Diff-Grep Baseline':<20}")
    print("-" * 78)
    print(
        f"{'Verdict Accuracy':<28} | {m_rule.verdict_accuracy:>19.1%} | {m_diff.verdict_accuracy:>19.1%}"
    )
    print(
        f"{'Culprit Accuracy':<28} | {m_rule.culprit_accuracy:>19.1%} | {m_diff.culprit_accuracy:>19.1%}"
    )
    print(
        f"{'False-Cause Rate':<28} | {m_rule.false_cause_rate:>19.1%} | {m_diff.false_cause_rate:>19.1%}"
    )
    print(
        f"{'Citation Validity':<28} | {m_rule.citation_validity_rate:>19.1%} | {m_diff.citation_validity_rate:>19.1%}"
    )
    print(
        f"{'Hallucinated Commits':<28} | {m_rule.hallucinated_commit_count:>20} | {m_diff.hallucinated_commit_count:>20}"
    )
    print("=" * 78)
    print(f"Rule Baseline Run Dir:      {run_dir_rule}")
    print(f"Diff-Grep Baseline Run Dir: {run_dir_diff}")
    print("=" * 78)


def run_agent(
    split: str,
    scenarios_dir: str,
    runs_dir: str,
    model: str,
    max_tool_calls: int,
    temperature: float,
    seed: int,
) -> None:
    """Run AgentInvestigator on the selected split."""
    print("=" * 78)
    print(f" PIPELINEGUARD: AGENT BENCHMARK EVALUATION ({split.upper()})")
    print(f" Evaluating AgentInvestigator ({model}, temp={temperature})")
    print("=" * 78)

    client = OllamaClient(model_name=model)
    print(f"Model: {client.model_name}")
    print(f"Digest: {client.digest}")

    agent = AgentInvestigator(
        llm_client=client,
        max_tool_calls=max_tool_calls,
        temperature=temperature,
        seed=seed,
    )
    investigator_name = f"AgentInvestigator_{model.replace(':', '_')}"

    start_time = time.time()
    run_dir, metrics, _ = run_evaluation(
        investigator=agent,
        investigator_name=investigator_name,
        scenarios_dir=scenarios_dir,
        runs_base_dir=runs_dir,
        split_name=split,
    )
    total_time = round(time.time() - start_time, 2)
    n = metrics.total_scenarios

    print("\n" + "=" * 78)
    print(f"PUBLISHED AGENT RESULTS ({split.upper()} SET - {n} SCENARIOS)")
    print("=" * 78)
    print(
        f"Total Time:           {total_time}s (Avg {total_time / max(n, 1):.1f}s/scenario)"
    )
    print(f"Verdict Accuracy:     {metrics.verdict_accuracy:.1%}")
    print(f"Culprit Accuracy:     {metrics.culprit_accuracy:.1%}")
    print(f"False-Cause Rate:     {metrics.false_cause_rate:.1%}")
    print(f"Citation Validity:    {metrics.citation_validity_rate:.1%}")
    print(f"Hallucinated Commits: {metrics.hallucinated_commit_count}")
    print("=" * 78)
    print(f"Run Directory:        {run_dir}")
    print("=" * 78)


def run_ablations(
    split: str,
    scenarios_dir: str,
    runs_dir: str,
    model: str,
    max_tool_calls: int,
    temperature: float,
    seed: int,
    ablation: str,
) -> None:
    """Run formal ablation studies (1: no diff, 2: no baseline stats, 3: no tools)."""
    selected = ["1", "2", "3"] if ablation == "all" else [ablation]

    if "1" in selected:
        print("\n=======================================================")
        print("Running Ablation 1: Agent without get_commit (No Diff)")
        print("=======================================================")
        agent1 = AgentInvestigator(
            llm_client=OllamaClient(model_name=model),
            tool_registry=create_ablation_1_registry(),
            max_tool_calls=max_tool_calls,
            temperature=temperature,
            seed=seed,
        )
        run_evaluation(
            investigator=agent1,
            investigator_name="Ablation1_NoDiff",
            scenarios_dir=scenarios_dir,
            runs_base_dir=runs_dir,
            split_name=split,
        )

    if "2" in selected:
        print("\n=======================================================")
        print("Running Ablation 2: Agent without Baseline Stats Tools")
        print("=======================================================")
        agent2 = AgentInvestigator(
            llm_client=OllamaClient(model_name=model),
            tool_registry=create_ablation_2_registry(),
            max_tool_calls=max_tool_calls,
            temperature=temperature,
            seed=seed,
        )
        run_evaluation(
            investigator=agent2,
            investigator_name="Ablation2_NoBaselineStats",
            scenarios_dir=scenarios_dir,
            runs_base_dir=runs_dir,
            split_name=split,
        )

    if "3" in selected:
        print("\n=======================================================")
        print("Running Ablation 3: Zero-Shot Agent with No Tools At All")
        print("=======================================================")
        inv3 = ZeroShotNoToolsInvestigator(
            model_name=model, temperature=temperature, seed=seed
        )
        run_evaluation(
            investigator=inv3,
            investigator_name="Ablation3_NoTools",
            scenarios_dir=scenarios_dir,
            runs_base_dir=runs_dir,
            split_name=split,
        )


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="PipelineGuard unified evaluation runner."
    )
    parser.add_argument(
        "--split",
        choices=["dev", "heldout"],
        default="dev",
        help="Scenario split to evaluate (default: dev).",
    )
    parser.add_argument(
        "--mode",
        choices=["agent", "baselines", "ablations"],
        required=True,
        help="Evaluation mode: agent, baselines, or ablations.",
    )
    parser.add_argument(
        "--ablation",
        choices=["1", "2", "3", "all"],
        default="all",
        help="Which ablation to run when --mode ablations (default: all).",
    )
    parser.add_argument(
        "--scenarios-dir",
        default=None,
        help="Optional override for scenarios directory (default: eval/scenarios/<split>).",
    )
    parser.add_argument(
        "--runs-dir",
        default="eval/runs",
        help="Directory to write run outputs (default: eval/runs).",
    )
    parser.add_argument(
        "--model",
        default="qwen2.5:7b",
        help="Ollama model name for agent/ablations (default: qwen2.5:7b).",
    )
    parser.add_argument(
        "--max-tool-calls",
        type=int,
        default=4,
        help="Maximum tool calls per scenario (default: 4).",
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=0.0,
        help="Sampling temperature (default: 0.0).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for LLM inference (default: 42).",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> None:
    args = parse_args(argv)
    scenarios_dir = args.scenarios_dir or os.path.join("eval", "scenarios", args.split)

    if args.mode == "baselines":
        run_baselines(args.split, scenarios_dir, args.runs_dir)
    elif args.mode == "agent":
        run_agent(
            split=args.split,
            scenarios_dir=scenarios_dir,
            runs_dir=args.runs_dir,
            model=args.model,
            max_tool_calls=args.max_tool_calls,
            temperature=args.temperature,
            seed=args.seed,
        )
    elif args.mode == "ablations":
        run_ablations(
            split=args.split,
            scenarios_dir=scenarios_dir,
            runs_dir=args.runs_dir,
            model=args.model,
            max_tool_calls=args.max_tool_calls,
            temperature=args.temperature,
            seed=args.seed,
            ablation=args.ablation,
        )


if __name__ == "__main__":
    main()
