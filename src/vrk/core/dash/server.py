"""Zero-dependency HTTP server for `vrk dash` with on-the-fly multi-modal preview."""
from __future__ import annotations

import getpass
import io
import json
import mimetypes
import pathlib
import socket
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, unquote, urlparse

from ... import __version__
from ...config import KitConfig
from ...registry import REGISTRY, check_optional_deps
from .actions import ACTION_ROUTES, JobManager, browse_directory
from .ab_analysis import compute_roi_fft, probe_pixel_pair, render_residual_heatmap
from .gpu_queue import GPUQueueManager
from .notifier import Notifier, WatchdogMonitor
from .workspace_ops import WorkspaceMetaStore, count_trash_items
from .collectors import (
    build_alerts,
    capture_tmux_pane,
    collect_disks,
    collect_gpus,
    collect_tmux,
    discover_experiments,
    discover_html_files,
    discover_vis_dirs,
    enrich_process_links,
    pair_vis_dirs,
)
from .log_parser import parse_run_metrics, read_log_tail

STATIC_DIR = pathlib.Path(__file__).resolve().parent / "static"

_EXTRA_MIME = {
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".jsonl": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".pdf": "application/pdf",
}
_DIRECT_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


_MAX_POST_BYTES = 2 * 1024 * 1024


class DashState:
    def __init__(
        self,
        config: KitConfig,
        gpu_idle_debounce_sec: float = 60.0,
        meta_path: Optional[pathlib.Path | str] = None,
        notify_path: Optional[pathlib.Path | str] = None,
        queue_path: Optional[pathlib.Path | str] = None,
        start_background: bool = False,
    ) -> None:
        self.config = config
        self.roots: List[pathlib.Path] = [pathlib.Path(r).resolve() for r in config.normalized_roots()]
        self._lock = threading.Lock()
        self._run_map: Dict[str, pathlib.Path] = {}
        self._preview_cache: Dict[Tuple[str, int, str, float], Tuple[bytes, str]] = {}
        self.gpu_idle_debounce_sec = max(0.0, float(gpu_idle_debounce_sec))
        self._gpu_idle_since: Dict[int, float] = {}
        self.jobs = JobManager()
        self.meta = WorkspaceMetaStore(meta_path)
        self.notifier = Notifier(notify_path)
        self.watchdog = WatchdogMonitor(self.notifier)
        self.queue = GPUQueueManager(queue_path, notifier=self.notifier)
        self._stop_event = threading.Event()
        self._bg_thread: Optional[threading.Thread] = None
        try:
            self.hostname = socket.gethostname()
        except OSError:
            self.hostname = "server"
        try:
            self.username = getpass.getuser()
        except Exception:
            self.username = "user"
        if start_background:
            self.start_background_loop()

    def start_background_loop(self, interval_sec: float = 20.0) -> None:
        if self._bg_thread is not None and self._bg_thread.is_alive():
            return
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.is_set():
                try:
                    ov = self.build_overview(int(self.config.port))
                    self.watchdog.tick(ov)
                    self.queue.tick(self, ov.get("gpus") or {}, ov.get("tmux") or {})
                except Exception:
                    pass
                self._stop_event.wait(max(2.0, float(interval_sec)))

        self._bg_thread = threading.Thread(target=_loop, name="vrk-watchdog", daemon=True)
        self._bg_thread.start()

    def stop_background_loop(self) -> None:
        self._stop_event.set()
        if self._bg_thread is not None and self._bg_thread.is_alive():
            self._bg_thread.join(timeout=2.0)

    def refresh_run_map(self, experiments: List[Dict[str, Any]]) -> None:
        with self._lock:
            for exp in experiments:
                self._run_map[exp["id"]] = pathlib.Path(exp["log_path"]).resolve()

    def get_run_log(self, run_id: str) -> Optional[pathlib.Path]:
        with self._lock:
            path = self._run_map.get(run_id)
        if path is not None and path.is_file():
            return path
        exps = discover_experiments([str(r) for r in self.roots], max_depth=self.config.max_scan_depth)
        self.refresh_run_map(exps)
        with self._lock:
            path = self._run_map.get(run_id)
        return path if (path is not None and path.is_file()) else None

    def apply_gpu_idle_debounce(self, gpus: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
        """Debounce `idle_with_vram` alerts so brief validation pauses do not trigger false alarms."""
        if not gpus.get("available"):
            return gpus
        ts = time.time() if now is None else float(now)
        with self._lock:
            seen_indices = set()
            for g in gpus.get("gpus", []):
                idx = int(g.get("index", 0))
                seen_indices.add(idx)
                raw_idle = int(g.get("mem_used_mib") or 0) > 2000 and int(g.get("util_pct") or 0) <= 2
                if raw_idle:
                    since = self._gpu_idle_since.setdefault(idx, ts)
                    dur = max(0.0, ts - since)
                    confirmed = dur >= self.gpu_idle_debounce_sec
                    g["idle_duration_sec"] = round(dur, 1)
                    g["idle_pending"] = not confirmed
                    g["idle_with_vram"] = confirmed
                else:
                    self._gpu_idle_since.pop(idx, None)
                    g["idle_duration_sec"] = 0.0
                    g["idle_pending"] = False
                    g["idle_with_vram"] = False
            for stale in list(self._gpu_idle_since.keys()):
                if stale not in seen_indices:
                    self._gpu_idle_since.pop(stale, None)
        return gpus

    def resolve_safe(self, root_idx: int, rel_path: str) -> Tuple[Optional[pathlib.Path], str]:
        if root_idx < 0 or root_idx >= len(self.roots):
            return None, "invalid root index"
        root = self.roots[root_idx]
        decoded = unquote(rel_path or "").replace("\\", "/")
        if "\x00" in decoded:
            return None, "invalid path"
        cleaned = decoded.lstrip("/")
        if not cleaned or cleaned == ".":
            return root, ""
        if cleaned.startswith("../") or "/../" in cleaned or cleaned == "..":
            return None, "path traversal blocked"
        try:
            candidate = (root / cleaned).resolve()
        except OSError:
            return None, "invalid path"
        try:
            candidate.relative_to(root)
        except ValueError:
            return None, "path traversal blocked"
        return candidate, ""

    def render_preview_cached(self, target: pathlib.Path, modality: str = "auto", ev: float = 0.0) -> Tuple[bytes, str]:
        """Render any supported image/RAW/Event/Video file into preview bytes (cached by mtime + EV)."""
        ev_r = round(float(ev), 2)
        if target.is_file() and target.suffix.lower() in _DIRECT_IMG_EXTS and abs(ev_r) < 1e-6:
            return target.read_bytes(), _guess_mime(target)
        st = target.stat()
        key = (str(target), st.st_mtime_ns, modality, ev_r)
        with self._lock:
            hit = self._preview_cache.get(key)
        if hit is not None:
            return hit

        mod_name = REGISTRY.detect_modality_for_path(target) if modality == "auto" else modality
        adapter = REGISTRY.get_modality(mod_name)
        sample = adapter.load(target)
        rgb = adapter.to_preview(sample, ev=ev_r)
        from PIL import Image  # type: ignore

        buf = io.BytesIO()
        Image.fromarray(rgb, mode="RGB").save(buf, format="PNG")
        res = (buf.getvalue(), "image/png")
        with self._lock:
            if len(self._preview_cache) >= 64:
                self._preview_cache.pop(next(iter(self._preview_cache)), None)
            self._preview_cache[key] = res
        return res

    def ssh_hint(self, port: int) -> str:
        return f"ssh -N -L {port}:127.0.0.1:{port} {self.username}@{self.hostname}"

    def build_overview(self, port: int) -> Dict[str, Any]:
        root_strs = [str(r) for r in self.roots]
        disks = collect_disks(
            self.config.disk_paths,
            warn_gb=self.config.disk_warn_gb,
            crit_gb=self.config.disk_crit_gb,
            warn_pct=self.config.disk_warn_pct,
            crit_pct=self.config.disk_crit_pct,
        )
        gpus = self.apply_gpu_idle_debounce(collect_gpus())
        tmux = collect_tmux()
        experiments = discover_experiments(root_strs, max_depth=self.config.max_scan_depth)
        self.refresh_run_map(experiments)
        root_idx_map = {str(r): i for i, r in enumerate(self.roots)}
        for exp in experiments:
            exp["root_idx"] = root_idx_map.get(exp.get("root", ""), 0)
            exp["meta"] = self.meta.get(exp["exp_dir"])
        enrich_process_links(gpus, tmux, experiments)
        alerts = build_alerts(disks, gpus, experiments)
        return {
            "version": __version__,
            "host": self.hostname,
            "user": self.username,
            "port": port,
            "timestamp": time.time(),
            "roots": root_strs,
            "root_names": [r.name or str(r) for r in self.roots],
            "ssh_hint": self.ssh_hint(port),
            "meta_path": str(self.meta.path),
            "all_tags": self.meta.all_tags(),
            "lq_refs": self.meta.list_lq_refs(),
            "trash_count": count_trash_items(self),
            "queue_summary": self.queue.summary(),
            "notify_enabled": bool(self.notifier.config.enabled),
            "alerts": alerts,
            "disks": disks,
            "gpus": gpus,
            "tmux": tmux,
            "experiments": experiments,
        }


def _guess_mime(path: pathlib.Path) -> str:
    ext = path.suffix.lower()
    if ext in _EXTRA_MIME:
        return _EXTRA_MIME[ext]
    mime, _ = mimetypes.guess_type(str(path))
    return mime or "application/octet-stream"


def make_handler(state: DashState):
    class DashRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_bytes(self, code: int, body: bytes, content_type: str, cache_control: str = "no-store") -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache_control)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, code: int, payload: Any) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(code, raw, "application/json; charset=utf-8")

        def _active_port(self) -> int:
            try:
                return int(self.server.server_address[1])
            except Exception:
                return state.config.port

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query, keep_blank_values=True)

            if path in ("/", "/index.html"):
                index_file = STATIC_DIR / "index.html"
                if not index_file.is_file():
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "dashboard template missing"})
                    return
                self._send_bytes(HTTPStatus.OK, index_file.read_bytes(), "text/html; charset=utf-8")
                return

            if path.startswith("/static/"):
                raw_name = unquote(path[len("/static/") :])
                if not raw_name or "/" in raw_name or "\\" in raw_name or ".." in raw_name or "\x00" in raw_name:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "invalid static path"})
                    return
                static_root = STATIC_DIR.resolve()
                target = (static_root / raw_name).resolve()
                try:
                    target.relative_to(static_root)
                except ValueError:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "path traversal blocked"})
                    return
                if not target.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "static file not found"})
                    return
                self._send_bytes(HTTPStatus.OK, target.read_bytes(), _guess_mime(target), cache_control="no-store")
                return

            if path == "/api/overview":
                self._send_json(HTTPStatus.OK, state.build_overview(self._active_port()))
                return

            if path == "/api/plugins":
                self._send_json(HTTPStatus.OK, {
                    "modalities": REGISTRY.list_modalities(),
                    "tasks": REGISTRY.list_tasks(),
                    "deps": check_optional_deps(),
                })
                return

            if path == "/api/browse":
                try:
                    root_idx = int(qs.get("root", ["0"])[0])
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid root index"})
                    return
                rel_p = qs.get("path", [""])[0]
                kind = qs.get("kind", ["all"])[0]
                exts_raw = qs.get("exts", [""])[0]
                exts = [e.strip() for e in exts_raw.split(",") if e.strip()] if exts_raw else None
                file_type = qs.get("file_type", [""])[0] or None
                code, payload = browse_directory(state, root_idx, rel_p, kind=kind, exts=exts, file_type=file_type)
                self._send_json(code, payload)
                return

            if path == "/api/queue":
                self._send_json(HTTPStatus.OK, state.queue.list_state())
                return

            if path == "/api/notify/config":
                self._send_json(HTTPStatus.OK, state.notifier.get_public_config())
                return

            if path in ("/api/ab/residual", "/api/ab/probe", "/api/ab/fft"):
                try:
                    root_a = int(qs.get("root_a", ["0"])[0])
                    root_b = int(qs.get("root_b", ["0"])[0])
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid root index"})
                    return
                rel_a = qs.get("path_a", [""])[0]
                rel_b = qs.get("path_b", [""])[0]
                if not rel_a or not rel_b:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "path_a and path_b are required"})
                    return
                pa, err_a = state.resolve_safe(root_a, rel_a)
                if pa is None:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": f"path_a: {err_a}"})
                    return
                pb, err_b = state.resolve_safe(root_b, rel_b)
                if pb is None:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": f"path_b: {err_b}"})
                    return
                if not pa.is_file() or not pb.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "one or both files not found"})
                    return
                modality = qs.get("modality", ["auto"])[0]
                try:
                    ev = max(-6.0, min(6.0, float(qs.get("ev", ["0"])[0])))
                except ValueError:
                    ev = 0.0
                try:
                    if path == "/api/ab/residual":
                        gain = float(qs.get("gain", ["5"])[0])
                        png_bytes, stats = render_residual_heatmap(pa, pb, gain=gain, ev=ev, modality=modality)
                        self.send_response(HTTPStatus.OK)
                        self.send_header("Content-Type", "image/png")
                        self.send_header("Content-Length", str(len(png_bytes)))
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("X-Content-Type-Options", "nosniff")
                        self.send_header("X-VRK-Stats", json.dumps(stats))
                        self.end_headers()
                        self.wfile.write(png_bytes)
                    elif path == "/api/ab/probe":
                        nx = float(qs.get("x", ["0.5"])[0])
                        ny = float(qs.get("y", ["0.5"])[0])
                        self._send_json(HTTPStatus.OK, probe_pixel_pair(pa, pb, norm_x=nx, norm_y=ny, ev=ev, modality=modality))
                    else:
                        rx = float(qs.get("x", ["0"])[0])
                        ry = float(qs.get("y", ["0"])[0])
                        rw = float(qs.get("w", ["1"])[0])
                        rh = float(qs.get("h", ["1"])[0])
                        self._send_json(HTTPStatus.OK, compute_roi_fft(pa, pb, x=rx, y=ry, w=rw, h=rh, ev=ev, modality=modality))
                except ImportError as exc:
                    self._send_json(HTTPStatus.NOT_IMPLEMENTED, {"error": str(exc)})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"analysis failed: {exc}"})
                return

            if path == "/api/jobs":
                jobs = state.jobs.list_jobs()
                self._send_json(HTTPStatus.OK, {"jobs": jobs, "count": len(jobs)})
                return

            if path.startswith("/api/jobs/"):
                job_id = unquote(path[len("/api/jobs/") :]).strip("/")
                job = state.jobs.get(job_id)
                if job is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "job not found"})
                    return
                self._send_json(HTTPStatus.OK, job)
                return

            if path == "/api/preview":
                try:
                    root_idx = int(qs.get("root", ["0"])[0])
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid root index"})
                    return
                rel = qs.get("path", [""])[0]
                if not rel:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "path is required"})
                    return
                target, err = state.resolve_safe(root_idx, rel)
                if target is None:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": err})
                    return
                if not target.exists():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "file not found"})
                    return
                modality = qs.get("modality", ["auto"])[0]
                try:
                    ev = max(-6.0, min(6.0, float(qs.get("ev", ["0"])[0])))
                except ValueError:
                    ev = 0.0
                try:
                    data, mime = state.render_preview_cached(target, modality=modality, ev=ev)
                    self._send_bytes(HTTPStatus.OK, data, mime, cache_control="public, max-age=120")
                except ImportError as exc:
                    self._send_json(HTTPStatus.NOT_IMPLEMENTED, {"error": str(exc)})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"preview failed: {exc}"})
                return

            if path == "/api/html_files":
                force = qs.get("refresh", ["0"])[0] == "1"
                items = discover_html_files([str(r) for r in state.roots], max_depth=state.config.max_scan_depth, force=force)
                for item in items:
                    item["url"] = f"/files/{item['root_idx']}/{quote(item['rel_path'], safe='/')}"
                    full_p = state.roots[item["root_idx"]] / item["rel_path"]
                    item["meta"] = state.meta.get(full_p)
                self._send_json(HTTPStatus.OK, {"items": items, "count": len(items)})
                return

            if path == "/api/vis_dirs":
                force = qs.get("refresh", ["0"])[0] == "1"
                items = discover_vis_dirs([str(r) for r in state.roots], max_depth=state.config.max_vis_depth, force=force)
                for item in items:
                    full_p = state.roots[item["root_idx"]] / item["rel_dir"]
                    item["meta"] = state.meta.get(full_p)
                self._send_json(HTTPStatus.OK, {"items": items, "count": len(items)})
                return

            if path == "/api/compare_dirs":
                try:
                    root_a = int(qs.get("root_a", ["0"])[0])
                    root_b = int(qs.get("root_b", ["0"])[0])
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid root index"})
                    return
                rel_a = qs.get("dir_a", [""])[0]
                rel_b = qs.get("dir_b", [""])[0]
                if "dir_a" not in qs or "dir_b" not in qs:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "dir_a and dir_b are required"})
                    return
                dir_a, err_a = state.resolve_safe(root_a, rel_a)
                if dir_a is None:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": f"dir_a: {err_a}"})
                    return
                dir_b, err_b = state.resolve_safe(root_b, rel_b)
                if dir_b is None:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": f"dir_b: {err_b}"})
                    return
                if not dir_a.is_dir() or not dir_b.is_dir():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "one or both directories not found"})
                    return
                result = pair_vis_dirs(dir_a, dir_b, root_a, rel_a, root_b, rel_b)
                self._send_json(HTTPStatus.OK, result)
                return

            if path.startswith("/api/tmux/") and path.endswith("/tail"):
                session = unquote(path[len("/api/tmux/") : -len("/tail")])
                try:
                    lines = int(qs.get("lines", ["50"])[0])
                except ValueError:
                    lines = 50
                res = capture_tmux_pane(session, lines=lines)
                self._send_json(HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST, res)
                return

            if path.startswith("/api/runs/"):
                parts = path[len("/api/runs/") :].split("/")
                if len(parts) == 2 and parts[1] == "metrics":
                    log_path = state.get_run_log(parts[0])
                    if log_path is None:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "run not found"})
                        return
                    try:
                        max_points = max(20, min(int(qs.get("max_points", ["400"])[0]), 2000))
                    except ValueError:
                        max_points = 400
                    self._send_json(HTTPStatus.OK, parse_run_metrics(log_path, max_points=max_points))
                    return
                if len(parts) == 2 and parts[1] == "tail":
                    log_path = state.get_run_log(parts[0])
                    if log_path is None:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "run not found"})
                        return
                    try:
                        n_lines = max(10, min(int(qs.get("lines", ["80"])[0]), 500))
                    except ValueError:
                        n_lines = 80
                    self._send_json(HTTPStatus.OK, {"id": parts[0], "log_path": str(log_path), "lines": read_log_tail(log_path, n_lines=n_lines)})
                    return

            if path.startswith("/files/"):
                rest = path[len("/files/") :]
                if "/" not in rest:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "malformed file URL"})
                    return
                idx_str, rel_part = rest.split("/", 1)
                try:
                    root_idx = int(idx_str)
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid root index"})
                    return
                target, err = state.resolve_safe(root_idx, rel_part)
                if target is None:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": err})
                    return
                if target.is_dir():
                    idx_file = target / "index.html"
                    if idx_file.is_file():
                        target = idx_file
                    else:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "directory has no index.html"})
                        return
                if not target.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "file not found"})
                    return
                try:
                    data = target.read_bytes()
                except OSError as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                    return
                cache = "public, max-age=300" if target.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".svg"} else "no-store"
                self._send_bytes(HTTPStatus.OK, data, _guess_mime(target), cache_control=cache)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"not found: {path}"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            handler_fn = ACTION_ROUTES.get(path)
            if handler_fn is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"unknown action endpoint: {path}"})
                return
            try:
                content_len = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid Content-Length"})
                return
            if content_len < 0 or content_len > _MAX_POST_BYTES:
                self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "request body too large (max 2 MiB)"})
                return
            raw = self.rfile.read(content_len) if content_len > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8")) if raw.strip() else {}
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"invalid JSON body: {exc}"})
                return
            if not isinstance(body, dict):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "JSON body must be an object"})
                return
            try:
                code, payload = handler_fn(state, body)
                self._send_json(code, payload)
            except ImportError as exc:
                self._send_json(HTTPStatus.NOT_IMPLEMENTED, {"error": str(exc)})
            except (FileNotFoundError, KeyError, ValueError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"{type(exc).__name__}: {exc}"})

    return DashRequestHandler


class _ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def server_close(self) -> None:
        st = getattr(self, "dash_state", None)
        if st is not None:
            st.stop_background_loop()
        super().server_close()


def create_server(
    config: KitConfig,
    meta_path: Optional[pathlib.Path | str] = None,
    notify_path: Optional[pathlib.Path | str] = None,
    queue_path: Optional[pathlib.Path | str] = None,
    start_background: bool = False,
) -> _ReusableThreadingHTTPServer:
    state = DashState(
        config,
        meta_path=meta_path,
        notify_path=notify_path,
        queue_path=queue_path,
        start_background=start_background,
    )
    srv = _ReusableThreadingHTTPServer((config.host, int(config.port)), make_handler(state))
    srv.dash_state = state  # type: ignore[attr-defined]
    return srv


def serve(config: KitConfig) -> None:
    server = create_server(config, start_background=True)
    host, port = server.server_address[0], server.server_address[1]
    state: DashState = server.dash_state  # type: ignore[attr-defined]
    print(f"Lab532-VisionResearchKit dash running at http://{host}:{port}/")
    print("Watching roots:")
    for r in state.roots:
        print(f"  - {r}")
    print(f"SSH port-forward hint: {state.ssh_hint(port)}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down dashboard...")
    finally:
        server.server_close()
