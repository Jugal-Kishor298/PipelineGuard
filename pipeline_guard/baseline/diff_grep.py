"""
DiffGrepBaseline.
Deterministic baseline that greps full diff text across all commits
for the anomalous service name or endpoint string.
Prevents a strawman comparison against naive keyword matching.
No LLM calls.
"""

from typing import Dict, Any, List, Tuple, Optional
from pipeline_guard.baseline.base import BaseInvestigator
from pipeline_guard.models.report import RootCauseReport
from pipeline_guard.models.commit import CommitRecord
from pipeline_guard.tools.changelog import GetCommitTool
from pipeline_guard.tools.base import ToolContext, generate_evidence_id


class DiffGrepBaseline(BaseInvestigator):
    """
    DiffGrep baseline. Greps full git diff content for the endpoint string
    and/or service identifier, selecting the most recent matching commit.
    """
    def __init__(self):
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

        matched_commits: List[Tuple[CommitRecord, str]] = []

        # Sort changelog by timestamp descending first
        sorted_raw = sorted(changelog, key=lambda c: c.get("timestamp", ""), reverse=True)

        for raw in sorted_raw:
            commit = CommitRecord(**raw)
            diff_text = commit.diff.lower()

            matched_reason = None
            if endpoint and endpoint.lower() in diff_text:
                matched_reason = f"endpoint '{endpoint}' found in diff"
            elif service and service.lower() in diff_text:
                matched_reason = f"service '{service}' found in diff"
            elif service:
                # Check base service name (e.g. 'auth' from 'auth-service')
                base_name = service.lower().replace("-service", "")
                if base_name in diff_text or any(base_name in f.lower() for f in commit.files_touched):
                    matched_reason = f"base service '{base_name}' matched in diff/files"

            if matched_reason:
                matched_commits.append((commit, matched_reason))

        if matched_commits:
            top_commit, reason = matched_commits[0]
            cid = top_commit.commit_id

            # Call get_commit to log evidence
            commit_res = self.get_commit_tool.run(context=ctx, commit_id=cid)
            tool_outputs.append(commit_res)

            # Record diff grep summary evidence
            grep_evidence = {
                "tool": "diff_grep",
                "service": service,
                "endpoint": endpoint,
                "culprit_commit": cid,
                "reason": reason
            }
            grep_eid = generate_evidence_id("diff_grep", grep_evidence)
            grep_evidence["evidence_id"] = grep_eid
            tool_outputs.append(grep_evidence)

            evidence_ids = [to["evidence_id"] for to in tool_outputs if "evidence_id" in to]

            report = RootCauseReport(
                verdict="CAUSED_BY_CHANGE",
                culprit_commit=cid,
                mechanism=f"Diff-grep matched commit {cid}: {reason}.",
                evidence_ids=evidence_ids,
                remediation=f"Inspect diff for commit {cid} touching {top_commit.files_touched}.",
                confidence=0.7,
                engine="baseline",
                model="diff_grep",
                model_digest=None,
                seed=0,
                temperature=0.0,
                tool_calls=len(tool_outputs)
            )
        else:
            evidence_ids = []
            report = RootCauseReport(
                verdict="NO_CHANGE_RESPONSIBLE",
                culprit_commit=None,
                mechanism=f"Diff-grep found no occurrences of service '{service}' or endpoint '{endpoint}' in any changelog diff.",
                evidence_ids=evidence_ids,
                remediation="Incident is likely caused by traffic load, network saturation, or external cloud dependencies.",
                confidence=0.5,
                engine="baseline",
                model="diff_grep",
                model_digest=None,
                seed=0,
                temperature=0.0,
                tool_calls=0
            )

        return report, tool_outputs
