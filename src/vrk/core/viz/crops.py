"""Smart ROI selection, split/side-by-side comparisons, and aspect-preserving resize (pure NumPy + Pillow)."""
from __future__ import annotations

from typing import Tuple

import numpy as np
from PIL import Image


def _gaussian_blur_2d(arr: np.ndarray, sigma: float) -> np.ndarray:
    s = max(float(sigma), 0.5)
    radius = max(1, int(round(3.0 * s)))
    # Cap radius for very large images so pure NumPy stays snappy
    radius = min(radius, 48)
    coords = np.arange(-radius, radius + 1, dtype=np.float32)
    kernel = np.exp(-0.5 * (coords / s) ** 2)
    kernel /= float(kernel.sum())

    # Separable convolution along X then Y using reflect/edge padding
    pad_x = np.pad(arr.astype(np.float32), ((0, 0), (radius, radius)), mode="edge")
    tmp = np.zeros_like(arr, dtype=np.float32)
    for k in range(kernel.size):
        tmp += kernel[k] * pad_x[:, k : k + arr.shape[1]]

    pad_y = np.pad(tmp, ((radius, radius), (0, 0)), mode="edge")
    out = np.zeros_like(arr, dtype=np.float32)
    for k in range(kernel.size):
        out += kernel[k] * pad_y[k : k + arr.shape[0], :]
    return out


def pick_peak_density_box(
    score_map: np.ndarray,
    target_hw: Tuple[int, int],
    crop_size: int = 512,
    margin_frac: float = 0.10,
) -> Tuple[int, int, int, int]:
    """Find `(y0, y1, x0, x1)` maximizing smoothed `score_map` density inside interior margin."""
    rh, rw = int(target_hw[0]), int(target_hw[1])
    cs = min(int(crop_size), rh, rw)
    m = score_map.astype(np.float32)
    if m.shape[:2] != (rh, rw):
        m = np.asarray(Image.fromarray(m, mode="F").resize((rw, rh), resample=Image.BILINEAR), dtype=np.float32)
    my = int(round(rh * float(margin_frac)))
    mx = int(round(rw * float(margin_frac)))
    roi = np.zeros_like(m)
    if rh - 2 * my > 0 and rw - 2 * mx > 0:
        roi[my : rh - my, mx : rw - mx] = m[my : rh - my, mx : rw - mx]
    else:
        roi = m

    if float(roi.max()) <= 1e-8:
        y0, x0 = (rh - cs) // 2, (rw - cs) // 2
        return y0, y0 + cs, x0, x0 + cs

    dens = _gaussian_blur_2d(roi, sigma=max(1.0, cs / 5.0))
    cy, cx = divmod(int(np.argmax(dens)), rw)
    y0 = int(np.clip(cy - cs // 2, 0, rh - cs))
    x0 = int(np.clip(cx - cs // 2, 0, rw - cs))
    return y0, y0 + cs, x0, x0 + cs


def pick_high_edge_box(
    rgb: np.ndarray,
    crop_size: int = 512,
    margin_frac: float = 0.14,
) -> Tuple[int, int, int, int]:
    """Find `(y0, y1, x0, x1)` centered on high-contrast text/sharp-edge regions."""
    if rgb.ndim == 2:
        gray = rgb.astype(np.float32)
    else:
        arr = rgb.astype(np.float32)
        gray = 0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]
    p = np.pad(gray, 1, mode="edge")
    gx = (
        -p[:-2, :-2] + p[:-2, 2:]
        - 2.0 * p[1:-1, :-2] + 2.0 * p[1:-1, 2:]
        - p[2:, :-2] + p[2:, 2:]
    )
    gy = (
        -p[:-2, :-2] - 2.0 * p[:-2, 1:-1] - p[:-2, 2:]
        + p[2:, :-2] + 2.0 * p[2:, 1:-1] + p[2:, 2:]
    )
    mag = np.hypot(gx, gy)
    return pick_peak_density_box(mag, rgb.shape[:2], crop_size=crop_size, margin_frac=margin_frac)


def make_split_comparison(
    left_rgb: np.ndarray,
    right_rgb: np.ndarray,
    split_frac: float = 0.5,
    divider_color: Tuple[int, int, int] = (0, 229, 255),
    divider_px: int = 3,
) -> np.ndarray:
    """Create a vertically split before/after composite (`left` on left, `right` on right)."""
    if left_rgb.shape[:2] != right_rgb.shape[:2]:
        raise ValueError(f"Shape mismatch: {left_rgb.shape} vs {right_rgb.shape}")
    h, w = left_rgb.shape[:2]
    col = int(np.clip(round(w * float(split_frac)), 1, w - 1))
    out = np.ascontiguousarray(np.concatenate([left_rgb[:, :col], right_rgb[:, col:]], axis=1))
    if divider_px > 0:
        half = max(0, int(divider_px) // 2)
        x0, x1 = max(0, col - half), min(w, col + half + (int(divider_px) % 2))
        out[:, x0:x1] = np.asarray(divider_color, dtype=out.dtype)
    return out


def make_side_by_side(
    left_rgb: np.ndarray,
    right_rgb: np.ndarray,
    divider_color: Tuple[int, int, int] = (0, 229, 255),
    divider_px: int = 2,
) -> np.ndarray:
    """Concatenate two same-height RGB images horizontally with an optional vertical divider."""
    if left_rgb.shape[0] != right_rgb.shape[0]:
        raise ValueError(f"Height mismatch: {left_rgb.shape} vs {right_rgb.shape}")
    h, wl = left_rgb.shape[:2]
    out = np.ascontiguousarray(np.concatenate([left_rgb, right_rgb], axis=1))
    if divider_px > 0:
        half = max(0, int(divider_px) // 2)
        x0, x1 = max(0, wl - half), min(out.shape[1], wl + half + (int(divider_px) % 2))
        out[:, x0:x1] = np.asarray(divider_color, dtype=out.dtype)
    return out


def resize_fit(
    rgb: np.ndarray,
    width: int,
    height: int,
    pad_color: Tuple[int, int, int] = (0, 0, 0),
) -> np.ndarray:
    """Resize RGB image to fit inside `(width, height)` preserving aspect ratio with letterboxing."""
    arr = np.stack([rgb, rgb, rgb], axis=-1) if rgb.ndim == 2 else rgb
    h, w = arr.shape[:2]
    scale = min(float(width) / max(w, 1), float(height) / max(h, 1))
    nw = max(1, int(round(w * scale)))
    nh = max(1, int(round(h * scale)))
    resample = Image.BOX if scale < 1.0 else Image.BICUBIC
    rs = np.asarray(Image.fromarray(np.ascontiguousarray(arr.astype(np.uint8)), mode="RGB").resize((nw, nh), resample=resample), dtype=np.uint8)
    canvas = np.full((height, width, 3), pad_color, dtype=np.uint8)
    y0 = (height - nh) // 2
    x0 = (width - nw) // 2
    canvas[y0 : y0 + nh, x0 : x0 + nw] = rs
    return canvas
