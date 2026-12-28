"""Demoireing task plugin (RAW/RGB): FFT moire spikes, color/corner cast, texture retention."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from ._metrics_common import (
    compute_delta_e76,
    compute_fft_band_metrics,
    compute_grad_ratio,
    compute_psnr,
    compute_ssim,
    make_false_color_fft_rgb,
    to_float_rgb,
    to_uint8_rgb,
)
from .base import DiagnosticItem, MetricResult, TaskPlugin


def _corner_color_drift(pred: Any, ref: Any) -> float:
    import numpy as np  # type: ignore

    p = to_float_rgb(pred)
    r = to_float_rgb(ref)
    h, w = p.shape[:2]
    ch, cw = max(1, h // 5), max(1, w // 5)
    corners = [(slice(0, ch), slice(0, cw)), (slice(0, ch), slice(w - cw, w)), (slice(h - ch, h), slice(0, cw)), (slice(h - ch, h), slice(w - cw, w))]
    drifts = []
    for sy, sx in corners:
        diff_c = p[sy, sx].mean(axis=(0, 1)) - r[sy, sx].mean(axis=(0, 1))
        drifts.append(float(np.linalg.norm(diff_c)))
    return float(np.mean(drifts))


class DemoireTask(TaskPlugin):
    name = "demoire"
    modalities: Tuple[str, ...] = ("raw", "rgb")
    description = "Demoireing metrics & diagnostics (achrom/color FFT spikes, color/corner drift, edge retention)"

    def compute_metrics(self, pred: Any, gt: Optional[Any] = None, **kwargs: Any) -> List[MetricResult]:
        p = to_float_rgb(pred)
        fft_p = compute_fft_band_metrics(p)
        results: List[MetricResult] = [
            MetricResult("achrom_moire_spike", round(fft_p["achrom_spike"], 3), False, "x"),
            MetricResult("color_moire_spike", round(fft_p["chroma_spike"], 3), False, "x"),
        ]
        if gt is not None:
            g = to_float_rgb(gt)
            de = compute_delta_e76(p, g)
            results = [
                MetricResult("psnr", round(compute_psnr(p, g), 4), True, "dB"),
                MetricResult("ssim", round(compute_ssim(p, g), 4), True, ""),
                MetricResult("delta_e", round(de["mean_de"], 4), False, ""),
                MetricResult("chroma_cast_ab", round(de["chroma_cast_ab"], 4), False, ""),
                MetricResult("corner_color_drift", round(_corner_color_drift(p, g), 4), False, "lvl"),
                MetricResult("grad_retention", round(compute_grad_ratio(p, g), 4), True, ""),
            ] + results
        return results

    def diagnose(self, pred: Any, gt: Optional[Any] = None, **kwargs: Any) -> List[DiagnosticItem]:
        p = to_float_rgb(pred)
        items: List[DiagnosticItem] = []
        fft_p = compute_fft_band_metrics(p)
        if fft_p["achrom_spike"] > 45.0:
            sev = "crit" if fft_p["achrom_spike"] > 120.0 else "warn"
            items.append(DiagnosticItem("achromatic_moire_residual", sev, round(fft_p["achrom_spike"], 2), f"Achromatic FFT spike={fft_p['achrom_spike']:.1f}x"))
        if fft_p["chroma_spike"] > 35.0:
            sev = "crit" if fft_p["chroma_spike"] > 90.0 else "warn"
            items.append(DiagnosticItem("color_moire_residual", sev, round(fft_p["chroma_spike"], 2), f"Color FFT spike={fft_p['chroma_spike']:.1f}x"))
        if gt is not None:
            g = to_float_rgb(gt)
            de = compute_delta_e76(p, g)
            if de["chroma_cast_ab"] > 2.0:
                sev = "crit" if de["chroma_cast_ab"] > 4.5 else "warn"
                items.append(DiagnosticItem("color_cast", sev, round(de["chroma_cast_ab"], 3), f"Color cast Δab={de['chroma_cast_ab']:.2f}"))
            ccd = _corner_color_drift(p, g)
            if ccd > 8.0:
                items.append(DiagnosticItem("corner_vignette_cast", "warn", round(ccd, 3), f"Corner color drift={ccd:.1f}"))
            gr = compute_grad_ratio(p, g)
            if gr < 0.72:
                items.append(DiagnosticItem("texture_blur", "warn", round(1.0 - gr, 3), f"Edge gradient retention={gr:.2f}"))
        return items

    def build_views(self, pred: Any, gt: Optional[Any] = None, inp: Optional[Any] = None, **kwargs: Any) -> Dict[str, Any]:
        from ..core.viz.overlays import make_signed_residual

        pu = to_uint8_rgb(pred)
        views: Dict[str, Any] = {"pred": pu, "fft_spectrum": make_false_color_fft_rgb(pu)}
        if inp is not None:
            views["input"] = to_uint8_rgb(inp)
        if gt is not None:
            gu = to_uint8_rgb(gt)
            views["gt"] = gu
            views["residual_5x"] = make_signed_residual(pu, gu, gain=5.0)
        elif inp is not None:
            views["residual_5x"] = make_signed_residual(to_uint8_rgb(inp), pu, gain=5.0)
        return views
