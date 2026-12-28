"""Template for creating a new custom ModalityAdapter plugin.

Copy or generate with:
    vrk new modality <name>
"""
from __future__ import annotations

import pathlib
from typing import Any, Dict, Tuple

from vrk.modalities.base import ModalityAdapter, ModalitySample, require_numpy_pil
from vrk.registry import register_modality


@register_modality("custom_modality")
class CustomModalityAdapter(ModalityAdapter):
    """Example custom modality adapter (replace with your own sensor format)."""

    name = "custom_modality"
    extensions: Tuple[str, ...] = (".npy", ".npz")
    description = "Describe your modality (e.g., thermal, hyperspectral, ToF depth)"

    def load(self, path: str | pathlib.Path, **kwargs: Any) -> ModalitySample:
        np, _ = require_numpy_pil()
        arr = np.load(str(path))
        return ModalitySample(
            modality=self.name,
            data=arr,
            metadata={"shape": list(arr.shape), "dtype": str(arr.dtype)},
            source_path=str(path),
        )

    def to_preview(self, sample: ModalitySample, **kwargs: Any) -> Any:
        np, _ = require_numpy_pil()
        arr = np.asarray(sample.data, dtype=np.float32)
        if arr.ndim == 2:
            norm = (arr - arr.min()) / max(float(arr.max() - arr.min()), 1e-6)
            gray = np.round(np.clip(norm, 0.0, 1.0) * 255.0).astype(np.uint8)
            return np.stack([gray, gray, gray], axis=-1)
        return np.ascontiguousarray(np.clip(arr[..., :3], 0, 255).astype(np.uint8))

    def stats(self, sample: ModalitySample) -> Dict[str, Any]:
        np, _ = require_numpy_pil()
        arr = np.asarray(sample.data, dtype=np.float32)
        return {
            "modality": self.name,
            "shape": list(arr.shape),
            "min": round(float(arr.min()), 5),
            "max": round(float(arr.max()), 5),
            "mean": round(float(arr.mean()), 5),
        }
