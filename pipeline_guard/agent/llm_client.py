"""
LLM Client abstraction for PipelineGuard.
Supports OllamaClient (default) and GroqClient (optional).
Strictly NO silent fallbacks. Every call records model name and digest.
"""

import http.client
import os
import json
from pathlib import Path
import time
import urllib.request
import urllib.error
from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional
from dataclasses import dataclass


def _parse_env_file(path: Path) -> Dict[str, str]:
    """Parse KEY=VALUE pairs from a .env file without external dependencies."""
    parsed: Dict[str, str] = {}
    if not path.exists() or not path.is_file():
        return parsed
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        if key:
            parsed[key] = val
    return parsed


def load_env_files(paths: Optional[List[Path]] = None) -> List[Path]:
    """
    Load environment variables from .env files without overwriting existing env vars.
    Search order (highest precedence after process env):
      1. ./.env (current working directory)
      2. ~/.pipelineguard/.env (user-level persistent config)
    """
    candidates = paths if paths is not None else [
        Path.cwd() / ".env",
        Path.home() / ".pipelineguard" / ".env",
    ]
    loaded: List[Path] = []
    for candidate in candidates:
        values = _parse_env_file(candidate)
        if values:
            for k, v in values.items():
                if v:
                    os.environ.setdefault(k, v)
            loaded.append(candidate)
    return loaded


@dataclass
class LLMResponse:
    content: str
    tool_calls: List[Dict[str, Any]]
    model: str
    model_digest: Optional[str]
    latency_seconds: float
    raw_response: Dict[str, Any]


class LLMClient(ABC):
    """Abstract interface for LLM interaction."""

    engine: str = "unknown"

    @abstractmethod
    def chat(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: float = 0.0,
        seed: int = 42
    ) -> LLMResponse:
        pass


class OllamaClient(LLMClient):
    """
    Ollama LLM implementation.
    Queries local Ollama endpoint and attaches exact SHA digest per call.
    """

    engine = "ollama"

    def __init__(
        self,
        model_name: str = "qwen2.5:7b",
        base_url: str = "http://localhost:11434",
        timeout: float = 600.0,
    ):
        self.model_name = model_name
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.chat_url = f"{self.base_url}/api/chat"
        self.show_url = f"{self.base_url}/api/show"
        self.digest: Optional[str] = self._fetch_model_digest()

    def _fetch_model_digest(self) -> Optional[str]:
        try:
            req = urllib.request.Request(
                self.show_url,
                data=json.dumps({"name": self.model_name}).encode("utf-8"),
                headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data.get("details", {}).get("parent_model") or data.get("digest") or data.get("details", {}).get("digest")
        except Exception:
            # Attempt tag fallback
            try:
                tags_url = f"{self.base_url}/api/tags"
                with urllib.request.urlopen(tags_url, timeout=5) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    for m in data.get("models", []):
                        if m.get("name") == self.model_name or m.get("model") == self.model_name:
                            return m.get("digest")
            except Exception:
                pass
        return None

    def chat(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: float = 0.0,
        seed: int = 42
    ) -> LLMResponse:
        payload = {
            "model": self.model_name,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": temperature,
                "seed": seed,
                "num_ctx": 8192,
                "num_predict": 512,
            }
        }
        if tools:
            payload["tools"] = tools

        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.chat_url, data=data, headers={"Content-Type": "application/json"})

        start_time = time.time()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                elapsed = time.time() - start_time
                res = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            # No silent fallbacks. Failures are explicit.
            raise RuntimeError(f"Ollama API request failed for model '{self.model_name}': {e}") from e

        message = res.get("message", {})
        content = message.get("content", "") or ""
        tool_calls = message.get("tool_calls") or []

        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            model=self.model_name,
            model_digest=self.digest,
            latency_seconds=round(elapsed, 3),
            raw_response=res
        )


class GroqClient(LLMClient):
    """
    Groq LLM implementation (optional secondary engine).
    Requires GROQ_API_KEY environment variable. Never logs key.
    """

    DEFAULT_MODEL = "openai/gpt-oss-120b"
    USER_AGENT = "pipelineguard/0.2.0"
    engine = "groq"

    def __init__(
        self,
        model_name: str = DEFAULT_MODEL,
        api_key: Optional[str] = None,
        max_retries: int = 4,
        retry_base_seconds: float = 2.0,
        timeout: float = 60.0,
    ):
        self.model_name = model_name
        self.api_key = api_key or os.environ.get("GROQ_API_KEY")
        self.max_retries = max_retries
        self.retry_base_seconds = retry_base_seconds
        self.timeout = timeout
        if not self.api_key:
            raise ValueError(
                "GROQ_API_KEY is required for GroqClient but was not provided. "
                "Set GROQ_API_KEY in your environment, create ./.env, or run "
                "`pipelineguard config --set-groq-key` (saves to ~/.pipelineguard/.env). "
                "Get a key at https://console.groq.com/keys."
            )

    @staticmethod
    def _parse_tool_use_failed(body: str) -> Optional[Dict[str, Any]]:
        """Parse Groq's `tool_use_failed` failed_generation JSON if present."""
        try:
            err_obj = json.loads(body).get("error", {})
        except Exception:
            return None
        if err_obj.get("code") != "tool_use_failed":
            return None
        raw_gen = err_obj.get("failed_generation")
        if not raw_gen or not isinstance(raw_gen, str):
            return None
        try:
            gen_obj = json.loads(raw_gen)
        except Exception:
            return None
        if not isinstance(gen_obj, dict):
            return None
        args = gen_obj.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except Exception:
                return None
        if not isinstance(args, dict):
            return None
        return {"name": gen_obj.get("name"), "arguments": args}

    def chat(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: float = 0.0,
        seed: int = 42
    ) -> LLMResponse:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "User-Agent": self.USER_AGENT,
        }
        payload: Dict[str, Any] = {
            "model": self.model_name,
            "messages": list(messages),
            "temperature": temperature,
            "seed": seed,
        }
        if tools:
            payload["tools"] = tools

        allowed_tools = {
            t["function"]["name"]
            for t in (tools or [])
            if isinstance(t, dict) and isinstance(t.get("function"), dict) and t["function"].get("name")
        }
        tool_retry_used = False
        data = json.dumps(payload).encode("utf-8")

        res: Optional[Dict[str, Any]] = None
        elapsed = 0.0
        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(
                "https://api.groq.com/openai/v1/chat/completions",
                data=data,
                headers=headers,
            )
            start_time = time.time()
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    elapsed = time.time() - start_time
                    res = json.loads(resp.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as e:
                body = ""
                try:
                    body = e.read().decode("utf-8", errors="replace")
                except Exception:
                    pass
                if e.code == 400 and body:
                    parsed_failed = self._parse_tool_use_failed(body)
                    if parsed_failed:
                        args = parsed_failed["arguments"]
                        if "verdict" in args:
                            elapsed = time.time() - start_time
                            return LLMResponse(
                                content=json.dumps(args),
                                tool_calls=[],
                                model=self.model_name,
                                model_digest=None,
                                latency_seconds=round(elapsed, 3),
                                raw_response={"recovered_from_tool_use_failed": True},
                            )
                        fn_name = parsed_failed.get("name")
                        if tools and fn_name in allowed_tools:
                            elapsed = time.time() - start_time
                            return LLMResponse(
                                content="",
                                tool_calls=[{
                                    "id": "call_recovered_0",
                                    "type": "function",
                                    "function": {"name": fn_name, "arguments": json.dumps(args)},
                                }],
                                model=self.model_name,
                                model_digest=None,
                                latency_seconds=round(elapsed, 3),
                                raw_response={"recovered_tool_call_from_tool_use_failed": True},
                            )
                    if "tool_use_failed" in body and not tool_retry_used and attempt < self.max_retries:
                        tool_retry_used = True
                        reminder = (
                            "Tools are disabled for this final step. Do not call any tool. "
                            "Output ONLY the final RootCauseReport JSON object."
                            if not tools
                            else "Your previous tool call was rejected. Either call an allowed tool with valid JSON arguments or output ONLY the final RootCauseReport JSON object."
                        )
                        payload["messages"] = list(payload["messages"]) + [{"role": "user", "content": reminder}]
                        data = json.dumps(payload).encode("utf-8")
                        continue
                if e.code in (429, 502, 503, 504) and attempt < self.max_retries:
                    retry_after = e.headers.get("Retry-After") if e.headers else None
                    try:
                        delay = float(retry_after) if retry_after else self.retry_base_seconds * (2 ** attempt)
                    except ValueError:
                        delay = self.retry_base_seconds * (2 ** attempt)
                    time.sleep(min(max(delay, 0.5), 60.0))
                    continue
                detail = f": {body}" if body else f": {e}"
                raise RuntimeError(
                    f"Groq API request failed for model '{self.model_name}' (HTTP {e.code}){detail}"
                ) from e
            except (http.client.HTTPException, urllib.error.URLError, TimeoutError) as e:
                if attempt < self.max_retries:
                    time.sleep(min(self.retry_base_seconds * (2 ** attempt), 30.0))
                    continue
                raise RuntimeError(f"Groq API request failed for model '{self.model_name}': {e}") from e
            except Exception as e:
                # No silent fallbacks to Ollama or baseline. Explicit failure.
                raise RuntimeError(f"Groq API request failed for model '{self.model_name}': {e}") from e

        assert res is not None
        choice = res.get("choices", [{}])[0].get("message", {})
        content = choice.get("content", "") or ""
        tool_calls = choice.get("tool_calls") or []

        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            model=self.model_name,
            model_digest=res.get("id"),
            latency_seconds=round(elapsed, 3),
            raw_response=res
        )
