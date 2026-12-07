"""
In-memory and mock providers for PipelineGuard.
Preserves exact deterministic behavior for unit tests and synthetic benchmark scenarios.
"""

from typing import Any, Dict, List, Optional
from pipeline_guard.models.commit import CommitRecord
from pipeline_guard.providers.base import ChangelogProvider, TelemetryProvider


# Default baseline metrics for standard synthetic benchmark services
DEFAULT_SERVICE_PROFILES: Dict[str, Dict[str, Any]] = {
    "auth-service": {
        "baseline_rps": 350.0,
        "slo_availability": 0.999,
        "endpoints": {
            "/api/v1/login": {"mean_err": 0.003, "std_err": 0.0009, "p50_ms": 35.0, "p95_ms": 85.0, "p99_ms": 180.0},
            "/api/v1/token": {"mean_err": 0.002, "std_err": 0.0006, "p50_ms": 25.0, "p95_ms": 65.0, "p99_ms": 120.0},
            "/api/v1/refresh": {"mean_err": 0.0035, "std_err": 0.001, "p50_ms": 30.0, "p95_ms": 70.0, "p99_ms": 150.0},
            "/api/v1/health": {"mean_err": 0.0001, "std_err": 0.0001, "p50_ms": 5.0, "p95_ms": 15.0, "p99_ms": 45.0},
        },
        "dependencies": ["redis-service", "postgres-auth"],
    },
    "payment-service": {
        "baseline_rps": 180.0,
        "slo_availability": 0.9995,
        "endpoints": {
            "/api/v1/checkout": {"mean_err": 0.001, "std_err": 0.0004, "p50_ms": 120.0, "p95_ms": 280.0, "p99_ms": 600.0},
            "/api/v2/checkout": {"mean_err": 0.001, "std_err": 0.0004, "p50_ms": 95.0, "p95_ms": 210.0, "p99_ms": 450.0},
            "/api/v1/refund": {"mean_err": 0.002, "std_err": 0.0008, "p50_ms": 110.0, "p95_ms": 250.0, "p99_ms": 550.0},
        },
        "dependencies": ["bank-gateway", "stripe-api"],
    },
    "user-service": {
        "baseline_rps": 220.0,
        "slo_availability": 0.999,
        "endpoints": {
            "/api/v1/profile": {"mean_err": 0.004, "std_err": 0.0012, "p50_ms": 40.0, "p95_ms": 90.0, "p99_ms": 220.0},
            "/api/v1/update-email": {"mean_err": 0.003, "std_err": 0.001, "p50_ms": 45.0, "p95_ms": 95.0, "p99_ms": 230.0},
        },
        "dependencies": ["postgres-user"],
    },
    "order-service": {
        "baseline_rps": 250.0,
        "slo_availability": 0.999,
        "endpoints": {
            "/api/v1/orders": {"mean_err": 0.005, "std_err": 0.0015, "p50_ms": 65.0, "p95_ms": 190.0, "p99_ms": 450.0},
        },
        "dependencies": ["payment-service", "inventory-service"],
    },
    "search-service": {
        "baseline_rps": 500.0,
        "slo_availability": 0.999,
        "endpoints": {
            "/api/v1/search": {"mean_err": 0.002, "std_err": 0.0006, "p50_ms": 80.0, "p95_ms": 320.0, "p99_ms": 750.0},
        },
        "dependencies": ["elasticsearch"],
    },
    "worker-service": {
        "baseline_rps": 80.0,
        "slo_availability": 0.995,
        "endpoints": {
            "job-processor": {"mean_err": 0.001, "std_err": 0.0005, "p50_ms": 200.0, "p95_ms": 800.0, "p99_ms": 2500.0},
        },
        "dependencies": ["rabbitmq"],
    },
    "product-service": {
        "baseline_rps": 400.0,
        "slo_availability": 0.999,
        "endpoints": {
            "/api/v1/product/{id}": {"mean_err": 0.002, "std_err": 0.0007, "p50_ms": 25.0, "p95_ms": 60.0, "p99_ms": 140.0},
        },
        "dependencies": ["postgres-product", "redis-cache"],
    },
    "api-gateway": {
        "baseline_rps": 1200.0,
        "slo_availability": 0.9999,
        "endpoints": {
            "/api/v1/search": {"mean_err": 0.001, "std_err": 0.0003, "p50_ms": 10.0, "p95_ms": 40.0, "p99_ms": 100.0},
        },
        "dependencies": ["search-service", "auth-service"],
    },
}


class InMemoryChangelogProvider(ChangelogProvider):
    """ChangelogProvider backed by an in-memory list of commit dicts."""

    def __init__(self, changelog: Optional[List[Dict[str, Any]]] = None):
        self._raw_changelog = changelog or []
        self._commits = [CommitRecord(**raw) for raw in self._raw_changelog]

    def list_commits(self) -> List[CommitRecord]:
        return list(self._commits)

    def search_commits(
        self,
        query: Optional[str] = None,
        service_ref: Optional[str] = None,
        since: Optional[str] = None,
    ) -> List[CommitRecord]:
        matched: List[CommitRecord] = []
        query_clean = query.strip().lower() if query else None
        svc_clean = service_ref.strip().lower() if service_ref else None

        for commit in self._commits:
            if since and commit.timestamp < since:
                continue

            matches_service = commit.matches_service_or_endpoint(svc_clean) if svc_clean else True
            matches_query = True
            if query_clean:
                matches_query = (
                    query_clean in commit.message.lower()
                    or query_clean in commit.diff.lower()
                    or any(query_clean in f.lower() for f in commit.files_touched)
                    or any(query_clean in r.lower() for r in commit.service_refs)
                )

            if svc_clean and query_clean:
                is_match = matches_service and matches_query
            elif svc_clean:
                is_match = matches_service
            elif query_clean:
                is_match = matches_query
            else:
                is_match = True

            if is_match:
                matched.append(commit)

        return matched

    def get_commit(self, commit_id: str) -> Optional[CommitRecord]:
        target = commit_id.strip().lower()
        for c in self._commits:
            c_id = c.commit_id.lower()
            if c_id == target or c_id.startswith(target) or target.startswith(c_id):
                return c
        return None


class MockTelemetryProvider(TelemetryProvider):
    """TelemetryProvider backed by preset service profiles and scenario hints."""

    def __init__(
        self,
        anomaly: Optional[Dict[str, Any]] = None,
        changelog: Optional[List[Dict[str, Any]]] = None,
        telemetry_overrides: Optional[Dict[str, Any]] = None,
        service_profiles: Optional[Dict[str, Dict[str, Any]]] = None,
    ):
        self.anomaly = anomaly or {}
        self.changelog = changelog or []
        self.telemetry_overrides = telemetry_overrides or {}
        self.service_profiles = service_profiles or DEFAULT_SERVICE_PROFILES

    def get_historical_error_rate(self, service: str, endpoint: str) -> Dict[str, Any]:
        svc_profile = self.service_profiles.get(service, {})
        ep_profile = svc_profile.get("endpoints", {}).get(
            endpoint,
            {"mean_err": 0.003, "std_err": 0.001, "p50_ms": 50.0, "p95_ms": 150.0, "p99_ms": 300.0},
        )
        mean_err = ep_profile.get("mean_err", 0.003)
        std_err = ep_profile.get("std_err", 0.001)
        p99_err = round(mean_err + 3 * std_err, 4)

        return {
            "service": service,
            "endpoint": endpoint,
            "sample_period_days": 30,
            "mean_error_rate": mean_err,
            "std_error_rate": std_err,
            "p99_error_rate": p99_err,
            "baseline_status": "ESTABLISHED",
        }

    def get_latency_history(self, service: str, endpoint: str) -> Dict[str, Any]:
        svc_profile = self.service_profiles.get(service, {})
        ep_profile = svc_profile.get("endpoints", {}).get(
            endpoint,
            {"p50_ms": 50.0, "p95_ms": 150.0, "p99_ms": 300.0},
        )
        return {
            "service": service,
            "endpoint": endpoint,
            "p50_ms": ep_profile.get("p50_ms", 50.0),
            "p95_ms": ep_profile.get("p95_ms", 150.0),
            "p99_ms": ep_profile.get("p99_ms", 300.0),
            "unit": "ms",
        }

    def get_baseline_stats(self, service: str) -> Dict[str, Any]:
        svc_profile = self.service_profiles.get(service, {})
        base_rps = svc_profile.get("baseline_rps", 200.0)
        slo = svc_profile.get("slo_availability", 0.999)

        observed_rps = base_rps
        burn_rate = 1.0
        traffic_surge = False

        if self.anomaly.get("service") == service:
            if "TRAFFIC_SURGE" in self.anomaly.get("anomaly_type", "") or "CAMPAIGN" in self.anomaly.get("metric", ""):
                observed_rps = base_rps * 4.5
                burn_rate = 8.5
                traffic_surge = True
            elif "traffic" in str(self.telemetry_overrides).lower():
                observed_rps = base_rps * 4.0
                burn_rate = 7.0
                traffic_surge = True

        return {
            "service": service,
            "baseline_rps": base_rps,
            "observed_rps": observed_rps,
            "slo_availability_target": slo,
            "error_budget_burn_rate": burn_rate,
            "traffic_surge_detected": traffic_surge,
        }

    def inspect_endpoint_changes(
        self,
        service: str,
        current_endpoints: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        svc_profile = self.service_profiles.get(service, {})
        known = list(svc_profile.get("endpoints", {}).keys())

        removed: List[str] = []
        added: List[str] = []
        if self.anomaly.get("service") == service and self.anomaly.get("anomaly_type") == "ENDPOINT_MISSING":
            missing_ep = self.anomaly.get("endpoint", "")
            if missing_ep:
                removed.append(missing_ep)
                added.append(missing_ep.replace("/v1/", "/v2/"))

        return {
            "service": service,
            "known_baseline_endpoints": known,
            "removed_endpoints": removed,
            "added_endpoints": added,
        }

    def inspect_anomalous_requests(
        self,
        service: str,
        condition: Optional[str] = None,
        limit: int = 5,
    ) -> Dict[str, Any]:
        endpoint = self.anomaly.get("endpoint", "/api/v1/resource")
        metric = self.anomaly.get("metric", "error_rate_5xx")
        samples: List[Dict[str, Any]] = []

        if "4xx" in metric or (condition and "4xx" in condition):
            samples.append({
                "status_code": 403,
                "endpoint": endpoint,
                "error_type": "DomainWhitelistError",
                "error_message": "Domain not present in whitelist or validation failed",
                "timestamp": "2026-11-18T14:32:00Z",
            })
        elif "latency" in metric or (condition and "timeout" in condition):
            samples.append({
                "status_code": 504,
                "endpoint": endpoint,
                "error_type": "GatewayTimeout",
                "error_message": "Upstream response exceeded timeout threshold",
                "timestamp": "2026-11-18T14:31:00Z",
            })
        elif "oom" in metric or "memory" in metric.lower():
            samples.append({
                "status_code": 137,
                "endpoint": endpoint,
                "error_type": "OOMKilled",
                "error_message": "Container exceeded cgroup memory limit (exit code 137)",
                "timestamp": "2026-11-18T14:30:00Z",
            })
        else:
            samples.append({
                "status_code": 500,
                "endpoint": endpoint,
                "error_type": "InternalServerError",
                "error_message": "Unhandled exception occurred during request execution",
                "timestamp": "2026-11-18T14:30:15Z",
            })
            samples.append({
                "status_code": 500,
                "endpoint": endpoint,
                "error_type": "NullReferenceException",
                "error_message": "'NoneType' object has no attribute or failed guard validation",
                "timestamp": "2026-11-18T14:30:28Z",
            })

        return {
            "service": service,
            "condition": condition,
            "sample_count": min(len(samples), limit),
            "samples": samples[:limit],
        }

    def check_dependency_health(
        self,
        upstream: str,
        downstream: Optional[str] = None,
    ) -> Dict[str, Any]:
        upstream_clean = upstream.lower().strip()
        status = "HEALTHY"
        err_rate = 0.0005
        latency_p99 = 15.0
        issues: List[str] = []

        touches_upstream = False
        for c in self.changelog:
            diff_text = c.get("diff", "").lower()
            refs = [r.lower() for r in c.get("service_refs", [])]
            if upstream_clean in refs or upstream_clean in diff_text:
                if "evict" in diff_text or "allkeys-lru" in diff_text or "outage" in diff_text or "bug" in diff_text:
                    touches_upstream = True
                    break

        if touches_upstream or (
            "redis" in upstream_clean
            and self.anomaly.get("service") == "auth-service"
            and any("redis" in c.get("diff", "").lower() for c in self.changelog)
        ):
            status = "DEGRADED"
            err_rate = 0.38
            latency_p99 = 420.0
            issues.append("Upstream cache eviction rate spiked 500% under allkeys-lru policy.")
            issues.append("Valid session keys being prematurely evicted under memory pressure.")

        return {
            "upstream_service": upstream,
            "downstream_service": downstream,
            "status": status,
            "error_rate": err_rate,
            "latency_p99_ms": latency_p99,
            "issues": issues,
        }
