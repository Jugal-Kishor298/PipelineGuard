"""
Data contracts for PipelineGuard.
Enforces strict RootCauseReport schema and explicit validation rules.
No silent fallbacks.
"""

import json
import re
from typing import Literal, Optional, List, Dict, Any, Tuple
from pydantic import BaseModel, Field, model_validator


class RootCauseReport(BaseModel):
    """
    Standardized Root Cause Report contract.
    """
    verdict: Literal["CAUSED_BY_CHANGE", "NO_CHANGE_RESPONSIBLE", "INSUFFICIENT_EVIDENCE"]
    culprit_commit: Optional[str] = None
    mechanism: str
    evidence_ids: List[str] = Field(default_factory=list)
    remediation: Optional[str] = None
    confidence: float = Field(ge=0.0, le=1.0)
    engine: str
    model: str
    model_digest: Optional[str] = None
    seed: int = 0
    temperature: float = 0.0
    tool_calls: int = 0

    @model_validator(mode="after")
    def validate_culprit_verdict_consistency(self) -> "RootCauseReport":
        if self.verdict == "CAUSED_BY_CHANGE" and not self.culprit_commit:
            raise ValueError("culprit_commit is required when verdict is CAUSED_BY_CHANGE")
        return self


def validate_report(
    report: RootCauseReport,
    changelog_commits: List[Dict[str, Any]],
    valid_evidence_ids: List[str]
) -> Tuple[bool, List[str]]:
    """
    Validates report against run context.
    Returns (is_valid, list_of_validation_errors).
    
    Validation rules:
    1. If verdict == CAUSED_BY_CHANGE, culprit_commit MUST exist in changelog.
    2. Every evidence_id MUST exist in the tool outputs from this run.
    """
    errors: List[str] = []
    known_commit_ids = {c.get("commit_id") for c in changelog_commits if "commit_id" in c}
    known_evidence_ids = set(valid_evidence_ids)

    if report.verdict == "CAUSED_BY_CHANGE":
        if not report.culprit_commit:
            errors.append("Verdict is CAUSED_BY_CHANGE but culprit_commit is missing.")
        elif report.culprit_commit not in known_commit_ids:
            errors.append(f"Hallucinated commit_id: '{report.culprit_commit}' is not present in changelog.")

    for eid in report.evidence_ids:
        if eid not in known_evidence_ids:
            errors.append(f"Invalid evidence_id: '{eid}' was not emitted by any tool call in this run.")

    is_valid = len(errors) == 0
    return is_valid, errors


def extract_json_object(text: Optional[str]) -> Optional[Dict[str, Any]]:
    """Extract a JSON object from raw text, fenced markdown JSON, or outer braces."""
    if not text:
        return None
    stripped = text.strip()
    try:
        obj = json.loads(stripped)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass

    match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", stripped, re.DOTALL)
    if match:
        try:
            obj = json.loads(match.group(1))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass

    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            obj = json.loads(stripped[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass

    return None
