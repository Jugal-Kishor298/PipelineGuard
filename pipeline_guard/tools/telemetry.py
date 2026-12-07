"""
Telemetry and baseline store tools for PipelineGuard.
Delegates all queries to `context.telemetry_provider` and attaches deterministic evidence IDs.
"""

from typing import Any, Dict, List, Optional
from pipeline_guard.providers.memory import DEFAULT_SERVICE_PROFILES
from pipeline_guard.tools.base import BaseTool, ToolContext, generate_evidence_id


class GetHistoricalErrorRateTool(BaseTool):
    name = "get_historical_error_rate"
    description = (
        "Returns baseline mean, standard deviation, and p99 of error rate for a service endpoint "
        "to establish baseline normalcy and verify if an anomaly is outside normal variance."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "service": {"type": "string", "description": "Service name (e.g. 'auth-service')."},
            "endpoint": {"type": "string", "description": "API endpoint path (e.g. '/api/v1/login')."},
        },
        "required": ["service", "endpoint"],
    }

    def run(self, context: ToolContext, service: str, endpoint: str, **kwargs) -> Dict[str, Any]:
        result = context.telemetry_provider.get_historical_error_rate(service=service, endpoint=endpoint)
        evidence_payload = {"tool": self.name, "service": service, "endpoint": endpoint}
        evidence_id = generate_evidence_id(self.name, evidence_payload)
        return {"evidence_id": evidence_id, **result}


class GetLatencyHistoryTool(BaseTool):
    name = "get_latency_history"
    description = (
        "Returns expected p50, p95, and p99 latency history for a service endpoint "
        "to determine if observed latency is an actual regression or within expected bounds."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "service": {"type": "string", "description": "Service name (e.g. 'user-service')."},
            "endpoint": {"type": "string", "description": "API endpoint path (e.g. '/api/v1/profile')."},
        },
        "required": ["service", "endpoint"],
    }

    def run(self, context: ToolContext, service: str, endpoint: str, **kwargs) -> Dict[str, Any]:
        result = context.telemetry_provider.get_latency_history(service=service, endpoint=endpoint)
        evidence_payload = {"tool": self.name, "service": service, "endpoint": endpoint}
        evidence_id = generate_evidence_id(self.name, evidence_payload)
        return {"evidence_id": evidence_id, **result}


class GetBaselineStatsTool(BaseTool):
    name = "get_baseline_stats"
    description = (
        "Returns expected baseline request rate (RPS), observed RPS, SLO availability threshold, "
        "and error budget burn rate for a service."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "service": {"type": "string", "description": "Service name (e.g. 'order-service')."},
        },
        "required": ["service"],
    }

    def run(self, context: ToolContext, service: str, **kwargs) -> Dict[str, Any]:
        result = context.telemetry_provider.get_baseline_stats(service=service)
        evidence_payload = {
            "tool": self.name,
            "service": service,
            "observed_rps": result.get("observed_rps"),
        }
        evidence_id = generate_evidence_id(self.name, evidence_payload)
        return {"evidence_id": evidence_id, **result}


class InspectEndpointChangesTool(BaseTool):
    name = "inspect_endpoint_changes"
    description = (
        "Compares current active endpoints against baseline inventory to identify "
        "added, removed, or deprecated endpoints."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "service": {"type": "string", "description": "Service name to audit."},
            "current_endpoints": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional list of current endpoints observed in production.",
            },
        },
        "required": ["service"],
    }

    def run(
        self,
        context: ToolContext,
        service: str,
        current_endpoints: Optional[List[str]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        result = context.telemetry_provider.inspect_endpoint_changes(
            service=service,
            current_endpoints=current_endpoints,
        )
        evidence_payload = {
            "tool": self.name,
            "service": service,
            "removed_count": len(result.get("removed_endpoints", [])),
        }
        evidence_id = generate_evidence_id(self.name, evidence_payload)
        return {"evidence_id": evidence_id, **result}


class InspectAnomalousRequestsTool(BaseTool):
    name = "inspect_anomalous_requests"
    description = (
        "Returns sampled failing or anomalous requests matching condition (status code, "
        "exception type, timeout) for an affected service."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "service": {"type": "string", "description": "Service name."},
            "condition": {"type": "string", "description": "Filter condition (e.g. '5xx', '4xx', 'timeout', 'oom')."},
            "limit": {"type": "integer", "description": "Max samples to return (default 5)."},
        },
        "required": ["service"],
    }

    def run(
        self,
        context: ToolContext,
        service: str,
        condition: Optional[str] = None,
        limit: int = 5,
        **kwargs,
    ) -> Dict[str, Any]:
        result = context.telemetry_provider.inspect_anomalous_requests(
            service=service,
            condition=condition,
            limit=limit,
        )
        evidence_payload = {
            "tool": self.name,
            "service": service,
            "condition": condition,
            "samples_len": result.get("sample_count", 0),
        }
        evidence_id = generate_evidence_id(self.name, evidence_payload)
        return {"evidence_id": evidence_id, **result}


class CheckDependencyHealthTool(BaseTool):
    name = "check_dependency_health"
    description = (
        "Audits availability, error rate, and latency for an upstream or downstream dependency service."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "upstream": {"type": "string", "description": "The upstream dependency service name (e.g. 'redis-service')."},
            "downstream": {"type": "string", "description": "The downstream caller service (e.g. 'auth-service')."},
        },
        "required": ["upstream"],
    }

    def run(
        self,
        context: ToolContext,
        upstream: str,
        downstream: Optional[str] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        result = context.telemetry_provider.check_dependency_health(
            upstream=upstream,
            downstream=downstream,
        )
        evidence_payload = {
            "tool": self.name,
            "upstream": upstream,
            "status": result.get("status", "HEALTHY"),
        }
        evidence_id = generate_evidence_id(self.name, evidence_payload)
        return {"evidence_id": evidence_id, **result}


__all__ = [
    "DEFAULT_SERVICE_PROFILES",
    "GetHistoricalErrorRateTool",
    "GetLatencyHistoryTool",
    "GetBaselineStatsTool",
    "InspectEndpointChangesTool",
    "InspectAnomalousRequestsTool",
    "CheckDependencyHealthTool",
]
