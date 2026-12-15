"""
Unit tests for AgentInvestigator and ReAct loop.
Verifies bounded tool budget, JSON repair retry, forced finalization,
and strict citation / hallucination constraints using deterministic mock LLM.
"""

import json
import pytest
from pipeline_guard.agent import AgentInvestigator, LLMClient, LLMResponse
from pipeline_guard.models.report import validate_report, RootCauseReport


class MockReActLLMClient(LLMClient):
    """
    Mock LLM client that simulates:
    Step 1: calling get_historical_error_rate
    Step 2: calling search_changelog
    Step 3: returning final RootCauseReport JSON
    """

    def __init__(
        self, should_fail_first_json: bool = False, hallucinate_commit: bool = False
    ):
        self.call_count = 0
        self.should_fail_first_json = should_fail_first_json
        self.hallucinate_commit = hallucinate_commit
        self.model_name = "qwen2.5:7b"
        self.digest = "845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e"

    def chat(self, messages, tools=None, temperature=0.0, seed=42) -> LLMResponse:
        self.call_count += 1

        if self.call_count == 1:
            # Emit tool call for get_historical_error_rate
            return LLMResponse(
                content="I will check baseline error rate.",
                tool_calls=[
                    {
                        "function": {
                            "name": "get_historical_error_rate",
                            "arguments": {
                                "service": "auth-service",
                                "endpoint": "/api/v1/login",
                            },
                        }
                    }
                ],
                model=self.model_name,
                model_digest=self.digest,
                latency_seconds=0.1,
                raw_response={},
            )
        elif self.call_count == 2:
            # Emit tool call for search_changelog
            return LLMResponse(
                content="Now searching changelog for auth-service.",
                tool_calls=[
                    {
                        "function": {
                            "name": "search_changelog",
                            "arguments": {"service_ref": "auth-service"},
                        }
                    }
                ],
                model=self.model_name,
                model_digest=self.digest,
                latency_seconds=0.1,
                raw_response={},
            )
        else:
            if self.should_fail_first_json and self.call_count == 3:
                return LLMResponse(
                    content="This is not valid JSON at all!",
                    tool_calls=[],
                    model=self.model_name,
                    model_digest=self.digest,
                    latency_seconds=0.1,
                    raw_response={},
                )

            culprit = (
                "hallucinated_commit_xyz" if self.hallucinate_commit else "a19f3b4"
            )
            final_json = {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": culprit,
                "mechanism": "Null guard removed from login handler caused 5xx errors.",
                "evidence_ids": [],
                "remediation": "Revert commit.",
                "confidence": 0.8,
            }
            return LLMResponse(
                content=json.dumps(final_json),
                tool_calls=[],
                model=self.model_name,
                model_digest=self.digest,
                latency_seconds=0.1,
                raw_response={},
            )


@pytest.fixture
def sample_scenario():
    return {
        "anomaly": {
            "service": "auth-service",
            "endpoint": "/api/v1/login",
            "metric": "error_rate_5xx",
            "observed_value": 0.28,
            "anomaly_type": "ERROR_RATE_SPIKE",
        },
        "changelog": [
            {
                "commit_id": "a19f3b4",
                "timestamp": "2026-11-18T14:15:00Z",
                "author": "alice@company.com",
                "message": "refactor(auth): simplify login handler exception path",
                "files_touched": ["services/auth/login_handler.py"],
                "service_refs": ["auth-service"],
                "diff": "- if user is None:\n-     raise HTTPException(status_code=404)\n+ # removed null guard",
            }
        ],
    }


def test_agent_investigator_react_flow(sample_scenario):
    mock_client = MockReActLLMClient()
    agent = AgentInvestigator(llm_client=mock_client, max_tool_calls=5)

    report, tool_outputs = agent.investigate(
        sample_scenario["anomaly"], sample_scenario["changelog"]
    )

    assert isinstance(report, RootCauseReport)
    assert report.verdict == "CAUSED_BY_CHANGE"
    assert report.culprit_commit == "a19f3b4"
    assert report.tool_calls == 2
    assert len(tool_outputs) == 2
    assert report.confidence > 0.0

    # Ensure evidence IDs cited are valid
    valid_eids = [to["evidence_id"] for to in tool_outputs if "evidence_id" in to]
    is_valid, errors = validate_report(report, sample_scenario["changelog"], valid_eids)
    assert is_valid, f"Validation errors: {errors}"


def test_agent_json_repair_retry(sample_scenario):
    # Tests that when model emits malformed text initially, retry recovers valid JSON
    mock_client = MockReActLLMClient(should_fail_first_json=True)
    agent = AgentInvestigator(llm_client=mock_client, max_tool_calls=5)

    report, tool_outputs = agent.investigate(
        sample_scenario["anomaly"], sample_scenario["changelog"]
    )

    assert report.verdict == "CAUSED_BY_CHANGE"
    assert report.culprit_commit == "a19f3b4"
    assert mock_client.call_count == 4  # 2 tool calls + 1 malformed + 1 repaired


def test_agent_hallucinated_commit_rejection(sample_scenario):
    # Tests that when model hallucinates a commit ID not in changelog, verdict is forced to INSUFFICIENT_EVIDENCE
    mock_client = MockReActLLMClient(hallucinate_commit=True)
    agent = AgentInvestigator(llm_client=mock_client, max_tool_calls=5)

    report, _ = agent.investigate(
        sample_scenario["anomaly"], sample_scenario["changelog"]
    )

    assert report.verdict == "INSUFFICIENT_EVIDENCE"
    assert report.culprit_commit is None


def test_agent_budget_exhaustion_slices_batched_tool_calls_and_sets_engine(sample_scenario):
    class BatchedToolLLM(LLMClient):
        engine = "groq"
        model_name = "openai/gpt-oss-120b"
        digest = "groq-id"

        def __init__(self):
            self.calls = 0

        def chat(self, messages, tools=None, temperature=0.0, seed=42) -> LLMResponse:
            self.calls += 1
            if self.calls == 1:
                return LLMResponse(
                    content="",
                    tool_calls=[
                        {"id": "tc1", "function": {"name": "get_historical_error_rate", "arguments": {"service": "auth-service", "endpoint": "/api/v1/login"}}},
                        {"id": "tc2", "function": {"name": "search_changelog", "arguments": {"service_ref": "auth-service"}}},
                    ],
                    model=self.model_name,
                    model_digest=self.digest,
                    latency_seconds=0.01,
                    raw_response={},
                )
            # Forced finalization: assistant message must have only 1 tool_call matching the 1 tool reply
            assistant_msg = next(m for m in messages if m.get("role") == "assistant")
            tool_msgs = [m for m in messages if m.get("role") == "tool"]
            assert len(assistant_msg["tool_calls"]) == 1
            assert len(tool_msgs) == 1
            assert tools is None
            return LLMResponse(
                content=json.dumps({
                    "verdict": "NO_CHANGE_RESPONSIBLE",
                    "culprit_commit": None,
                    "mechanism": "Within normal baseline.",
                    "evidence_ids": [],
                    "remediation": None,
                    "confidence": 0.9,
                }),
                tool_calls=[],
                model=self.model_name,
                model_digest=self.digest,
                latency_seconds=0.01,
                raw_response={},
            )

    agent = AgentInvestigator(llm_client=BatchedToolLLM(), max_tool_calls=1)
    report, tool_outputs = agent.investigate(
        sample_scenario["anomaly"], sample_scenario["changelog"]
    )
    assert report.verdict == "NO_CHANGE_RESPONSIBLE"
    assert report.engine == "groq"
    assert report.model == "openai/gpt-oss-120b"
    assert report.tool_calls == 1
    assert len(tool_outputs) == 1
    assert report.confidence == 0.95


def test_agent_rejects_whitespace_or_one_char_culprit(sample_scenario):
    class BadCulpritLLM(LLMClient):
        engine = "ollama"
        model_name = "qwen2.5:7b"
        digest = "d"

        def __init__(self, bad_id: str):
            self.bad_id = bad_id

        def chat(self, messages, tools=None, temperature=0.0, seed=42) -> LLMResponse:
            return LLMResponse(
                content=json.dumps({
                    "verdict": "CAUSED_BY_CHANGE",
                    "culprit_commit": self.bad_id,
                    "mechanism": "Guessed commit.",
                    "evidence_ids": [],
                    "remediation": None,
                    "confidence": 0.9,
                }),
                tool_calls=[],
                model=self.model_name,
                model_digest=self.digest,
                latency_seconds=0.01,
                raw_response={},
            )

    for bad in (" ", "a", "a19f3b4_fake"):
        agent = AgentInvestigator(llm_client=BadCulpritLLM(bad), max_tool_calls=2)
        report, _ = agent.investigate(sample_scenario["anomaly"], sample_scenario["changelog"])
        assert report.verdict == "INSUFFICIENT_EVIDENCE"
        assert report.culprit_commit is None
        assert report.confidence == 0.1
