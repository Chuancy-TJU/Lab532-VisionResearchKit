"""Video restoration task plugin: frame PSNR/SSIM, flicker index, temporal error, X-T slices."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from ._metrics_common import compute_grad_ratio, compute_psnr, compute_ssim
from .base import DiagnosticItem, MetricResult, TaskPlugin


def _ensure_video(arr: Any) -> Any:
    import numpy as np  # type: ignore

    a = np.asarray(arr)
    if a.ndim == 3:
        a = a[None, ...]
    if a.ndim != 4:
        raise ValueError(f"Expected 4D (T,H,W,C) video array, got shape {a.shape}")
    if np.issubdtype(a.dtype, np.floating):
        a = np.round(np.clip(a, 0.0, 1.0 if float(a.max()) <= 1.5 else 255.0) * (255.0 if float(a.max()) <= 1.5 else 1.0)).astype(np.uint8)
    elif a.dtype != np.uint8:
        a = np.round(np.clip(a.astype(np.float32) / 65535.0, 0.0, 1.0) * 255.0).astype(np.uint8)
    if a.shape[-1] == 1:
        a = np.repeat(a, 3, axis=-1)
    elif a.shape[-1] > 3:
        a = a[..., :3]
    return a


class VideoRestoreTask(TaskPlugin):
    name = "video_restore"
    modalities: Tuple[str, ...] = ("video",)
    description = "Video restoration metrics & diagnostics (PSNR/SSIM, flicker index, temporal error, X-T slice)"

    def compute_metrics(self, pred: Any, gt: Optional[Any] = None, **kwargs: Any) -> List[MetricResult]:
        import numpy as np  # type: ignore
        from ..modalities.video import compute_flicker_index

        pv = _ensure_video(pred)
        fl = compute_flicker_index(pv)
        results: List[MetricResult] = [
            MetricResult("luma_flicker_std", round(fl["luma_flicker_std"], 4), False, "lvl"),
            MetricResult("chroma_flicker_std", round(fl["chroma_flicker_std"], 4), False, "lvl"),
            MetricResult("mean_temporal_diff", round(fl["mean_abs_diff"], 4), False, "lvl"),
        ]
        if gt is not None:
            gv = _ensure_video(gt)
            t = min(pv.shape[0], gv.shape[0])
            psnrs = [compute_psnr(pv[i], gv[i]) for i in range(t)]
            ssims = [compute_ssim(pv[i], gv[i]) for i in range(t)]
            t_err = 0.0
            if t >= 2:
                dp = np.diff(pv[:t].astype(np.float32), axis=0)
                dg = np.diff(gv[:t].astype(np.float32), axis=0)
                t_err = float(np.mean(np.abs(dp - dg)))
            results = [
                MetricResult("psnr", round(float(np.mean(psnrs)), 4), True, "dB"),
                MetricResult("ssim", round(float(np.mean(ssims)), 4), True, ""),
                MetricResult("temporal_diff_error", round(t_err, 4), False, "lvl"),
            ] + results
        return results

    def diagnose(self, pred: Any, gt: Optional[Any] = None, **kwargs: Any) -> List[DiagnosticItem]:
        from ..modalities.video import compute_flicker_index

        pv = _ensure_video(pred)
        fl = compute_flicker_index(pv)
        items: List[DiagnosticItem] = []
        if fl["luma_flicker_std"] > 3.0:
            sev = "crit" if fl["luma_flicker_std"] > 7.0 else "warn"
            items.append(DiagnosticItem("luma_flicker", sev, round(fl["luma_flicker_std"], 3), f"Luma flicker std={fl['luma_flicker_std']:.2f}"))
        if fl["chroma_flicker_std"] > 1.5:
            items.append(DiagnosticItem("chroma_flicker", "warn", round(fl["chroma_flicker_std"], 3), f"Chroma flicker std={fl['chroma_flicker_std']:.2f}"))
        if gt is not None:
            gv = _ensure_video(gt)
            mid = min(pv.shape[0], gv.shape[0]) // 2
            gr = compute_grad_ratio(pv[mid], gv[mid])
            if gr < 0.72:
                items.append(DiagnosticItem("spatial_blur", "warn", round(1.0 - gr, 3), f"Mid-frame edge retention={gr:.2f}"))
        return items

    def build_views(self, pred: Any, gt: Optional[Any] = None, inp: Optional[Any] = None, **kwargs: Any) -> Dict[str, Any]:
        from ..modalities.video import compute_temporal_diff, make_xt_slice

        pv = _ensure_video(pred)
        mid = pv.shape[0] // 2
        views: Dict[str, Any] = {
            "mid_pred": pv[mid],
            "xt_slice_pred": make_xt_slice(pv, axis="x", scale_t=4),
        }
        if pv.shape[0] >= 2:
            views["temporal_diff_pred"] = compute_temporal_diff(pv, gain=5.0)[0]
        if gt is not None:
            gv = _ensure_video(gt)
            views["mid_gt"] = gv[min(mid, gv.shape[0] - 1)]
            views["xt_slice_gt"] = make_xt_slice(gv, axis="x", scale_t=4)
        return views
