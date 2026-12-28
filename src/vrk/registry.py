"""Central plugin registry for modalities and task plugins (zero heavy imports)."""
from __future__ import annotations

import importlib.util
import pathlib
from typing import Any, Callable, Dict, List, Optional, Tuple, Type

OPTIONAL_DEPS: List[Tuple[str, str, str]] = [
    ("numpy", "viz", "Numerical arrays & modality math"),
    ("PIL", "viz", "Image IO, resizing, WebP/GIF encoding"),
    ("scipy", "viz", "Optional scientific filtering helpers"),
    ("matplotlib", "plots", "Static multi-panel grids & FFT plots"),
    ("rawpy", "raw", "Camera DNG/ARW/CR2/NEF raw decoding"),
    ("h5py", "event", "HDF5 event stream loading"),
    ("fitz", "pdf", "PDF layout inspection (PyMuPDF)"),
    ("yaml", "yaml", "YAML config/state parsing"),
]


def check_optional_deps() -> List[Dict[str, Any]]:
    """Probe availability of optional extras without importing heavy modules."""
    results: List[Dict[str, Any]] = []
    for mod_name, extra, purpose in OPTIONAL_DEPS:
        available = importlib.util.find_spec(mod_name) is not None
        results.append(
            {
                "module": mod_name,
                "extra": extra,
                "purpose": purpose,
                "available": available,
            }
        )
    return results


class Registry:
    """Lightweight registry for ModalityAdapter and TaskPlugin classes."""

    def __init__(self) -> None:
        self._modalities: Dict[str, Type[Any]] = {}
        self._tasks: Dict[str, Type[Any]] = {}
        self._builtins_loaded = False

    def register_modality(self, name: str, cls: Type[Any]) -> Type[Any]:
        key = name.strip().lower()
        if not key:
            raise ValueError("Modality name must be non-empty.")
        self._modalities[key] = cls
        return cls

    def register_task(self, name: str, cls: Type[Any]) -> Type[Any]:
        key = name.strip().lower()
        if not key:
            raise ValueError("Task name must be non-empty.")
        self._tasks[key] = cls
        return cls

    def ensure_builtins(self) -> None:
        if self._builtins_loaded:
            return
        self._builtins_loaded = True
        from .modalities import register_builtin_modalities
        from .tasks import register_builtin_tasks

        register_builtin_modalities(self)
        register_builtin_tasks(self)

    def get_modality(self, name: str) -> Any:
        self.ensure_builtins()
        key = name.strip().lower()
        if key not in self._modalities:
            avail = ", ".join(sorted(self._modalities)) or "(none)"
            raise KeyError(f"Unknown modality '{name}'. Available: {avail}")
        return self._modalities[key]()

    def get_task(self, name: str) -> Any:
        self.ensure_builtins()
        key = name.strip().lower()
        if key not in self._tasks:
            avail = ", ".join(sorted(self._tasks)) or "(none)"
            raise KeyError(f"Unknown task plugin '{name}'. Available: {avail}")
        return self._tasks[key]()

    def list_modalities(self) -> List[Dict[str, Any]]:
        self.ensure_builtins()
        items: List[Dict[str, Any]] = []
        for key in sorted(self._modalities):
            cls = self._modalities[key]
            items.append(
                {
                    "name": key,
                    "extensions": list(getattr(cls, "extensions", ())),
                    "description": str(getattr(cls, "description", "")),
                    "class": f"{cls.__module__}.{cls.__qualname__}",
                }
            )
        return items

    def list_tasks(self) -> List[Dict[str, Any]]:
        self.ensure_builtins()
        items: List[Dict[str, Any]] = []
        for key in sorted(self._tasks):
            cls = self._tasks[key]
            items.append(
                {
                    "name": key,
                    "modalities": list(getattr(cls, "modalities", ())),
                    "description": str(getattr(cls, "description", "")),
                    "class": f"{cls.__module__}.{cls.__qualname__}",
                }
            )
        return items

    def detect_modality_for_path(self, path: str | pathlib.Path) -> str:
        """Best-effort modality detection based on path shape and filename hints."""
        self.ensure_builtins()
        p = pathlib.Path(path)
        if p.is_dir():
            return "video"
        ext = p.suffix.lower()
        stem = p.stem.lower()
        if ext in (".dng", ".arw", ".cr2", ".nef", ".raf", ".rw2"):
            return "raw"
        if ext in (".h5", ".hdf5", ".aedat4", ".evt"):
            return "event"
        if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"):
            return "rgb"
        if ext in (".npz", ".npy"):
            if any(tok in stem for tok in ("event", "evt", "voxel", "evs")):
                return "event"
            if any(tok in stem for tok in ("video", "seq", "clip", "frames")):
                return "video"
            if any(tok in stem for tok in ("raw", "bayer", "rggb", "bggr", "grbg", "gbrg", "moire", "defocus")):
                return "raw"
            # Inspect array shape/keys lightly only if numpy is installed
            try:
                import numpy as np  # type: ignore

                if ext == ".npz":
                    with np.load(str(p), allow_pickle=False) as z:
                        keys = {k.lower() for k in z.files}
                        if {"x", "y", "t", "p"}.issubset(keys) or "events" in keys or "voxel" in keys:
                            return "event"
                        if "raw" in keys or "bayer" in keys or "rggb" in keys:
                            return "raw"
                        if z.files:
                            arr = z[z.files[0]]
                            if arr.ndim == 4:
                                return "video"
                            if arr.ndim == 2 or (arr.ndim == 3 and (arr.shape[-1] == 4 or arr.shape[0] == 4)):
                                return "raw"
                else:
                    arr = np.load(str(p), mmap_mode="r")
                    if arr.ndim == 4:
                        return "video"
                    if arr.ndim == 2 or (arr.ndim == 3 and (arr.shape[-1] == 4 or arr.shape[0] == 4)):
                        return "raw"
            except Exception:
                pass
            return "raw"
        return "rgb"


REGISTRY = Registry()


def register_modality(name: str) -> Callable[[Type[Any]], Type[Any]]:
    def _deco(cls: Type[Any]) -> Type[Any]:
        return REGISTRY.register_modality(name, cls)

    return _deco


def register_task(name: str) -> Callable[[Type[Any]], Type[Any]]:
    def _deco(cls: Type[Any]) -> Type[Any]:
        return REGISTRY.register_task(name, cls)

    return _deco
