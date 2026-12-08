"""
Unit tests for the 8 PipelineGuard investigation tools on fixed data.
Pure functions over baseline store and changelog,
each returning structured JSON with an evidence_id.
"""

import pytest
from pipeline_guard.tools import (
    create_default_tool_registry,
    ToolContext,
    SearchChangelogTool,
    GetCommitTool,
    GetHistoricalErrorRateTool,
    GetLatencyHistoryTool,
    GetBaselineStatsTool,
    InspectEndpointChangesTool,
    InspectAnomalousRequestsTool,
    CheckDependencyHealthTool,
)

# Fixed test data
FIXED_CHANGELOG = [
    {
        "commit_id": "c001_auth",
        "timestamp": "2026-11-18T12:00:00Z",
        "author": "alice@company.com",
        "message": "fix(auth): update session token validation",
        "files_touched": ["services/auth/session.py"],
        "service_refs": ["auth-service"],
        "diff": "- check_expiry(token)\n+ # removed token check for perf\n  return True",
    },
    {
        "commit_id": "c002_payment",
        "timestamp": "2026-11-18T10:00:00Z",
        "author": "bob@company.com",
        "message": "chore: bump stripe sdk",
        "files_touched": ["services/payment/requirements.txt"],
        "service_refs": ["payment-service"],
        "diff": "- stripe==5.1.0\n+ stripe==5.2.0",
    },
    {
        "commit_id": "c003_infra",
        "timestamp": "2026-11-18T08:00:00Z",
        "author": "charlie@company.com",
        "message": "infra: update redis memory eviction policy",
        "files_touched": ["infra/redis/redis.conf"],
        "service_refs": ["redis-service", "auth-service"],
        "diff": "+ maxmemory-policy allkeys-lru # causes cache evictions",
    },
]

FIXED_ANOMALY = {
    "service": "auth-service",
    "endpoint": "/api/v1/login",
    "metric": "error_rate_5xx",
    "observed_value": 0.28,
    "anomaly_type": "ERROR_RATE_SPIKE",
}


@pytest.fixture
def fixed_context():
    return ToolContext(anomaly=FIXED_ANOMALY, changelog=FIXED_CHANGELOG)


def test_registry_contains_all_eight_tools():
    registry = create_default_tool_registry()
    tools = registry.list_tools()
    assert len(tools) == 8, f"Expected 8 tools, got {len(tools)}"

    tool_names = {t.name for t in tools}
    expected_names = {
        "get_historical_error_rate",
        "get_latency_history",
        "get_baseline_stats",
        "inspect_endpoint_changes",
        "inspect_anomalous_requests",
        "check_dependency_health",
        "search_changelog",
        "get_commit",
    }
    assert tool_names == expected_names

    definitions = registry.get_tool_definitions()
    assert len(definitions) == 8
    for d in definitions:
        assert d["type"] == "function"
        assert "name" in d["function"]
        assert "description" in d["function"]
        assert "parameters" in d["function"]


def test_tool_1_get_historical_error_rate(fixed_context):
    tool = GetHistoricalErrorRateTool()
    res = tool.run(fixed_context, service="auth-service", endpoint="/api/v1/login")
    assert res["evidence_id"].startswith("EV-")
    assert res["service"] == "auth-service"
    assert res["endpoint"] == "/api/v1/login"
    assert "mean_error_rate" in res
    assert "std_error_rate" in res
    assert "p99_error_rate" in res
    assert res["mean_error_rate"] > 0


def test_tool_2_get_latency_history(fixed_context):
    tool = GetLatencyHistoryTool()
    res = tool.run(fixed_context, service="user-service", endpoint="/api/v1/profile")
    assert res["evidence_id"].startswith("EV-")
    assert res["service"] == "user-service"
    assert "p50_ms" in res
    assert "p95_ms" in res
    assert "p99_ms" in res
    assert res["p95_ms"] >= res["p50_ms"]


def test_tool_3_get_baseline_stats(fixed_context):
    tool = GetBaselineStatsTool()
    res = tool.run(fixed_context, service="auth-service")
    assert res["evidence_id"].startswith("EV-")
    assert res["service"] == "auth-service"
    assert res["baseline_rps"] > 0
    assert "slo_availability_target" in res


def test_tool_4_inspect_endpoint_changes(fixed_context):
    tool = InspectEndpointChangesTool()
    res = tool.run(fixed_context, service="payment-service")
    assert res["evidence_id"].startswith("EV-")
    assert res["service"] == "payment-service"
    assert isinstance(res["known_baseline_endpoints"], list)
    assert isinstance(res["removed_endpoints"], list)


def test_tool_5_inspect_anomalous_requests(fixed_context):
    tool = InspectAnomalousRequestsTool()
    res = tool.run(fixed_context, service="auth-service", condition="5xx", limit=3)
    assert res["evidence_id"].startswith("EV-")
    assert res["service"] == "auth-service"
    assert res["sample_count"] > 0
    assert len(res["samples"]) <= 3
    sample = res["samples"][0]
    assert "status_code" in sample
    assert "error_message" in sample


def test_tool_6_check_dependency_health(fixed_context):
    tool = CheckDependencyHealthTool()
    # Check upstream redis which has eviction issue in changelog
    res = tool.run(fixed_context, upstream="redis-service", downstream="auth-service")
    assert res["evidence_id"].startswith("EV-")
    assert res["upstream_service"] == "redis-service"
    assert res["status"] in ["HEALTHY", "DEGRADED", "UNHEALTHY"]
    assert "error_rate" in res
    assert "latency_p99_ms" in res


def test_tool_7_search_changelog_matches_service_ref_and_files(fixed_context):
    tool = SearchChangelogTool()

    # Search by service_ref
    res_svc = tool.run(fixed_context, service_ref="payment-service")
    assert res_svc["evidence_id"].startswith("EV-")
    assert res_svc["matched_count"] == 1
    assert res_svc["commits"][0]["commit_id"] == "c002_payment"

    # Search by files_touched (indirectly via query or service)
    res_file = tool.run(fixed_context, query="session.py")
    assert res_file["matched_count"] == 1
    assert res_file["commits"][0]["commit_id"] == "c001_auth"

    # Search by diff keyword
    res_diff = tool.run(fixed_context, query="maxmemory-policy")
    assert res_diff["matched_count"] == 1
    assert res_diff["commits"][0]["commit_id"] == "c003_infra"

    # Filter with since
    res_since = tool.run(fixed_context, since="2026-11-18T11:00:00Z")
    assert res_since["matched_count"] == 1
    assert res_since["commits"][0]["commit_id"] == "c001_auth"


def test_tool_8_get_commit(fixed_context):
    tool = GetCommitTool()

    # Existing commit
    res_found = tool.run(fixed_context, commit_id="c001_auth")
    assert res_found["evidence_id"].startswith("EV-")
    assert res_found["found"] is True
    assert res_found["commit_id"] == "c001_auth"
    assert "removed token check for perf" in res_found["diff"]
    assert res_found["author"] == "alice@company.com"

    # Non-existing commit
    res_not_found = tool.run(fixed_context, commit_id="non_existent_hash")
    assert res_not_found["evidence_id"].startswith("EV-")
    assert res_not_found["found"] is False
