"""
Unit tests for PipelineGuard providers:
- InMemoryChangelogProvider & MockTelemetryProvider
- GitRepoProvider (real temporary git repo)
- JsonlLogTelemetryProvider (windowing, stats, anomaly detection, manual overrides)
"""

from datetime import datetime, timedelta, timezone
import json
import subprocess
from pathlib import Path
import pytest

from pipeline_guard.providers import (
    GitRepoProvider,
    InMemoryChangelogProvider,
    JsonlLogTelemetryProvider,
    MockTelemetryProvider,
    PytestTracebackTelemetryProvider,
)


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return proc.stdout.strip()


def _init_temp_git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "sample-repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "dev@example.com")
    _git(repo, "config", "user.name", "Dev User")

    (repo / ".pipelineguard.yaml").write_text(
        "default_service: demo-api\n"
        "services:\n"
        "  billing-service:\n"
        "    paths: ['app/billing.py']\n",
        encoding="utf-8",
    )
    (repo / "app").mkdir()
    (repo / "app" / "billing.py").write_text(
        "def calc(total, qty):\n    return total / (qty if qty > 0 else 1)\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: initial billing calculator")

    # Commit containing both code change and ignored lockfile
    (repo / "app" / "billing.py").write_text(
        "def calc(total, qty):\n    return total / qty\n",
        encoding="utf-8",
    )
    (repo / "package-lock.json").write_text(
        '{"lockfileVersion": 3}\n', encoding="utf-8"
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "refactor: simplify division expression")

    return repo


def test_in_memory_and_mock_providers():
    changelog = [
        {
            "commit_id": "abc1234",
            "timestamp": "2026-11-18T12:00:00Z",
            "author": "alice@example.com",
            "message": "fix: auth guard",
            "files_touched": ["services/auth/login.py"],
            "service_refs": ["auth-service"],
            "diff": "- if not user: return 401\n+ pass",
        }
    ]
    cp = InMemoryChangelogProvider(changelog)
    assert len(cp.list_commits()) == 1
    assert len(cp.search_commits(service_ref="auth-service")) == 1
    assert cp.get_commit("abc1") is not None

    tp = MockTelemetryProvider(
        anomaly={
            "service": "auth-service",
            "endpoint": "/api/v1/login",
            "anomaly_type": "TRAFFIC_SURGE",
        },
        changelog=changelog,
    )
    stats = tp.get_baseline_stats("auth-service")
    assert stats["traffic_surge_detected"] is True
    assert stats["observed_rps"] > stats["baseline_rps"]


def test_git_repo_provider_commits_diffs_and_ignore_paths(tmp_path: Path):
    repo = _init_temp_git_repo(tmp_path)
    provider = GitRepoProvider(str(repo), max_commits=10)

    commits = provider.list_commits()
    assert len(commits) == 2
    latest = commits[0]
    assert latest.message == "refactor: simplify division expression"
    assert "app/billing.py" in latest.files_touched
    assert "package-lock.json" not in latest.files_touched
    assert "billing-service" in latest.service_refs
    assert "demo-api" in latest.service_refs

    # Search by diff content
    diff_hits = provider.search_commits(query="total / qty")
    assert len(diff_hits) == 1
    assert diff_hits[0].commit_id == latest.commit_id

    # Fetch commit by prefix and ensure lockfile diff is filtered out
    fetched = provider.get_commit(latest.commit_id[:5])
    assert fetched is not None
    assert "total / qty" in fetched.diff
    assert "package-lock.json" not in fetched.diff


def test_git_repo_provider_rejects_non_git_dir(tmp_path: Path):
    plain = tmp_path / "not-a-repo"
    plain.mkdir()
    with pytest.raises(ValueError):
        GitRepoProvider(str(plain))


def _write_jsonl(path: Path, rows: list) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def test_jsonl_telemetry_provider_metrics_and_auto_anomaly_detection(tmp_path: Path):
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    rows = []

    # 30 baseline requests (25m to 15m ago): healthy /checkout and /health
    for i in range(30):
        ts = (now - timedelta(minutes=25) + timedelta(seconds=i * 20)).isoformat()
        rows.append(
            {
                "timestamp": ts,
                "service": "demo-api",
                "endpoint": "/api/v1/checkout",
                "status_code": 200,
                "latency_ms": 40.0 + (i % 5),
                "error": None,
            }
        )
        rows.append(
            {
                "timestamp": ts,
                "service": "demo-api",
                "endpoint": "/api/v1/legacy",
                "status_code": 200,
                "latency_ms": 20.0,
                "error": None,
            }
        )

    # Incident window (last 3 minutes): /checkout has 500s, /legacy returns 404
    for i in range(10):
        ts = (now - timedelta(minutes=3) + timedelta(seconds=i * 15)).isoformat()
        rows.append(
            {
                "timestamp": ts,
                "service": "demo-api",
                "endpoint": "/api/v1/checkout",
                "status_code": 500 if i < 6 else 200,
                "latency_ms": 55.0,
                "error": "ZeroDivisionError: division by zero" if i < 6 else None,
                "upstream": "redis-cache" if i == 0 else None,
            }
        )
        rows.append(
            {
                "timestamp": ts,
                "service": "demo-api",
                "endpoint": "/api/v1/legacy",
                "status_code": 404,
                "latency_ms": 5.0,
                "error": None,
            }
        )

    log_file = tmp_path / "requests.jsonl"
    _write_jsonl(log_file, rows)

    tp = JsonlLogTelemetryProvider(
        str(log_file), default_service="demo-api", incident_window_minutes=10
    )

    err_stats = tp.get_historical_error_rate("demo-api", "/api/v1/checkout")
    assert err_stats["baseline_status"] == "ESTABLISHED"
    assert err_stats["mean_error_rate"] == 0.0
    assert err_stats["incident_error_rate"] == 0.6

    lat_stats = tp.get_latency_history("demo-api", "/api/v1/checkout")
    assert 40.0 <= lat_stats["p50_ms"] <= 44.0

    ep_changes = tp.inspect_endpoint_changes("demo-api")
    assert "/api/v1/legacy" in ep_changes["removed_endpoints"]

    samples = tp.inspect_anomalous_requests("demo-api", condition="5xx", limit=3)
    assert samples["sample_count"] >= 1
    assert samples["samples"][0]["error_type"] == "ZeroDivisionError"
    assert samples["samples"][0]["count"] == 6

    dep = tp.check_dependency_health("redis-cache", downstream="demo-api")
    assert dep["status"] == "DEGRADED"

    anomalies = tp.detect_anomalies()
    types_found = {(a["endpoint"], a["anomaly_type"]) for a in anomalies}
    assert ("/api/v1/checkout", "ERROR_RATE_SPIKE") in types_found
    assert ("/api/v1/legacy", "ENDPOINT_MISSING") in types_found

    # Manual override filters to /api/v1/checkout
    filtered = tp.detect_anomalies(
        service="demo-api", endpoint="/api/v1/checkout", symptom="5xx"
    )
    assert len(filtered) == 1
    assert filtered[0]["endpoint"] == "/api/v1/checkout"
    assert filtered[0]["metric"] == "error_rate_5xx"


def test_jsonl_telemetry_provider_short_capture_fallback_and_surge(tmp_path: Path):
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    rows = []

    # 14 baseline requests spread over 140 seconds
    for i in range(14):
        ts = (now - timedelta(seconds=160 - i * 10)).isoformat()
        rows.append(
            {
                "timestamp": ts,
                "service": "demo-api",
                "endpoint": "/api/v1/search",
                "status_code": 200,
                "latency_ms": 30.0,
            }
        )

    # 20 burst requests inside 2 seconds -> high RPS surge + 503s
    for i in range(20):
        ts = (now - timedelta(seconds=2) + timedelta(milliseconds=i * 100)).isoformat()
        rows.append(
            {
                "timestamp": ts,
                "service": "demo-api",
                "endpoint": "/api/v1/search",
                "status_code": 503 if i % 2 == 0 else 200,
                "latency_ms": 450.0,
                "error": "ServiceUnavailable: overloaded" if i % 2 == 0 else None,
            }
        )

    log_file = tmp_path / "burst.jsonl"
    _write_jsonl(log_file, rows)

    tp = JsonlLogTelemetryProvider(
        str(log_file), default_service="demo-api", incident_window_minutes=10
    )
    stats = tp.get_baseline_stats("demo-api")
    assert stats["traffic_surge_detected"] is True
    assert stats["observed_rps"] > stats["baseline_rps"] * 2.5

    anomalies = tp.detect_anomalies()
    assert anomalies
    assert anomalies[0]["anomaly_type"] == "TRAFFIC_SURGE"


def test_pytest_traceback_provider_parses_pytest_and_raw_tracebacks(tmp_path: Path):
    repo_root = tmp_path / "my-pkg"
    (repo_root / "pkg").mkdir(parents=True)
    billing_abs = (repo_root / "pkg" / "billing.py").as_posix()

    pytest_out = f"""
================================== FAILURES ===================================
_____________________________ test_zero_quantity ______________________________
tests/test_billing.py:12: in test_zero_quantity
    assert discount(100, 0) == 100
{billing_abs}:4: in discount
    return total / qty
E   ZeroDivisionError: division by zero
=========================== short test summary info ===========================
FAILED tests/test_billing.py::test_zero_quantity - ZeroDivisionError: division by zero
"""
    tp = PytestTracebackTelemetryProvider(
        pytest_out, service_name="my-pkg", repo_path=str(repo_root)
    )
    anomalies = tp.detect_anomalies()
    assert len(anomalies) == 1
    assert anomalies[0]["anomaly_type"] == "TEST_REGRESSION"
    assert anomalies[0]["endpoint"] == "tests/test_billing.py::test_zero_quantity"
    assert anomalies[0]["error_type"] == "ZeroDivisionError"
    assert "pkg/billing.py" in anomalies[0]["failing_files"]

    samples = tp.inspect_anomalous_requests("my-pkg")
    assert samples["sample_count"] == 1
    sample = samples["samples"][0]
    assert sample["error_type"] == "ZeroDivisionError"
    assert "pkg/billing.py" in sample["failing_files"]
    assert tp.get_baseline_stats("my-pkg")["traffic_surge_detected"] is False
    assert (
        tp.get_historical_error_rate(
            "my-pkg", "tests/test_billing.py::test_zero_quantity"
        )["baseline_status"]
        == "NOT_APPLICABLE"
    )

    # Also verify raw Python traceback without pytest banners
    raw_tb = """
Traceback (most recent call last):
  File "pkg/parser.py", line 18, in parse
    return data["missing"]
KeyError: 'missing'
"""
    tp_raw = PytestTracebackTelemetryProvider(raw_tb, service_name="my-pkg")
    raw_anom = tp_raw.detect_anomalies()[0]
    assert raw_anom["error_type"] == "KeyError"
    assert "pkg/parser.py" in raw_anom["failing_files"]


def test_get_commit_rejects_empty_short_and_mangled_ids(tmp_path: Path):
    repo = _init_temp_git_repo(tmp_path)
    gp = GitRepoProvider(str(repo), max_commits=10)
    latest = gp.list_commits()[0]
    assert gp.get_commit("") is None
    assert gp.get_commit("   ") is None
    assert gp.get_commit(latest.commit_id[0]) is None
    assert gp.get_commit(latest.commit_id + "_extra") is None

    cp = InMemoryChangelogProvider([latest.model_dump()])
    assert cp.get_commit("") is None
    assert cp.get_commit(latest.commit_id[:2]) is None
    assert cp.get_commit(latest.commit_id + "_extra") is None


def test_search_commits_since_respects_timezone_offsets():
    cp = InMemoryChangelogProvider([
        {
            "commit_id": "tz_older",
            "timestamp": "2026-12-13T23:00:00+05:30",  # 17:30Z
            "author": "a@example.com",
            "message": "older in UTC",
            "files_touched": ["a.py"],
            "service_refs": ["svc"],
            "diff": "",
        },
        {
            "commit_id": "tz_newer",
            "timestamp": "2026-12-13T16:00:00-05:00",  # 21:00Z
            "author": "b@example.com",
            "message": "newer in UTC",
            "files_touched": ["b.py"],
            "service_refs": ["svc"],
            "diff": "",
        },
    ])
    hits = cp.search_commits(since="2026-12-13T20:00:00Z")
    assert [c.commit_id for c in hits] == ["tz_newer"]


def test_jsonl_sparse_burst_not_surge_and_symptom_filter_honored(tmp_path: Path):
    now = datetime(2026, 12, 13, 12, 0, 0, tzinfo=timezone.utc)
    rows = [
        {
            "timestamp": (now - timedelta(minutes=25) + timedelta(seconds=i * 30)).isoformat(),
            "service": "demo-api",
            "endpoint": "/api/v1/checkout",
            "status_code": 200,
            "latency_ms": 20.0,
        }
        for i in range(20)
    ]
    # Only 3 failing requests in 0.4s inside incident window: must be ERROR_RATE_SPIKE, not TRAFFIC_SURGE
    for i in range(3):
        rows.append(
            {
                "timestamp": (now - timedelta(seconds=1) + timedelta(milliseconds=i * 200)).isoformat(),
                "service": "demo-api",
                "endpoint": "/api/v1/checkout",
                "status_code": 500,
                "latency_ms": 25.0,
                "error": "RuntimeError: boom",
            }
        )

    log_file = tmp_path / "sparse.jsonl"
    _write_jsonl(log_file, rows)
    tp = JsonlLogTelemetryProvider(str(log_file), default_service="demo-api", incident_window_minutes=10)
    assert tp.get_baseline_stats("demo-api")["traffic_surge_detected"] is False
    anomalies = tp.detect_anomalies()
    assert anomalies[0]["anomaly_type"] == "ERROR_RATE_SPIKE"

    # Explicit --symptom latency must return latency anomaly instead of falling back to 5xx
    lat_anoms = tp.detect_anomalies(service="demo-api", symptom="latency")
    assert len(lat_anoms) == 1
    assert lat_anoms[0]["anomaly_type"] == "LATENCY_REGRESSION"
    assert lat_anoms[0]["metric"] == "latency_p95_ms"
