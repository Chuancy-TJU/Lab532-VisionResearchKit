"""Event-camera modality adapter (event streams & voxel grids) using pure NumPy."""
from __future__ import annotations

import pathlib
from typing import Any, Dict, Optional, Tuple

from .base import ModalityAdapter, ModalitySample, require_numpy_pil


def _normalize_polarity(p: Any) -> Any:
    np, _ = require_numpy_pil()
    pf = np.asarray(p, dtype=np.float32)
    if pf.size == 0:
        return pf
    if float(pf.min()) >= 0.0 and float(pf.max()) <= 1.0:
        return np.where(pf > 0.5, 1.0, -1.0).astype(np.float32)
    return np.sign(pf).astype(np.float32)


def _infer_sensor_hw(x: Any, y: Any, meta_hw: Optional[Tuple[int, int]] = None) -> Tuple[int, int]:
    np, _ = require_numpy_pil()
    if meta_hw is not None:
        return int(meta_hw[0]), int(meta_hw[1])
    if x.size == 0 or y.size == 0:
        return 256, 256
    h = max(1, int(np.max(y)) + 1)
    w = max(1, int(np.max(x)) + 1)
    return h, w


def render_polarity_frame(
    x: Any,
    y: Any,
    p: Any,
    sensor_hw: Optional[Tuple[int, int]] = None,
    t: Any = None,
    t_window: Optional[Tuple[float, float]] = None,
    bg: str = "dark",
    clip_count: int = 5,
) -> Any:
    """Render accumulated red(+)/blue(-) polarity frame as `uint8 (H, W, 3)`."""
    np, _ = require_numpy_pil()
    xx = np.asarray(x, dtype=np.int64)
    yy = np.asarray(y, dtype=np.int64)
    pp = _normalize_polarity(p)
    if t is not None and t_window is not None:
        tt = np.asarray(t, dtype=np.float64)
        mask = (tt >= float(t_window[0])) & (tt <= float(t_window[1]))
        xx, yy, pp = xx[mask], yy[mask], pp[mask]

    h, w = _infer_sensor_hw(xx, yy, sensor_hw)
    valid = (xx >= 0) & (xx < w) & (yy >= 0) & (yy < h)
    xx, yy, pp = xx[valid], yy[valid], pp[valid]

    pos_cnt = np.zeros((h, w), dtype=np.float32)
    neg_cnt = np.zeros((h, w), dtype=np.float32)
    np.add.at(pos_cnt, (yy[pp > 0], xx[pp > 0]), 1.0)
    np.add.at(neg_cnt, (yy[pp < 0], xx[pp < 0]), 1.0)

    denom = max(float(clip_count), 1.0)
    pos_n = np.clip(pos_cnt / denom, 0.0, 1.0)
    neg_n = np.clip(neg_cnt / denom, 0.0, 1.0)

    if bg == "white":
        out = np.ones((h, w, 3), dtype=np.float32)
        out[..., 1] = np.clip(1.0 - 0.85 * (pos_n + neg_n), 0.0, 1.0)
        out[..., 2] = np.clip(1.0 - 0.85 * pos_n, 0.0, 1.0)
        out[..., 0] = np.clip(1.0 - 0.85 * neg_n, 0.0, 1.0)
    else:
        out = np.full((h, w, 3), 0.06, dtype=np.float32)
        out[..., 0] = np.clip(out[..., 0] + 0.94 * pos_n, 0.0, 1.0)
        out[..., 2] = np.clip(out[..., 2] + 0.94 * neg_n, 0.0, 1.0)
        out[..., 1] = np.clip(out[..., 1] + 0.12 * np.minimum(pos_n, neg_n), 0.0, 1.0)
    return np.ascontiguousarray(np.round(out * 255.0).astype(np.uint8))


def render_voxel_slices(voxel: Any, max_bins: int = 6) -> Any:
    """Render a 3D event voxel grid `(B, H, W)` or `(H, W, B)` as a horizontal signed strip."""
    np, _ = require_numpy_pil()
    v = np.asarray(voxel, dtype=np.float32)
    if v.ndim != 3:
        raise ValueError(f"Expected 3D voxel grid, got shape {v.shape}")
    if v.shape[0] > 32 and v.shape[-1] <= 32:
        v = np.transpose(v, (2, 0, 1))
    b_cnt = min(v.shape[0], int(max_bins))
    idxs = np.linspace(0, v.shape[0] - 1, b_cnt, dtype=int) if b_cnt < v.shape[0] else np.arange(v.shape[0])
    scale = max(float(np.percentile(np.abs(v), 99.5)), 1e-6)
    tiles = []
    for idx in idxs:
        s = np.clip(v[idx] / scale, -1.0, 1.0)
        tile = np.full((s.shape[0], s.shape[1], 3), 0.06, dtype=np.float32)
        tile[..., 0] = np.clip(0.06 + 0.94 * np.maximum(s, 0.0), 0.0, 1.0)
        tile[..., 2] = np.clip(0.06 + 0.94 * np.maximum(-s, 0.0), 0.0, 1.0)
        tiles.append(np.round(tile * 255.0).astype(np.uint8))
    return np.ascontiguousarray(np.concatenate(tiles, axis=1))


def overlay_events_on_image(
    base_rgb: Any,
    event_rgb: Any,
    alpha: float = 0.85,
    bg_dim: float = 0.85,
) -> Any:
    """Overlay red/blue polarity event frame onto a synchronized RGB/RAW preview image."""
    np, Image = require_numpy_pil()
    base = np.asarray(base_rgb, dtype=np.float32)
    if base.ndim == 2:
        base = np.stack([base, base, base], axis=-1)
    h, w = base.shape[:2]
    ev = np.asarray(event_rgb, dtype=np.uint8)
    if ev.shape[:2] != (h, w):
        ev = np.asarray(Image.fromarray(ev).resize((w, h), resample=Image.NEAREST), dtype=np.uint8)
    ev_f = ev.astype(np.float32)
    # Detect active pixels relative to dark background floor
    mag = np.maximum(ev_f[..., 0], ev_f[..., 2])
    mask = (mag > 32.0).astype(np.float32)[..., None] * float(alpha)
    out = base * float(bg_dim) * (1.0 - mask) + ev_f * mask
    return np.ascontiguousarray(np.clip(out, 0.0, 255.0).astype(np.uint8))


class EventAdapter(ModalityAdapter):
    """Adapter for event streams (`x, y, t, p`) and 3D event voxel grids."""

    name = "event"
    extensions = (".npz", ".npy", ".h5", ".hdf5")
    description = "Event streams (x,y,t,p) & voxel grids: polarity frame, RGB overlay, rate/hot-pixel stats"

    def load(
        self,
        path: str | pathlib.Path,
        sensor_hw: Optional[Tuple[int, int]] = None,
        **kwargs: Any,
    ) -> ModalitySample:
        np, _ = require_numpy_pil()
        p = pathlib.Path(path)
        ext = p.suffix.lower()
        meta: Dict[str, Any] = {"format": ext.lstrip(".")}
        if sensor_hw is not None:
            meta["sensor_hw"] = tuple(int(v) for v in sensor_hw)

        if ext in (".h5", ".hdf5"):
            try:
                import h5py  # type: ignore
            except ImportError as exc:
                raise ImportError(
                    f"Loading '{ext}' event files requires optional dependency 'h5py'. "
                    'Install with: pip install -e ".[event]"'
                ) from exc
            with h5py.File(str(p), "r") as hf:
                if "events" in hf and isinstance(hf["events"], h5py.Group):
                    grp = hf["events"]
                    data = {k: np.asarray(grp[k]) for k in ("x", "y", "t", "p") if k in grp}
                    meta["representation"] = "stream"
                elif all(k in hf for k in ("x", "y", "t", "p")):
                    data = {k: np.asarray(hf[k]) for k in ("x", "y", "t", "p")}
                    meta["representation"] = "stream"
                elif "voxel" in hf:
                    data = np.asarray(hf["voxel"])
                    meta["representation"] = "voxel"
                else:
                    first_key = next(iter(hf.keys()))
                    data = np.asarray(hf[first_key])
                    meta["representation"] = "voxel"
            return ModalitySample(modality=self.name, data=data, metadata=meta, source_path=str(p))

        if ext == ".npy":
            arr = np.load(str(p))
            if arr.ndim == 2 and arr.shape[1] == 4:
                data = {"x": arr[:, 0], "y": arr[:, 1], "t": arr[:, 2], "p": arr[:, 3]}
                meta["representation"] = "stream"
            elif arr.ndim == 3:
                data = arr
                meta["representation"] = "voxel"
            else:
                raise ValueError(f"Unsupported event .npy shape {arr.shape}")
            return ModalitySample(modality=self.name, data=data, metadata=meta, source_path=str(p))

        with np.load(str(p), allow_pickle=False) as z:
            keys = set(z.files)
            if {"x", "y", "t", "p"}.issubset(keys):
                data = {k: np.asarray(z[k]) for k in ("x", "y", "t", "p")}
                meta["representation"] = "stream"
                if "sensor_hw" in z.files:
                    hw = np.asarray(z["sensor_hw"]).ravel()
                    meta["sensor_hw"] = (int(hw[0]), int(hw[1]))
                elif "height" in z.files and "width" in z.files:
                    meta["sensor_hw"] = (int(z["height"]), int(z["width"]))
            elif "events" in keys:
                arr = np.asarray(z["events"])
                data = {"x": arr[:, 0], "y": arr[:, 1], "t": arr[:, 2], "p": arr[:, 3]}
                meta["representation"] = "stream"
            elif "voxel" in keys:
                data = np.asarray(z["voxel"])
                meta["representation"] = "voxel"
            elif z.files:
                arr = np.asarray(z[z.files[0]])
                if arr.ndim == 3:
                    data = arr
                    meta["representation"] = "voxel"
                else:
                    raise KeyError(f"Could not interpret event .npz keys: {z.files}")
            else:
                raise ValueError(f"Empty .npz file: {p}")
        return ModalitySample(modality=self.name, data=data, metadata=meta, source_path=str(p))

    def to_preview(
        self,
        sample: ModalitySample,
        bg: str = "dark",
        clip_count: int = 5,
        mode: str = "polarity",
        base_rgb: Any = None,
        **kwargs: Any,
    ) -> Any:
        rep = sample.metadata.get("representation", "stream")
        if rep == "voxel" or mode == "voxel":
            if rep != "voxel":
                raise ValueError("Cannot render voxel slices from raw stream without voxelizing first.")
            return render_voxel_slices(sample.data)
        d = sample.data
        frame = render_polarity_frame(
            d["x"],
            d["y"],
            d["p"],
            sensor_hw=sample.metadata.get("sensor_hw"),
            t=d.get("t"),
            bg=bg,
            clip_count=clip_count,
        )
        if base_rgb is not None:
            return overlay_events_on_image(base_rgb, frame)
        return frame

    def stats(self, sample: ModalitySample) -> Dict[str, Any]:
        np, _ = require_numpy_pil()
        rep = sample.metadata.get("representation", "stream")
        if rep == "voxel":
            v = np.asarray(sample.data, dtype=np.float32)
            return {
                "modality": self.name,
                "representation": "voxel",
                "shape": list(v.shape),
                "nonzero_ratio": round(float((np.abs(v) > 1e-6).mean()), 5),
                "min": round(float(v.min()), 5),
                "max": round(float(v.max()), 5),
                "pos_sum": round(float(np.maximum(v, 0.0).sum()), 2),
                "neg_sum": round(float(np.maximum(-v, 0.0).sum()), 2),
            }

        d = sample.data
        x = np.asarray(d["x"], dtype=np.int64)
        y = np.asarray(d["y"], dtype=np.int64)
        t = np.asarray(d["t"], dtype=np.float64)
        p = _normalize_polarity(d["p"])
        h, w = _infer_sensor_hw(x, y, sample.metadata.get("sensor_hw"))
        n = int(x.size)
        if n == 0:
            return {"modality": self.name, "representation": "stream", "num_events": 0, "sensor_hw": [h, w]}
        t_span = float(t.max() - t.min())
        # Heuristic: timestamps > 1e3 assumed microseconds if span is large
        dur_ms = t_span / 1000.0 if t_span > 1e4 else t_span
        dur_ms = max(dur_ms, 1e-6)
        hist, _ = np.histogram(t, bins=min(20, max(1, n // 10)))
        bin_ms = dur_ms / max(len(hist), 1)
        counts = np.zeros((h, w), dtype=np.int32)
        valid = (x >= 0) & (x < w) & (y >= 0) & (y < h)
        np.add.at(counts, (y[valid], x[valid]), 1)
        active = int((counts > 0).sum())
        med_active = float(np.median(counts[counts > 0])) if active > 0 else 0.0
        hot_thr = max(10.0, med_active * 10.0)
        return {
            "modality": self.name,
            "representation": "stream",
            "sensor_hw": [h, w],
            "num_events": n,
            "pos_ratio": round(float((p > 0).mean()), 4),
            "duration_ms": round(dur_ms, 3),
            "mean_rate_ev_per_ms": round(n / dur_ms, 2),
            "peak_rate_ev_per_ms": round(float(hist.max()) / max(bin_ms, 1e-6), 2),
            "active_pixel_ratio": round(active / float(max(h * w, 1)), 5),
            "hot_pixel_count": int((counts > hot_thr).sum()),
        }
