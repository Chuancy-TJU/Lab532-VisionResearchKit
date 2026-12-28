"""Super-resolution task plugin (RGB/RAW): PSNR/SSIM, sharpness ratio, HF energy, ringing overshoot."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from ._metrics_common import (
    compute_delta_e76,
    compute_fft_band_metrics,
    compute_grad_ratio,
    compute_psnr,
    compute_ssim,
    to_float_rgb,
    to_luma,
    to_uint8_rgb,
)
from .base import DiagnosticItem, MetricResult, TaskPlugin


def _ringing_overshoot(pred: Any, gt: Any) -> float:
    import numpy as np  # type: ignore

    p = to_luma(pred)
    g = to_luma(gt)
    gp = np.pad(g, 1, mode="edge")
    gmax = np.maximum.reduce([gp[:-2, :-2], gp[:-2, 1:-1], gp[:-2, 2:], gp[1:-1, :-2], gp[1:-1, 1:-1], gp[1:-1, 2:], gp[2:, :-2], gp[2:, 1:-1], gp[2:, 2:]])
    gmin = np.minimum.reduce([gp[:-2, :-2], gp[:-2, 1:-1], gp[:-2, 2:], gp[1:-1, :-2], gp[1:-1, 1:-1], gp[1:-1, 2:], gp[2:, :-2], gp[2:, 1:-1], gp[2:, 2:]])
    over = np.maximum(0.0, p - gmax) + np.maximum(0.0, gmin - p)
    return float(over.mean())


class SuperResTask(TaskPlugin):
    name = "super_res"
    modalities: Tuple[str, ...] = ("rgb", "raw")
    description = "Super-resolution metrics & diagnostics (edge sharpness, HF energy, ringing overshoot)"

    def compute_metrics(self, pred: Any, gt: Optional[Any] = None, **kwargs: Any) -> List[MetricResult]:
        p = to_float_rgb(pred)
        fft_p = compute_fft_band_metrics(p)
        results: List[MetricResult] = [MetricResult("luma_hf_ratio", round(fft_p["luma_hf_ratio"], 5), True, "")]
        if gt is not None:
            g = to_float_rgb(gt)
            fft_g = compute_fft_band_metrics(g)
            results.insert(0, MetricResult("psnr", round(compute_psnr(p, g), 4), True, "dB"))
            results.insert(1, MetricResult("ssim", round(compute_ssim(p, g), 4), True, ""))
            results.append(MetricResult("edge_sharpness_ratio", round(compute_grad_ratio(p, g), 4), True, ""))
            results.append(MetricResult("hf_energy_ratio", round(fft_p["luma_hf_ratio"] / max(fft_g["luma_hf_ratio"], 1e-6), 4), True, ""))
            results.append(MetricResult("ringing_overshoot", round(_ringing_overshoot(p, g), 4), False, "lvl"))
            results.append(MetricResult("delta_e", round(compute_delta_e76(p, g)["mean_de"], 4), False, ""))
        return results

    def diagnose(self, pred: Any, gt: Optional[Any] = None, **kwargs: Any) -> List[DiagnosticItem]:
        if gt is None:
            return []
        p, g = to_float_rgb(pred), to_float_rgb(gt)
        items: List[DiagnosticItem] = []
        sr_ratio = compute_grad_ratio(p, g)
        if sr_ratio < 0.78:
            sev = "crit" if sr_ratio < 0.60 else "warn"
            items.append(DiagnosticItem("blurry_edges", sev, round(1.0 - sr_ratio, 3), f"Edge sharpness ratio={sr_ratio:.2f}"))
        ring = _ringing_overshoot(p, g)
        if ring > 3.5:
            sev = "crit" if ring > 7.5 else "warn"
            items.append(DiagnosticItem("ringing_artifact", sev, round(ring, 3), f"Ringing overshoot={ring:.2f}"))
        cast = compute_delta_e76(p, g)["chroma_cast_ab"]
        if cast > 2.0:
            items.append(DiagnosticItem("color_shift", "warn", round(cast, 3), f"Color shift Δab={cast:.2f}"))
        return items

    def build_views(self, pred: Any, gt: Optional[Any] = None, inp: Optional[Any] = None, **kwargs: Any) -> Dict[str, Any]:
        from ..core.viz.crops import make_split_comparison, pick_high_edge_box
        from ..core.viz.overlays import make_abs_diff_heatmap

        pu = to_uint8_rgb(pred)
        views: Dict[str, Any] = {"pred": pu}
        if inp is not None:
            views["input"] = to_uint8_rgb(inp)
        if gt is not None:
            gu = to_uint8_rgb(gt)
            views["gt"] = gu
            h, w = pu.shape[:2]
            cs = min(256, h, w)
            y0, y1, x0, x1 = pick_high_edge_box(gu, crop_size=cs)
            views["edge_crop_split"] = make_split_comparison(gu[y0:y1, x0:x1], pu[y0:y1, x0:x1])
            views["abs_diff"] = make_abs_diff_heatmap(pu, gu, base_rgb=gu, scale_max=16.0)
        return views
