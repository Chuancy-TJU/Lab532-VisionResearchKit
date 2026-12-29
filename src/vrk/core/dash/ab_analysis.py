"""Scientific A/B diagnostics: residual heatmap, pixel probe, and ROI 2D FFT."""
from __future__ import annotations

import base64
import io
import math
import pathlib
from typing import Any, Dict, Tuple

from ...registry import REGISTRY


def _inferno_lut():
    import numpy as np  # type: ignore

    stops = np.array(
        [
            [0.00, 0.00, 0.02],
            [0.25, 0.04, 0.41],
            [0.57, 0.14, 0.41],
            [0.86, 0.32, 0.23],
            [0.99, 0.65, 0.04],
            [0.99, 1.00, 0.64],
        ],
        dtype=np.float32,
    )
    xp = np.linspace(0.0, 1.0, len(stops), dtype=np.float32)
    x = np.linspace(0.0, 1.0, 256, dtype=np.float32)
    lut = np.stack([np.interp(x, xp, stops[:, c]) for c in range(3)], axis=-1)
    return np.clip(lut * 255.0 + 0.5, 0, 255).astype(np.uint8)


def _encode_png(rgb_u8: Any) -> bytes:
    from PIL import Image  # type: ignore

    buf = io.BytesIO()
    Image.fromarray(rgb_u8, mode="RGB").save(buf, format="PNG")
    return buf.getvalue()


def _load_pair_rgb_and_raw(
    path_a: pathlib.Path,
    path_b: pathlib.Path,
    modality: str = "auto",
    ev: float = 0.0,
) -> Tuple[Any, Any, Any, Any]:
    mod_a = REGISTRY.detect_modality_for_path(path_a) if modality == "auto" else modality
    mod_b = REGISTRY.detect_modality_for_path(path_b) if modality == "auto" else modality
    ad_a = REGISTRY.get_modality(mod_a)
    ad_b = REGISTRY.get_modality(mod_b)
    sample_a = ad_a.load(path_a)
    sample_b = ad_b.load(path_b)
    rgb_a = ad_a.to_preview(sample_a, ev=float(ev))
    rgb_b = ad_b.to_preview(sample_b, ev=float(ev))
    h = min(int(rgb_a.shape[0]), int(rgb_b.shape[0]))
    w = min(int(rgb_a.shape[1]), int(rgb_b.shape[1]))
    return rgb_a[:h, :w], rgb_b[:h, :w], sample_a, sample_b


def render_residual_heatmap(
    path_a: pathlib.Path,
    path_b: pathlib.Path,
    *,
    gain: float = 5.0,
    ev: float = 0.0,
    modality: str = "auto",
) -> Tuple[bytes, Dict[str, Any]]:
    """Render Inferno-colored `mean(|A - B|) * gain` heatmap PNG + error stats."""
    import numpy as np  # type: ignore

    rgb_a, rgb_b, _, _ = _load_pair_rgb_and_raw(path_a, path_b, modality=modality, ev=ev)
    fa = rgb_a.astype(np.float32) / 255.0
    fb = rgb_b.astype(np.float32) / 255.0
    abs_diff = np.abs(fa - fb)
    err_map = abs_diff.mean(axis=-1)
    mse = float(np.mean((fa - fb) ** 2))
    psnr = float("inf") if mse <= 1e-12 else float(10.0 * math.log10(1.0 / mse))
    g = max(0.5, min(50.0, float(gain)))
    idx = np.clip((err_map * g * 255.0).astype(np.int32), 0, 255)
    lut = _inferno_lut()
    heat = lut[idx]
    stats = {
        "mae": round(float(err_map.mean()), 6),
        "max_diff": round(float(abs_diff.max()), 6),
        "psnr_ab": round(psnr, 3) if math.isfinite(psnr) else None,
        "gain": g,
        "width": int(rgb_a.shape[1]),
        "height": int(rgb_a.shape[0]),
    }
    return _encode_png(heat), stats


def _extract_raw_value(sample: Any, py: int, px: int) -> Any:
    import numpy as np  # type: ignore

    data = getattr(sample, "data", None)
    if not isinstance(data, np.ndarray):
        return None
    if not np.issubdtype(data.dtype, np.number):
        return None
    h, w = int(data.shape[0]), int(data.shape[1]) if data.ndim >= 2 else (0, 0)
    if h <= 0 or w <= 0:
        return None
    yy = max(0, min(h - 1, py))
    xx = max(0, min(w - 1, px))
    val = data[yy, xx]
    if np.ndim(val) == 0:
        return round(float(val), 6)
    flat = np.ravel(val)[:4]
    return [round(float(x), 6) for x in flat]


def probe_pixel_pair(
    path_a: pathlib.Path,
    path_b: pathlib.Path,
    *,
    norm_x: float,
    norm_y: float,
    ev: float = 0.0,
    modality: str = "auto",
) -> Dict[str, Any]:
    """Sample exact pixel + 5x5 patch mean values for A and B at normalized coords."""
    import numpy as np  # type: ignore

    rgb_a, rgb_b, sample_a, sample_b = _load_pair_rgb_and_raw(path_a, path_b, modality=modality, ev=ev)
    h, w = int(rgb_a.shape[0]), int(rgb_a.shape[1])
    nx = max(0.0, min(1.0, float(norm_x)))
    ny = max(0.0, min(1.0, float(norm_y)))
    px = max(0, min(w - 1, int(round(nx * (w - 1)))))
    py = max(0, min(h - 1, int(round(ny * (h - 1)))))

    y0, y1 = max(0, py - 2), min(h, py + 3)
    x0, x1 = max(0, px - 2), min(w, px + 3)

    va = [int(x) for x in rgb_a[py, px].tolist()]
    vb = [int(x) for x in rgb_b[py, px].tolist()]
    diff = [abs(va[c] - vb[c]) for c in range(3)]
    patch_a = [round(float(x), 2) for x in rgb_a[y0:y1, x0:x1].mean(axis=(0, 1)).tolist()]
    patch_b = [round(float(x), 2) for x in rgb_b[y0:y1, x0:x1].mean(axis=(0, 1)).tolist()]

    return {
        "x": px,
        "y": py,
        "width": w,
        "height": h,
        "a": {"rgb": va, "patch5_mean": patch_a, "raw": _extract_raw_value(sample_a, py, px)},
        "b": {"rgb": vb, "patch5_mean": patch_b, "raw": _extract_raw_value(sample_b, py, px)},
        "abs_diff": diff,
        "mae_pixel": round(float(np.mean(diff)), 2),
    }


def _to_luma(rgb_u8: Any) -> Any:
    import numpy as np  # type: ignore

    f = rgb_u8.astype(np.float32) / 255.0
    return 0.2126 * f[..., 0] + 0.7152 * f[..., 1] + 0.0722 * f[..., 2]


def _b64_map(arr_norm: Any, lut: Any, max_side: int = 512) -> str:
    import numpy as np  # type: ignore
    from PIL import Image  # type: ignore

    idx = np.clip((arr_norm * 255.0).astype(np.int32), 0, 255)
    img = Image.fromarray(lut[idx], mode="RGB")
    w, h = img.size
    if max(w, h) > max_side:
        scale = float(max_side) / float(max(w, h))
        nw = max(1, int(round(w * scale)))
        nh = max(1, int(round(h * scale)))
        img = img.resize((nw, nh), Image.Resampling.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def compute_roi_fft(
    path_a: pathlib.Path,
    path_b: pathlib.Path,
    *,
    x: float = 0.0,
    y: float = 0.0,
    w: float = 1.0,
    h: float = 1.0,
    ev: float = 0.0,
    modality: str = "auto",
) -> Dict[str, Any]:
    """Compute windowed 2D FFT log-magnitude spectra for ROI in A, B, and |FFT_A - FFT_B|."""
    import numpy as np  # type: ignore

    rgb_a, rgb_b, _, _ = _load_pair_rgb_and_raw(path_a, path_b, modality=modality, ev=ev)
    img_h, img_w = int(rgb_a.shape[0]), int(rgb_a.shape[1])

    nx = max(0.0, min(1.0, float(x)))
    ny = max(0.0, min(1.0, float(y)))
    nw = max(0.02, min(1.0 - nx, float(w)))
    nh = max(0.02, min(1.0 - ny, float(h)))

    x0 = int(round(nx * img_w))
    y0 = int(round(ny * img_h))
    x1 = min(img_w, max(x0 + 16, int(round((nx + nw) * img_w))))
    y1 = min(img_h, max(y0 + 16, int(round((ny + nh) * img_h))))
    if x1 - x0 < 16:
        x0 = max(0, x1 - 16)
    if y1 - y0 < 16:
        y0 = max(0, y1 - 16)

    la = _to_luma(rgb_a[y0:y1, x0:x1])
    lb = _to_luma(rgb_b[y0:y1, x0:x1])
    rh, rw = la.shape
    if max(rh, rw) > 1024:
        from PIL import Image  # type: ignore

        scale = 1024.0 / float(max(rh, rw))
        ds_w = max(16, int(round(rw * scale)))
        ds_h = max(16, int(round(rh * scale)))
        la = np.asarray(Image.fromarray(la, mode="F").resize((ds_w, ds_h), Image.Resampling.BILINEAR), dtype=np.float32)
        lb = np.asarray(Image.fromarray(lb, mode="F").resize((ds_w, ds_h), Image.Resampling.BILINEAR), dtype=np.float32)
        rh, rw = la.shape
    win = np.outer(np.hanning(rh).astype(np.float32), np.hanning(rw).astype(np.float32))
    la_w = (la - la.mean()) * win
    lb_w = (lb - lb.mean()) * win

    fa = np.abs(np.fft.fftshift(np.fft.fft2(la_w)))
    fb = np.abs(np.fft.fftshift(np.fft.fft2(lb_w)))
    log_a = np.log1p(fa)
    log_b = np.log1p(fb)
    log_d = np.log1p(np.abs(fa - fb))

    shared_max = max(float(log_a.max()), float(log_b.max()), 1e-6)
    diff_max = max(float(log_d.max()), 1e-6)

    # High-frequency energy (outside central 25% radius)
    yy, xx = np.ogrid[:rh, :rw]
    cy, cx = rh / 2.0, rw / 2.0
    dist = np.sqrt(((yy - cy) / max(cy, 1.0)) ** 2 + ((xx - cx) / max(cx, 1.0)) ** 2)
    hf_mask = dist >= 0.35
    hf_a = float(np.mean(fa[hf_mask] ** 2)) if np.any(hf_mask) else 0.0
    hf_b = float(np.mean(fb[hf_mask] ** 2)) if np.any(hf_mask) else 0.0
    hf_ratio = (hf_b / hf_a) if hf_a > 1e-12 else 0.0

    lut = _inferno_lut()
    return {
        "roi_px": {"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0, "img_w": img_w, "img_h": img_h},
        "fft_a_b64": _b64_map(log_a / shared_max, lut),
        "fft_b_b64": _b64_map(log_b / shared_max, lut),
        "fft_diff_b64": _b64_map(log_d / diff_max, lut),
        "hf_energy_a": round(hf_a, 4),
        "hf_energy_b": round(hf_b, 4),
        "hf_ratio_b_over_a": round(hf_ratio, 4),
    }
