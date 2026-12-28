"""Shared pure-NumPy image/video metrics and diagnostics (zero cv2, lazy numpy import)."""
from __future__ import annotations

import math
from typing import Any, Dict, Optional, Tuple


def _np():
    try:
        import numpy as np  # type: ignore
    except ImportError as exc:
        raise ImportError('Task metrics require numpy. Install with: pip install -e ".[viz]"') from exc
    return np


def to_float_rgb(img: Any) -> Any:
    """Normalize any 2D/3D uint8/uint16/float image to float32 `(H, W, 3)` in `[0, 255]`."""
    np = _np()
    arr = np.asarray(img)
    if arr.ndim == 2:
        arr = np.stack([arr, arr, arr], axis=-1)
    elif arr.ndim == 3 and arr.shape[0] in (1, 3, 4) and arr.shape[-1] not in (1, 3, 4):
        arr = np.transpose(arr, (1, 2, 0))
    if arr.shape[-1] == 1:
        arr = np.repeat(arr, 3, axis=-1)
    elif arr.shape[-1] > 3:
        arr = arr[..., :3]

    if arr.dtype == np.uint8:
        return arr.astype(np.float32)
    if arr.dtype == np.uint16:
        return np.clip(arr.astype(np.float32) / 65535.0 * 255.0, 0.0, 255.0)
    f = np.nan_to_num(arr.astype(np.float32), nan=0.0, posinf=1.0, neginf=0.0)
    if float(f.max()) <= 1.5 and float(f.min()) >= -0.05:
        return np.clip(f * 255.0, 0.0, 255.0)
    return np.clip(f, 0.0, 255.0)


def to_uint8_rgb(img: Any) -> Any:
    """Convert any 2D/3D image to contiguous `uint8 (H, W, 3)`."""
    np = _np()
    return np.ascontiguousarray(np.round(np.clip(to_float_rgb(img), 0.0, 255.0)).astype(np.uint8))


def to_luma(img: Any) -> Any:
    """Compute BT.601 luminance `(H, W)` in `[0, 255]` float32."""
    rgb = to_float_rgb(img)
    return 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]


def compute_psnr(pred: Any, gt: Any, peak: float = 255.0) -> float:
    """Compute PSNR (dB) between two arrays of the same shape."""
    np = _np()
    p = np.asarray(pred, dtype=np.float32)
    g = np.asarray(gt, dtype=np.float32)
    mse = float(np.mean((p - g) ** 2))
    if mse <= 1e-12:
        return 99.0
    return float(10.0 * math.log10((float(peak) ** 2) / mse))


def _gaussian_blur_2d(arr: Any, sigma: float = 1.5, radius: int = 5) -> Any:
    np = _np()
    coords = np.arange(-radius, radius + 1, dtype=np.float32)
    k = np.exp(-0.5 * (coords / float(sigma)) ** 2)
    k /= float(k.sum())
    px = np.pad(arr.astype(np.float32), ((0, 0), (radius, radius)), mode="edge")
    tmp = np.zeros_like(arr, dtype=np.float32)
    for i in range(k.size):
        tmp += k[i] * px[:, i : i + arr.shape[1]]
    py = np.pad(tmp, ((radius, radius), (0, 0)), mode="edge")
    out = np.zeros_like(arr, dtype=np.float32)
    for i in range(k.size):
        out += k[i] * py[i : i + arr.shape[0], :]
    return out


def compute_ssim(pred: Any, gt: Any, peak: float = 255.0) -> float:
    """Compute standard pure-NumPy SSIM across channels."""
    np = _np()
    p = np.asarray(pred, dtype=np.float32)
    g = np.asarray(gt, dtype=np.float32)
    if p.ndim == 2:
        p = p[..., None]
        g = g[..., None]
    h, w = p.shape[:2]
    radius = min(5, max(1, (min(h, w) - 1) // 2))
    c1 = (0.01 * float(peak)) ** 2
    c2 = (0.03 * float(peak)) ** 2
    vals = []
    for ch in range(p.shape[-1]):
        x = p[..., ch]
        y = g[..., ch]
        mu_x = _gaussian_blur_2d(x, 1.5, radius)
        mu_y = _gaussian_blur_2d(y, 1.5, radius)
        mu_x2, mu_y2, mu_xy = mu_x * mu_x, mu_y * mu_y, mu_x * mu_y
        sig_x2 = np.maximum(0.0, _gaussian_blur_2d(x * x, 1.5, radius) - mu_x2)
        sig_y2 = np.maximum(0.0, _gaussian_blur_2d(y * y, 1.5, radius) - mu_y2)
        sig_xy = _gaussian_blur_2d(x * y, 1.5, radius) - mu_xy
        num = (2.0 * mu_xy + c1) * (2.0 * sig_xy + c2)
        den = (mu_x2 + mu_y2 + c1) * (sig_x2 + sig_y2 + c2)
        vals.append(float(np.mean(num / np.maximum(den, 1e-12))))
    return float(np.mean(vals))


def compute_delta_e76(pred: Any, gt: Any) -> Dict[str, float]:
    """Compute CIE76 Delta-E and signed a*/b* chromaticity drift between two RGB images."""
    np = _np()
    from ..modalities.rgb import rgb_to_lab

    lp = rgb_to_lab(to_float_rgb(pred) / 255.0)
    lg = rgb_to_lab(to_float_rgb(gt) / 255.0)
    diff = lp - lg
    de = np.sqrt(np.sum(diff * diff, axis=-1))
    mean_da = float(diff[..., 1].mean())
    mean_db = float(diff[..., 2].mean())
    return {
        "mean_de": float(de.mean()),
        "p95_de": float(np.percentile(de, 95.0)),
        "mean_da": mean_da,
        "mean_db": mean_db,
        "chroma_cast_ab": float(math.hypot(mean_da, mean_db)),
    }


def compute_sobel_grad(img: Any) -> Any:
    """Compute Sobel gradient magnitude on luminance."""
    np = _np()
    gray = to_luma(img)
    p = np.pad(gray, 1, mode="edge")
    gx = -p[:-2, :-2] + p[:-2, 2:] - 2.0 * p[1:-1, :-2] + 2.0 * p[1:-1, 2:] - p[2:, :-2] + p[2:, 2:]
    gy = -p[:-2, :-2] - 2.0 * p[:-2, 1:-1] - p[:-2, 2:] + p[2:, :-2] + 2.0 * p[2:, 1:-1] + p[2:, 2:]
    return np.hypot(gx, gy)


def compute_grad_ratio(pred: Any, ref: Any) -> float:
    """Ratio of pred mean gradient to ref mean gradient over ref's top-25% edge pixels."""
    np = _np()
    gp = compute_sobel_grad(pred)
    gr = compute_sobel_grad(ref)
    thr = float(np.percentile(gr, 75.0))
    mask = gr >= max(thr, 1e-3)
    if int(mask.sum()) < 8:
        return 1.0
    return float(gp[mask].mean() / max(float(gr[mask].mean()), 1e-6))


def _downsample_max_side(arr: Any, max_side: int = 512) -> Any:
    np = _np()
    h, w = arr.shape[:2]
    m = max(h, w)
    if m <= max_side:
        return arr
    step = max(1, int(math.ceil(m / float(max_side))))
    return np.ascontiguousarray(arr[::step, ::step])


def compute_flat_noise_stats(img: Any) -> Dict[str, float]:
    """Estimate flat-region noise std (MAD of 3×3 high-pass Laplacian) and RGB noise correlation."""
    np = _np()
    rgb = _downsample_max_side(to_float_rgb(img), max_side=512)
    grad = compute_sobel_grad(rgb)
    thr = float(np.percentile(grad, 25.0))
    flat = grad <= max(thr, 1e-3)
    if int(flat.sum()) < 32:
        flat = np.ones(grad.shape, dtype=bool)

    hp_channels = []
    stds = []
    for c in range(3):
        ch = rgb[..., c]
        p = np.pad(ch, 1, mode="edge")
        # Immerkaer-style zero-mean 2D Laplacian scaled to unit noise variance
        lap = (
            p[:-2, :-2] - 2.0 * p[:-2, 1:-1] + p[:-2, 2:]
            - 2.0 * p[1:-1, :-2] + 4.0 * p[1:-1, 1:-1] - 2.0 * p[1:-1, 2:]
            + p[2:, :-2] - 2.0 * p[2:, 1:-1] + p[2:, 2:]
        ) / 6.0
        vals = lap[flat]
        mad = float(np.median(np.abs(vals - np.median(vals))))
        stds.append(1.4826 * mad)
        hp_channels.append(vals)

    corrs = []
    for i, j in ((0, 1), (0, 2), (1, 2)):
        si, sj = float(np.std(hp_channels[i])), float(np.std(hp_channels[j]))
        if si > 1e-5 and sj > 1e-5:
            corrs.append(abs(float(np.corrcoef(hp_channels[i], hp_channels[j])[0, 1])))
    return {
        "flat_noise_std": float(np.mean(stds)),
        "channel_noise_corr": float(np.mean(corrs)) if corrs else 0.0,
    }


def compute_fft_band_metrics(img: Any) -> Dict[str, float]:
    """Compute luma & chroma 2D FFT high-frequency energy fraction and periodic spike ratio."""
    np = _np()
    rgb = _downsample_max_side(to_float_rgb(img), max_side=256)
    h, w = rgb.shape[:2]
    y = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    u = -0.14713 * rgb[..., 0] - 0.28886 * rgb[..., 1] + 0.436 * rgb[..., 2]
    v = 0.615 * rgb[..., 0] - 0.51499 * rgb[..., 1] - 0.10001 * rgb[..., 2]

    win = np.outer(np.hanning(h), np.hanning(w)).astype(np.float32)
    yy, xx = np.meshgrid(np.linspace(-0.5, 0.5, h), np.linspace(-0.5, 0.5, w), indexing="ij")
    rr = np.hypot(xx, yy)
    band = (rr >= 0.06) & (rr <= 0.45)
    hf = rr >= 0.20

    def _stats(plane: Any) -> Tuple[float, float]:
        ac = plane - float(plane.mean())
        sp = np.fft.fftshift(np.fft.fft2(ac * win))
        pw = sp.real ** 2 + sp.imag ** 2
        total = float(pw.sum()) + 1e-12
        hf_frac = float(pw[hf].sum() / total) if int(hf.sum()) else 0.0
        bvals = pw[band]
        spike = float(np.percentile(bvals, 99.7) / (float(np.median(bvals)) + 1e-8)) if bvals.size > 16 else 1.0
        return hf_frac, spike

    y_hf, y_sp = _stats(y)
    u_hf, u_sp = _stats(u)
    v_hf, v_sp = _stats(v)
    return {
        "luma_hf_ratio": y_hf,
        "achrom_spike": y_sp,
        "chroma_spike": 0.5 * (u_sp + v_sp),
        "chroma_hf_ratio": 0.5 * (u_hf + v_hf),
    }


def make_false_color_fft_rgb(img: Any, patch_size: int = 128, nfft: int = 192) -> Any:
    """Render a centered 2D log-FFT power spectrum as a `uint8 (H, W, 3)` RGB image (zero matplotlib)."""
    np = _np()
    from ..core.viz.overlays import _get_colormap_lut
    from ..core.viz.spectra import compute_patch_log_fft

    rgb = to_float_rgb(img)
    h, w = rgb.shape[:2]
    ps = min(int(patch_size), h, w)
    pw = compute_patch_log_fft(rgb, center_xy=(w // 2, h // 2), patch_size=ps, nfft=max(nfft, ps))
    vmin = float(np.percentile(pw, 15.0))
    vmax = float(np.percentile(pw, 99.8))
    norm = np.clip((pw - vmin) / max(vmax - vmin, 1e-6), 0.0, 1.0)
    lut = _get_colormap_lut("magma")
    idx = np.clip(np.round(norm * 255.0), 0, 255).astype(np.uint8)
    return np.ascontiguousarray(lut[idx])
