"""
Tool layer for PipelineGuard.
Exports all 8 investigation tools and default ToolRegistry.
"""

from pipeline_guard.tools.base import BaseTool, ToolContext, ToolRegistry, generate_evidence_id
from pipeline_guard.tools.changelog import SearchChangelogTool, GetCommitTool
from pipeline_guard.tools.telemetry import (
    GetHistoricalErrorRateTool,
    GetLatencyHistoryTool,
    GetBaselineStatsTool,
    InspectEndpointChangesTool,
    InspectAnomalousRequestsTool,
    CheckDependencyHealthTool,
)


def create_default_tool_registry() -> ToolRegistry:
    """
    Creates and returns a ToolRegistry with all 8 tools registered.
    """
    registry = ToolRegistry()
    registry.register(GetHistoricalErrorRateTool())
    registry.register(GetLatencyHistoryTool())
    registry.register(GetBaselineStatsTool())
    registry.register(InspectEndpointChangesTool())
    registry.register(InspectAnomalousRequestsTool())
    registry.register(CheckDependencyHealthTool())
    registry.register(SearchChangelogTool())
    registry.register(GetCommitTool())
    return registry


default_tool_registry = create_default_tool_registry()

__all__ = [
    "BaseTool",
    "ToolContext",
    "ToolRegistry",
    "generate_evidence_id",
    "SearchChangelogTool",
    "GetCommitTool",
    "GetHistoricalErrorRateTool",
    "GetLatencyHistoryTool",
    "GetBaselineStatsTool",
    "InspectEndpointChangesTool",
    "InspectAnomalousRequestsTool",
    "CheckDependencyHealthTool",
    "create_default_tool_registry",
    "default_tool_registry",
]
