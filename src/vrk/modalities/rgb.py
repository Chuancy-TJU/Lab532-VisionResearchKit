"""RGB / HDR modality adapter with pure-NumPy color transforms and tone-mapping."""
from __future__ import annotations

import math
import pathlib
from typing import Any, Dict, Tuple

from .base import ModalityAdapter, ModalitySample, require_numpy_pil

_DEFAULT_NPZ_KEYS = ("rgb", "image", "img", "hdr", "data", "arr_0")


def srgb_to_linear(img: Any) -> Any:
    """Convert sRGB array in [0, 1] to linear RGB."""
    np, _ = require_numpy_pil()
    x = np.clip(np.asarray(img, dtype=np.float32), 0.0, 1.0)
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4).astype(np.float32)


def linear_to_srgb(img: Any) -> Any:
    """Convert linear RGB array in [0, 1] to sRGB."""
    np, _ = require_numpy_pil()
    x = np.clip(np.asarray(img, dtype=np.float32), 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * (x ** (1.0 / 2.4)) - 0.055).astype(np.float32)


def rgb_to_yuv(img: Any) -> Any:
    """Convert normalized [0, 1] RGB (..., 3) to BT.601 YUV (..., 3)."""
    np, _ = require_numpy_pil()
    x = np.asarray(img, dtype=np.float32)
    r, g, b = x[..., 0], x[..., 1], x[..., 2]
    y = 0.299 * r + 0.587 * g + 0.114 * b
    u = -0.14713 * r - 0.28886 * g + 0.436 * b
    v = 0.615 * r - 0.51499 * g - 0.10001 * b
    return np.stack([y, u, v], axis=-1).astype(np.float32)


def rgb_to_lab(img: Any) -> Any:
    """Convert sRGB [0, 1] (..., 3) to CIE Lab (D65 white point) using pure NumPy."""
    np, _ = require_numpy_pil()
    lin = srgb_to_linear(img)
    r, g, b = lin[..., 0], lin[..., 1], lin[..., 2]
    # sRGB to XYZ (D65)
    x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    y = (0.2126729 * r + 0.7151522 * g + 0.0721750 * b) / 1.00000
    z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883

    eps = 216.0 / 24389.0
    kappa = 24389.0 / 27.0

    def _f(t: Any) -> Any:
        return np.where(t > eps, np.cbrt(np.maximum(t, 0.0)), (kappa * t + 16.0) / 116.0)

    fx, fy, fz = _f(x), _f(y), _f(z)
    L = 116.0 * fy - 16.0
    a = 500.0 * (fx - fy)
    b_ch = 200.0 * (fy - fz)
    return np.stack([L, a, b_ch], axis=-1).astype(np.float32)


def tonemap(
    img: Any,
    method: str = "reinhard",
    ev: float = 0.0,
    mu: float = 5000.0,
    to_srgb: bool = True,
) -> Any:
    """Tone-map a linear/HDR RGB array into `uint8 (H, W, 3)`."""
    np, _ = require_numpy_pil()
    arr = np.asarray(img, dtype=np.float32)
    if arr.ndim == 2:
        arr = np.stack([arr, arr, arr], axis=-1)
    if arr.shape[-1] > 3:
        arr = arr[..., :3]
    gain = float(2.0 ** float(ev))
    x = np.maximum(arr * gain, 0.0)
    m = method.strip().lower()
    if m == "linear":
        mapped = np.clip(x, 0.0, 1.0)
    elif m == "reinhard":
        mapped = x / (1.0 + x)
    elif m in ("mu_law", "mulaw", "mu"):
        x_norm = np.clip(x, 0.0, 1.0) if float(x.max()) <= 1.0 else (x / (float(x.max()) + 1e-8))
        mapped = np.log1p(float(mu) * x_norm) / math.log1p(float(mu))
    elif m == "aces":
        a, b, c, d, e = 2.51, 0.03, 2.43, 0.59, 0.14
        mapped = np.clip((x * (a * x + b)) / (x * (c * x + d) + e), 0.0, 1.0)
    else:
        raise ValueError(f"Unsupported tonemap method '{method}'. Choose linear, reinhard, mu_law, or aces.")
    out = linear_to_srgb(mapped) if to_srgb else np.clip(mapped, 0.0, 1.0)
    return np.ascontiguousarray(np.round(out * 255.0).clip(0, 255).astype(np.uint8))


def _load_array_from_file(path: pathlib.Path, key: str | None = None) -> Tuple[Any, Dict[str, Any]]:
    np, Image = require_numpy_pil()
    ext = path.suffix.lower()
    meta: Dict[str, Any] = {"format": ext.lstrip(".")}
    if ext == ".npy":
        arr = np.load(str(path))
        return arr, meta
    if ext == ".npz":
        with np.load(str(path), allow_pickle=False) as z:
            chosen = key
            if chosen is None:
                for cand in _DEFAULT_NPZ_KEYS:
                    if cand in z.files:
                        chosen = cand
                        break
                if chosen is None and z.files:
                    chosen = z.files[0]
            if chosen is None or chosen not in z.files:
                raise KeyError(f"No usable array key found in {path} (keys={z.files})")
            meta["npz_key"] = chosen
            meta["npz_keys"] = list(z.files)
            return np.asarray(z[chosen]), meta
    with Image.open(str(path)) as im:
        mode = im.mode
        meta["pil_mode"] = mode
        if mode in ("I;16", "I;16L", "I;16B", "I"):
            arr = np.asarray(im, dtype=np.float32)
            denom = 65535.0 if arr.max() > 255.0 else 255.0
            arr = arr / denom
            meta["is_hdr"] = False
            return arr, meta
        if mode == "F":
            arr = np.asarray(im, dtype=np.float32)
            meta["is_hdr"] = True
            return arr, meta
        arr = np.asarray(im.convert("RGB"), dtype=np.uint8)
        return arr, meta


class RGBAdapter(ModalityAdapter):
    """Adapter for 8/16-bit RGB images and float32 linear/HDR arrays."""

    name = "rgb"
    extensions = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".npy", ".npz")
    description = "8/16-bit RGB and float32 HDR images (EV shift, tone-mapping, YUV/Lab)"

    def load(self, path: str | pathlib.Path, key: str | None = None, **kwargs: Any) -> ModalitySample:
        np, _ = require_numpy_pil()
        p = pathlib.Path(path)
        arr, meta = _load_array_from_file(p, key=key)
        if arr.ndim == 3 and arr.shape[0] in (1, 3, 4) and arr.shape[-1] not in (1, 3, 4):
            arr = np.transpose(arr, (1, 2, 0))
            meta["transposed_chw_to_hwc"] = True
        if arr.ndim == 2:
            arr = np.stack([arr, arr, arr], axis=-1)
        is_float = np.issubdtype(arr.dtype, np.floating)
        meta["is_hdr"] = bool(meta.get("is_hdr") or (is_float and float(np.nanmax(arr)) > 1.05))
        return ModalitySample(modality=self.name, data=arr, metadata=meta, source_path=str(p))

    def to_preview(
        self,
        sample: ModalitySample,
        ev: float = 0.0,
        tonemap_method: str = "reinhard",
        **kwargs: Any,
    ) -> Any:
        np, _ = require_numpy_pil()
        arr = np.asarray(sample.data)
        if arr.ndim == 2:
            arr = np.stack([arr, arr, arr], axis=-1)
        if arr.shape[-1] > 3:
            arr = arr[..., :3]

        if arr.dtype == np.uint8:
            if abs(float(ev)) < 1e-6:
                return np.ascontiguousarray(arr)
            lin = srgb_to_linear(arr.astype(np.float32) / 255.0)
            return tonemap(lin, method="linear", ev=ev, to_srgb=True)

        if np.issubdtype(arr.dtype, np.integer):
            max_val = 65535.0 if arr.dtype == np.uint16 else float(np.iinfo(arr.dtype).max)
            norm = np.clip(arr.astype(np.float32) / max_val, 0.0, 1.0)
            if abs(float(ev)) < 1e-6:
                return np.ascontiguousarray(np.round(norm * 255.0).astype(np.uint8))
            return tonemap(srgb_to_linear(norm), method="linear", ev=ev, to_srgb=True)

        arr_f = np.nan_to_num(arr.astype(np.float32), nan=0.0, posinf=1.0, neginf=0.0)
        if sample.metadata.get("is_hdr") or float(arr_f.max()) > 1.05:
            return tonemap(arr_f, method=tonemap_method, ev=ev, to_srgb=True)
        gain = float(2.0 ** float(ev))
        return np.ascontiguousarray(np.round(np.clip(arr_f * gain, 0.0, 1.0) * 255.0).astype(np.uint8))

    def stats(self, sample: ModalitySample) -> Dict[str, Any]:
        np, _ = require_numpy_pil()
        arr = np.asarray(sample.data, dtype=np.float32)
        if sample.data.dtype == np.uint8:
            scale = 255.0
        elif sample.data.dtype == np.uint16:
            scale = 65535.0
        else:
            scale = 1.0
        norm = arr / scale
        finite = np.isfinite(norm)
        safe = np.where(finite, norm, 0.0)
        pos = safe[safe > 1e-6]
        dyn_stops = float(math.log2(float(np.percentile(pos, 99.9)) / float(np.percentile(pos, 0.1)))) if pos.size > 16 and float(np.percentile(pos, 0.1)) > 0 else 0.0
        ch_means = [round(float(safe[..., c].mean()), 5) for c in range(safe.shape[-1])] if safe.ndim == 3 else [round(float(safe.mean()), 5)]
        ch_stds = [round(float(safe[..., c].std()), 5) for c in range(safe.shape[-1])] if safe.ndim == 3 else [round(float(safe.std()), 5)]
        return {
            "modality": self.name,
            "shape": list(sample.data.shape),
            "dtype": str(sample.data.dtype),
            "is_hdr": bool(sample.metadata.get("is_hdr", False)),
            "min": round(float(safe.min()), 5),
            "max": round(float(safe.max()), 5),
            "channel_means": ch_means,
            "channel_stds": ch_stds,
            "zero_ratio": round(float((safe <= 1e-6).mean()), 5),
            "sat_ratio": round(float((safe >= 0.999).mean()), 5),
            "dynamic_range_stops": round(max(0.0, dyn_stops), 2),
        }
