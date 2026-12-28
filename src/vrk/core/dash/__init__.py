"""Local experiment dashboard & interactive research workbench (`vrk dash`)."""
from .actions import JobManager
from .gpu_queue import GPUQueueManager
from .notifier import Notifier, WatchdogMonitor
from .workspace_ops import WorkspaceMetaStore
from .collectors import (
    build_alerts,
    capture_tmux_pane,
    collect_disks,
    collect_gpus,
    collect_tmux,
    deduplicate_experiments,
    discover_experiments,
    discover_html_files,
    discover_vis_dirs,
    enrich_process_links,
    pair_vis_dirs,
)
from .log_parser import (
    infer_total_iter,
    parse_log_summary,
    parse_run_metrics,
    read_log_tail,
)

__all__ = [
    "GPUQueueManager",
    "JobManager",
    "Notifier",
    "WatchdogMonitor",
    "WorkspaceMetaStore",
    "build_alerts",
    "capture_tmux_pane",
    "collect_disks",
    "collect_gpus",
    "collect_tmux",
    "deduplicate_experiments",
    "discover_experiments",
    "discover_html_files",
    "discover_vis_dirs",
    "enrich_process_links",
    "pair_vis_dirs",
    "infer_total_iter",
    "parse_log_summary",
    "parse_run_metrics",
    "read_log_tail",
]
