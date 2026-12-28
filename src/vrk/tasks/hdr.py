"""HDR reconstruction task plugin: PSNR-L, PSNR-mu, SSIM-mu, highlight clipping, ghosting, EV slices."""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from ._metrics_common import compute_psnr, compute_ssim
from .base import DiagnosticItem, MetricResult, TaskPlugin


def _to_linear_hdr(img: Any) -> Any:
    import numpy as np  # type: ignore

    arr = np.asarray(img, dtype=np.float32)
    if arr.ndim == 2:
        arr = np.stack([arr, arr, arr], axis=-1)
    if arr.shape[-1] > 3:
        arr = arr[..., :3]
    if img.dtype == np.uint8:
        return arr / 255.0
    if img.dtype == np.uint16:
        return arr / 65535.0
    return np.maximum(np.nan_to_num(arr, nan=0.0, posinf=1.0, neginf=0.0), 0.0)


def _mu_law(x: Any, mu: float = 5000.0) -> Any:
    import numpy as np  # type: ignore

    peak = max(float(np.max(x)), 1.0)
    xn = np.clip(x / peak, 0.0, 1.0)
    return np.log1p(float(mu) * xn) / math.log1p(float(mu))


class HDRTask(TaskPlugin):
    name = "hdr"
    modalities: Tuple[str, ...] = ("rgb", "raw")
    description = "HDR metrics & diagnostics (PSNR-L, PSNR-mu, highlight clip, ghosting, -2/0/+2 EV views)"

    def compute_metrics(self, pred: Any, gt: Optional[Any] = None, **kwargs: Any) -> List[MetricResult]:
        import numpy as np  # type: ignore

        p = _to_linear_hdr(pred)
        peak = max(float(p.max()), 1.0)
        hi_clip = float((p >= peak * 0.995).mean())
        results: List[MetricResult] = [MetricResult("highlight_clip_ratio", round(hi_clip, 5), False, "")]
        if gt is not None:
            g = _to_linear_hdr(gt)
            joint_peak = max(float(g.max()), float(p.max()), 1.0)
            pm = _mu_law(p / joint_peak)
            gm = _mu_law(g / joint_peak)
            results = [
                MetricResult("psnr_mu", round(compute_psnr(pm, gm, peak=1.0), 4), True, "dB"),
                MetricResult("psnr_l", round(compute_psnr(p, g, peak=joint_peak), 4), True, "dB"),
                MetricResult("ssim_mu", round(compute_ssim(pm, gm, peak=1.0), 4), True, ""),
                MetricResult("ghosting_score", round(float(np.percentile(np.abs(pm - gm), 99.0)), 4), False, ""),
            ] + results
        return results

    def diagnose(self, pred: Any, gt: Optional[Any] = None, **kwargs: Any) -> List[DiagnosticItem]:
        import numpy as np  # type: ignore

        p = _to_linear_hdr(pred)
        items: List[DiagnosticItem] = []
        peak = max(float(p.max()), 1.0)
        hi_clip = float((p >= peak * 0.995).mean())
        if hi_clip > 0.03:
            sev = "crit" if hi_clip > 0.10 else "warn"
            items.append(DiagnosticItem("highlight_clipping", sev, round(hi_clip, 4), f"Highlight clipping ratio={hi_clip:.3f}"))
        dark_crush = float((p <= 1e-4).mean())
        if dark_crush > 0.08:
            items.append(DiagnosticItem("dark_crush", "warn", round(dark_crush, 4), f"Dark crush ratio={dark_crush:.3f}"))
        if gt is not None:
            g = _to_linear_hdr(gt)
            jp = max(float(g.max()), float(p.max()), 1.0)
            ghost = float(np.percentile(np.abs(_mu_law(p / jp) - _mu_law(g / jp)), 99.0))
            if ghost > 0.12:
                sev = "crit" if ghost > 0.25 else "warn"
                items.append(DiagnosticItem("ghosting_artifact", sev, round(ghost, 4), f"HDR p99 |Δμ|={ghost:.3f}"))
        return items

    def build_views(self, pred: Any, gt: Optional[Any] = None, inp: Optional[Any] = None, **kwargs: Any) -> Dict[str, Any]:
        from ..core.viz.overlays import make_abs_diff_heatmap
        from ..modalities.rgb import tonemap

        p = _to_linear_hdr(pred)
        views: Dict[str, Any] = {
            "pred_0ev": tonemap(p, method="reinhard", ev=0.0),
            "pred_neg2ev": tonemap(p, method="reinhard", ev=-2.0),
            "pred_pos2ev": tonemap(p, method="reinhard", ev=2.0),
        }
        if gt is not None:
            g_tm = tonemap(_to_linear_hdr(gt), method="reinhard", ev=0.0)
            views["gt_0ev"] = g_tm
            views["abs_diff"] = make_abs_diff_heatmap(views["pred_0ev"], g_tm, base_rgb=g_tm, scale_max=20.0)
        return views
