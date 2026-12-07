"""
Changelog tools for PipelineGuard.
Delegates commit search and diff inspection to `context.changelog_provider`.
"""

from typing import Any, Dict, List, Optional
from pipeline_guard.tools.base import BaseTool, ToolContext, generate_evidence_id


class SearchChangelogTool(BaseTool):
    name = "search_changelog"
    description = (
        "Searches commit changelog by keyword, touched service, or files. "
        "Matches against service_refs, files_touched, messages, and diffs. "
        "Returns commit metadata and diff excerpts."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Optional specific filename or code symbol (e.g. 'billing.py'). Omit query to list all recent commits for a service; never pass '5xx' or 'error'.",
            },
            "service_ref": {
                "type": "string",
                "description": "Service name to filter commits touching it via service_refs or files_touched (e.g. 'auth-service', 'payment-service').",
            },
            "since": {
                "type": "string",
                "description": "Optional ISO timestamp filter. Omit unless you specifically need to filter out older commits.",
            },
        },
    }

    def run(
        self,
        context: ToolContext,
        query: Optional[str] = None,
        service_ref: Optional[str] = None,
        since: Optional[str] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        commits = context.changelog_provider.search_commits(
            query=query,
            service_ref=service_ref,
            since=since,
        )

        matched_commits: List[Dict[str, Any]] = []
        for commit in commits:
            diff_lines = commit.diff.splitlines()
            excerpt = "\n".join(diff_lines[:10])
            if len(diff_lines) > 10:
                excerpt += f"\n... [{len(diff_lines) - 10} more lines]"

            matched_commits.append({
                "commit_id": commit.commit_id,
                "timestamp": commit.timestamp,
                "author": commit.author,
                "message": commit.message,
                "files_touched": commit.files_touched,
                "service_refs": commit.service_refs,
                "diff_excerpt": excerpt,
            })

        evidence_payload = {
            "tool": self.name,
            "query": query,
            "service_ref": service_ref,
            "since": since,
            "match_count": len(matched_commits),
        }
        evidence_id = generate_evidence_id(self.name, evidence_payload)

        result = {
            "evidence_id": evidence_id,
            "query": query,
            "service_ref": service_ref,
            "since": since,
            "matched_count": len(matched_commits),
            "commits": matched_commits,
        }
        if not matched_commits and (query or since):
            result["hint"] = (
                f"No commits matched with query={query!r} / since={since!r}. "
                f"Retry search_changelog(service_ref={service_ref!r}) with query and since omitted."
            )
        return result


class GetCommitTool(BaseTool):
    name = "get_commit"
    description = (
        "Retrieves the full diff, metadata, files touched, and service references "
        "for a specific commit ID."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "commit_id": {
                "type": "string",
                "description": "The exact or prefix commit hash/ID returned by search_changelog.",
            }
        },
        "required": ["commit_id"],
    }

    def run(
        self,
        context: ToolContext,
        commit_id: str,
        **kwargs,
    ) -> Dict[str, Any]:
        found_commit = context.changelog_provider.get_commit(commit_id)

        evidence_payload = {"tool": self.name, "commit_id": commit_id, "found": bool(found_commit)}
        evidence_id = generate_evidence_id(self.name, evidence_payload)

        if not found_commit:
            return {
                "evidence_id": evidence_id,
                "found": False,
                "commit_id": commit_id,
                "message": f"Commit '{commit_id}' not found in changelog.",
            }

        return {
            "evidence_id": evidence_id,
            "found": True,
            "commit_id": found_commit.commit_id,
            "timestamp": found_commit.timestamp,
            "author": found_commit.author,
            "message": found_commit.message,
            "files_touched": found_commit.files_touched,
            "service_refs": found_commit.service_refs,
            "diff": found_commit.diff,
        }
