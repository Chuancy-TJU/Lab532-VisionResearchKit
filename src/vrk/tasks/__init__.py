"""Built-in task plugins for low-level vision & computational imaging."""
from __future__ import annotations

from .base import DiagnosticItem, MetricResult, TaskPlugin
from .demoire import DemoireTask
from .denoising import DenoisingTask
from .hdr import HDRTask
from .raw_compress import RawCompressTask
from .super_res import SuperResTask
from .video_restore import VideoRestoreTask


def register_builtin_tasks(registry) -> None:
    registry.register_task("denoising", DenoisingTask)
    registry.register_task("super_res", SuperResTask)
    registry.register_task("demoire", DemoireTask)
    registry.register_task("hdr", HDRTask)
    registry.register_task("raw_compress", RawCompressTask)
    registry.register_task("video_restore", VideoRestoreTask)


__all__ = [
    "TaskPlugin",
    "MetricResult",
    "DiagnosticItem",
    "DenoisingTask",
    "SuperResTask",
    "DemoireTask",
    "HDRTask",
    "RawCompressTask",
    "VideoRestoreTask",
    "register_builtin_tasks",
]
