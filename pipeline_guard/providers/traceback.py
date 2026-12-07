"""
Pytest & Python Traceback TelemetryProvider for PipelineGuard.
Parses pytest failure output or raw Python tracebacks into structured failure
samples and anomaly descriptors for Git-based regression root-cause analysis.
"""

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any, Dict, List, Optional

from pipeline_guard.providers.base import TelemetryProvider


_PYTEST_SUMMARY_RE = re.compile(
    r"^(?:FAILED|ERROR)\s+(?P<node>[^\s]+)(?:\s+-\s+(?P<err>.+))?$"
)
_PYTEST_SECTION_RE = re.compile(r"^_{3,}\s+(?P<name>.+?)\s+_{3,}$")
_PY_FRAME_RE = re.compile(
    r'^\s*File "(?P<file>[^"]+)", line (?P<line>\d+)(?:, in (?P<func>.+))?$'
)
_PYTEST_FRAME_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^:\n]+?\.py):(?P<line>\d+)(?::\s*in\s+(?P<func>.+))?$"
)
_PYTEST_ERR_LINE_RE = re.compile(
    r"^E\s+(?P<etype>[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Failure|Exit|Interrupt|Warning)?)\s*:\s*(?P<emsg>.*)$"
)
_RAW_EXC_LINE_RE = re.compile(
    r"^(?P<etype>[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Failure|Exit|Interrupt|Warning))(?:\s*:\s*(?P<emsg>.*))?$"
)


@dataclass
class TracebackFailure:
    """Structured representation of a single failing test or Python traceback."""

    test_name: str
    error_type: str
    error_message: str
    frames: List[Dict[str, Any]] = field(default_factory=list)
    traceback_excerpt: str = ""

    @property
    def source_files(self) -> List[str]:
        seen: List[str] = []
        for frame in self.frames:
            fpath = frame.get("file")
            if fpath and fpath not in seen:
                seen.append(fpath)
        if not seen and "::" in self.test_name:
            test_file = self.test_name.split("::", 1)[0].strip()
            if test_file:
                seen.append(test_file)
        return seen


def _normalize_frame_path(raw_path: str, repo_root: Optional[Path]) -> str:
    cleaned = raw_path.strip().replace("\\", "/")
    if repo_root is not None:
        try:
            candidate = Path(raw_path).resolve()
            root_resolved = repo_root.resolve()
            rel = candidate.relative_to(root_resolved)
            return rel.as_posix()
        except Exception:
            pass
        root_str = repo_root.resolve().as_posix().rstrip("/") + "/"
        if cleaned.lower().startswith(root_str.lower()):
            return cleaned[len(root_str):]
    return cleaned


def _truncate_excerpt(lines: List[str], max_chars: int = 2400) -> str:
    text = "\n".join(lines).strip()
    if len(text) <= max_chars:
        return text
    kept: List[str] = []
    total = 0
    for line in reversed(lines):
        if total + len(line) + 1 > max_chars:
            break
        kept.append(line)
        total += len(line) + 1
    kept.reverse()
    return "...[earlier lines truncated]\n" + "\n".join(kept)


def parse_pytest_traceback(
    traceback_text: str,
    repo_path: Optional[str] = None,
) -> List[TracebackFailure]:
    """
    Parse pytest output (default / --tb=short / --tb=long / -q) or a raw Python
    traceback into a list of `TracebackFailure` items.
    """
    text = (traceback_text or "").strip()
    if not text:
        return []

    repo_root = Path(repo_path).resolve() if repo_path else None
    lines = text.splitlines()

    # 1. Extract summary lines (FAILED path::test - Exc: msg)
    summary_errors: Dict[str, str] = {}
    ordered_nodes: List[str] = []
    for line in lines:
        m = _PYTEST_SUMMARY_RE.match(line.strip())
        if m:
            node = m.group("node").strip()
            err = (m.group("err") or "").strip()
            if node not in ordered_nodes:
                ordered_nodes.append(node)
            if err:
                summary_errors[node] = err

    # 2. Split into per-test FAILURES/ERRORS sections when pytest headers exist
    sections: List[tuple[str, List[str]]] = []
    current_name: Optional[str] = None
    current_lines: List[str] = []

    for line in lines:
        sec_m = _PYTEST_SECTION_RE.match(line.strip())
        if sec_m:
            if current_name is not None:
                sections.append((current_name, current_lines))
            current_name = sec_m.group("name").strip()
            current_lines = []
        elif line.strip().startswith("=====") and "short test summary info" in line.lower():
            if current_name is not None:
                sections.append((current_name, current_lines))
                current_name = None
                current_lines = []
        elif current_name is not None:
            current_lines.append(line)

    if current_name is not None:
        sections.append((current_name, current_lines))

    # Fallback: raw traceback or pytest output without section banners
    if not sections:
        sections = [(ordered_nodes[0] if ordered_nodes else "pytest", lines)]

    failures: List[TracebackFailure] = []
    for sec_name, sec_lines in sections:
        frames: List[Dict[str, Any]] = []
        exc_type: Optional[str] = None
        exc_msg: Optional[str] = None

        for raw in sec_lines:
            stripped = raw.strip()
            m_py = _PY_FRAME_RE.match(raw)
            if m_py:
                frames.append({
                    "file": _normalize_frame_path(m_py.group("file"), repo_root),
                    "line": int(m_py.group("line")),
                    "function": (m_py.group("func") or "").strip() or None,
                })
                continue

            m_pt = _PYTEST_FRAME_RE.match(stripped)
            if m_pt:
                frames.append({
                    "file": _normalize_frame_path(m_pt.group("file"), repo_root),
                    "line": int(m_pt.group("line")),
                    "function": (m_pt.group("func") or "").strip() or None,
                })
                continue

            m_e = _PYTEST_ERR_LINE_RE.match(stripped)
            if m_e:
                exc_type = m_e.group("etype").strip()
                exc_msg = f"{exc_type}: {m_e.group('emsg').strip()}".strip(": ")
                continue

            m_raw = _RAW_EXC_LINE_RE.match(stripped)
            if m_raw:
                exc_type = m_raw.group("etype").strip()
                msg_part = (m_raw.group("emsg") or "").strip()
                exc_msg = f"{exc_type}: {msg_part}" if msg_part else exc_type

        # Match section name to full node ID from summary when available
        matched_node = sec_name
        for node in ordered_nodes:
            if node == sec_name or node.endswith(f"::{sec_name}") or sec_name.replace(".", "::") in node:
                matched_node = node
                break

        if not exc_msg and matched_node in summary_errors:
            raw_sum = summary_errors[matched_node]
            exc_msg = raw_sum
            if ":" in raw_sum:
                exc_type = raw_sum.split(":", 1)[0].strip()

        if not exc_type:
            exc_type = "TestFailure"
        if not exc_msg:
            exc_msg = f"{exc_type} in {matched_node}"

        failures.append(
            TracebackFailure(
                test_name=matched_node,
                error_type=exc_type,
                error_message=exc_msg,
                frames=frames,
                traceback_excerpt=_truncate_excerpt(sec_lines),
            )
        )

    # Add any summary-only failures that had no detailed section
    seen_nodes = {f.test_name for f in failures}
    for node in ordered_nodes:
        if node not in seen_nodes:
            raw_sum = summary_errors.get(node, "")
            etype = raw_sum.split(":", 1)[0].strip() if ":" in raw_sum else "TestFailure"
            failures.append(
                TracebackFailure(
                    test_name=node,
                    error_type=etype,
                    error_message=raw_sum or f"FAILED {node}",
                    frames=[],
                    traceback_excerpt=f"FAILED {node}" + (f" - {raw_sum}" if raw_sum else ""),
                )
            )

    return failures


class PytestTracebackTelemetryProvider(TelemetryProvider):
    """
    TelemetryProvider backed by pytest failure output or a Python traceback.
    Enables PipelineGuard to investigate test regressions directly against Git history
    without requiring HTTP JSONL request logs.
    """

    def __init__(
        self,
        traceback_text: str,
        service_name: str = "app",
        repo_path: Optional[str] = None,
    ):
        self.raw_traceback = traceback_text or ""
        self.service_name = service_name
        self.repo_path = repo_path
        self.failures = parse_pytest_traceback(self.raw_traceback, repo_path=repo_path)
        if not self.failures:
            raise ValueError("No pytest failures or Python tracebacks could be parsed from the provided input.")

    @classmethod
    def from_file(
        cls,
        traceback_path: str,
        service_name: str = "app",
        repo_path: Optional[str] = None,
    ) -> "PytestTracebackTelemetryProvider":
        path = Path(traceback_path).resolve()
        if not path.exists() or not path.is_file():
            raise FileNotFoundError(f"Traceback file does not exist: {path}")
        content = path.read_text(encoding="utf-8", errors="replace")
        return cls(traceback_text=content, service_name=service_name, repo_path=repo_path)

    def _not_applicable(self, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "service": self.service_name,
            "mode": "pytest_traceback",
            "applicable": False,
            "note": (
                "HTTP production telemetry is not applicable in pytest traceback mode. "
                "Use inspect_anomalous_requests, search_changelog, and get_commit."
            ),
        }
        if extra:
            payload.update(extra)
        return payload

    def get_historical_error_rate(self, service: str, endpoint: str) -> Dict[str, Any]:
        return self._not_applicable({
            "endpoint": endpoint,
            "baseline_status": "NOT_APPLICABLE",
            "mean_error_rate": 0.0,
            "incident_error_rate": 1.0,
        })

    def get_latency_history(self, service: str, endpoint: str) -> Dict[str, Any]:
        return self._not_applicable({"endpoint": endpoint, "unit": "ms"})

    def get_baseline_stats(self, service: str) -> Dict[str, Any]:
        return self._not_applicable({
            "baseline_rps": 0.0,
            "observed_rps": 0.0,
            "traffic_surge_detected": False,
        })

    def inspect_endpoint_changes(
        self,
        service: str,
        current_endpoints: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        return self._not_applicable({
            "known_baseline_endpoints": [],
            "removed_endpoints": [],
            "added_endpoints": [],
        })

    def inspect_anomalous_requests(
        self,
        service: str,
        condition: Optional[str] = None,
        limit: int = 5,
    ) -> Dict[str, Any]:
        cond = condition.lower().strip() if condition else None
        selected = self.failures
        if cond and cond not in ("5xx", "4xx", "error", "failure", "pytest", "traceback", "all"):
            filtered = [
                f for f in self.failures
                if cond in f.test_name.lower()
                or cond in f.error_type.lower()
                or cond in f.error_message.lower()
                or any(cond in sf.lower() for sf in f.source_files)
            ]
            if filtered:
                selected = filtered

        samples = [
            {
                "endpoint": f.test_name,
                "error_type": f.error_type,
                "error_message": f.error_message,
                "failing_files": f.source_files,
                "frames": f.frames[-10:],
                "traceback_excerpt": f.traceback_excerpt,
                "count": 1,
            }
            for f in selected[:limit]
        ]
        return {
            "service": service,
            "mode": "pytest_traceback",
            "condition": condition,
            "sample_count": len(samples),
            "samples": samples,
        }

    def check_dependency_health(
        self,
        upstream: str,
        downstream: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._not_applicable({
            "upstream_service": upstream,
            "downstream_service": downstream,
            "status": "NOT_APPLICABLE",
            "issues": [],
        })

    def detect_anomalies(
        self,
        service: Optional[str] = None,
        endpoint: Optional[str] = None,
        symptom: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        svc = service or self.service_name
        ep_filter = endpoint.lower().strip() if endpoint else None
        sym_filter = symptom.lower().strip() if symptom else None

        matched = self.failures
        if ep_filter:
            matched = [f for f in matched if ep_filter in f.test_name.lower()]
        if sym_filter:
            matched = [
                f for f in matched
                if sym_filter in f.error_type.lower()
                or sym_filter in f.error_message.lower()
                or any(sym_filter in sf.lower() for sf in f.source_files)
            ]

        if not matched:
            return []

        primary = matched[0]
        all_files: List[str] = []
        for f in matched:
            for sf in f.source_files:
                if sf not in all_files:
                    all_files.append(sf)

        return [{
            "service": svc,
            "endpoint": primary.test_name,
            "metric": "pytest_failure",
            "observed_value": len(matched),
            "anomaly_type": "TEST_REGRESSION",
            "error_type": primary.error_type,
            "error_message": primary.error_message,
            "failing_files": all_files,
        }]
