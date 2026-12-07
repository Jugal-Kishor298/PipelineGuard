"""
Base investigator interface for PipelineGuard.
Enforces that all investigators (Agent and Baselines) share the exact same
input signature and output contract:
investigate(anomaly: Dict[str, Any], changelog: List[Dict[str, Any]]) -> RootCauseReport
"""

from abc import ABC, abstractmethod
from typing import Dict, Any, List, Tuple
from pipeline_guard.models.report import RootCauseReport


class BaseInvestigator(ABC):
    """
    Abstract interface for all incident root-cause investigators.
    """
    @abstractmethod
    def investigate(
        self,
        anomaly: Dict[str, Any],
        changelog: List[Dict[str, Any]]
    ) -> Tuple[RootCauseReport, List[Dict[str, Any]]]:
        """
        Investigate an incident given anomaly and changelog.
        Returns:
            Tuple of (RootCauseReport, tool_outputs_list)
        """
        pass
