"""Lightweight single-node GPU auto-queue backed by named tmux sessions."""
from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import re
import shlex
import subprocess
import tempfile
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from ...config import DEFAULT_QUEUE_PATH

_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_PROTECTED_TMUX = {"vrk-dash"}
_ACTIVE_STATUSES = ("queued", "waiting_stable")
_DEFAULT_SNAPSHOT_REL = "outputs/vrk_workbench/run_snapshots"
_MAX_DIFF_BYTES = 65536


@dataclasses.dataclass
class QueueJob:
    id: str
    name: str
    root_idx: int
    work_rel_dir: str
    command: str
    trigger_mode: str = "gpu_free"  # "gpu_free" | "after_tmux"
    gpu_selector: str = "any"       # "any" | "0" | "0,1"
    min_free_mib: int = 16000
    max_util_pct: int = 20
    stable_sec: int = 60
    wait_tmux: str = ""
    set_cuda_visible: bool = True
    capture_git_snapshot: bool = True
    status: str = "queued"          # queued | waiting_stable | running | finished | failed | cancelled
    created_at: float = 0.0
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    ready_since: Optional[float] = None
    matched_gpus: List[int] = dataclasses.field(default_factory=list)
    tmux_session: str = ""
    snapshot_rel_path: str = ""
    error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return dataclasses.asdict(self)


def _atomic_write_json(path: pathlib.Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _parse_gpu_selector(raw: str) -> Tuple[str, Optional[List[int]]]:
    s = str(raw or "any").strip().lower()
    if not s or s == "any":
        return "any", None
    parts = [p.strip() for p in s.split(",") if p.strip()]
    indices: List[int] = []
    for p in parts:
        if not p.isdigit():
            raise ValueError(f"invalid GPU selector token: {p!r}")
        idx = int(p)
        if idx not in indices:
            indices.append(idx)
    if not indices:
        return "any", None
    return ",".join(str(i) for i in indices), indices


def _select_ready_gpus(
    gpus: Dict[str, Any],
    gpu_selector: str,
    min_free_mib: int,
    max_util_pct: int,
) -> Optional[List[int]]:
    if not gpus.get("available"):
        return None
    gpu_list = gpus.get("gpus") or []
    by_idx: Dict[int, Dict[str, Any]] = {int(g.get("index", i)): g for i, g in enumerate(gpu_list)}
    norm_sel, target_indices = _parse_gpu_selector(gpu_selector)

    def _is_ready(g: Dict[str, Any]) -> Tuple[bool, int]:
        free_mib = int(g.get("mem_total_mib") or 0) - int(g.get("mem_used_mib") or 0)
        util = int(g.get("util_pct") or 0)
        ok = free_mib >= int(min_free_mib) and util <= int(max_util_pct)
        return ok, free_mib

    if norm_sel == "any":
        cands = []
        for idx, g in by_idx.items():
            ok, free_mib = _is_ready(g)
            if ok:
                cands.append((free_mib, -idx, idx))
        if not cands:
            return None
        cands.sort(reverse=True)
        return [cands[0][2]]

    assert target_indices is not None
    for idx in target_indices:
        g = by_idx.get(idx)
        if g is None:
            return None
        ok, _ = _is_ready(g)
        if not ok:
            return None
    return list(target_indices)


def _capture_git_snapshot(
    root: pathlib.Path,
    job: QueueJob,
    work_dir: pathlib.Path,
    matched_gpus: List[int],
) -> str:
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime())
    out_dir = (root / _DEFAULT_SNAPSHOT_REL).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    snap_path = out_dir / f"{stamp}_{job.id}_{job.name}.txt"

    lines = [
        f"job_id: {job.id}",
        f"name: {job.name}",
        f"timestamp: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime())}",
        f"work_dir: {work_dir}",
        f"tmux_session: {job.tmux_session}",
        f"matched_gpus: {','.join(str(i) for i in matched_gpus) if matched_gpus else 'unset'}",
        f"cuda_visible_devices: {','.join(str(i) for i in matched_gpus) if (job.set_cuda_visible and matched_gpus) else 'unchanged'}",
        f"command: {job.command}",
        "",
    ]

    def _git(*args: str) -> str:
        try:
            proc = subprocess.run(
                ["git", "-C", str(work_dir), *args],
                capture_output=True,
                text=True,
                timeout=6.0,
                check=False,
            )
            return proc.stdout if proc.returncode == 0 else ""
        except (OSError, subprocess.TimeoutExpired):
            return ""

    head = _git("rev-parse", "HEAD").strip()
    if head:
        branch = _git("rev-parse", "--abbrev-ref", "HEAD").strip()
        status = _git("status", "--short").rstrip()
        diff_stat = _git("diff", "--stat").rstrip()
        diff_body = _git("diff")
        if len(diff_body.encode("utf-8", errors="ignore")) > _MAX_DIFF_BYTES:
            diff_body = diff_body[:_MAX_DIFF_BYTES] + "\n... [diff truncated]\n"
        lines += [
            f"git_head: {head}",
            f"git_branch: {branch}",
            "--- git status --short ---",
            status or "(clean)",
            "--- git diff --stat ---",
            diff_stat or "(no diff)",
            "--- git diff ---",
            diff_body or "(no diff)",
        ]
    else:
        lines.append("git_head: (not a git repository)")

    snap_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    try:
        return snap_path.relative_to(root).as_posix()
    except ValueError:
        return str(snap_path)


def _default_launcher(
    job: QueueJob,
    work_dir: pathlib.Path,
    matched_gpus: List[int],
) -> Tuple[bool, str]:
    prefix = ""
    if job.set_cuda_visible and matched_gpus:
        devs = ",".join(str(i) for i in matched_gpus)
        prefix = f"export CUDA_VISIBLE_DEVICES={shlex.quote(devs)}; "
    wrapped = f"{prefix}{job.command}"
    cmd = [
        "tmux",
        "new-session",
        "-d",
        "-s",
        job.tmux_session,
        "-c",
        str(work_dir),
        "bash",
        "-lc",
        wrapped,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=8.0, check=False)
        if proc.returncode != 0:
            return False, (proc.stderr or proc.stdout).strip() or "tmux new-session failed"
        return True, ""
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)


class GPUQueueManager:
    """Single-node FIFO GPU job queue dispatching into named tmux sessions."""

    def __init__(
        self,
        queue_path: Optional[pathlib.Path | str] = None,
        notifier: Optional[Any] = None,
    ) -> None:
        self.path = pathlib.Path(os.path.expanduser(str(queue_path))) if queue_path else DEFAULT_QUEUE_PATH
        self.notifier = notifier
        self._lock = threading.Lock()
        self.paused: bool = False
        self.jobs: List[QueueJob] = []
        self._load_unlocked()

    def _load_unlocked(self) -> None:
        if not self.path.is_file():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, dict):
            return
        self.paused = bool(data.get("paused", False))
        loaded: List[QueueJob] = []
        valid_fields = {f.name for f in dataclasses.fields(QueueJob)}
        for raw in data.get("jobs") or []:
            if not isinstance(raw, dict):
                continue
            filtered = {k: v for k, v in raw.items() if k in valid_fields}
            if "id" in filtered and "name" in filtered and "command" in filtered:
                try:
                    loaded.append(QueueJob(**filtered))
                except TypeError:
                    continue
        self.jobs = loaded

    def _save_unlocked(self) -> None:
        _atomic_write_json(
            self.path,
            {"paused": self.paused, "jobs": [j.to_dict() for j in self.jobs]},
        )

    def _notify(self, title: str, body_md: str, event_key: str) -> None:
        if self.notifier is not None:
            try:
                self.notifier.send(title, body_md, event_key=event_key, event_type="queue_events")
            except Exception:
                pass

    def summary(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "paused": self.paused,
                "queued": sum(1 for j in self.jobs if j.status in _ACTIVE_STATUSES),
                "running": sum(1 for j in self.jobs if j.status == "running"),
                "total": len(self.jobs),
            }

    def _list_state_unlocked(self) -> Dict[str, Any]:
        return {
            "path": str(self.path),
            "paused": self.paused,
            "jobs": [j.to_dict() for j in self.jobs],
            "queued_count": sum(1 for j in self.jobs if j.status in _ACTIVE_STATUSES),
            "running_count": sum(1 for j in self.jobs if j.status == "running"),
        }

    def list_state(self) -> Dict[str, Any]:
        with self._lock:
            return self._list_state_unlocked()

    def add_job(self, state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        name = str(body.get("name") or "").strip()
        if not name or not _NAME_RE.match(name):
            return 400, {"error": "task name must match [A-Za-z0-9._-]+"}
        if name in _PROTECTED_TMUX:
            return 400, {"error": f"reserved tmux session name: {name}"}
        command = str(body.get("command") or "").strip()
        if not command:
            return 400, {"error": "command is required"}

        try:
            root_idx = int(body.get("root_idx", 0))
        except (TypeError, ValueError):
            root_idx = 0
        work_rel = str(body.get("work_rel_dir") or "").strip()
        work_dir, err = state.resolve_safe(root_idx, work_rel)
        if work_dir is None:
            return 403, {"error": err}
        if not work_dir.is_dir():
            return 404, {"error": "working directory not found"}

        trigger_mode = str(body.get("trigger_mode") or "gpu_free").strip()
        if trigger_mode not in ("gpu_free", "after_tmux"):
            return 400, {"error": "trigger_mode must be 'gpu_free' or 'after_tmux'"}
        try:
            gpu_sel, _ = _parse_gpu_selector(str(body.get("gpu_selector") or "any"))
        except ValueError as exc:
            return 400, {"error": str(exc)}

        wait_tmux = str(body.get("wait_tmux") or "").strip()
        if trigger_mode == "after_tmux" and not wait_tmux:
            return 400, {"error": "wait_tmux is required when trigger_mode='after_tmux'"}

        min_free_mib = max(0, int(body.get("min_free_mib", 16000)))
        max_util_pct = max(0, min(100, int(body.get("max_util_pct", 20))))
        stable_sec = max(0, min(3600, int(body.get("stable_sec", 60))))

        job = QueueJob(
            id=uuid.uuid4().hex[:8],
            name=name,
            root_idx=root_idx,
            work_rel_dir=work_rel,
            command=command,
            trigger_mode=trigger_mode,
            gpu_selector=gpu_sel,
            min_free_mib=min_free_mib,
            max_util_pct=max_util_pct,
            stable_sec=stable_sec,
            wait_tmux=wait_tmux,
            set_cuda_visible=bool(body.get("set_cuda_visible", True)),
            capture_git_snapshot=bool(body.get("capture_git_snapshot", True)),
            status="queued",
            created_at=time.time(),
            tmux_session=name,
        )
        with self._lock:
            self.jobs.append(job)
            self._save_unlocked()
            return 200, {"job": job.to_dict(), "state": self._list_state_unlocked()}

    def cancel_job(self, job_id: str) -> Tuple[int, Dict[str, Any]]:
        jid = str(job_id or "").strip()
        with self._lock:
            for j in self.jobs:
                if j.id == jid:
                    if j.status not in _ACTIVE_STATUSES:
                        return 409, {"error": f"cannot cancel job in status '{j.status}'"}
                    j.status = "cancelled"
                    j.ready_since = None
                    j.finished_at = time.time()
                    self._save_unlocked()
                    return 200, {"job": j.to_dict(), "state": self._list_state_unlocked()}
        return 404, {"error": "job not found"}

    def remove_job(self, job_id: str) -> Tuple[int, Dict[str, Any]]:
        jid = str(job_id or "").strip()
        with self._lock:
            for idx, j in enumerate(self.jobs):
                if j.id == jid:
                    if j.status == "running":
                        return 409, {"error": "cannot remove a running job"}
                    removed = self.jobs.pop(idx)
                    self._save_unlocked()
                    return 200, {"removed": removed.to_dict(), "state": self._list_state_unlocked()}
        return 404, {"error": "job not found"}

    def move_job(self, job_id: str, direction: str) -> Tuple[int, Dict[str, Any]]:
        jid = str(job_id or "").strip()
        step = -1 if direction == "up" else 1
        with self._lock:
            idx = next((i for i, j in enumerate(self.jobs) if j.id == jid), None)
            if idx is None:
                return 404, {"error": "job not found"}
            if self.jobs[idx].status not in _ACTIVE_STATUSES:
                return 409, {"error": "only queued jobs can be reordered"}
            target = idx + step
            if 0 <= target < len(self.jobs):
                self.jobs[idx], self.jobs[target] = self.jobs[target], self.jobs[idx]
                self._save_unlocked()
            return 200, {"state": self._list_state_unlocked()}

    def set_paused(self, paused: bool) -> Dict[str, Any]:
        with self._lock:
            self.paused = bool(paused)
            if self.paused:
                for j in self.jobs:
                    if j.status == "waiting_stable":
                        j.status = "queued"
                        j.ready_since = None
            self._save_unlocked()
            return self._list_state_unlocked()

    def tick(
        self,
        state: Any,
        gpus: Dict[str, Any],
        tmux: Dict[str, Any],
        *,
        now: Optional[float] = None,
        launcher: Optional[Callable[[QueueJob, pathlib.Path, List[int]], Tuple[bool, str]]] = None,
    ) -> List[Dict[str, Any]]:
        ts = time.time() if now is None else float(now)
        active_sessions = {str(s.get("name") or "") for s in (tmux.get("sessions") or [])}
        events: List[Dict[str, Any]] = []
        notifications: List[Tuple[str, str, str]] = []
        to_dispatch: Optional[Tuple[QueueJob, List[int]]] = None

        with self._lock:
            dirty = False
            for j in self.jobs:
                if j.status == "running" and tmux.get("available") and j.tmux_session not in active_sessions:
                    j.status = "finished"
                    j.finished_at = ts
                    dirty = True
                    events.append({"event": "finished", "job_id": j.id, "name": j.name})
                    notifications.append((
                        f"队列任务已结束 · {j.name}",
                        f"- **tmux**: `{j.tmux_session}`\n- **GPU**: `{','.join(str(x) for x in j.matched_gpus) or '-'}`\n- **状态**: 已离开 tmux 活跃列表",
                        f"queue_finish:{j.id}",
                    ))

            if not self.paused:
                next_job = next((j for j in self.jobs if j.status in _ACTIVE_STATUSES), None)
                if next_job is not None:
                    matched_gpus: Optional[List[int]] = None
                    cond_ok = False
                    if next_job.trigger_mode == "after_tmux":
                        dep_done = bool(tmux.get("available")) and next_job.wait_tmux not in active_sessions
                        if dep_done:
                            if next_job.min_free_mib > 0:
                                matched_gpus = _select_ready_gpus(gpus, next_job.gpu_selector, next_job.min_free_mib, next_job.max_util_pct)
                                cond_ok = matched_gpus is not None
                            else:
                                matched_gpus = []
                                cond_ok = True
                    else:
                        matched_gpus = _select_ready_gpus(gpus, next_job.gpu_selector, next_job.min_free_mib, next_job.max_util_pct)
                        cond_ok = matched_gpus is not None

                    if cond_ok:
                        if next_job.ready_since is None:
                            next_job.ready_since = ts
                            next_job.status = "waiting_stable"
                            next_job.matched_gpus = list(matched_gpus or [])
                            dirty = True
                        if (ts - next_job.ready_since) >= next_job.stable_sec:
                            to_dispatch = (next_job, list(matched_gpus or []))
                    elif next_job.ready_since is not None or next_job.status == "waiting_stable":
                        next_job.ready_since = None
                        next_job.status = "queued"
                        next_job.matched_gpus = []
                        dirty = True

            if dirty:
                self._save_unlocked()

        if to_dispatch is not None:
            job, matched_gpus = to_dispatch
            work_dir, err = state.resolve_safe(job.root_idx, job.work_rel_dir)
            if work_dir is None or not work_dir.is_dir():
                with self._lock:
                    job.status = "failed"
                    job.error = err or "working directory not found"
                    job.finished_at = ts
                    self._save_unlocked()
                events.append({"event": "failed", "job_id": job.id, "error": job.error})
                notifications.append((f"队列任务启动失败 · {job.name}", f"- **错误**: {job.error}", f"queue_fail:{job.id}"))
            else:
                # Avoid colliding with an existing tmux session of the same name
                sess_name = job.name
                if sess_name in active_sessions:
                    sess_name = f"{job.name}_{job.id[:4]}"
                job.tmux_session = sess_name
                snap_rel = ""
                if job.capture_git_snapshot:
                    try:
                        snap_rel = _capture_git_snapshot(state.roots[job.root_idx], job, work_dir, matched_gpus)
                    except OSError:
                        snap_rel = ""

                launch_fn = launcher if launcher is not None else _default_launcher
                ok, l_err = launch_fn(job, work_dir, matched_gpus)
                with self._lock:
                    job.snapshot_rel_path = snap_rel
                    job.matched_gpus = matched_gpus
                    if ok:
                        job.status = "running"
                        job.started_at = ts
                        job.error = ""
                    else:
                        job.status = "failed"
                        job.error = l_err
                        job.finished_at = ts
                    self._save_unlocked()
                if ok:
                    events.append({"event": "started", "job_id": job.id, "name": job.name, "tmux": sess_name, "gpus": matched_gpus})
                    notifications.append((
                        f"队列任务已启动 · {job.name}",
                        f"- **tmux**: `{sess_name}`\n- **GPU**: `{','.join(str(x) for x in matched_gpus) or 'auto'}`\n- **目录**: `{job.work_rel_dir or '/'}`\n- **快照**: `{snap_rel or '-'}`",
                        f"queue_start:{job.id}",
                    ))
                else:
                    events.append({"event": "failed", "job_id": job.id, "error": l_err})
                    notifications.append((f"队列任务启动失败 · {job.name}", f"- **错误**: {l_err}", f"queue_fail:{job.id}"))

        for title, body_md, ev_key in notifications:
            self._notify(title, body_md, ev_key)
        return events
