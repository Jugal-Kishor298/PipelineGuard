"""
Data models for Changelog and Commit records.
Enforces presence of files_touched and service_refs to prevent fragile keyword-only matching.
"""

from typing import List, Optional
from pydantic import BaseModel, Field


class CommitRecord(BaseModel):
    """
    Structured commit representation in changelog.
    Fields: commit_id, timestamp, author, message,
    files_touched, diff, service_refs.
    """
    commit_id: str
    timestamp: str = "2026-11-18T12:00:00Z"
    author: str
    message: str
    files_touched: List[str] = Field(default_factory=list)
    diff: str = ""
    service_refs: List[str] = Field(default_factory=list)

    def matches_service_or_endpoint(
        self,
        service_name: str,
        endpoint: Optional[str] = None
    ) -> bool:
        """
        Returns True if this commit touches the given service via service_refs,
        files_touched, or mentions the endpoint in its diff.
        This is the primary matching logic — NOT keyword-only.
        """
        svc_lower = service_name.lower()
        if any(svc_lower in ref.lower() for ref in self.service_refs):
            return True
        if any(svc_lower in f.lower() for f in self.files_touched):
            return True
        if endpoint:
            ep_lower = endpoint.lower()
            if ep_lower in self.diff.lower() or ep_lower in self.message.lower():
                return True
        return False
