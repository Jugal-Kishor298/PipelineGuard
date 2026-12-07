"""
Base tool interfaces and registry for PipelineGuard.
Provides pure function wrappers, OpenAI/Ollama function-calling schemas,
and deterministic evidence_id generation for citation tracking.
"""

from abc import ABC, abstractmethod
import hashlib
import json
from typing import Any, Dict, List, Optional

from pipeline_guard.providers.base import ChangelogProvider, TelemetryProvider
from pipeline_guard.providers.memory import InMemoryChangelogProvider, MockTelemetryProvider


class ToolContext:
    """
    Read-only contextual data supplied to tools during an investigation.
    Wraps ChangelogProvider and TelemetryProvider while remaining backward-compatible
    with raw `anomaly` and `changelog` dicts.
    """

    def __init__(
        self,
        anomaly: Optional[Dict[str, Any]] = None,
        changelog: Optional[List[Dict[str, Any]]] = None,
        telemetry_overrides: Optional[Dict[str, Any]] = None,
        changelog_provider: Optional[ChangelogProvider] = None,
        telemetry_provider: Optional[TelemetryProvider] = None,
    ):
        self.anomaly = anomaly or {}
        self.changelog = changelog or []
        self.telemetry_overrides = telemetry_overrides or {}
        self.changelog_provider: ChangelogProvider = (
            changelog_provider or InMemoryChangelogProvider(self.changelog)
        )
        self.telemetry_provider: TelemetryProvider = (
            telemetry_provider
            or MockTelemetryProvider(
                anomaly=self.anomaly,
                changelog=self.changelog,
                telemetry_overrides=self.telemetry_overrides,
            )
        )


def generate_evidence_id(tool_name: str, payload: Dict[str, Any]) -> str:
    """
    Generates a deterministic, unique evidence_id based on tool name and query params.
    Enables reports to cite tool outputs reliably.
    """
    content = json.dumps(payload, sort_keys=True, default=str)
    short_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()[:8]
    slug = tool_name.replace("get_", "").replace("inspect_", "").replace("check_", "").upper()
    return f"EV-{slug}-{short_hash}"


class BaseTool(ABC):
    """
    Base class for all PipelineGuard investigation tools.
    Must define name, description, parameters_schema, and run().
    """

    name: str
    description: str
    parameters_schema: Dict[str, Any]

    @abstractmethod
    def run(self, context: ToolContext, **kwargs) -> Dict[str, Any]:
        """
        Executes tool logic and returns structured JSON with an 'evidence_id'.
        """
        pass

    def get_openai_definition(self) -> Dict[str, Any]:
        """
        Formats tool into standard JSON schema for OpenAI / Ollama tool calling.
        """
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters_schema,
            },
        }


class ToolRegistry:
    """
    Registry managing tool registration, schema extraction, and execution.
    """

    def __init__(self):
        self._tools: Dict[str, BaseTool] = {}
        self._current_context: Optional[ToolContext] = None

    def register(self, tool: BaseTool) -> None:
        self._tools[tool.name] = tool

    def get_tool(self, name: str) -> BaseTool:
        if name not in self._tools:
            raise KeyError(f"Tool '{name}' not found in registry.")
        return self._tools[name]

    def set_context(self, context: ToolContext) -> None:
        self._current_context = context

    def get_context(self) -> ToolContext:
        if self._current_context is None:
            return ToolContext()
        return self._current_context

    def list_tools(self) -> List[BaseTool]:
        return list(self._tools.values())

    def get_tool_definitions(self) -> List[Dict[str, Any]]:
        return [tool.get_openai_definition() for tool in self._tools.values()]

    def execute(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        context: Optional[ToolContext] = None,
    ) -> Dict[str, Any]:
        """
        Executes a registered tool with provided arguments and context.
        """
        ctx = context or self.get_context()
        tool = self.get_tool(tool_name)
        return tool.run(context=ctx, **arguments)
