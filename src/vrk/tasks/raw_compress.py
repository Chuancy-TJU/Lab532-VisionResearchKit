"""RAW compression task plugin: RAW-PSNR, Post-ISP PSNR/SSIM/ΔE, blockiness, and BD-Rate."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from ._metrics_common import compute_delta_e76, compute_psnr, compute_ssim, to_luma
from .base import DiagnosticItem, MetricResult, TaskPlugin


def compute_bd_rate(
    rate1: Sequence[float],
    psnr1: Sequence[float],
    rate2: Sequence[float],
    psnr2: Sequence[float],
) -> float:
    """Compute Bjontegaard Delta Rate (%) between anchor (rate1, psnr1) and test (rate2, psnr2)."""
    import numpy as np  # type: ignore

    r1 = np.log(np.maximum(np.asarray(rate1, dtype=np.float64), 1e-12))
    r2 = np.log(np.maximum(np.asarray(rate2, dtype=np.float64), 1e-12))
    p1 = np.asarray(psnr1, dtype=np.float64)
    p2 = np.asarray(psnr2, dtype=np.float64)
    if len(p1) < 2 or len(p2) < 2:
        raise ValueError("BD-Rate requires at least 2 RD points per curve.")
    deg = min(3, len(p1) - 1, len(p2) - 1)
    idx1, idx2 = np.argsort(p1), np.argsort(p2)
    p1, r1 = p1[idx1], r1[idx1]
    p2, r2 = p2[idx2], r2[idx2]
    min_int = max(float(p1.min()), float(p2.min()))
    max_int = min(float(p1.max()), float(p2.max()))
    if max_int <= min_int:
        return 0.0
    poly1 = np.polyfit(p1, r1, deg)
    poly2 = np.polyfit(p2, r2, deg)
    int1 = np.polyint(poly1)
    int2 = np.polyint(poly2)
    avg_diff = ((np.polyval(int2, max_int) - np.polyval(int2, min_int)) - (np.polyval(int1, max_int) - np.polyval(int1, min_int))) / (max_int - min_int)
    return float((np.exp(avg_diff) - 1.0) * 100.0)


def _blockiness_ratio(img_rgb: Any, block: int = 8) -> float:
    import numpy as np  # type: ignore

    y = to_luma(img_rgb)
    h, w = y.shape
    if h < block * 2 or w < block * 2:
        return 1.0
    dx = np.abs(np.diff(y, axis=1))
    b_cols = np.arange(dx.shape[1]) % block == (block - 1)
    b_mean = float(dx[:, b_cols].mean()) if int(b_cols.sum()) else 0.0
    in_mean = float(dx[:, ~b_cols].mean()) + 1e-6
    return b_mean / in_mean


def _render_if_raw(arr: Any, bayer_pattern: str = "RGGB") -> Any:
    import numpy as np  # type: ignore
    from ..modalities.raw import render_raw_preview

    a = np.asarray(arr)
    if a.ndim == 2 or (a.ndim == 3 and (a.shape[-1] == 4 or a.shape[0] == 4)):
        return render_raw_preview(a, bayer_pattern=bayer_pattern, auto_wb=True)
    from ._metrics_common import to_uint8_rgb

    return to_uint8_rgb(a)


class RawCompressTask(TaskPlugin):
    name = "raw_compress"
    modalities: Tuple[str, ...] = ("raw",)
    description = "RAW compression metrics (RAW-PSNR, Post-ISP PSNR/SSIM/ΔE, blockiness, BD-Rate)"

    def compute_metrics(self, pred: Any, gt: Optional[Any] = None, **kwargs: Any) -> List[MetricResult]:
        import numpy as np  # type: ignore

        bayer = str(kwargs.get("bayer_pattern", "RGGB"))
        p_isp = _render_if_raw(pred, bayer)
        results: List[MetricResult] = [MetricResult("blockiness_ratio", round(_blockiness_ratio(p_isp), 4), False, "x")]
        if "bpp" in kwargs and kwargs["bpp"] is not None:
            results.append(MetricResult("bpp", round(float(kwargs["bpp"]), 5), False, "bpp"))
        if gt is not None:
            pa = np.asarray(pred, dtype=np.float32)
            ga = np.asarray(gt, dtype=np.float32)
            peak = 1.0 if float(max(pa.max(), ga.max())) <= 1.5 else (16383.0 if float(max(pa.max(), ga.max())) <= 16383.0 else 65535.0)
            g_isp = _render_if_raw(gt, bayer)
            de = compute_delta_e76(p_isp, g_isp)
            results = [
                MetricResult("isp_psnr", round(compute_psnr(p_isp, g_isp), 4), True, "dB"),
                MetricResult("raw_psnr", round(compute_psnr(pa, ga, peak=peak), 4), True, "dB"),
                MetricResult("isp_ssim", round(compute_ssim(p_isp, g_isp), 4), True, ""),
                MetricResult("isp_delta_e", round(de["mean_de"], 4), False, ""),
                MetricResult("isp_chroma_cast_ab", round(de["chroma_cast_ab"], 4), False, ""),
            ] + results
        return results

    def diagnose(self, pred: Any, gt: Optional[Any] = None, **kwargs: Any) -> List[DiagnosticItem]:
        bayer = str(kwargs.get("bayer_pattern", "RGGB"))
        p_isp = _render_if_raw(pred, bayer)
        items: List[DiagnosticItem] = []
        blk = _blockiness_ratio(p_isp)
        if blk > 1.35:
            sev = "crit" if blk > 1.8 else "warn"
            items.append(DiagnosticItem("block_artifact", sev, round(blk - 1.0, 3), f"8×8 blockiness ratio={blk:.2f}x"))
        if gt is not None:
            g_isp = _render_if_raw(gt, bayer)
            de = compute_delta_e76(p_isp, g_isp)
            if de["chroma_cast_ab"] > 2.0 or de["mean_de"] > 3.5:
                sev = "crit" if de["chroma_cast_ab"] > 4.5 or de["mean_de"] > 6.5 else "warn"
                items.append(
                    DiagnosticItem(
                        "post_isp_color_shift",
                        sev,
                        round(max(de["chroma_cast_ab"], de["mean_de"]), 3),
                        f"Post-ISP color shift ΔE={de['mean_de']:.2f}, Δab={de['chroma_cast_ab']:.2f}",
                    )
                )
        return items

    def build_views(self, pred: Any, gt: Optional[Any] = None, inp: Optional[Any] = None, **kwargs: Any) -> Dict[str, Any]:
        from ..core.viz.overlays import make_abs_diff_heatmap, make_signed_residual

        bayer = str(kwargs.get("bayer_pattern", "RGGB"))
        p_isp = _render_if_raw(pred, bayer)
        views: Dict[str, Any] = {"pred_isp": p_isp}
        if gt is not None:
            g_isp = _render_if_raw(gt, bayer)
            views["gt_isp"] = g_isp
            views["isp_residual_5x"] = make_signed_residual(p_isp, g_isp, gain=5.0)
            views["isp_diff"] = make_abs_diff_heatmap(p_isp, g_isp, base_rgb=g_isp, scale_max=16.0)
        return views
