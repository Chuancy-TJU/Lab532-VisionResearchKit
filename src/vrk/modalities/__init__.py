"""Built-in modality adapters for RGB/HDR, RAW, Event, and Video."""
from __future__ import annotations

from .base import ModalityAdapter, ModalitySample
from .event import EventAdapter
from .raw import RAWAdapter
from .rgb import RGBAdapter
from .video import VideoAdapter


def register_builtin_modalities(registry) -> None:
    registry.register_modality("rgb", RGBAdapter)
    registry.register_modality("raw", RAWAdapter)
    registry.register_modality("event", EventAdapter)
    registry.register_modality("video", VideoAdapter)


__all__ = [
    "ModalityAdapter",
    "ModalitySample",
    "RGBAdapter",
    "RAWAdapter",
    "EventAdapter",
    "VideoAdapter",
    "register_builtin_modalities",
]
