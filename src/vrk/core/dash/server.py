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
from ...registry import REGISTRY
from .collectors import (
    build_alerts,
    capture_tmux_pane,
    collect_disks,
    collect_gpus,
    collect_tmux,
    discover_experiments,
    discover_html_files,
    discover_vis_dirs,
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


class DashState:
    def __init__(self, config: KitConfig) -> None:
        self.config = config
        self.roots: List[pathlib.Path] = [pathlib.Path(r).resolve() for r in config.normalized_roots()]
        self._lock = threading.Lock()
        self._run_map: Dict[str, pathlib.Path] = {}
        self._preview_cache: Dict[Tuple[str, int, str, float], Tuple[bytes, str]] = {}
        try:
            self.hostname = socket.gethostname()
        except OSError:
            self.hostname = "server"
        try:
            self.username = getpass.getuser()
        except Exception:
            self.username = "user"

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

    def resolve_safe(self, root_idx: int, rel_path: str) -> Tuple[Optional[pathlib.Path], str]:
        if root_idx < 0 or root_idx >= len(self.roots):
            return None, "invalid root index"
        root = self.roots[root_idx]
        decoded = unquote(rel_path).replace("\\", "/")
        if "\x00" in decoded:
            return None, "invalid path"
        cleaned = decoded.lstrip("/")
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
        gpus = collect_gpus()
        tmux = collect_tmux()
        experiments = discover_experiments(root_strs, max_depth=self.config.max_scan_depth)
        self.refresh_run_map(experiments)
        alerts = build_alerts(disks, gpus, experiments)
        return {
            "version": __version__,
            "host": self.hostname,
            "user": self.username,
            "port": port,
            "timestamp": time.time(),
            "roots": root_strs,
            "ssh_hint": self.ssh_hint(port),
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
            qs = parse_qs(parsed.query)

            if path in ("/", "/index.html"):
                index_file = STATIC_DIR / "index.html"
                if not index_file.is_file():
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "dashboard template missing"})
                    return
                self._send_bytes(HTTPStatus.OK, index_file.read_bytes(), "text/html; charset=utf-8")
                return

            if path == "/api/overview":
                self._send_json(HTTPStatus.OK, state.build_overview(self._active_port()))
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
                self._send_json(HTTPStatus.OK, {"items": items, "count": len(items)})
                return

            if path == "/api/vis_dirs":
                force = qs.get("refresh", ["0"])[0] == "1"
                items = discover_vis_dirs([str(r) for r in state.roots], max_depth=state.config.max_vis_depth, force=force)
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
                if not rel_a or not rel_b:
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

    return DashRequestHandler


class _ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def create_server(config: KitConfig) -> _ReusableThreadingHTTPServer:
    state = DashState(config)
    srv = _ReusableThreadingHTTPServer((config.host, int(config.port)), make_handler(state))
    srv.dash_state = state  # type: ignore[attr-defined]
    return srv


def serve(config: KitConfig) -> None:
    server = create_server(config)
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
