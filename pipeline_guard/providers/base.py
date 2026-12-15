"""
Abstract provider interfaces for PipelineGuard.
Decouples investigation tools from synthetic vs. real-repository data sources.
"""

from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from pipeline_guard.models.commit import CommitRecord


def parse_iso_timestamp(raw: str) -> datetime:
    """Parse an ISO-8601 timestamp string into a UTC-aware datetime."""
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def is_before_since(commit_timestamp: str, since: str) -> bool:
    """Compare commit timestamp against a `since` filter using UTC datetimes when valid ISO."""
    try:
        return parse_iso_timestamp(commit_timestamp) < parse_iso_timestamp(since)
    except ValueError:
        return commit_timestamp < since


def match_commit_id(commits: List[CommitRecord], commit_id: str) -> Optional[CommitRecord]:
    """Match an exact commit ID or an unambiguous >=4-char prefix (never empty/1-char)."""
    target = (commit_id or "").strip().lower()
    if not target:
        return None
    for commit in commits:
        if commit.commit_id.lower() == target:
            return commit
    if len(target) < 4:
        return None
    for commit in commits:
        if commit.commit_id.lower().startswith(target):
            return commit
    return None


class ChangelogProvider(ABC):
    """Source of commit metadata and diffs for changelog investigation tools."""

    @abstractmethod
    def list_commits(self) -> List[CommitRecord]:
        """Return recent commits ordered newest-first when possible."""

    @abstractmethod
    def search_commits(
        self,
        query: Optional[str] = None,
        service_ref: Optional[str] = None,
        since: Optional[str] = None,
    ) -> List[CommitRecord]:
        """Filter commits by keyword, service/path reference, and ISO timestamp."""

    @abstractmethod
    def get_commit(self, commit_id: str) -> Optional[CommitRecord]:
        """Retrieve a full commit record (including full diff) by exact or prefix ID."""


class TelemetryProvider(ABC):
    """Source of baseline metrics, failing request samples, and dependency health."""

    @abstractmethod
    def get_historical_error_rate(self, service: str, endpoint: str) -> Dict[str, Any]:
        """Return baseline error rate stats (mean, std, p99) for a service endpoint."""

    @abstractmethod
    def get_latency_history(self, service: str, endpoint: str) -> Dict[str, Any]:
        """Return baseline latency percentiles (p50, p95, p99) for a service endpoint."""

    @abstractmethod
    def get_baseline_stats(self, service: str) -> Dict[str, Any]:
        """Return baseline vs. observed RPS, SLO availability, burn rate, and surge flag."""

    @abstractmethod
    def inspect_endpoint_changes(
        self,
        service: str,
        current_endpoints: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Compare active endpoints against baseline inventory to detect removals/additions."""

    @abstractmethod
    def inspect_anomalous_requests(
        self,
        service: str,
        condition: Optional[str] = None,
        limit: int = 5,
    ) -> Dict[str, Any]:
        """Return sampled failing or anomalous requests matching the filter condition."""

    @abstractmethod
    def check_dependency_health(
        self,
        upstream: str,
        downstream: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Audit availability, error rate, and latency for an upstream dependency."""

    def detect_anomalies(
        self,
        service: Optional[str] = None,
        endpoint: Optional[str] = None,
        symptom: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Detect candidate anomalies from telemetry data (empty for mock-only providers)."""
        return []
