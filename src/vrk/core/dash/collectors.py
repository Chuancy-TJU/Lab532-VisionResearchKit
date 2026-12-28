"""Failure-tolerant system and artifact collectors for `vrk dash`."""
from __future__ import annotations

import os
import pathlib
import pwd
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
    ".vrk_trash",
}
_VIS_PARENT_HINTS = {"visualization", "visualizations", "vis", "results", "outputs", "figures", "preview"}
_STANDARD_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
_MODAL_EXTS = {".npz", ".npy", ".dng", ".arw", ".cr2", ".nef", ".h5", ".hdf5"}
_PREVIEWABLE_EXTS = _STANDARD_IMG_EXTS | _MODAL_EXTS
_TMUX_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)

_HTML_CACHE: Dict[Tuple[Tuple[str, ...], int], Tuple[float, List[Dict[str, Any]]]] = {}
_VIS_CACHE: Dict[Tuple[Tuple[str, ...], int], Tuple[float, List[Dict[str, Any]]]] = {}
_CACHE_TTL_SEC = 15.0


def invalidate_discovery_caches() -> None:
    """Clear cached HTML/visualization directory scans after file mutations."""
    _HTML_CACHE.clear()
    _VIS_CACHE.clear()

_STATUS_PRIORITY = {"error": 0, "running": 1, "stalled": 2, "idle": 3, "completed": 4}


def _safe_run(cmd: Sequence[str], timeout: float = 5.0) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(list(cmd), capture_output=True, text=True, timeout=timeout, check=False)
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
        ["nvidia-smi", "--query-compute-apps=gpu_uuid,pid,process_name,used_memory", "--format=csv,noheader,nounits"]
    )
    if rc_p == 0:
        for line in out_p.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 4:
                continue
            target = by_uuid.get(parts[0])
            if target is not None:
                target["processes"].append(
                    {"pid": _to_int(parts[1]), "name": os.path.basename(parts[2]), "cmd": parts[2], "mem_mib": _to_int(parts[3])}
                )
    return {"available": True, "gpus": gpus, "error": None}


def collect_tmux() -> Dict[str, Any]:
    rc, out, err = _safe_run(
        ["tmux", "list-sessions", "-F", "#{session_name}\t#{session_windows}\t#{session_attached}\t#{session_activity}"]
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
    if not _TMUX_NAME_RE.match(session_name):
        return {"ok": False, "session": session_name, "lines": [], "error": "invalid session name"}
    clamped = max(5, min(int(lines), 300))
    rc, out, err = _safe_run(["tmux", "capture-pane", "-pt", session_name, "-S", f"-{clamped}"])
    if rc != 0:
        return {"ok": False, "session": session_name, "lines": [], "error": (err or out).strip()}
    return {"ok": True, "session": session_name, "lines": out.splitlines()[-clamped:], "error": None}


def _read_proc_info(pid: int) -> Dict[str, Any]:
    info: Dict[str, Any] = {"pid": pid, "ppid": None, "user": "", "cwd": "", "cmdline": ""}
    proc_dir = pathlib.Path(f"/proc/{int(pid)}")
    if not proc_dir.is_dir():
        return info
    try:
        stat_txt = (proc_dir / "stat").read_text(encoding="utf-8", errors="ignore")
        rparen = stat_txt.rfind(")")
        if rparen >= 0:
            fields = stat_txt[rparen + 2 :].split()
            if len(fields) >= 2:
                info["ppid"] = _to_int(fields[1])
    except OSError:
        pass
    try:
        raw_cmd = (proc_dir / "cmdline").read_bytes()
        info["cmdline"] = " ".join(p.decode("utf-8", errors="replace") for p in raw_cmd.split(b"\x00") if p).strip()
    except OSError:
        pass
    try:
        info["cwd"] = os.readlink(str(proc_dir / "cwd"))
    except OSError:
        pass
    try:
        for ln in (proc_dir / "status").read_text(encoding="utf-8", errors="ignore").splitlines():
            if ln.startswith("Uid:"):
                parts = ln.split()
                if len(parts) >= 2:
                    uid = _to_int(parts[1])
                    if uid is not None:
                        try:
                            info["user"] = pwd.getpwuid(uid).pw_name
                        except KeyError:
                            info["user"] = str(uid)
                break
    except OSError:
        pass
    return info


def collect_tmux_panes() -> Dict[int, Dict[str, str]]:
    rc, out, _ = _safe_run(
        ["tmux", "list-panes", "-a", "-F", "#{session_name}\t#{pane_pid}\t#{pane_current_path}"]
    )
    if rc != 0:
        return {}
    panes: Dict[int, Dict[str, str]] = {}
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        pid = _to_int(parts[1])
        if pid is not None and pid > 0:
            panes[pid] = {"session": parts[0].strip(), "cwd": parts[2].strip()}
    return panes


def _match_experiment_for_proc(
    cmdline: str,
    cwd: str,
    experiments: Sequence[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    hay = f"{cmdline} {cwd}"
    if not hay.strip():
        return None
    best: Optional[Tuple[int, Dict[str, Any]]] = None
    for exp in experiments:
        exp_dir = str(exp.get("exp_dir") or "").strip()
        rel_dir = str(exp.get("rel_dir") or "").strip()
        name = str(exp.get("name") or "").strip()
        score = 0
        if exp_dir and exp_dir in hay:
            score = max(score, 1000 + len(exp_dir))
        if rel_dir and rel_dir != "." and len(rel_dir) >= 4 and rel_dir in hay:
            score = max(score, 500 + len(rel_dir))
        if name and len(name) >= 5 and name in hay:
            score = max(score, 100 + len(name))
        if score > 0 and (best is None or score > best[0]):
            best = (score, exp)
    return best[1] if best is not None else None


def enrich_process_links(
    gpus: Dict[str, Any],
    tmux: Dict[str, Any],
    experiments: Sequence[Dict[str, Any]],
    *,
    pane_map: Optional[Dict[int, Dict[str, str]]] = None,
    proc_reader: Optional[Any] = None,
) -> None:
    """Link GPU processes, tmux sessions, and discovered experiments in-place."""
    panes = pane_map if pane_map is not None else collect_tmux_panes()
    read_proc = proc_reader if proc_reader is not None else _read_proc_info
    proc_cache: Dict[int, Dict[str, Any]] = {}

    def _get_proc(pid: int) -> Dict[str, Any]:
        if pid not in proc_cache:
            proc_cache[pid] = read_proc(pid)
        return proc_cache[pid]

    tmux_gpu_map: Dict[str, set] = {}
    tmux_exp_map: Dict[str, set] = {}
    exp_gpu_map: Dict[str, set] = {}
    exp_tmux_map: Dict[str, str] = {}

    for g in gpus.get("gpus", []) if isinstance(gpus, dict) else []:
        g_idx = int(g.get("index", 0))
        for proc in g.get("processes", []):
            pid = _to_int(str(proc.get("pid"))) if proc.get("pid") is not None else None
            if pid is None or pid <= 0:
                continue
            pinfo = _get_proc(pid)
            user = str(proc.get("user") or pinfo.get("user") or "")
            cwd = str(proc.get("cwd") or pinfo.get("cwd") or "")
            cmdline = str(proc.get("cmdline") or pinfo.get("cmdline") or "")

            tmux_session = str(proc.get("tmux_session") or "")
            if not tmux_session and panes:
                cur_pid: Optional[int] = pid
                visited = set()
                for _ in range(16):
                    if cur_pid is None or cur_pid <= 1 or cur_pid in visited:
                        break
                    visited.add(cur_pid)
                    hit = panes.get(cur_pid)
                    if hit:
                        tmux_session = hit.get("session", "")
                        if not cwd and hit.get("cwd"):
                            cwd = hit["cwd"]
                        break
                    cur_pid = _get_proc(cur_pid).get("ppid")

            proc["user"] = user
            proc["tmux_session"] = tmux_session or None
            proc["cwd"] = cwd
            proc["cmdline_short"] = cmdline[:160]

            matched_exp = _match_experiment_for_proc(cmdline, cwd, experiments)
            if matched_exp is not None:
                exp_id = str(matched_exp.get("id") or "")
                exp_name = str(matched_exp.get("name") or "")
                proc["exp_id"] = exp_id
                proc["exp_name"] = exp_name
                proc["exp_rel_dir"] = matched_exp.get("rel_dir")
                proc["exp_root_idx"] = matched_exp.get("root_idx", 0)
                proc["exp_eta"] = matched_exp.get("eta")
                if exp_id:
                    exp_gpu_map.setdefault(exp_id, set()).add(g_idx)
                    if tmux_session and exp_id not in exp_tmux_map:
                        exp_tmux_map[exp_id] = tmux_session
                if tmux_session and exp_name:
                    tmux_exp_map.setdefault(tmux_session, set()).add(exp_name)

            if tmux_session:
                tmux_gpu_map.setdefault(tmux_session, set()).add(g_idx)

    for sess in tmux.get("sessions", []) if isinstance(tmux, dict) else []:
        sname = str(sess.get("name") or "")
        sess["gpu_indices"] = sorted(tmux_gpu_map.get(sname, set()))
        sess["exp_names"] = sorted(tmux_exp_map.get(sname, set()))

    for exp in experiments:
        exp_id = str(exp.get("id") or "")
        exp["gpu_indices"] = sorted(exp_gpu_map.get(exp_id, set()))
        exp["tmux_session"] = exp_tmux_map.get(exp_id)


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


def deduplicate_experiments(runs: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Remove mirrored wrapper/queue logs that duplicate a canonical experiment directory's metrics."""
    grouped: Dict[Tuple[Any, ...], List[Dict[str, Any]]] = {}
    passthrough: List[Dict[str, Any]] = []
    for r in runs:
        cur_iter = r.get("iter")
        eta = r.get("eta")
        latest = r.get("latest_metrics") or {}
        if cur_iter is None or not latest:
            passthrough.append(r)
            continue
        top_sig = tuple(sorted((k, str(v)) for k, v in list(latest.items())[:2]))
        sig = (cur_iter, eta or "", top_sig)
        grouped.setdefault(sig, []).append(r)

    kept: List[Dict[str, Any]] = list(passthrough)
    for items in grouped.values():
        if len(items) == 1:
            kept.append(items[0])
            continue
        # Prefer canonical experiment dirs (with *.yml or models/), then known total_iter, then more points
        items_sorted = sorted(
            items,
            key=lambda x: (
                1 if x.get("is_canonical_exp") else 0,
                1 if x.get("total_iter") is not None else 0,
                int(x.get("num_points") or 0),
                float(x.get("mtime") or 0.0),
            ),
            reverse=True,
        )
        winner = items_sorted[0]
        if winner.get("is_canonical_exp") or any(not it.get("is_canonical_exp") for it in items_sorted[1:]):
            kept.append(winner)
            for other in items_sorted[1:]:
                # Keep distinct canonical experiments that merely happen to share identical numbers
                if other.get("is_canonical_exp") and winner.get("is_canonical_exp") and other["name"] != winner["name"]:
                    kept.append(other)
        else:
            kept.extend(items_sorted)
    return kept


def discover_experiments(roots: Sequence[str], max_depth: int = 6) -> List[Dict[str, Any]]:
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

    runs = deduplicate_experiments(runs)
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


def discover_html_files(roots: Sequence[str], max_depth: int = 6, force: bool = False) -> List[Dict[str, Any]]:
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
            posix_cur = cur.as_posix()
            if "core/dash/static" in posix_cur or "core/viz/templates" in posix_cur:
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
    # Fold sibling scene HTML pages underneath a directory's index.html
    by_dir: Dict[Tuple[int, str], List[Dict[str, Any]]] = {}
    for it in items:
        parent = pathlib.PurePosixPath(it["rel_path"]).parent.as_posix()
        by_dir.setdefault((int(it["root_idx"]), parent), []).append(it)
    for (_r_idx, _parent), group in by_dir.items():
        idx_item = next((x for x in group if x["name"].lower() == "index.html"), None)
        if idx_item is not None and len(group) > 1:
            children = [
                {
                    "name": x["name"],
                    "title": x["title"],
                    "rel_path": x["rel_path"],
                    "url": x["url"],
                    "size_kb": x["size_kb"],
                    "mtime": x["mtime"],
                }
                for x in sorted(group, key=lambda c: c["name"].lower())
                if x is not idx_item
            ]
            idx_item["is_scene_child"] = False
            idx_item["scene_children"] = children
            for x in group:
                if x is not idx_item:
                    x["is_scene_child"] = True
                    x["parent_index"] = idx_item["rel_path"]
                    x["scene_children"] = []
        else:
            for x in group:
                x["is_scene_child"] = False
                x["scene_children"] = []
    _HTML_CACHE[key] = (now, items)
    return items


def discover_vis_dirs(roots: Sequence[str], max_depth: int = 7, force: bool = False) -> List[Dict[str, Any]]:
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
            items = [fn for fn in filenames if pathlib.Path(fn).suffix.lower() in _PREVIEWABLE_EXTS]
            if not items:
                continue
            has_modal = any(pathlib.Path(fn).suffix.lower() in _MODAL_EXTS for fn in items)
            try:
                mtime = cur.stat().st_mtime
            except OSError:
                mtime = 0.0
            dirs.append(
                {
                    "root_idx": root_idx,
                    "root": rstr,
                    "rel_dir": cur.relative_to(root).as_posix(),
                    "image_count": len(items),
                    "has_modal_files": has_modal,
                    "mtime": mtime,
                }
            )
    dirs.sort(key=lambda d: -d["mtime"])
    _VIS_CACHE[key] = (now, dirs)
    return dirs


_PAIR_SUFFIX_RE = re.compile(
    r"(?:_iter\d+|_\d{4,7}|_(?:pred|out|output|sr|lq|gt|input|denoised|demoired|restored|hdr|rec|clean|noisy|raw))+$",
    re.IGNORECASE,
)


def _normalize_pair_stem(stem: str) -> str:
    norm = _PAIR_SUFFIX_RE.sub("", stem.strip())
    return (norm or stem.strip()).lower()


def pair_vis_dirs(
    dir_a: pathlib.Path,
    dir_b: pathlib.Path,
    root_a: int,
    rel_a: str,
    root_b: int,
    rel_b: str,
) -> Dict[str, Any]:
    """Match previewable files (RGB/RAW/Event/NPZ/NPY/DNG/H5) between two directories.

    Matching priority: exact filename -> exact stem -> normalized stem -> unique underscore prefix.
    """
    from urllib.parse import quote

    files_a = sorted(f for f in dir_a.iterdir() if f.is_file() and f.suffix.lower() in _PREVIEWABLE_EXTS)
    files_b = sorted(f for f in dir_b.iterdir() if f.is_file() and f.suffix.lower() in _PREVIEWABLE_EXTS)
    map_b_name = {f.name: f for f in files_b}
    map_b_stem: Dict[str, pathlib.Path] = {}
    for f in files_b:
        map_b_stem.setdefault(f.stem, f)

    def _url(r_idx: int, rel_dir: str, fname: str) -> Tuple[str, bool]:
        cleaned_dir = rel_dir.strip("/")
        rel_file = f"{cleaned_dir}/{fname}" if cleaned_dir else fname
        is_modal = pathlib.Path(fname).suffix.lower() in _MODAL_EXTS
        if is_modal:
            return f"/api/preview?root={r_idx}&path={quote(rel_file, safe='/')}&modality=auto", True
        return f"/files/{r_idx}/{quote(rel_file, safe='/')}", False

    matched: Dict[str, pathlib.Path] = {}
    used_b = set()
    unmatched_list_a: List[pathlib.Path] = []

    # Stage 1 & 2: exact filename and exact stem
    for fa in files_a:
        fb = map_b_name.get(fa.name)
        if fb is None:
            cand = map_b_stem.get(fa.stem)
            if cand is not None and cand.name not in used_b:
                fb = cand
        if fb is not None and fb.name not in used_b:
            matched[fa.name] = fb
            used_b.add(fb.name)
        else:
            unmatched_list_a.append(fa)

    # Stage 3a: normalized stem (strips _iter200000, _200000, _pred, _lq, _gt, ...)
    still_unmatched_a: List[pathlib.Path] = []
    norm_b: Dict[str, List[pathlib.Path]] = {}
    for fb in files_b:
        if fb.name not in used_b:
            norm_b.setdefault(_normalize_pair_stem(fb.stem), []).append(fb)
    for fa in unmatched_list_a:
        key = _normalize_pair_stem(fa.stem)
        cands = [x for x in norm_b.get(key, []) if x.name not in used_b]
        if len(cands) == 1:
            matched[fa.name] = cands[0]
            used_b.add(cands[0].name)
        else:
            still_unmatched_a.append(fa)

    # Stage 3b: unique underscore prefix (e.g. `imgA_ExpV4.png` <-> `imgA.png`)
    rem_b = [fb for fb in files_b if fb.name not in used_b]
    for fa in still_unmatched_a:
        sa = fa.stem.lower()
        cands = []
        for fb in rem_b:
            if fb.name in used_b:
                continue
            sb = fb.stem.lower()
            if (sa.startswith(sb + "_") or sb.startswith(sa + "_")) and min(len(sa), len(sb)) >= 2:
                cands.append(fb)
        if len(cands) == 1:
            # Ensure no other unmatched A file also uniquely competes for this B file
            fb_cand = cands[0]
            sb = fb_cand.stem.lower()
            competitors = [
                other for other in still_unmatched_a
                if other.name != fa.name and other.name not in matched
                and (other.stem.lower().startswith(sb + "_") or sb.startswith(other.stem.lower() + "_"))
            ]
            if not competitors:
                matched[fa.name] = fb_cand
                used_b.add(fb_cand.name)

    pairs: List[Dict[str, Any]] = []
    unmatched_a = 0
    for fa in files_a:
        fb = matched.get(fa.name)
        if fb is not None:
            url_a, mod_a = _url(root_a, rel_a, fa.name)
            url_b, mod_b = _url(root_b, rel_b, fb.name)
            pairs.append(
                {
                    "name": _normalize_pair_stem(fa.stem) if fa.stem != fb.stem else fa.stem,
                    "file_a": fa.name,
                    "file_b": fb.name,
                    "url_a": url_a,
                    "url_b": url_b,
                    "is_modal": bool(mod_a or mod_b),
                    "fuzzy": fa.stem != fb.stem,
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
    alerts: List[Dict[str, str]] = []
    for d in disks:
        if d["level"] == "crit":
            alerts.append({"level": "crit", "source": f"disk:{','.join(d['labels'])}", "message": f"Only {d['free_gb']:.1f} GB free ({d['used_pct']:.1f}% used)"})
        elif d["level"] == "warn":
            alerts.append({"level": "warn", "source": f"disk:{','.join(d['labels'])}", "message": f"Low space: {d['free_gb']:.1f} GB free ({d['used_pct']:.1f}% used)"})
    for g in gpus.get("gpus", []):
        if g.get("idle_with_vram"):
            alerts.append({"level": "warn", "source": f"gpu:{g['index']}", "message": f"GPU {g['index']} holds {g['mem_used_mib']} MiB VRAM at {g['util_pct']}% util (possible hang/DataLoader stall)"})
    for exp in experiments:
        if exp["status"] == "error":
            alerts.append({"level": "crit", "source": f"run:{exp['name']}", "message": exp.get("status_reason") or "Error detected in training log"})
        elif exp["status"] == "stalled":
            alerts.append({"level": "warn", "source": f"run:{exp['name']}", "message": exp.get("status_reason") or "Training log stopped updating"})
    return alerts
