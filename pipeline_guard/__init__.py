"""
PipelineGuard core package & Python SDK.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
import yaml

from pipeline_guard.agent import (
    AgentInvestigator,
    GroqClient,
    LLMClient,
    OllamaClient,
    load_env_files,
)
from pipeline_guard.models.report import RootCauseReport
from pipeline_guard.providers import (
    GitRepoProvider,
    JsonlLogTelemetryProvider,
    PytestTracebackTelemetryProvider,
)

__version__ = "0.2.0"


@dataclass
class InvestigationResult:
    """Structured result returned by `investigate_repo()`."""

    anomaly: Dict[str, Any]
    report: RootCauseReport
    tool_outputs: List[Dict[str, Any]]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "anomaly": self.anomaly,
            "report": self.report.model_dump(),
            "tool_outputs": self.tool_outputs,
        }


def load_config(config_path: Optional[str] = None) -> Dict[str, Any]:
    """Loads config.yaml (CWD or ~/.pipelineguard/config.yaml) if present, else defaults."""
    defaults: Dict[str, Any] = {
        "llm": {
            "provider": "ollama",
            "model": "qwen2.5:7b",
            "temperature": 0.0,
            "seed": 42,
            "max_tool_calls": 6,
            "ollama_url": "http://localhost:11434",
        }
    }
    candidates = (
        [Path(config_path)]
        if config_path
        else [Path.cwd() / "config.yaml", Path.home() / ".pipelineguard" / "config.yaml"]
    )
    for candidate in candidates:
        if candidate.exists() and candidate.is_file():
            with open(candidate, "r", encoding="utf-8") as f:
                loaded = yaml.safe_load(f) or {}
            if isinstance(loaded, dict):
                for section, values in loaded.items():
                    if isinstance(values, dict) and isinstance(defaults.get(section), dict):
                        defaults[section].update(values)
                    else:
                        defaults[section] = values
            break
    return defaults


def create_llm_client(
    provider: str = "ollama",
    model: Optional[str] = None,
    ollama_url: str = "http://localhost:11434",
    api_key: Optional[str] = None,
) -> LLMClient:
    """Instantiates either OllamaClient or GroqClient."""
    prov = provider.lower().strip()
    if prov == "ollama":
        return OllamaClient(
            model_name=model or "qwen2.5:7b",
            base_url=ollama_url,
        )
    if prov == "groq":
        load_env_files()
        return GroqClient(
            model_name=model or GroqClient.DEFAULT_MODEL,
            api_key=api_key,
        )
    raise ValueError(f"Unsupported LLM provider '{provider}'. Expected 'ollama' or 'groq'.")


def _run_with_providers(
    git_provider: GitRepoProvider,
    telemetry_provider: Any,
    service: Optional[str] = None,
    endpoint: Optional[str] = None,
    symptom: Optional[str] = None,
    provider: str = "ollama",
    model: Optional[str] = None,
    ollama_url: str = "http://localhost:11434",
    max_tool_calls: int = 6,
    temperature: float = 0.0,
    seed: int = 42,
    llm_client: Optional[LLMClient] = None,
    on_step: Optional[Callable[[str, Dict[str, Any]], None]] = None,
) -> InvestigationResult:
    anomalies = telemetry_provider.detect_anomalies(
        service=service,
        endpoint=endpoint,
        symptom=symptom,
    )
    if not anomalies:
        raise ValueError(
            "No anomalies detected in telemetry input. Pass `endpoint` or `symptom` to target a specific failure."
        )

    primary_anomaly = anomalies[0]
    client = llm_client or create_llm_client(
        provider=provider,
        model=model,
        ollama_url=ollama_url,
    )
    investigator = AgentInvestigator(
        llm_client=client,
        max_tool_calls=max_tool_calls,
        temperature=temperature,
        seed=seed,
    )
    report, tool_outputs = investigator.investigate(
        anomaly=primary_anomaly,
        changelog=[],
        changelog_provider=git_provider,
        telemetry_provider=telemetry_provider,
        on_step=on_step,
    )
    return InvestigationResult(
        anomaly=primary_anomaly,
        report=report,
        tool_outputs=tool_outputs,
    )


def investigate_repo(
    log_path: Optional[str] = None,
    repo_path: str = ".",
    service: Optional[str] = None,
    endpoint: Optional[str] = None,
    symptom: Optional[str] = None,
    since: Optional[str] = None,
    max_commits: int = 30,
    incident_window_minutes: int = 10,
    baseline_window_minutes: Optional[int] = None,
    provider: str = "ollama",
    model: Optional[str] = None,
    ollama_url: str = "http://localhost:11434",
    max_tool_calls: int = 6,
    temperature: float = 0.0,
    seed: int = 42,
    llm_client: Optional[LLMClient] = None,
    on_step: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    traceback_path: Optional[str] = None,
    traceback_text: Optional[str] = None,
) -> InvestigationResult:
    """
    High-level Python SDK entry point to investigate an incident on a real Git repository
    backed by JSONL request logs or pytest/Python traceback output.
    """
    if bool(log_path) == bool(traceback_path or traceback_text):
        raise ValueError("Provide either `log_path` or `traceback_path`/`traceback_text` (not both or neither).")

    git_provider = GitRepoProvider(
        repo_path=repo_path,
        max_commits=max_commits,
        since=since,
        default_service=service,
    )
    if log_path:
        telemetry_provider = JsonlLogTelemetryProvider(
            log_path=log_path,
            default_service=git_provider.default_service,
            incident_window_minutes=incident_window_minutes,
            baseline_window_minutes=baseline_window_minutes,
        )
    elif traceback_path:
        telemetry_provider = PytestTracebackTelemetryProvider.from_file(
            traceback_path=traceback_path,
            service_name=git_provider.default_service,
            repo_path=str(git_provider.repo_path),
        )
    else:
        telemetry_provider = PytestTracebackTelemetryProvider(
            traceback_text=traceback_text or "",
            service_name=git_provider.default_service,
            repo_path=str(git_provider.repo_path),
        )

    return _run_with_providers(
        git_provider=git_provider,
        telemetry_provider=telemetry_provider,
        service=service,
        endpoint=endpoint,
        symptom=symptom,
        provider=provider,
        model=model,
        ollama_url=ollama_url,
        max_tool_calls=max_tool_calls,
        temperature=temperature,
        seed=seed,
        llm_client=llm_client,
        on_step=on_step,
    )


def investigate_traceback(
    repo_path: str = ".",
    traceback_text: Optional[str] = None,
    traceback_path: Optional[str] = None,
    service: Optional[str] = None,
    endpoint: Optional[str] = None,
    symptom: Optional[str] = None,
    since: Optional[str] = None,
    max_commits: int = 10,
    provider: str = "ollama",
    model: Optional[str] = None,
    ollama_url: str = "http://localhost:11434",
    max_tool_calls: int = 6,
    temperature: float = 0.0,
    seed: int = 42,
    llm_client: Optional[LLMClient] = None,
    on_step: Optional[Callable[[str, Dict[str, Any]], None]] = None,
) -> InvestigationResult:
    """Investigate a pytest/Python traceback regression against the last `max_commits` Git commits."""
    return investigate_repo(
        log_path=None,
        repo_path=repo_path,
        service=service,
        endpoint=endpoint,
        symptom=symptom,
        since=since,
        max_commits=max_commits,
        provider=provider,
        model=model,
        ollama_url=ollama_url,
        max_tool_calls=max_tool_calls,
        temperature=temperature,
        seed=seed,
        llm_client=llm_client,
        on_step=on_step,
        traceback_path=traceback_path,
        traceback_text=traceback_text,
    )


__all__ = [
    "__version__",
    "InvestigationResult",
    "create_llm_client",
    "investigate_repo",
    "investigate_traceback",
    "load_config",
    "load_env_files",
]
