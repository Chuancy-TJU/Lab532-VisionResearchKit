"""Failure-tolerant system and artifact collectors for expdash."""
from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .log_parser import parse_log_summary

_PRUNE_DIRS = {
    ".git",
    ".venvs",
    "venv",
    ".venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    "models",
    "training_states",
    "checkpoints",
    ".cache",
}
_VIS_PARENT_HINTS = {"visualization", "visualizations", "vis", "results", "outputs", "figures", "preview"}
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
_TMUX_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)

_HTML_CACHE: Dict[Tuple[Tuple[str, ...], int], Tuple[float, List[Dict[str, Any]]]] = {}
_VIS_CACHE: Dict[Tuple[Tuple[str, ...], int], Tuple[float, List[Dict[str, Any]]]] = {}
_CACHE_TTL_SEC = 15.0

_STATUS_PRIORITY = {"error": 0, "running": 1, "stalled": 2, "idle": 3, "completed": 4}


def _safe_run(cmd: Sequence[str], timeout: float = 5.0) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            list(cmd),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", f"command not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"command timed out: {cmd[0]}"
    except OSError as exc:
        return 1, "", str(exc)


def _to_int(raw: str) -> Optional[int]:
    try:
        return int(float(raw.strip()))
    except (TypeError, ValueError):
        return None


def _to_float(raw: str) -> Optional[float]:
    try:
        return float(raw.strip())
    except (TypeError, ValueError):
        return None


def collect_gpus() -> Dict[str, Any]:
    """Query NVIDIA GPUs and running compute processes via nvidia-smi."""
    rc, out, err = _safe_run(
        [
            "nvidia-smi",
            "--query-gpu=index,uuid,name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw",
            "--format=csv,noheader,nounits",
        ]
    )
    if rc != 0:
        return {"available": False, "gpus": [], "error": (err or out).strip() or "nvidia-smi failed"}

    gpus: List[Dict[str, Any]] = []
    by_uuid: Dict[str, Dict[str, Any]] = {}
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 8:
            continue
        mem_used = _to_int(parts[4]) or 0
        mem_total = _to_int(parts[5]) or 0
        util = _to_int(parts[3]) or 0
        gpu = {
            "index": _to_int(parts[0]) if _to_int(parts[0]) is not None else len(gpus),
            "uuid": parts[1],
            "name": parts[2],
            "util_pct": util,
            "mem_used_mib": mem_used,
            "mem_total_mib": mem_total,
            "mem_pct": round((mem_used / mem_total) * 100.0, 1) if mem_total > 0 else 0.0,
            "temp_c": _to_int(parts[6]),
            "power_w": _to_float(parts[7]),
            "processes": [],
            "idle_with_vram": mem_used > 2000 and util <= 2,
        }
        gpus.append(gpu)
        by_uuid[gpu["uuid"]] = gpu

    rc_p, out_p, _ = _safe_run(
        [
            "nvidia-smi",
            "--query-compute-apps=gpu_uuid,pid,process_name,used_memory",
            "--format=csv,noheader,nounits",
        ]
    )
    if rc_p == 0:
        for line in out_p.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 4:
                continue
            target = by_uuid.get(parts[0])
            if target is not None:
                target["processes"].append(
                    {
                        "pid": _to_int(parts[1]),
                        "name": os.path.basename(parts[2]),
                        "cmd": parts[2],
                        "mem_mib": _to_int(parts[3]),
                    }
                )
    return {"available": True, "gpus": gpus, "error": None}


def collect_tmux() -> Dict[str, Any]:
    """List tmux sessions safely."""
    rc, out, err = _safe_run(
        [
            "tmux",
            "list-sessions",
            "-F",
            "#{session_name}\t#{session_windows}\t#{session_attached}\t#{session_activity}",
        ]
    )
    if rc != 0:
        msg = (err or out).strip()
        if "no server running" in msg.lower() or "no sessions" in msg.lower():
            return {"available": True, "sessions": [], "error": None}
        return {"available": False, "sessions": [], "error": msg or "tmux unavailable"}

    sessions: List[Dict[str, Any]] = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 4:
            continue
        sessions.append(
            {
                "name": parts[0],
                "windows": _to_int(parts[1]) or 1,
                "attached": (_to_int(parts[2]) or 0) > 0,
                "activity": _to_int(parts[3]),
            }
        )
    sessions.sort(key=lambda s: s["name"])
    return {"available": True, "sessions": sessions, "error": None}


def capture_tmux_pane(session_name: str, lines: int = 40) -> Dict[str, Any]:
    """Safely capture tail lines from a tmux session pane."""
    if not _TMUX_NAME_RE.match(session_name):
        return {"ok": False, "session": session_name, "lines": [], "error": "invalid session name"}
    clamped = max(5, min(int(lines), 300))
    rc, out, err = _safe_run(["tmux", "capture-pane", "-pt", session_name, "-S", f"-{clamped}"])
    if rc != 0:
        return {"ok": False, "session": session_name, "lines": [], "error": (err or out).strip()}
    return {"ok": True, "session": session_name, "lines": out.splitlines()[-clamped:], "error": None}


def classify_disk_level(
    free_gb: float,
    used_pct: float,
    warn_gb: float = 30.0,
    crit_gb: float = 15.0,
    warn_pct: float = 90.0,
    crit_pct: float = 95.0,
) -> str:
    if free_gb <= crit_gb or used_pct >= crit_pct:
        return "crit"
    if free_gb <= warn_gb or used_pct >= warn_pct:
        return "warn"
    return "ok"


def collect_disks(
    paths: Sequence[str],
    warn_gb: float = 30.0,
    crit_gb: float = 15.0,
    warn_pct: float = 90.0,
    crit_pct: float = 95.0,
) -> List[Dict[str, Any]]:
    """Collect disk usage deduplicated by filesystem device ID."""
    by_dev: Dict[int, Dict[str, Any]] = {}
    gb = float(1024 ** 3)
    for raw in paths:
        p = os.path.expanduser(str(raw))
        if not os.path.exists(p):
            continue
        try:
            st = os.stat(p)
            usage = shutil.disk_usage(p)
        except OSError:
            continue
        if st.st_dev in by_dev:
            if p not in by_dev[st.st_dev]["labels"]:
                by_dev[st.st_dev]["labels"].append(p)
            continue
        total_gb = usage.total / gb
        used_gb = usage.used / gb
        free_gb = usage.free / gb
        used_pct = (usage.used / usage.total * 100.0) if usage.total > 0 else 0.0
        level = classify_disk_level(free_gb, used_pct, warn_gb, crit_gb, warn_pct, crit_pct)
        by_dev[st.st_dev] = {
            "path": p,
            "labels": [p],
            "total_gb": round(total_gb, 1),
            "used_gb": round(used_gb, 1),
            "free_gb": round(free_gb, 1),
            "used_pct": round(used_pct, 1),
            "level": level,
        }
    return list(by_dev.values())


def _walk_limited(root: pathlib.Path, max_depth: int, prune_data: bool = False):
    root = root.resolve()
    if not root.is_dir():
        return
    base_depth = len(root.parts)
    for dirpath, dirnames, filenames in os.walk(root):
        cur = pathlib.Path(dirpath)
        depth = len(cur.parts) - base_depth
        kept: List[str] = []
        for d in sorted(dirnames):
            if d in _PRUNE_DIRS or d.endswith("_assets"):
                continue
            if prune_data and d == "data":
                continue
            if depth >= max_depth:
                continue
            kept.append(d)
        dirnames[:] = kept
        yield cur, filenames


def discover_experiments(roots: Sequence[str], max_depth: int = 6) -> List[Dict[str, Any]]:
    """Discover experiment directories containing training logs."""
    now = time.time()
    seen_logs = set()
    runs: List[Dict[str, Any]] = []
    for raw_root in roots:
        root = pathlib.Path(os.path.expanduser(str(raw_root))).resolve()
        if not root.is_dir():
            continue
        for cur, filenames in _walk_limited(root, max_depth=max_depth, prune_data=True):
            candidates: List[pathlib.Path] = []
            for fn in filenames:
                if (fn.startswith("train_") and fn.endswith(".log")) or fn in ("train.log", "metrics.jsonl"):
                    candidates.append(cur / fn)
            if not candidates:
                continue
            # Pick the most recently modified log per experiment directory
            candidates.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True)
            chosen = candidates[0].resolve()
            if str(chosen) in seen_logs:
                continue
            seen_logs.add(str(chosen))
            try:
                summary = parse_log_summary(chosen, exp_dir=cur, now=now)
                summary["root"] = str(root)
                summary["rel_dir"] = str(cur.relative_to(root))
                runs.append(summary)
            except OSError:
                continue

    runs.sort(key=lambda r: (_STATUS_PRIORITY.get(r["status"], 9), -r["mtime"]))
    return runs


def _extract_html_title(path: pathlib.Path) -> str:
    try:
        with path.open("rb") as f:
            head = f.read(4096).decode("utf-8", errors="ignore")
    except OSError:
        return path.stem
    m = _TITLE_RE.search(head)
    if not m:
        return path.stem
    title = re.sub(r"\s+", " ", m.group(1)).strip()
    return title[:120] if title else path.stem


def discover_html_files(
    roots: Sequence[str],
    max_depth: int = 6,
    force: bool = False,
) -> List[Dict[str, Any]]:
    """Index generated HTML viewers under watched roots (cached briefly)."""
    norm_roots = tuple(str(pathlib.Path(os.path.expanduser(str(r))).resolve()) for r in roots)
    key = (norm_roots, max_depth)
    now = time.time()
    if not force and key in _HTML_CACHE:
        ts, cached = _HTML_CACHE[key]
        if now - ts < _CACHE_TTL_SEC:
            return cached

    items: List[Dict[str, Any]] = []
    for root_idx, rstr in enumerate(norm_roots):
        root = pathlib.Path(rstr)
        if not root.is_dir():
            continue
        for cur, filenames in _walk_limited(root, max_depth=max_depth, prune_data=False):
            # Exclude research-kit's own dashboard template
            if "research-kit/src/research_kit/dash/static" in cur.as_posix():
                continue
            for fn in filenames:
                if not fn.lower().endswith(".html"):
                    continue
                p = cur / fn
                try:
                    st = p.stat()
                except OSError:
                    continue
                rel = p.relative_to(root).as_posix()
                items.append(
                    {
                        "root_idx": root_idx,
                        "root": rstr,
                        "rel_path": rel,
                        "name": fn,
                        "title": _extract_html_title(p),
                        "size_kb": round(st.st_size / 1024.0, 1),
                        "mtime": st.st_mtime,
                        "url": f"/files/{root_idx}/{rel}",
                    }
                )
    items.sort(key=lambda x: -x["mtime"])
    _HTML_CACHE[key] = (now, items)
    return items


def discover_vis_dirs(
    roots: Sequence[str],
    max_depth: int = 7,
    force: bool = False,
) -> List[Dict[str, Any]]:
    """Find image directories under visualization/results/outputs/figures hints."""
    norm_roots = tuple(str(pathlib.Path(os.path.expanduser(str(r))).resolve()) for r in roots)
    key = (norm_roots, max_depth)
    now = time.time()
    if not force and key in _VIS_CACHE:
        ts, cached = _VIS_CACHE[key]
        if now - ts < _CACHE_TTL_SEC:
            return cached

    dirs: List[Dict[str, Any]] = []
    for root_idx, rstr in enumerate(norm_roots):
        root = pathlib.Path(rstr)
        if not root.is_dir():
            continue
        for cur, filenames in _walk_limited(root, max_depth=max_depth, prune_data=True):
            rel_parts = cur.relative_to(root).parts
            if not any(part.lower() in _VIS_PARENT_HINTS or part.lower().startswith("vis") for part in rel_parts):
                continue
            imgs = [fn for fn in filenames if pathlib.Path(fn).suffix.lower() in _IMAGE_EXTS]
            if not imgs:
                continue
            try:
                mtime = cur.stat().st_mtime
            except OSError:
                mtime = 0.0
            dirs.append(
                {
                    "root_idx": root_idx,
                    "root": rstr,
                    "rel_dir": cur.relative_to(root).as_posix(),
                    "image_count": len(imgs),
                    "mtime": mtime,
                }
            )
    dirs.sort(key=lambda d: -d["mtime"])
    _VIS_CACHE[key] = (now, dirs)
    return dirs


def pair_vis_dirs(
    dir_a: pathlib.Path,
    dir_b: pathlib.Path,
    url_prefix_a: str,
    url_prefix_b: str,
) -> Dict[str, Any]:
    """Match images between two directories by exact filename, falling back to stem."""
    files_a = sorted(f for f in dir_a.iterdir() if f.is_file() and f.suffix.lower() in _IMAGE_EXTS)
    files_b = sorted(f for f in dir_b.iterdir() if f.is_file() and f.suffix.lower() in _IMAGE_EXTS)
    map_b_name = {f.name: f for f in files_b}
    map_b_stem: Dict[str, pathlib.Path] = {}
    for f in files_b:
        map_b_stem.setdefault(f.stem, f)

    pairs: List[Dict[str, str]] = []
    used_b = set()
    unmatched_a = 0
    for fa in files_a:
        fb = map_b_name.get(fa.name)
        if fb is None:
            cand = map_b_stem.get(fa.stem)
            if cand is not None and cand.name not in used_b:
                fb = cand
        if fb is not None:
            used_b.add(fb.name)
            pairs.append(
                {
                    "name": fa.stem,
                    "file_a": fa.name,
                    "file_b": fb.name,
                    "url_a": f"{url_prefix_a.rstrip('/')}/{fa.name}",
                    "url_b": f"{url_prefix_b.rstrip('/')}/{fb.name}",
                }
            )
        else:
            unmatched_a += 1

    return {
        "pairs": pairs,
        "count": len(pairs),
        "unmatched_a": unmatched_a,
        "unmatched_b": len(files_b) - len(used_b),
    }


def build_alerts(
    disks: Sequence[Dict[str, Any]],
    gpus: Dict[str, Any],
    experiments: Sequence[Dict[str, Any]],
) -> List[Dict[str, str]]:
    """Aggregate actionable warnings from disks, GPUs, and training runs."""
    alerts: List[Dict[str, str]] = []
    for d in disks:
        if d["level"] == "crit":
            alerts.append(
                {
                    "level": "crit",
                    "source": f"disk:{','.join(d['labels'])}",
                    "message": f"Only {d['free_gb']:.1f} GB free ({d['used_pct']:.1f}% used)",
                }
            )
        elif d["level"] == "warn":
            alerts.append(
                {
                    "level": "warn",
                    "source": f"disk:{','.join(d['labels'])}",
                    "message": f"Low space: {d['free_gb']:.1f} GB free ({d['used_pct']:.1f}% used)",
                }
            )
    for g in gpus.get("gpus", []):
        if g.get("idle_with_vram"):
            alerts.append(
                {
                    "level": "warn",
                    "source": f"gpu:{g['index']}",
                    "message": f"GPU {g['index']} holds {g['mem_used_mib']} MiB VRAM at {g['util_pct']}% util (possible hang/DataLoader stall)",
                }
            )
    for exp in experiments:
        if exp["status"] == "error":
            alerts.append(
                {
                    "level": "crit",
                    "source": f"run:{exp['name']}",
                    "message": exp.get("status_reason") or "Error detected in training log",
                }
            )
        elif exp["status"] == "stalled":
            alerts.append(
                {
                    "level": "warn",
                    "source": f"run:{exp['name']}",
                    "message": exp.get("status_reason") or "Training log stopped updating",
                }
            )
    return alerts
