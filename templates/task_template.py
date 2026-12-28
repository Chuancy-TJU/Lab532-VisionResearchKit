"""Template for creating a new custom TaskPlugin.

Copy or generate with:
    vrk new task <name>
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from vrk.registry import register_task
from vrk.tasks.base import DiagnosticItem, MetricResult, TaskPlugin


@register_task("custom_task")
class CustomTaskPlugin(TaskPlugin):
    """Example custom task plugin (e.g., deblurring, low-light enhancement, dehazing)."""

    name = "custom_task"
    modalities: Tuple[str, ...] = ("rgb",)
    description = "Describe your vision/imaging task"

    def compute_metrics(self, pred: Any, gt: Optional[Any] = None, **kwargs: Any) -> List[MetricResult]:
        if gt is None:
            return []
        import math
        import numpy as np  # type: ignore

        p = np.asarray(pred, dtype=np.float32)
        g = np.asarray(gt, dtype=np.float32)
        mse = float(np.mean((p - g) ** 2))
        peak = 255.0 if p.max() > 1.5 or g.max() > 1.5 else 1.0
        psnr = 99.0 if mse < 1e-12 else 10.0 * math.log10((peak * peak) / mse)
        return [MetricResult(name="psnr", value=round(psnr, 4), higher_is_better=True, unit="dB")]

    def diagnose(self, pred: Any, gt: Optional[Any] = None, **kwargs: Any) -> List[DiagnosticItem]:
        return []

    def build_views(
        self,
        pred: Any,
        gt: Optional[Any] = None,
        inp: Optional[Any] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        views: Dict[str, Any] = {"pred": pred}
        if inp is not None:
            views["input"] = inp
        if gt is not None:
            views["gt"] = gt
        return views
