"""RAW (Bayer / Quad-Bayer) modality adapter with pure-NumPy minimal ISP and diagnostics."""
from __future__ import annotations

import pathlib
from typing import Any, Dict, Optional, Sequence, Tuple

from .base import ModalityAdapter, ModalitySample, require_numpy_pil
from .rgb import linear_to_srgb

_DEFAULT_RAW_KEYS = ("raw", "bayer", "moire", "clean", "data", "img", "image", "arr_0")
_PATTERNS = {
    "RGGB": ((0, 0), (0, 1), (1, 0), (1, 1)),  # (R, Gr, Gb, B)
    "BGGR": ((1, 1), (1, 0), (0, 1), (0, 0)),
    "GRBG": ((0, 1), (0, 0), (1, 1), (1, 0)),
    "GBRG": ((1, 0), (1, 1), (0, 0), (0, 1)),
}


def _infer_white_level(arr: Any) -> float:
    np, _ = require_numpy_pil()
    if np.issubdtype(arr.dtype, np.floating):
        mx = float(np.nanmax(arr)) if arr.size else 1.0
        if mx <= 1.5:
            return 1.0
        if mx <= 1023.0:
            return 1023.0
        if mx <= 4095.0:
            return 4095.0
        if mx <= 16383.0:
            return 16383.0
        return 65535.0
    mx = float(arr.max()) if arr.size else 0.0
    if arr.dtype == np.uint8:
        return 255.0
    if mx <= 1023.0:
        return 1023.0
    if mx <= 4095.0:
        return 4095.0
    if mx <= 16383.0:
        return 16383.0
    return 65535.0


def pack_bayer(mosaic: Any, pattern: str = "RGGB") -> Any:
    """Pack single-channel `(H, W)` Bayer mosaic into `(H/2, W/2, 4)` ordered `[R, Gr, Gb, B]`."""
    np, _ = require_numpy_pil()
    pat = pattern.upper()
    if pat not in _PATTERNS:
        raise ValueError(f"Unsupported Bayer pattern '{pattern}'. Choose from {sorted(_PATTERNS)}.")
    arr = np.asarray(mosaic)
    h, w = (arr.shape[0] // 2) * 2, (arr.shape[1] // 2) * 2
    crop = arr[:h, :w]
    coords = _PATTERNS[pat]
    ch = [crop[r::2, c::2] for (r, c) in coords]
    return np.ascontiguousarray(np.stack(ch, axis=-1))


def unpack_bayer(packed: Any, pattern: str = "RGGB") -> Any:
    """Unpack `(H, W, 4)` `[R, Gr, Gb, B]` array into `(2H, 2W)` Bayer mosaic."""
    np, _ = require_numpy_pil()
    pat = pattern.upper()
    if pat not in _PATTERNS:
        raise ValueError(f"Unsupported Bayer pattern '{pattern}'. Choose from {sorted(_PATTERNS)}.")
    arr = np.asarray(packed)
    if arr.ndim == 3 and arr.shape[0] == 4 and arr.shape[-1] != 4:
        arr = np.transpose(arr, (1, 2, 0))
    h, w = arr.shape[:2]
    mosaic = np.zeros((h * 2, w * 2), dtype=arr.dtype)
    for idx, (r, c) in enumerate(_PATTERNS[pat]):
        mosaic[r::2, c::2] = arr[..., idx]
    return mosaic


def _upsample_2x(ch: Any) -> Any:
    np, _ = require_numpy_pil()
    h, w = ch.shape
    up = np.empty((h * 2, w * 2), dtype=np.float32)
    up[0::2, 0::2] = ch
    up[0::2, 1::2] = ch
    up[1::2, 0::2] = ch
    up[1::2, 1::2] = ch
    # Smooth 2x bilinear via simple shifted average
    padded = np.pad(up, 1, mode="edge")
    return 0.25 * (
        padded[:-2, :-2] * 0.0
        + padded[1:-1, 1:-1] * 2.0
        + (padded[1:-1, :-2] + padded[1:-1, 2:] + padded[:-2, 1:-1] + padded[2:, 1:-1]) * 0.5
    )


def bilinear_demosaic(mosaic: Any, pattern: str = "RGGB") -> Any:
    """Fast pure-NumPy bilinear demosaic returning float32 `(H, W, 3)` RGB."""
    np, _ = require_numpy_pil()
    packed = pack_bayer(mosaic.astype(np.float32), pattern=pattern)
    r = _upsample_2x(packed[..., 0])
    g = _upsample_2x(0.5 * (packed[..., 1] + packed[..., 2]))
    b = _upsample_2x(packed[..., 3])
    return np.stack([r, g, b], axis=-1).astype(np.float32)


def render_raw_preview(
    raw: Any,
    bayer_pattern: str = "RGGB",
    black_level: Optional[float] = None,
    white_level: Optional[float] = None,
    wb_gains: Optional[Sequence[float]] = None,
    auto_wb: bool = True,
    ccm: Optional[Any] = None,
    ev: float = 0.0,
    gamma: float = 2.2,
    demosaic: bool = True,
) -> Any:
    """Deterministic minimal ISP rendering RAW `(H, W)` or `(H, W, 4)`/`(4, H, W)` to `uint8` RGB."""
    np, _ = require_numpy_pil()
    arr = np.asarray(raw, dtype=np.float32)
    bl = float(black_level) if black_level is not None else 0.0
    wl = float(white_level) if white_level is not None else _infer_white_level(raw)
    denom = max(wl - bl, 1e-6)
    norm = np.clip((arr - bl) / denom, 0.0, 1.0)

    if norm.ndim == 2:
        packed = pack_bayer(norm, pattern=bayer_pattern)
    elif norm.ndim == 3 and norm.shape[0] == 4 and norm.shape[-1] != 4:
        packed = np.transpose(norm, (1, 2, 0))
    elif norm.ndim == 3 and norm.shape[-1] == 4:
        packed = norm
    else:
        raise ValueError(f"Expected 2D mosaic or 4-ch packed RAW, got shape {arr.shape}")

    if wb_gains is not None:
        g_vals = [float(x) for x in wb_gains]
        if len(g_vals) == 3:
            r_g, gr_g, gb_g, b_g = g_vals[0], g_vals[1], g_vals[1], g_vals[2]
        elif len(g_vals) == 4:
            r_g, gr_g, gb_g, b_g = g_vals
        else:
            raise ValueError("wb_gains must have 3 or 4 values")
    elif auto_wb:
        r_m = float(packed[..., 0].mean()) + 1e-6
        g_m = float(0.5 * (packed[..., 1].mean() + packed[..., 2].mean())) + 1e-6
        b_m = float(packed[..., 3].mean()) + 1e-6
        r_g, gr_g, gb_g, b_g = float(np.clip(g_m / r_m, 0.5, 4.0)), 1.0, 1.0, float(np.clip(g_m / b_m, 0.5, 4.0))
    else:
        r_g = gr_g = gb_g = b_g = 1.0

    gains = np.array([r_g, gr_g, gb_g, b_g], dtype=np.float32).reshape(1, 1, 4)
    wb_packed = np.clip(packed * gains, 0.0, 1.0)

    if demosaic:
        rgb = bilinear_demosaic(unpack_bayer(wb_packed, pattern=bayer_pattern), pattern=bayer_pattern)
    else:
        rgb = np.stack(
            [wb_packed[..., 0], 0.5 * (wb_packed[..., 1] + wb_packed[..., 2]), wb_packed[..., 3]],
            axis=-1,
        )

    if ccm is not None:
        mat = np.asarray(ccm, dtype=np.float32).reshape(3, 3)
        rgb = np.einsum("ij,hwj->hwi", mat, rgb)

    ev_gain = float(2.0 ** float(ev))
    rgb = np.clip(rgb * ev_gain, 0.0, 1.0)
    if abs(float(gamma) - 2.2) < 1e-3:
        out = linear_to_srgb(rgb)
    else:
        out = np.power(rgb, 1.0 / max(float(gamma), 0.1))
    return np.ascontiguousarray(np.round(np.clip(out, 0.0, 1.0) * 255.0).astype(np.uint8))


def _corner_to_center_ratio(packed: Any) -> float:
    np, _ = require_numpy_pil()
    luma = 0.25 * (packed[..., 0] + packed[..., 1] + packed[..., 2] + packed[..., 3])
    h, w = luma.shape
    ch, cw = max(1, h // 5), max(1, w // 5)
    center = float(luma[h // 2 - ch // 2 : h // 2 + ch // 2 + 1, w // 2 - cw // 2 : w // 2 + cw // 2 + 1].mean())
    if center <= 1e-6:
        return 0.0
    corners = [
        luma[:ch, :cw].mean(),
        luma[:ch, -cw:].mean(),
        luma[-ch:, :cw].mean(),
        luma[-ch:, -cw:].mean(),
    ]
    return round(float(np.mean(corners)) / center, 4)


class RAWAdapter(ModalityAdapter):
    """Adapter for Bayer/Quad-Bayer RAW arrays (`.npz`, `.npy`, and optional `.dng` via rawpy)."""

    name = "raw"
    extensions = (".npz", ".npy", ".dng", ".arw", ".cr2", ".nef", ".raf", ".rw2")
    description = "Bayer RAW mosaic/4-ch packed loader, minimal ISP with EV slider, LSC/WB diagnostics"

    def load(
        self,
        path: str | pathlib.Path,
        key: Optional[str] = None,
        bayer_pattern: str = "RGGB",
        black_level: Optional[float] = None,
        white_level: Optional[float] = None,
        **kwargs: Any,
    ) -> ModalitySample:
        np, _ = require_numpy_pil()
        p = pathlib.Path(path)
        ext = p.suffix.lower()
        meta: Dict[str, Any] = {"bayer_pattern": bayer_pattern.upper(), "format": ext.lstrip(".")}

        if ext in (".dng", ".arw", ".cr2", ".nef", ".raf", ".rw2"):
            try:
                import rawpy  # type: ignore
            except ImportError as exc:
                raise ImportError(
                    f"Loading '{ext}' files requires optional dependency 'rawpy'. "
                    'Install with: pip install -e ".[raw]"'
                ) from exc
            with rawpy.imread(str(p)) as rp:
                arr = np.asarray(rp.raw_image_visible).copy()
                bl_list = getattr(rp, "black_level_per_channel", None)
                meta["black_level"] = float(np.mean(bl_list)) if bl_list else 0.0
                meta["white_level"] = float(getattr(rp, "white_level", _infer_white_level(arr)))
                pat_desc = getattr(rp, "raw_pattern", None)
                if pat_desc is not None:
                    color_desc = rp.color_desc.decode("ascii", errors="ignore")
                    try:
                        pat_str = "".join(color_desc[int(i)] for i in pat_desc.ravel()[:4])
                        if pat_str.upper() in _PATTERNS:
                            meta["bayer_pattern"] = pat_str.upper()
                    except Exception:
                        pass
                wb = getattr(rp, "camera_whitebalance", None)
                if wb is not None and len(wb) >= 3 and wb[1] > 0:
                    meta["wb_gains"] = [float(wb[0] / wb[1]), 1.0, 1.0, float(wb[2] / wb[1])]
        elif ext == ".npy":
            arr = np.load(str(p))
            meta["black_level"] = float(black_level) if black_level is not None else 0.0
            meta["white_level"] = float(white_level) if white_level is not None else _infer_white_level(arr)
        elif ext == ".npz":
            with np.load(str(p), allow_pickle=False) as z:
                chosen = key
                if chosen is None:
                    for cand in _DEFAULT_RAW_KEYS:
                        if cand in z.files:
                            chosen = cand
                            break
                    if chosen is None and z.files:
                        chosen = z.files[0]
                if chosen is None or chosen not in z.files:
                    raise KeyError(f"No usable RAW key in {p} (keys={z.files})")
                arr = np.asarray(z[chosen])
                meta["npz_key"] = chosen
                meta["npz_keys"] = list(z.files)
                for mkey in ("black_level", "white_level", "bayer_pattern", "wb_gains", "pattern"):
                    if mkey in z.files:
                        val = z[mkey]
                        if mkey in ("bayer_pattern", "pattern"):
                            meta["bayer_pattern"] = str(val.item() if val.ndim == 0 else val).upper()
                        elif mkey == "wb_gains":
                            meta["wb_gains"] = [float(x) for x in np.asarray(val).ravel()[:4]]
                        else:
                            meta[mkey] = float(np.asarray(val).mean())
                if black_level is not None:
                    meta["black_level"] = float(black_level)
                if white_level is not None:
                    meta["white_level"] = float(white_level)
                meta.setdefault("black_level", 0.0)
                meta.setdefault("white_level", _infer_white_level(arr))
        else:
            raise ValueError(f"Unsupported RAW extension '{ext}' for {p}")

        if arr.ndim == 3 and arr.shape[0] == 4 and arr.shape[-1] != 4:
            arr = np.transpose(arr, (1, 2, 0))
            meta["transposed_chw_to_hwc"] = True
        return ModalitySample(modality=self.name, data=arr, metadata=meta, source_path=str(p))

    def to_preview(
        self,
        sample: ModalitySample,
        ev: float = 0.0,
        bayer_pattern: Optional[str] = None,
        auto_wb: bool = True,
        demosaic: bool = True,
        gamma: float = 2.2,
        **kwargs: Any,
    ) -> Any:
        meta = sample.metadata
        pat = (bayer_pattern or meta.get("bayer_pattern") or "RGGB").upper()
        wb = meta.get("wb_gains") if not auto_wb else meta.get("wb_gains")
        return render_raw_preview(
            sample.data,
            bayer_pattern=pat,
            black_level=meta.get("black_level", 0.0),
            white_level=meta.get("white_level"),
            wb_gains=wb,
            auto_wb=(wb is None and auto_wb),
            ev=ev,
            gamma=gamma,
            demosaic=demosaic,
        )

    def stats(self, sample: ModalitySample) -> Dict[str, Any]:
        np, _ = require_numpy_pil()
        arr = np.asarray(sample.data, dtype=np.float32)
        bl = float(sample.metadata.get("black_level", 0.0))
        wl = float(sample.metadata.get("white_level", _infer_white_level(sample.data)))
        pat = str(sample.metadata.get("bayer_pattern", "RGGB")).upper()
        norm = (arr - bl) / max(wl - bl, 1e-6)
        packed = pack_bayer(norm, pattern=pat) if norm.ndim == 2 else norm
        r_m = float(packed[..., 0].mean())
        gr_m = float(packed[..., 1].mean())
        gb_m = float(packed[..., 2].mean())
        b_m = float(packed[..., 3].mean())
        g_m = 0.5 * (gr_m + gb_m)
        return {
            "modality": self.name,
            "shape": list(sample.data.shape),
            "dtype": str(sample.data.dtype),
            "layout": "mosaic_1ch" if arr.ndim == 2 else "packed_4ch",
            "bayer_pattern": pat,
            "black_level": bl,
            "white_level": wl,
            "channel_means_rggb": [round(r_m, 5), round(gr_m, 5), round(gb_m, 5), round(b_m, 5)],
            "rg_ratio": round(r_m / max(g_m, 1e-6), 4),
            "bg_ratio": round(b_m / max(g_m, 1e-6), 4),
            "zero_ratio": round(float((norm <= 1e-6).mean()), 5),
            "sat_ratio": round(float((norm >= 0.999).mean()), 5),
            "corner_to_center_ratio": _corner_to_center_ratio(np.clip(packed, 0.0, 1.0)),
        }
