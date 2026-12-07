"""
AgentInvestigator for PipelineGuard.
Implements bounded ReAct tool-calling loop with local/remote LLM (Ollama or Groq),
configurable tool budget, one JSON-repair retry, forced finalization, and evidence calibration.
"""

import hashlib
import importlib.resources
import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from pipeline_guard.agent.llm_client import LLMClient, OllamaClient
from pipeline_guard.baseline.base import BaseInvestigator
from pipeline_guard.models.commit import CommitRecord
from pipeline_guard.models.report import RootCauseReport
from pipeline_guard.providers.base import ChangelogProvider, TelemetryProvider
from pipeline_guard.tools import ToolContext, ToolRegistry, default_tool_registry


PROMPT_PATH = importlib.resources.files("pipeline_guard.prompts").joinpath("system_prompt.txt")


def load_system_prompt() -> Tuple[str, str]:
    """Loads system prompt and returns (prompt_text, sha256_hash)."""
    text = PROMPT_PATH.read_text(encoding="utf-8")
    p_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return text, p_hash


def _truncate_diff(diff_text: str, limit: int = 3000) -> str:
    """Truncates large diffs cleanly on line boundaries."""
    if len(diff_text) <= limit:
        return diff_text
    lines = diff_text.splitlines(keepends=True)
    kept: List[str] = []
    size = 0
    for line in lines:
        if size + len(line) > limit:
            break
        kept.append(line)
        size += len(line)
    if not kept:
        return diff_text[:limit] + "\n...[truncated]"
    return "".join(kept).rstrip("\n") + "\n...[truncated]"


class AgentInvestigator(BaseInvestigator):
    """
    Bounded ReAct investigator powered by an LLMClient (Ollama or Groq).
    Enforces investigation guardrails:
    - Bounded tool call budget
    - One JSON-repair retry on malformed output
    - Forced-finalization on tool budget exhaustion
    - Hallucination checks against changelog / ChangelogProvider
    """

    def __init__(
        self,
        llm_client: Optional[LLMClient] = None,
        tool_registry: Optional[ToolRegistry] = None,
        max_tool_calls: int = 8,
        temperature: float = 0.0,
        seed: int = 42,
    ):
        self.client = llm_client or OllamaClient()
        self.registry = tool_registry or default_tool_registry
        self.max_tool_calls = max_tool_calls
        self.temperature = temperature
        self.seed = seed
        self.system_prompt, self.prompt_hash = load_system_prompt()

    def investigate(
        self,
        anomaly: Dict[str, Any],
        changelog: List[Dict[str, Any]],
        changelog_provider: Optional[ChangelogProvider] = None,
        telemetry_provider: Optional[TelemetryProvider] = None,
        on_step: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    ) -> Tuple[RootCauseReport, List[Dict[str, Any]]]:
        ctx = ToolContext(
            anomaly=anomaly,
            changelog=changelog,
            changelog_provider=changelog_provider,
            telemetry_provider=telemetry_provider,
        )
        effective_changelog = (
            changelog
            if changelog
            else [c.model_dump() for c in ctx.changelog_provider.list_commits()]
        )

        tool_outputs: List[Dict[str, Any]] = []
        valid_evidence_ids: List[str] = []

        user_message_text = (
            f"Production Anomaly Detected:\n"
            f"- Service: {anomaly.get('service')}\n"
            f"- Endpoint: {anomaly.get('endpoint')}\n"
            f"- Metric: {anomaly.get('metric')}\n"
            f"- Observed Value: {anomaly.get('observed_value')}\n"
            f"- Anomaly Type: {anomaly.get('anomaly_type')}\n\n"
            f"Please investigate using available tools to determine if a recent deployment caused this."
        )

        messages: List[Dict[str, Any]] = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": user_message_text},
        ]

        tool_defs = self.registry.get_tool_definitions()
        tool_budget = self.max_tool_calls
        tool_call_count = 0
        final_response_content = None

        if on_step:
            on_step("start", {"anomaly": anomaly, "model": getattr(self.client, "model_name", "unknown")})

        try:
            while tool_budget > 0:
                resp = self.client.chat(
                    messages=messages,
                    tools=tool_defs if tool_budget > 0 else None,
                    temperature=self.temperature,
                    seed=self.seed,
                )

                if resp.tool_calls:
                    messages.append({
                        "role": "assistant",
                        "content": resp.content or "",
                        "tool_calls": resp.tool_calls,
                    })

                    for tc in resp.tool_calls:
                        if tool_budget <= 0:
                            break

                        func = tc.get("function", {})
                        fn_name = func.get("name")
                        fn_args = func.get("arguments", {})
                        if isinstance(fn_args, str):
                            try:
                                fn_args = json.loads(fn_args)
                            except Exception:
                                fn_args = {}

                        tool_budget -= 1
                        tool_call_count += 1

                        if on_step:
                            on_step("tool_call", {
                                "step": tool_call_count,
                                "tool": fn_name,
                                "arguments": fn_args,
                            })

                        try:
                            res = self.registry.execute(fn_name, fn_args, context=ctx)
                        except Exception as err:
                            res = {"error": f"Tool execution failed: {err}"}

                        if "tool" not in res and fn_name:
                            res["tool"] = fn_name

                        tool_outputs.append(res)
                        if "evidence_id" in res:
                            valid_evidence_ids.append(res["evidence_id"])

                        if on_step:
                            on_step("tool_result", {
                                "step": tool_call_count,
                                "tool": fn_name,
                                "evidence_id": res.get("evidence_id"),
                                "error": res.get("error"),
                            })

                        compact_res = dict(res)
                        if "diff" in compact_res and isinstance(compact_res["diff"], str):
                            compact_res["diff"] = _truncate_diff(compact_res["diff"], limit=3000)
                        if "commits" in compact_res and isinstance(compact_res["commits"], list):
                            commits_list = compact_res["commits"][:12]
                            if len(commits_list) > 5:
                                commits_list = [
                                    {
                                        **c,
                                        "diff_excerpt": _truncate_diff(c.get("diff_excerpt", ""), limit=240),
                                    }
                                    if isinstance(c, dict) and "diff_excerpt" in c else c
                                    for c in commits_list
                                ]
                            compact_res["commits"] = commits_list

                        tool_msg: Dict[str, Any] = {
                            "role": "tool",
                            "content": json.dumps(compact_res),
                        }
                        if tc.get("id"):
                            tool_msg["tool_call_id"] = tc["id"]
                        messages.append(tool_msg)

                    continue
                else:
                    final_response_content = resp.content
                    break

            if not final_response_content:
                forced_msg = {
                    "role": "user",
                    "content": (
                        "Tool budget exhausted. Synthesize your findings and output ONLY your final RootCauseReport JSON now "
                        "matching schema: {\"verdict\": \"CAUSED_BY_CHANGE\" | \"NO_CHANGE_RESPONSIBLE\" | \"INSUFFICIENT_EVIDENCE\", "
                        "\"culprit_commit\": \"commit_id\" or null, \"mechanism\": \"one sentence explanation\", "
                        "\"evidence_ids\": [\"EV-...\"], \"remediation\": \"string or null\", \"confidence\": 0.0 to 1.0}. Output JSON only."
                    ),
                }
                messages.append(forced_msg)
                forced_resp = self.client.chat(
                    messages=messages,
                    tools=None,
                    temperature=self.temperature,
                    seed=self.seed,
                )
                final_response_content = forced_resp.content

            report = self._parse_and_repair_report(
                raw_content=final_response_content,
                messages=messages,
                anomaly=anomaly,
                changelog=effective_changelog,
                ctx=ctx,
                tool_outputs=tool_outputs,
                valid_evidence_ids=valid_evidence_ids,
                tool_call_count=tool_call_count,
            )
        except Exception as exc:
            report = RootCauseReport(
                verdict="INSUFFICIENT_EVIDENCE",
                culprit_commit=None,
                mechanism=f"Investigation timed out or failed: {exc}",
                evidence_ids=valid_evidence_ids,
                remediation=None,
                confidence=0.0,
                engine=getattr(self.client, "model_name", "ollama"),
                model=getattr(self.client, "model_name", "qwen2.5:7b"),
                model_digest=getattr(self.client, "digest", None),
                seed=self.seed,
                temperature=self.temperature,
                tool_calls=tool_call_count,
            )

        if on_step:
            on_step("final", {"report": report.model_dump()})

        return report, tool_outputs

    def _parse_and_repair_report(
        self,
        raw_content: Optional[str],
        messages: List[Dict[str, Any]],
        anomaly: Dict[str, Any],
        changelog: List[Dict[str, Any]],
        ctx: ToolContext,
        tool_outputs: List[Dict[str, Any]],
        valid_evidence_ids: List[str],
        tool_call_count: int,
    ) -> RootCauseReport:
        parsed_data = self._extract_json(raw_content)

        if not parsed_data:
            repair_prompt = {
                "role": "user",
                "content": (
                    "Your previous response was not valid JSON conforming to RootCauseReport schema. "
                    "Please output ONLY the valid JSON object with keys: verdict, culprit_commit, "
                    "mechanism, evidence_ids, remediation, confidence."
                ),
            }
            repair_messages = list(messages) + [
                {"role": "assistant", "content": raw_content or ""},
                repair_prompt,
            ]
            repair_resp = self.client.chat(
                messages=repair_messages,
                tools=None,
                temperature=self.temperature,
                seed=self.seed,
            )
            parsed_data = self._extract_json(repair_resp.content)

        if not parsed_data:
            return RootCauseReport(
                verdict="INSUFFICIENT_EVIDENCE",
                culprit_commit=None,
                mechanism="Failed to produce valid JSON report after retry.",
                evidence_ids=[],
                remediation=None,
                confidence=0.0,
                engine=getattr(self.client, "model_name", "ollama"),
                model=getattr(self.client, "model_name", "qwen2.5:7b"),
                model_digest=getattr(self.client, "digest", None),
                seed=self.seed,
                temperature=self.temperature,
                tool_calls=tool_call_count,
            )

        # Sanitize evidence IDs - only keep valid evidence IDs emitted in this run
        raw_eids = parsed_data.get("evidence_ids", [])
        clean_eids = [eid for eid in raw_eids if eid in valid_evidence_ids]
        if not clean_eids and valid_evidence_ids:
            clean_eids = list(valid_evidence_ids)

        verdict = parsed_data.get("verdict", "INSUFFICIENT_EVIDENCE")
        if verdict not in ("CAUSED_BY_CHANGE", "NO_CHANGE_RESPONSIBLE", "INSUFFICIENT_EVIDENCE"):
            verdict = "INSUFFICIENT_EVIDENCE"

        culprit = parsed_data.get("culprit_commit")
        known_commits = {c.get("commit_id") for c in changelog if "commit_id" in c}

        if verdict == "CAUSED_BY_CHANGE":
            if not culprit:
                verdict = "INSUFFICIENT_EVIDENCE"
                culprit = None
            elif culprit not in known_commits:
                matched = ctx.changelog_provider.get_commit(str(culprit))
                if matched:
                    culprit = matched.commit_id
                    if all(c.get("commit_id") != matched.commit_id for c in changelog):
                        changelog = list(changelog) + [matched.model_dump()]
                else:
                    verdict = "INSUFFICIENT_EVIDENCE"
                    culprit = None

        if verdict == "NO_CHANGE_RESPONSIBLE":
            culprit = None

        confidence = self._compute_calibrated_confidence(
            verdict=verdict,
            culprit=culprit,
            anomaly=anomaly,
            changelog=changelog,
            clean_eids=clean_eids,
            tool_outputs=tool_outputs,
        )

        return RootCauseReport(
            verdict=verdict,
            culprit_commit=culprit,
            mechanism=str(parsed_data.get("mechanism", "Incident investigation completed.")),
            evidence_ids=clean_eids,
            remediation=parsed_data.get("remediation"),
            confidence=confidence,
            engine=getattr(self.client, "model_name", "ollama"),
            model=getattr(self.client, "model_name", "qwen2.5:7b"),
            model_digest=getattr(self.client, "digest", None),
            seed=self.seed,
            temperature=self.temperature,
            tool_calls=tool_call_count,
        )

    def _extract_json(self, text: Optional[str]) -> Optional[Dict[str, Any]]:
        if not text:
            return None
        text = text.strip()
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass

        # Regex search for ```json ... ```
        match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
        if match:
            try:
                obj = json.loads(match.group(1))
                if isinstance(obj, dict):
                    return obj
            except Exception:
                pass

        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                obj = json.loads(text[start : end + 1])
                if isinstance(obj, dict):
                    return obj
            except Exception:
                pass

        return None

    def _compute_calibrated_confidence(
        self,
        verdict: str,
        culprit: Optional[str],
        anomaly: Dict[str, Any],
        changelog: List[Dict[str, Any]],
        clean_eids: List[str],
        tool_outputs: List[Dict[str, Any]],
    ) -> float:
        """
        Computes evidence-derived confidence score:
        - +0.2 if valid tool evidence IDs were gathered
        - +0.3 if culprit diff/refs match anomalous service/endpoint (or +0.15 for indirect commit)
        - +0.3 if diff or request-sample evidence was inspected
        - +0.2 if no competing commits exist (<= 2) or baseline stats verified
        """
        if verdict == "INSUFFICIENT_EVIDENCE":
            return 0.1

        score = 0.0
        if clean_eids:
            score += 0.2

        if verdict == "NO_CHANGE_RESPONSIBLE":
            has_baseline_check = any(
                "baseline_rps" in to or "mean_error_rate" in to or "p50_ms" in to
                for to in tool_outputs
            )
            if has_baseline_check:
                score += 0.2
            return round(min(score + 0.55, 0.95), 2)

        if culprit:
            matching_raw = next((c for c in changelog if c.get("commit_id") == culprit), None)
            if matching_raw:
                service = str(anomaly.get("service") or "")
                endpoint = anomaly.get("endpoint")
                commit_rec = CommitRecord(**matching_raw)
                if service and commit_rec.matches_service_or_endpoint(service, endpoint):
                    score += 0.3
                else:
                    score += 0.15

                inspected_diff_or_samples = any(
                    ("diff" in to and to.get("found") is True) or "samples" in to
                    for to in tool_outputs
                )
                if inspected_diff_or_samples:
                    score += 0.3

                if len(changelog) <= 2:
                    score += 0.2
                elif any("baseline_rps" in to or "mean_error_rate" in to for to in tool_outputs):
                    score += 0.2

        return round(min(score, 1.0), 2)
