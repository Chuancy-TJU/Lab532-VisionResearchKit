"""Abstract interface contract for task-specific plugins (denoising, super_res, demoire, hdr, raw_compress, video_restore)."""
from __future__ import annotations

import abc
import dataclasses
from typing import Any, Dict, List, Optional, Tuple


@dataclasses.dataclass
class MetricResult:
    name: str
    value: float
    higher_is_better: bool = True
    unit: str = ""
    note: str = ""


@dataclasses.dataclass
class DiagnosticItem:
    code: str
    severity: str  # "info" | "warn" | "crit"
    score: float
    message: str


class TaskPlugin(abc.ABC):
    """Minimal 3-method contract for plugging in any vision/imaging task."""

    name: str = "base"
    modalities: Tuple[str, ...] = ("rgb",)
    description: str = ""

    @abc.abstractmethod
    def compute_metrics(
        self,
        pred: Any,
        gt: Optional[Any] = None,
        **kwargs: Any,
    ) -> List[MetricResult]:
        """Compute quantitative metrics for one sample."""

    @abc.abstractmethod
    def diagnose(
        self,
        pred: Any,
        gt: Optional[Any] = None,
        **kwargs: Any,
    ) -> List[DiagnosticItem]:
        """Detect task-specific failure modes (e.g., color cast, ringing, ghosting, flicker)."""

    @abc.abstractmethod
    def build_views(
        self,
        pred: Any,
        gt: Optional[Any] = None,
        inp: Optional[Any] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Return named RGB uint8 preview images ready for `vrk.core.viz`."""
