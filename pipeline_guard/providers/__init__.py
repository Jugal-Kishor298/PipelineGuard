"""
Provider implementations for PipelineGuard (changelog & telemetry sources).
"""

from pipeline_guard.providers.base import ChangelogProvider, TelemetryProvider
from pipeline_guard.providers.memory import (
    DEFAULT_SERVICE_PROFILES,
    InMemoryChangelogProvider,
    MockTelemetryProvider,
)
from pipeline_guard.providers.git_repo import GitRepoProvider
from pipeline_guard.providers.jsonl_logs import JsonlLogTelemetryProvider, LogEntry
from pipeline_guard.providers.traceback import (
    PytestTracebackTelemetryProvider,
    TracebackFailure,
    parse_pytest_traceback,
)

__all__ = [
    "ChangelogProvider",
    "TelemetryProvider",
    "DEFAULT_SERVICE_PROFILES",
    "InMemoryChangelogProvider",
    "MockTelemetryProvider",
    "GitRepoProvider",
    "JsonlLogTelemetryProvider",
    "LogEntry",
    "PytestTracebackTelemetryProvider",
    "TracebackFailure",
    "parse_pytest_traceback",
]
