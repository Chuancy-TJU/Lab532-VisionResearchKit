"""Abstract interface contract for all data modality adapters."""
from __future__ import annotations

import abc
import dataclasses
import pathlib
from typing import Any, Dict, Optional, Tuple


def require_numpy_pil():
    """Lazy-import numpy and Pillow with a clear install hint if missing."""
    try:
        import numpy as np  # type: ignore
        from PIL import Image  # type: ignore
    except ImportError as exc:
        raise ImportError(
            "This operation requires optional visualization dependencies. "
            'Install them with: pip install -e ".[viz]"'
        ) from exc
    return np, Image


@dataclasses.dataclass
class ModalitySample:
    """Unified container returned by `ModalityAdapter.load(...)`."""

    modality: str
    data: Any
    metadata: Dict[str, Any] = dataclasses.field(default_factory=dict)
    source_path: Optional[str] = None


class ModalityAdapter(abc.ABC):
    """Minimal 3-method contract for every modality adapter (RGB, RAW, Event, Video, ...)."""

    name: str = "base"
    extensions: Tuple[str, ...] = ()
    description: str = ""

    def can_load(self, path: str | pathlib.Path) -> bool:
        p = pathlib.Path(path)
        return p.suffix.lower() in self.extensions

    @abc.abstractmethod
    def load(self, path: str | pathlib.Path, **kwargs: Any) -> ModalitySample:
        """Load data from disk into a `ModalitySample`."""

    @abc.abstractmethod
    def to_preview(self, sample: ModalitySample, **kwargs: Any) -> Any:
        """Render a contiguous `uint8 (H, W, 3)` RGB preview array."""

    @abc.abstractmethod
    def stats(self, sample: ModalitySample) -> Dict[str, Any]:
        """Compute modality-specific physical/diagnostic summary statistics."""
