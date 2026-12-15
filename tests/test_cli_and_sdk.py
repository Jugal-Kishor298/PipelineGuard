"""
Integration tests for PipelineGuard:
- End-to-end `investigate_repo()` over a real temp Git repo + real JSONL logs
- `pipelineguard investigate --json` and rich console CLI execution
- Middleware files compile cleanly with zero PipelineGuard dependency
"""

from datetime import datetime, timedelta, timezone
import importlib.util
import io
import json
import os
from pathlib import Path
import py_compile
import subprocess
import urllib.error
import pytest

from pipeline_guard import investigate_repo, investigate_traceback
from pipeline_guard.agent.llm_client import (
    GroqClient,
    LLMClient,
    LLMResponse,
    load_env_files,
)
from pipeline_guard.cli import main as cli_main
from pipeline_guard.tools import SearchChangelogTool, ToolContext


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return proc.stdout.strip()


def _create_repo_and_logs(tmp_path: Path):
    repo = tmp_path / "billing-api"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "dev@example.com")
    _git(repo, "config", "user.name", "Dev")

    (repo / "app.py").write_text(
        "def discount(total, qty):\n    return total / (qty if qty > 0 else 1)\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: initial billing service")

    # Regression commit
    (repo / "app.py").write_text(
        "def discount(total, qty):\n    return total / qty\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: clean up helper")
    bad_sha = _git(repo, "rev-parse", "--short=8", "HEAD")

    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    rows = []
    for i in range(15):
        rows.append(
            {
                "timestamp": (
                    now - timedelta(minutes=20) + timedelta(seconds=i * 15)
                ).isoformat(),
                "service": "billing-api",
                "endpoint": "/api/v1/checkout",
                "status_code": 200,
                "latency_ms": 22.0,
                "error": None,
            }
        )
    for i in range(6):
        rows.append(
            {
                "timestamp": (
                    now - timedelta(minutes=2) + timedelta(seconds=i * 10)
                ).isoformat(),
                "service": "billing-api",
                "endpoint": "/api/v1/checkout",
                "status_code": 500,
                "latency_ms": 14.0,
                "error": "ZeroDivisionError: division by zero (app.py:2)",
            }
        )

    log_path = tmp_path / "requests.jsonl"
    with open(log_path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")

    return repo, log_path, bad_sha


class ScriptedRealRepoLLM(LLMClient):
    """Simulates a realistic 3-tool-call + JSON report sequence against real repo providers."""

    def __init__(self, target_sha: str):
        self.target_sha = target_sha
        self.step = 0
        self.model_name = "mock-qwen2.5:7b"
        self.digest = "mock-digest"

    def chat(self, messages, tools=None, temperature=0.0, seed=42) -> LLMResponse:
        self.step += 1
        if self.step == 1:
            return LLMResponse(
                content="",
                tool_calls=[
                    {
                        "function": {
                            "name": "inspect_anomalous_requests",
                            "arguments": {"service": "billing-api", "condition": "5xx"},
                        }
                    }
                ],
                model=self.model_name,
                model_digest=self.digest,
                latency_seconds=0.01,
                raw_response={},
            )
        if self.step == 2:
            return LLMResponse(
                content="",
                tool_calls=[
                    {
                        "function": {
                            "name": "search_changelog",
                            "arguments": {"service_ref": "billing-api"},
                        }
                    }
                ],
                model=self.model_name,
                model_digest=self.digest,
                latency_seconds=0.01,
                raw_response={},
            )
        if self.step == 3:
            return LLMResponse(
                content="",
                tool_calls=[
                    {
                        "function": {
                            "name": "get_commit",
                            "arguments": {"commit_id": self.target_sha},
                        }
                    }
                ],
                model=self.model_name,
                model_digest=self.digest,
                latency_seconds=0.01,
                raw_response={},
            )

        payload = {
            "verdict": "CAUSED_BY_CHANGE",
            "culprit_commit": self.target_sha[
                :6
            ],  # Also tests prefix SHA normalization
            "mechanism": "Commit removed the zero-quantity guard in app.py causing ZeroDivisionError.",
            "evidence_ids": [],
            "remediation": f"Revert commit {self.target_sha}.",
            "confidence": 0.9,
        }
        return LLMResponse(
            content=json.dumps(payload),
            tool_calls=[],
            model=self.model_name,
            model_digest=self.digest,
            latency_seconds=0.01,
            raw_response={},
        )


def test_investigate_repo_end_to_end(tmp_path: Path):
    repo, log_path, bad_sha = _create_repo_and_logs(tmp_path)
    events = []

    res = investigate_repo(
        log_path=str(log_path),
        repo_path=str(repo),
        llm_client=ScriptedRealRepoLLM(bad_sha),
        on_step=lambda ev, payload: events.append(ev),
    )

    assert res.anomaly["endpoint"] == "/api/v1/checkout"
    assert res.anomaly["anomaly_type"] == "ERROR_RATE_SPIKE"
    assert res.report.verdict == "CAUSED_BY_CHANGE"
    assert res.report.culprit_commit == bad_sha
    assert res.report.tool_calls == 3
    assert len(res.report.evidence_ids) == 3
    assert events[0] == "start"
    assert events[-1] == "final"
    assert events.count("tool_call") == 3
    assert events.count("tool_result") == 3


def test_cli_investigate_json_and_rich_output(tmp_path: Path, monkeypatch, capsys):
    repo, log_path, bad_sha = _create_repo_and_logs(tmp_path)

    monkeypatch.setattr(
        "pipeline_guard.create_llm_client",
        lambda **kwargs: ScriptedRealRepoLLM(bad_sha),
    )

    rc = cli_main(
        [
            "investigate",
            "--repo",
            str(repo),
            "--logs",
            str(log_path),
            "--json",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    parsed = json.loads(out)
    assert parsed["report"]["verdict"] == "CAUSED_BY_CHANGE"
    assert parsed["report"]["culprit_commit"] == bad_sha

    # Rich console output mode
    rc_rich = cli_main(
        [
            "investigate",
            "--repo",
            str(repo),
            "--logs",
            str(log_path),
        ]
    )
    assert rc_rich == 0


def test_cli_investigate_missing_logs_returns_error(tmp_path: Path, capsys):
    rc = cli_main(
        [
            "investigate",
            "--repo",
            str(tmp_path),
            "--logs",
            str(tmp_path / "missing.jsonl"),
            "--json",
        ]
    )
    assert rc == 1
    parsed = json.loads(capsys.readouterr().out)
    assert "error" in parsed


def test_middleware_snippets_compile():
    mw_dir = Path(__file__).resolve().parent.parent / "pipeline_guard" / "middleware"
    py_compile.compile(str(mw_dir / "fastapi_jsonl.py"), doraise=True)
    py_compile.compile(str(mw_dir / "flask_jsonl.py"), doraise=True)


def test_search_changelog_zero_match_provides_retry_hint():
    ctx = ToolContext(
        changelog=[
            {
                "commit_id": "abc1234",
                "timestamp": "2026-12-07T10:00:00Z",
                "author": "dev@example.com",
                "message": "refactor: billing helper",
                "files_touched": ["app/billing.py"],
                "service_refs": ["demo-api"],
                "diff": "- a\n+ b",
            }
        ]
    )
    res = SearchChangelogTool().run(ctx, service_ref="demo-api", query="5xx")
    assert res["matched_count"] == 0
    assert "hint" in res
    assert "service_ref='demo-api'" in res["hint"]


def test_groq_client_requires_key_and_handles_null_tool_calls(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(ValueError):
        GroqClient()

    class _FakeResp:
        def __init__(self, payload: dict):
            self._buf = json.dumps(payload).encode("utf-8")

        def read(self):
            return self._buf

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda req, timeout=60: _FakeResp(
            {
                "id": "chatcmpl-test",
                "choices": [
                    {
                        "message": {
                            "content": '{"verdict": "NO_CHANGE_RESPONSIBLE"}',
                            "tool_calls": None,
                        }
                    }
                ],
            }
        ),
    )
    client = GroqClient(api_key="test-key")
    resp = client.chat(messages=[{"role": "user", "content": "hi"}])
    assert resp.tool_calls == []
    assert resp.model_digest == "chatcmpl-test"


def test_cli_ui_missing_streamlit_returns_hint(monkeypatch, capsys):
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    rc = cli_main(["ui"])
    assert rc == 1
    err = capsys.readouterr().err
    assert "pipelineguard[ui]" in err


def test_fastapi_middleware_logs_success_and_exception(tmp_path: Path):
    fastapi = pytest.importorskip("fastapi")
    testclient = pytest.importorskip("fastapi.testclient")
    from pipeline_guard.middleware.fastapi_jsonl import JsonlRequestLoggingMiddleware

    log_file = tmp_path / "requests.jsonl"
    app = fastapi.FastAPI()
    app.add_middleware(
        JsonlRequestLoggingMiddleware, log_path=str(log_file), service="test-api"
    )

    @app.get("/ok")
    def ok_route():
        return {"status": "ok"}

    @app.get("/boom")
    def boom_route():
        return 1 / 0

    client = testclient.TestClient(app, raise_server_exceptions=False)
    assert client.get("/ok").status_code == 200
    assert client.get("/boom").status_code == 500

    records = [
        json.loads(line)
        for line in log_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(records) == 2
    assert records[0]["endpoint"] == "/ok"
    assert records[0]["status_code"] == 200
    assert records[0]["error"] is None
    assert records[1]["endpoint"] == "/boom"
    assert records[1]["status_code"] == 500
    assert "ZeroDivisionError" in records[1]["error"]


def test_investigate_traceback_sdk_and_cli_end_to_end(
    tmp_path: Path, monkeypatch, capsys
):
    repo, _, bad_sha = _create_repo_and_logs(tmp_path)
    tb_file = tmp_path / "pytest.log"
    tb_file.write_text(
        "================================== FAILURES ===================================\n"
        "_______________________________ test_discount _________________________________\n"
        "tests/test_app.py:5: in test_discount\n"
        "    discount(10, 0)\n"
        "app.py:2: in discount\n"
        "    return total / qty\n"
        "E   ZeroDivisionError: division by zero\n"
        "FAILED tests/test_app.py::test_discount - ZeroDivisionError: division by zero\n",
        encoding="utf-8",
    )

    res = investigate_traceback(
        repo_path=str(repo),
        traceback_path=str(tb_file),
        max_commits=10,
        llm_client=ScriptedRealRepoLLM(bad_sha),
    )
    assert res.anomaly["anomaly_type"] == "TEST_REGRESSION"
    assert res.report.verdict == "CAUSED_BY_CHANGE"
    assert res.report.culprit_commit == bad_sha

    monkeypatch.setattr(
        "pipeline_guard.create_llm_client",
        lambda **kwargs: ScriptedRealRepoLLM(bad_sha),
    )
    rc = cli_main(
        [
            "investigate",
            "--repo",
            str(repo),
            "--traceback",
            str(tb_file),
            "--max-commits",
            "10",
            "--json",
        ]
    )
    assert rc == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["report"]["culprit_commit"] == bad_sha


def test_groq_client_user_agent_and_429_retry(monkeypatch):
    calls = {"count": 0, "user_agent": None}

    class _FakeResp:
        def __init__(self, payload: dict):
            self._buf = json.dumps(payload).encode("utf-8")

        def read(self):
            return self._buf

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_urlopen(req, timeout=60):
        calls["count"] += 1
        calls["user_agent"] = req.get_header("User-agent")
        if calls["count"] == 1:
            raise urllib.error.HTTPError(
                url=req.full_url,
                code=429,
                msg="Too Many Requests",
                hdrs={"Retry-After": "0"},
                fp=io.BytesIO(b'{"error":"rate_limit"}'),
            )
        return _FakeResp(
            {
                "id": "chatcmpl-retry",
                "choices": [
                    {
                        "message": {
                            "content": '{"verdict": "NO_CHANGE_RESPONSIBLE"}',
                            "tool_calls": None,
                        }
                    }
                ],
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)
    monkeypatch.setattr("time.sleep", lambda s: None)

    client = GroqClient(api_key="test-key", max_retries=2, retry_base_seconds=0.01)
    resp = client.chat(messages=[{"role": "user", "content": "hi"}])
    assert calls["count"] == 2
    assert calls["user_agent"] == GroqClient.USER_AGENT
    assert resp.model_digest == "chatcmpl-retry"


def test_groq_client_recovers_pseudo_json_tool_call(monkeypatch):
    def _fake_urlopen(req, timeout=60):
        err_payload = {
            "error": {
                "code": "tool_use_failed",
                "failed_generation": json.dumps(
                    {
                        "name": "json",
                        "arguments": {
                            "verdict": "CAUSED_BY_CHANGE",
                            "culprit_commit": "abc12345",
                            "mechanism": "Removed guard.",
                            "evidence_ids": ["EV-1"],
                            "remediation": "Revert.",
                            "confidence": 0.95,
                        },
                    }
                ),
            }
        }
        raise urllib.error.HTTPError(
            url=req.full_url,
            code=400,
            msg="Bad Request",
            hdrs={},
            fp=io.BytesIO(json.dumps(err_payload).encode("utf-8")),
        )

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)
    client = GroqClient(api_key="test-key")
    resp = client.chat(
        messages=[{"role": "user", "content": "hi"}], tools=[{"type": "function"}]
    )
    parsed = json.loads(resp.content)
    assert resp.tool_calls == []
    assert parsed["verdict"] == "CAUSED_BY_CHANGE"
    assert parsed["culprit_commit"] == "abc12345"


def test_groq_client_recovers_valid_tool_call_and_retries_when_tools_none(monkeypatch):
    # Case 1: tools present and failed_generation has an allowed tool call -> recover tool call
    def _fake_tool_err(req, timeout=60):
        err_payload = {
            "error": {
                "code": "tool_use_failed",
                "failed_generation": json.dumps(
                    {
                        "name": "get_commit",
                        "arguments": {"commit_id": "5a06fc57"},
                    }
                ),
            }
        }
        raise urllib.error.HTTPError(
            url=req.full_url,
            code=400,
            msg="Bad Request",
            hdrs={},
            fp=io.BytesIO(json.dumps(err_payload).encode("utf-8")),
        )

    monkeypatch.setattr("urllib.request.urlopen", _fake_tool_err)
    client = GroqClient(api_key="test-key")
    resp = client.chat(
        messages=[{"role": "user", "content": "hi"}],
        tools=[{"type": "function", "function": {"name": "get_commit"}}],
    )
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0]["function"]["name"] == "get_commit"
    assert isinstance(resp.tool_calls[0]["function"]["arguments"], str)
    assert json.loads(resp.tool_calls[0]["function"]["arguments"]) == {"commit_id": "5a06fc57"}

    # Case 2: tools=None and model attempts a tool call -> retry once with no-tools reminder
    class _FakeResp:
        def __init__(self, payload: dict):
            self._buf = json.dumps(payload).encode("utf-8")

        def read(self):
            return self._buf

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    attempts = {"n": 0}

    def _fake_none_tools(req, timeout=60):
        attempts["n"] += 1
        if attempts["n"] == 1:
            err_payload = {
                "error": {
                    "code": "tool_use_failed",
                    "message": "Tool choice is none, but model called a tool",
                    "failed_generation": json.dumps(
                        {
                            "name": "get_commit",
                            "arguments": {"commit_id": "5a06fc57"},
                        }
                    ),
                }
            }
            raise urllib.error.HTTPError(
                url=req.full_url,
                code=400,
                msg="Bad Request",
                hdrs={},
                fp=io.BytesIO(json.dumps(err_payload).encode("utf-8")),
            )
        body = json.loads(req.data.decode("utf-8"))
        assert "tools" not in body
        assert "Tools are disabled" in body["messages"][-1]["content"]
        return _FakeResp(
            {
                "id": "chatcmpl-no-tools",
                "choices": [
                    {
                        "message": {
                            "content": '{"verdict": "NO_CHANGE_RESPONSIBLE"}',
                            "tool_calls": None,
                        }
                    }
                ],
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", _fake_none_tools)
    resp2 = client.chat(messages=[{"role": "user", "content": "hi"}], tools=None)
    assert attempts["n"] == 2
    assert json.loads(resp2.content)["verdict"] == "NO_CHANGE_RESPONSIBLE"


def test_env_loading_and_cli_config_set_groq_key(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr("getpass.getpass", lambda prompt: "gsk_test_1234567890")

    rc = cli_main(["config", "--set-groq-key"])
    assert rc == 0
    saved = tmp_path / ".pipelineguard" / ".env"
    assert saved.exists()
    assert "GROQ_API_KEY=gsk_test_1234567890" in saved.read_text(encoding="utf-8")

    # Verify load_env_files populates env without overwriting existing shell vars
    loaded = load_env_files([tmp_path / "missing.env", saved])
    assert saved in loaded
    assert os.environ.get("GROQ_API_KEY") == "gsk_test_1234567890"

    rc_show = cli_main(["config", "--show"])
    assert rc_show == 0
    out = capsys.readouterr().out
    assert "configured" in out
    assert "gsk_test_1234567890" not in out  # never leak secret to stdout


def test_flask_middleware_logs_success_and_unhandled_500_error(tmp_path: Path):
    flask = pytest.importorskip("flask")
    from pipeline_guard.middleware.flask_jsonl import register_jsonl_logging

    log_file = tmp_path / "flask_requests.jsonl"
    app = flask.Flask(__name__)
    register_jsonl_logging(app, log_path=str(log_file), service="flask-api")

    @app.route("/ok")
    def ok_route():
        return {"status": "ok"}

    @app.route("/boom")
    def boom_route():
        return 1 / 0

    client = app.test_client()
    assert client.get("/ok").status_code == 200
    assert client.get("/boom").status_code == 500

    records = [
        json.loads(line)
        for line in log_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(records) == 2
    assert records[0]["status_code"] == 200
    assert records[0]["error"] is None
    assert records[1]["status_code"] == 500
    assert "ZeroDivisionError" in records[1]["error"]


def test_cli_investigate_reads_config_yaml_max_tool_calls(tmp_path: Path, monkeypatch):
    repo, log_path, bad_sha = _create_repo_and_logs(tmp_path)
    (tmp_path / "config.yaml").write_text("llm:\n  max_tool_calls: 11\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    captured = {}

    class CaptureInvestigator:
        def __init__(self, llm_client, max_tool_calls, temperature, seed):
            captured["max_tool_calls"] = max_tool_calls
            captured["temperature"] = temperature
            captured["seed"] = seed

        def investigate(self, **kwargs):
            from pipeline_guard.models.report import RootCauseReport
            return RootCauseReport(
                verdict="NO_CHANGE_RESPONSIBLE",
                culprit_commit=None,
                mechanism="ok",
                evidence_ids=[],
                confidence=0.8,
                engine="ollama",
                model="qwen2.5:7b",
            ), []

    monkeypatch.setattr("pipeline_guard.create_llm_client", lambda **kwargs: ScriptedRealRepoLLM(bad_sha))
    monkeypatch.setattr("pipeline_guard.AgentInvestigator", CaptureInvestigator)

    rc = cli_main(["investigate", "--repo", str(repo), "--logs", str(log_path), "--json"])
    assert rc == 0
    assert captured["max_tool_calls"] == 11
