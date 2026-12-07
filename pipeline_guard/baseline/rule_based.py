"""
BaselineInvestigator.
Deterministic rule-based baseline that matches anomalous service and endpoint
against files_touched and service_refs, ranks by recency, and returns a verdict.
No LLM calls.
"""

from typing import Dict, Any, List, Tuple, Optional
from datetime import datetime
from pipeline_guard.baseline.base import BaseInvestigator
from pipeline_guard.models.report import RootCauseReport
from pipeline_guard.models.commit import CommitRecord
from pipeline_guard.tools.changelog import SearchChangelogTool, GetCommitTool
from pipeline_guard.tools.base import ToolContext


class BaselineInvestigator(BaseInvestigator):
    """
    Deterministic rule-based baseline.
    Matches service and endpoint against files_touched and service_refs,
    takes the most recent match, and returns CAUSED_BY_CHANGE.
    If no match, returns NO_CHANGE_RESPONSIBLE.
    """
    def __init__(self):
        self.search_tool = SearchChangelogTool()
        self.get_commit_tool = GetCommitTool()

    def investigate(
        self,
        anomaly: Dict[str, Any],
        changelog: List[Dict[str, Any]]
    ) -> Tuple[RootCauseReport, List[Dict[str, Any]]]:
        tool_outputs: List[Dict[str, Any]] = []
        ctx = ToolContext(anomaly=anomaly, changelog=changelog)

        service = anomaly.get("service", "")
        endpoint = anomaly.get("endpoint")

        # Execute changelog search tool matching service_refs and files
        search_res = self.search_tool.run(context=ctx, service_ref=service)
        tool_outputs.append(search_res)

        matched_commits = search_res.get("commits", [])

        if not matched_commits and endpoint:
            # Fallback search if endpoint mentioned in diff/query
            search_res_ep = self.search_tool.run(context=ctx, query=endpoint)
            tool_outputs.append(search_res_ep)
            matched_commits = search_res_ep.get("commits", [])

        if matched_commits:
            # Sort by timestamp descending (most recent first)
            sorted_commits = sorted(
                matched_commits,
                key=lambda c: c.get("timestamp", ""),
                reverse=True
            )
            top_commit = sorted_commits[0]
            cid = top_commit.get("commit_id")

            # Retrieve commit details for evidence
            commit_res = self.get_commit_tool.run(context=ctx, commit_id=cid)
            tool_outputs.append(commit_res)

            evidence_ids = [to["evidence_id"] for to in tool_outputs if "evidence_id" in to]

            report = RootCauseReport(
                verdict="CAUSED_BY_CHANGE",
                culprit_commit=cid,
                mechanism=f"Commit {cid} touched service '{service}' or related files in {top_commit.get('files_touched', [])}.",
                evidence_ids=evidence_ids,
                remediation=f"Review and revert commit {cid} or patch {top_commit.get('files_touched', ['service'])}.",
                confidence=0.6,
                engine="baseline",
                model="rule_based",
                model_digest=None,
                seed=0,
                temperature=0.0,
                tool_calls=len(tool_outputs)
            )
        else:
            evidence_ids = [to["evidence_id"] for to in tool_outputs if "evidence_id" in to]
            report = RootCauseReport(
                verdict="NO_CHANGE_RESPONSIBLE",
                culprit_commit=None,
                mechanism=f"No commits in changelog touched service '{service}' or endpoint '{endpoint}'.",
                evidence_ids=evidence_ids,
                remediation="Investigate external infrastructure, upstream third-party APIs, or traffic surges.",
                confidence=0.5,
                engine="baseline",
                model="rule_based",
                model_digest=None,
                seed=0,
                temperature=0.0,
                tool_calls=len(tool_outputs)
            )

        return report, tool_outputs
