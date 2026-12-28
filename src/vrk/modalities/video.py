"""Video / image-sequence modality adapter with temporal diff, X-T slice, flicker, and animation export."""
from __future__ import annotations

import pathlib
from typing import Any, Dict, List, Optional

from .base import ModalityAdapter, ModalitySample, require_numpy_pil

_FRAME_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def compute_temporal_diff(frames: Any, gain: float = 5.0) -> Any:
    """Compute amplified signed frame-to-frame difference centered at 128 (`uint8 (T-1, H, W, 3)`)."""
    np, _ = require_numpy_pil()
    arr = np.asarray(frames, dtype=np.float32)
    if arr.shape[0] < 2:
        raise ValueError("Need at least 2 frames for temporal diff.")
    diff = arr[1:] - arr[:-1]
    return np.ascontiguousarray(np.clip(128.0 + float(gain) * diff, 0.0, 255.0).astype(np.uint8))


def make_xt_slice(
    frames: Any,
    coord: Optional[int] = None,
    axis: str = "x",
    scale_t: int = 4,
) -> Any:
    """Build an X-T (horizontal row over time) or Y-T spatiotemporal slice image (`uint8 RGB`)."""
    np, _ = require_numpy_pil()
    arr = np.asarray(frames, dtype=np.uint8)
    t_len, h, w = arr.shape[:3]
    if arr.ndim == 3:
        arr = np.stack([arr, arr, arr], axis=-1)
    if axis.lower() == "x":
        row = h // 2 if coord is None else int(np.clip(coord, 0, h - 1))
        sl = arr[:, row, :, :]  # (T, W, 3)
    elif axis.lower() == "y":
        col = w // 2 if coord is None else int(np.clip(coord, 0, w - 1))
        sl = arr[:, :, col, :]  # (T, H, 3)
    else:
        raise ValueError("axis must be 'x' or 'y'")
    st = max(1, int(scale_t))
    if st > 1:
        sl = np.repeat(sl, st, axis=0)
    return np.ascontiguousarray(sl)


def compute_flicker_index(frames: Any) -> Dict[str, float]:
    """Quantify inter-frame global luma/chroma jitter and mean temporal absolute difference."""
    np, _ = require_numpy_pil()
    arr = np.asarray(frames, dtype=np.float32)
    if arr.ndim == 3:
        arr = np.stack([arr, arr, arr], axis=-1)
    if arr.shape[0] < 2:
        return {"mean_abs_diff": 0.0, "luma_flicker_std": 0.0, "chroma_flicker_std": 0.0}
    luma = 0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]
    mean_luma = luma.mean(axis=(1, 2))
    diff_luma = np.diff(mean_luma)
    rg = (arr[..., 0] - arr[..., 1]).mean(axis=(1, 2))
    bg = (arr[..., 2] - arr[..., 1]).mean(axis=(1, 2))
    chroma_jit = 0.5 * (float(np.std(np.diff(rg))) + float(np.std(np.diff(bg))))
    return {
        "mean_abs_diff": round(float(np.abs(arr[1:] - arr[:-1]).mean()), 4),
        "luma_flicker_std": round(float(np.std(diff_luma)), 4),
        "chroma_flicker_std": round(chroma_jit, 4),
    }


def save_animated_preview(
    frames: Any,
    out_path: str | pathlib.Path,
    fps: float = 12.0,
    fmt: Optional[str] = None,
    max_side: int = 720,
) -> pathlib.Path:
    """Save a sequence of RGB frames as an animated WebP or GIF using Pillow (zero ffmpeg needed)."""
    np, Image = require_numpy_pil()
    arr = np.asarray(frames, dtype=np.uint8)
    out = pathlib.Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    target_fmt = (fmt or out.suffix.lstrip(".") or "webp").lower()
    pil_frames: List[Any] = []
    for i in range(arr.shape[0]):
        im = Image.fromarray(np.ascontiguousarray(arr[i]), mode="RGB")
        if max_side > 0 and max(im.size) > max_side:
            sc = float(max_side) / float(max(im.size))
            im = im.resize((max(1, int(round(im.width * sc))), max(1, int(round(im.height * sc)))), Image.BILINEAR)
        pil_frames.append(im)
    duration_ms = max(20, int(round(1000.0 / max(float(fps), 0.5))))
    if target_fmt == "webp":
        pil_frames[0].save(
            str(out),
            format="WEBP",
            save_all=True,
            append_images=pil_frames[1:],
            duration=duration_ms,
            loop=0,
            quality=80,
        )
    elif target_fmt == "gif":
        pil_frames[0].save(
            str(out),
            format="GIF",
            save_all=True,
            append_images=pil_frames[1:],
            duration=duration_ms,
            loop=0,
        )
    else:
        raise ValueError(f"Unsupported animation format '{target_fmt}'. Choose 'webp' or 'gif'.")
    return out


class VideoAdapter(ModalityAdapter):
    """Adapter for image-sequence directories and 4D `(T, H, W, C)` video arrays."""

    name = "video"
    extensions = (".npy", ".npz")
    description = "Video/frame sequences: frame preview, temporal diff, X-T slice, flicker index, WebP/GIF"

    def can_load(self, path: str | pathlib.Path) -> bool:
        p = pathlib.Path(path)
        return p.is_dir() or p.suffix.lower() in self.extensions

    def load(
        self,
        path: str | pathlib.Path,
        max_frames: int = 32,
        **kwargs: Any,
    ) -> ModalitySample:
        np, Image = require_numpy_pil()
        p = pathlib.Path(path)
        meta: Dict[str, Any] = {}
        if p.is_dir():
            files = sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() in _FRAME_EXTS)
            if not files:
                raise FileNotFoundError(f"No image frames found in directory: {p}")
            if max_frames > 0 and len(files) > max_frames:
                files = files[:max_frames]
            frames = [np.asarray(Image.open(str(f)).convert("RGB"), dtype=np.uint8) for f in files]
            arr = np.stack(frames, axis=0)
            meta["frame_names"] = [f.name for f in files]
            meta["format"] = "frame_dir"
        elif p.suffix.lower() == ".npy":
            arr = np.load(str(p))
            if max_frames > 0 and arr.shape[0] > max_frames:
                arr = arr[:max_frames]
            meta["format"] = "npy"
        elif p.suffix.lower() == ".npz":
            with np.load(str(p), allow_pickle=False) as z:
                key = "frames" if "frames" in z.files else ("video" if "video" in z.files else z.files[0])
                arr = np.asarray(z[key])
                meta["npz_key"] = key
            if max_frames > 0 and arr.shape[0] > max_frames:
                arr = arr[:max_frames]
            meta["format"] = "npz"
        else:
            raise ValueError(f"Unsupported video source: {p}")

        if arr.ndim != 4:
            raise ValueError(f"Expected 4D (T, H, W, C) video array, got shape {arr.shape}")
        if arr.shape[1] in (1, 3, 4) and arr.shape[-1] not in (1, 3, 4):
            arr = np.transpose(arr, (0, 2, 3, 1))
        if np.issubdtype(arr.dtype, np.floating):
            arr = np.round(np.clip(arr, 0.0, 1.0) * 255.0).astype(np.uint8)
        elif arr.dtype != np.uint8:
            mx = float(arr.max()) if arr.size else 1.0
            scale = 65535.0 if mx > 255.0 else 255.0
            arr = np.round(np.clip(arr.astype(np.float32) / scale, 0.0, 1.0) * 255.0).astype(np.uint8)
        if arr.shape[-1] == 1:
            arr = np.repeat(arr, 3, axis=-1)
        elif arr.shape[-1] > 3:
            arr = arr[..., :3]
        return ModalitySample(modality=self.name, data=arr, metadata=meta, source_path=str(p))

    def to_preview(
        self,
        sample: ModalitySample,
        mode: str = "frame",
        frame_idx: Optional[int] = None,
        axis: str = "x",
        **kwargs: Any,
    ) -> Any:
        arr = sample.data
        m = mode.lower()
        if m == "xt_slice":
            return make_xt_slice(arr, axis=axis)
        if m == "temporal_diff":
            if arr.shape[0] >= 2:
                return compute_temporal_diff(arr)[0]
            return arr[0]
        idx = (arr.shape[0] // 2) if frame_idx is None else max(0, min(int(frame_idx), arr.shape[0] - 1))
        return arr[idx]

    def stats(self, sample: ModalitySample) -> Dict[str, Any]:
        arr = sample.data
        flicker = compute_flicker_index(arr)
        return {
            "modality": self.name,
            "num_frames": int(arr.shape[0]),
            "frame_hw": [int(arr.shape[1]), int(arr.shape[2])],
            "dtype": str(arr.dtype),
            **flicker,
        }
