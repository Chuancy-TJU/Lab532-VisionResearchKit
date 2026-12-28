"""Task-specific plugin namespace (built-in task plugins land in Phase 3)."""
from __future__ import annotations

from .base import DiagnosticItem, MetricResult, TaskPlugin


def register_builtin_tasks(_registry) -> None:
    """Placeholder hook for Phase 3 task plugins (denoising, super_res, demoire, hdr, raw_compress, video_restore)."""
    return None


__all__ = ["TaskPlugin", "MetricResult", "DiagnosticItem", "register_builtin_tasks"]
