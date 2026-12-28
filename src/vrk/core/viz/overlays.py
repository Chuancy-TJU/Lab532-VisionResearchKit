"""Pixel-space overlay, residual, heatmap, and annotation utilities (pure NumPy + Pillow, zero cv2)."""
from __future__ import annotations

from typing import Dict, List, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

# Anchor RGB stops for crisp perceptually distinct 256-entry colormaps (no matplotlib/cv2 required).
_CMAP_STOPS: Dict[str, List[Tuple[float, Tuple[int, int, int]]]] = {
    "inferno": [
        (0.0, (0, 0, 4)),
        (0.25, (87, 16, 110)),
        (0.5, (188, 55, 84)),
        (0.75, (249, 142, 9)),
        (1.0, (252, 255, 164)),
    ],
    "magma": [
        (0.0, (0, 0, 4)),
        (0.25, (81, 18, 124)),
        (0.5, (183, 55, 121)),
        (0.75, (252, 137, 97)),
        (1.0, (252, 253, 191)),
    ],
    "viridis": [
        (0.0, (68, 1, 84)),
        (0.25, (59, 82, 139)),
        (0.5, (33, 145, 140)),
        (0.75, (94, 201, 98)),
        (1.0, (253, 231, 37)),
    ],
    "plasma": [
        (0.0, (13, 8, 135)),
        (0.25, (126, 3, 168)),
        (0.5, (204, 71, 120)),
        (0.75, (248, 149, 64)),
        (1.0, (240, 249, 33)),
    ],
    "turbo": [
        (0.0, (48, 18, 59)),
        (0.2, (62, 155, 254)),
        (0.4, (70, 248, 132)),
        (0.6, (225, 221, 55)),
        (0.8, (240, 91, 18)),
        (1.0, (122, 4, 3)),
    ],
    "jet": [
        (0.0, (0, 0, 128)),
        (0.25, (0, 128, 255)),
        (0.5, (128, 255, 128)),
        (0.75, (255, 128, 0)),
        (1.0, (128, 0, 0)),
    ],
}
_CMAP_LUT_CACHE: Dict[str, np.ndarray] = {}


def _get_colormap_lut(name: str) -> np.ndarray:
    key = name.lower().strip()
    if key not in _CMAP_STOPS:
        raise ValueError(f"Unsupported colormap '{name}'. Choose from {sorted(_CMAP_STOPS)}.")
    if key not in _CMAP_LUT_CACHE:
        stops = _CMAP_STOPS[key]
        xs = np.array([s[0] for s in stops], dtype=np.float32)
        grid = np.linspace(0.0, 1.0, 256, dtype=np.float32)
        lut = np.stack(
            [np.interp(grid, xs, [s[1][c] for s in stops]) for c in range(3)],
            axis=-1,
        )
        _CMAP_LUT_CACHE[key] = np.clip(np.round(lut), 0, 255).astype(np.uint8)
    return _CMAP_LUT_CACHE[key]


def _dilate_bool(mask: np.ndarray, radius_px: int) -> np.ndarray:
    if radius_px <= 1:
        return mask
    out = mask.copy()
    steps = max(0, int(radius_px) - 1)
    for _ in range(steps):
        cur = out.copy()
        out[1:, :] |= cur[:-1, :]
        out[:-1, :] |= cur[1:, :]
        out[:, 1:] |= cur[:, :-1]
        out[:, :-1] |= cur[:, 1:]
    return out


def make_region_palette(n: int = 256, seed: int = 12345) -> np.ndarray:
    """Generate a deterministic RGB uint8 palette for region/segmentation IDs (ID 0 is black)."""
    rng = np.random.default_rng(seed)
    pal = np.zeros((n, 3), dtype=np.uint8)
    if n > 1:
        pal[1:] = rng.integers(50, 245, size=(n - 1, 3), dtype=np.uint8)
    return pal


def overlay_segmentation(
    img: np.ndarray,
    seg_id: np.ndarray,
    alpha: float = 0.35,
    border_px: int = 2,
    border_color: Tuple[int, int, int] = (255, 255, 255),
    palette: np.ndarray | None = None,
) -> np.ndarray:
    """Overlay an integer segmentation label map and crisp boundaries onto an RGB/gray image."""
    base = np.stack([img, img, img], axis=-1) if img.ndim == 2 else img
    h, w = base.shape[:2]
    if seg_id.shape[:2] != (h, w):
        seg_rs = np.asarray(
            Image.fromarray(seg_id.astype(np.int32), mode="I").resize((w, h), resample=Image.NEAREST),
            dtype=seg_id.dtype,
        )
    else:
        seg_rs = seg_id

    out = base.astype(np.float32).copy()
    if alpha > 0.0:
        max_id = int(seg_rs.max()) if seg_rs.size > 0 else 1
        pal = palette if palette is not None else make_region_palette(max(256, max_id + 1))
        color = pal[np.clip(seg_rs, 0, len(pal) - 1)]
        valid = seg_rs > 0
        out[valid] = (1.0 - alpha) * out[valid] + alpha * color[valid].astype(np.float32)

    if border_px > 0:
        bnd = np.zeros((h, w), dtype=bool)
        bnd[:-1, :] |= seg_rs[:-1, :] != seg_rs[1:, :]
        bnd[:, :-1] |= seg_rs[:, :-1] != seg_rs[:, 1:]
        bnd = _dilate_bool(bnd, int(border_px))
        out[bnd] = np.asarray(border_color, dtype=np.float32)
    return np.ascontiguousarray(np.clip(out, 0, 255).astype(np.uint8))


def draw_points_overlay(
    rgb: np.ndarray,
    points_xy: Sequence[Sequence[float]],
    labels: Sequence[str] | None = None,
    color_map: Dict[str, Tuple[int, int, int]] | None = None,
    default_color: Tuple[int, int, int] = (0, 229, 255),
    src_hw: Tuple[int, int] | None = None,
    radius: int | None = None,
    outline: bool = True,
) -> np.ndarray:
    """Draw scatter points (optionally scaled from `src_hw` and colored by label) onto RGB."""
    base = np.stack([rgb, rgb, rgb], axis=-1) if rgb.ndim == 2 else rgb
    h, w = base.shape[:2]
    im = Image.fromarray(np.ascontiguousarray(base.astype(np.uint8)), mode="RGB")
    draw = ImageDraw.Draw(im)
    if src_hw is not None:
        sy, sx = float(h) / float(src_hw[0]), float(w) / float(src_hw[1])
    else:
        sy, sx = 1.0, 1.0
    rad = int(radius) if radius is not None else max(4, int(round(min(h, w) / 140.0)))
    cmap = color_map or {}

    for idx, pt in enumerate(points_xy):
        cx = int(round(float(pt[0]) * sx))
        cy = int(round(float(pt[1]) * sy))
        if not (0 <= cx < w and 0 <= cy < h):
            continue
        col = tuple(int(c) for c in (cmap.get(labels[idx], default_color) if labels is not None else default_color))
        if outline:
            draw.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=(0, 0, 0))
            inner = max(2, rad - 2)
            draw.ellipse((cx - inner, cy - inner, cx + inner, cy + inner), fill=col)
        else:
            draw.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=col)
    return np.ascontiguousarray(np.asarray(im, dtype=np.uint8))


def blend_heatmap(
    base_rgb: np.ndarray,
    heat_01: np.ndarray,
    colormap: str = "inferno",
    alpha: float = 0.72,
    bg_dim: float = 0.65,
) -> np.ndarray:
    """Blend a [0, 1] scalar heatmap onto a dimmed grayscale copy of `base_rgb`."""
    lut = _get_colormap_lut(colormap)
    h, w = base_rgb.shape[:2]
    hf = heat_01.astype(np.float32)
    if hf.shape[:2] != (h, w):
        hf = np.asarray(Image.fromarray(hf, mode="F").resize((w, h), resample=Image.BILINEAR), dtype=np.float32)
    idx = np.clip(np.round(hf * 255.0), 0, 255).astype(np.uint8)
    cmap_rgb = lut[idx].astype(np.float32)
    if base_rgb.ndim == 2:
        gray = base_rgb.astype(np.float32)
    else:
        b = base_rgb.astype(np.float32)
        gray = 0.299 * b[..., 0] + 0.587 * b[..., 1] + 0.114 * b[..., 2]
    gray3 = np.stack([gray, gray, gray], axis=-1) * float(bg_dim)
    blended = (1.0 - float(alpha)) * gray3 + float(alpha) * cmap_rgb
    return np.ascontiguousarray(np.clip(blended, 0.0, 255.0).astype(np.uint8))


def make_signed_residual(
    img_a: np.ndarray,
    img_b: np.ndarray,
    gain: float = 5.0,
    midpoint: float = 128.0,
) -> np.ndarray:
    """Compute amplified signed difference `midpoint + gain * (img_a - img_b)` as RGB uint8."""
    diff = img_a.astype(np.float32) - img_b.astype(np.float32)
    return np.ascontiguousarray(np.clip(float(midpoint) + float(gain) * diff, 0.0, 255.0).astype(np.uint8))


def make_abs_diff_heatmap(
    img_a: np.ndarray,
    img_b: np.ndarray,
    base_rgb: np.ndarray | None = None,
    scale_max: float = 8.0,
    colormap: str = "turbo",
    alpha: float = 0.78,
) -> np.ndarray:
    """Visualize mean absolute RGB difference `|img_a - img_b|` as a heatmap."""
    abs_diff = np.abs(img_a.astype(np.float32) - img_b.astype(np.float32))
    mag = abs_diff.mean(axis=-1) if abs_diff.ndim == 3 else abs_diff
    heat_01 = np.clip(mag / max(float(scale_max), 1e-6), 0.0, 1.0)
    bg = base_rgb if base_rgb is not None else img_a
    return blend_heatmap(bg, heat_01, colormap=colormap, alpha=alpha)


def draw_crop_boxes(
    rgb: np.ndarray,
    boxes: Sequence[Tuple[int, int, int, int]],
    colors: Sequence[Tuple[int, int, int]] | None = None,
    labels: Sequence[str] | None = None,
    thickness: int = 3,
) -> np.ndarray:
    """Draw axis-aligned `(y0, y1, x0, x1)` boxes and optional labels onto an RGB image."""
    base = np.stack([rgb, rgb, rgb], axis=-1) if rgb.ndim == 2 else rgb
    im = Image.fromarray(np.ascontiguousarray(base.astype(np.uint8)), mode="RGB")
    draw = ImageDraw.Draw(im)
    default_colors = [(0, 229, 255), (255, 160, 0), (57, 255, 20), (255, 64, 129)]
    font = ImageFont.load_default()
    for i, (y0, y1, x0, x1) in enumerate(boxes):
        col = tuple(int(c) for c in (colors[i] if colors is not None else default_colors[i % len(default_colors)]))
        draw.rectangle((int(x0), int(y0), int(x1), int(y1)), outline=col, width=max(1, int(thickness)))
        if labels is not None and i < len(labels) and labels[i]:
            ty = max(2, int(y0) - 14)
            draw.text((int(x0) + 2, ty), str(labels[i]), fill=col, font=font)
    return np.ascontiguousarray(np.asarray(im, dtype=np.uint8))
