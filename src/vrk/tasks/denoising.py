"""Denoising task plugin (RGB/RAW): noise variance, channel corr, over-smoothing, color cast."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from ._metrics_common import (
    compute_delta_e76,
    compute_flat_noise_stats,
    compute_grad_ratio,
    compute_psnr,
    compute_ssim,
    to_float_rgb,
    to_uint8_rgb,
)
from .base import DiagnosticItem, MetricResult, TaskPlugin


class DenoisingTask(TaskPlugin):
    name = "denoising"
    modalities: Tuple[str, ...] = ("rgb", "raw")
    description = "Denoising metrics & diagnostics (PSNR, SSIM, flat noise std, channel corr, over-smoothing)"

    def compute_metrics(self, pred: Any, gt: Optional[Any] = None, **kwargs: Any) -> List[MetricResult]:
        p = to_float_rgb(pred)
        results: List[MetricResult] = []
        if gt is not None:
            g = to_float_rgb(gt)
            results.append(MetricResult("psnr", round(compute_psnr(p, g), 4), True, "dB"))
            results.append(MetricResult("ssim", round(compute_ssim(p, g), 4), True, ""))
            de = compute_delta_e76(p, g)
            results.append(MetricResult("delta_e", round(de["mean_de"], 4), False, ""))
            results.append(MetricResult("chroma_cast_ab", round(de["chroma_cast_ab"], 4), False, ""))
            results.append(MetricResult("grad_retention", round(compute_grad_ratio(p, g), 4), True, ""))
        ns = compute_flat_noise_stats(p)
        results.append(MetricResult("flat_noise_std", round(ns["flat_noise_std"], 4), False, "lvl"))
        results.append(MetricResult("channel_noise_corr", round(ns["channel_noise_corr"], 4), False, ""))
        return results

    def diagnose(self, pred: Any, gt: Optional[Any] = None, **kwargs: Any) -> List[DiagnosticItem]:
        p = to_float_rgb(pred)
        items: List[DiagnosticItem] = []
        ns = compute_flat_noise_stats(p)
        if ns["flat_noise_std"] > 3.5:
            sev = "crit" if ns["flat_noise_std"] > 7.0 else "warn"
            items.append(DiagnosticItem("residual_noise", sev, round(ns["flat_noise_std"], 3), f"High flat-region noise std={ns['flat_noise_std']:.2f}"))
        if gt is not None:
            g = to_float_rgb(gt)
            gr = compute_grad_ratio(p, g)
            if gr < 0.72:
                sev = "crit" if gr < 0.55 else "warn"
                items.append(DiagnosticItem("over_smoothing", sev, round(1.0 - gr, 3), f"Edge gradient retention dropped to {gr:.2f}"))
            de = compute_delta_e76(p, g)
            if de["chroma_cast_ab"] > 2.0:
                sev = "crit" if de["chroma_cast_ab"] > 4.5 else "warn"
                items.append(DiagnosticItem("color_cast", sev, round(de["chroma_cast_ab"], 3), f"Chromaticity shift Δab={de['chroma_cast_ab']:.2f}"))
        return items

    def build_views(self, pred: Any, gt: Optional[Any] = None, inp: Optional[Any] = None, **kwargs: Any) -> Dict[str, Any]:
        from ..core.viz.overlays import make_abs_diff_heatmap, make_signed_residual

        pu = to_uint8_rgb(pred)
        views: Dict[str, Any] = {"pred": pu}
        if inp is not None:
            views["input"] = to_uint8_rgb(inp)
        if gt is not None:
            gu = to_uint8_rgb(gt)
            views["gt"] = gu
            views["residual_5x"] = make_signed_residual(pu, gu, gain=5.0)
            views["abs_diff"] = make_abs_diff_heatmap(pu, gu, base_rgb=gu, scale_max=16.0)
        elif inp is not None:
            iu = to_uint8_rgb(inp)
            views["residual_5x"] = make_signed_residual(iu, pu, gain=5.0)
        return views
