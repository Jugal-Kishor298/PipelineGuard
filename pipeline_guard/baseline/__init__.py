"""
Baselines module for PipelineGuard.
Exports deterministic non-LLM baselines:
- BaselineInvestigator: rule-based match on service_refs and files_touched
- DiffGrepBaseline: string grep over full git diffs
"""

from pipeline_guard.baseline.base import BaseInvestigator
from pipeline_guard.baseline.rule_based import BaselineInvestigator
from pipeline_guard.baseline.diff_grep import DiffGrepBaseline

__all__ = [
    "BaseInvestigator",
    "BaselineInvestigator",
    "DiffGrepBaseline",
]
