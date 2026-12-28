"""Safe asset organization, metadata, recycle bin, config diff, and disk slimmer for `vrk dash`.

Storage contract:
- Unified metadata (`workspace_meta.json`): stored at `DEFAULT_META_PATH`
  (`~/.config/lab532-vrk/workspace_meta.json`, only a few KB, zero git pollution).
- Recycle bin (`.vrk_trash/`): stored per watched root (`<root>/.vrk_trash/`), so
  moving multi-GB experiment folders stays an instant same-filesystem atomic rename
  and never fills up the system disk.

Pure Python stdlib.
"""
from __future__ import annotations

import difflib
import json
import os
import pathlib
import re
import shutil
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote

from ...config import DEFAULT_META_PATH
from .collectors import _TMUX_NAME_RE, _safe_run, discover_experiments, invalidate_discovery_caches

TRASH_DIR_NAME = ".vrk_trash"
_TRASH_MANIFEST = "manifest.json"
_PROTECTED_TMUX = {"vrk-dash"}
_VALID_CATEGORIES = {"", "deprecated", "archived"}

_CONFIG_EXTS = {".yml", ".yaml", ".json", ".toml", ".ini", ".cfg"}
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".svg", ".tif", ".tiff"}
_MODAL_EXTS = {".npz", ".npy", ".dng", ".arw", ".cr2", ".nef", ".h5", ".hdf5"}
_TEXT_EXTS = {
    ".txt", ".md", ".log", ".yml", ".yaml", ".json", ".jsonl", ".csv", ".tsv",
    ".py", ".sh", ".tex", ".bib", ".toml", ".ini", ".cfg", ".xml", ".svg",
}
_WEIGHT_EXTS = {".pth", ".pt", ".ckpt", ".safetensors", ".state", ".bin", ".onnx"}


def classify_file_type(path: pathlib.Path, is_dir: bool) -> str:
    if is_dir:
        return "dir"
    ext = path.suffix.lower()
    if ext == ".html":
        return "html"
    if ext in _IMAGE_EXTS or ext in _MODAL_EXTS:
        return "image"
    if ext == ".log":
        return "log"
    if ext in _CONFIG_EXTS:
        return "config"
    if ext in _WEIGHT_EXTS:
        return "weights"
    return "other"


def _default_meta() -> Dict[str, Any]:
    return {
        "alias": "",
        "notes": "",
        "tags": [],
        "starred": False,
        "category": "",
        "updated_at": None,
    }


def _normalize_tags(raw: Any) -> List[str]:
    if isinstance(raw, str):
        items = re.split(r"[,;\n\s]+", raw)
    elif isinstance(raw, (list, tuple, set)):
        items = [str(x) for x in raw]
    else:
        return []
    out: List[str] = []
    seen = set()
    for it in items:
        t = it.strip().lstrip("#")
        if not t or t in seen:
            continue
        seen.add(t)
        out.append(t[:40])
    return out[:20]


class WorkspaceMetaStore:
    """Thread-safe unified JSON metadata store for aliases, tags, notes, stars, and categories."""

    def __init__(self, meta_path: Optional[pathlib.Path | str] = None) -> None:
        self.path = pathlib.Path(meta_path) if meta_path is not None else DEFAULT_META_PATH
        self._lock = threading.Lock()
        self._entries: Dict[str, Dict[str, Any]] = {}
        self._lq_refs: List[Dict[str, Any]] = []
        self._load_unlocked()

    def _norm_key(self, target: pathlib.Path | str) -> str:
        return str(pathlib.Path(target).resolve())

    def _load_unlocked(self) -> None:
        if not self.path.is_file():
            self._entries = {}
            self._lq_refs = []
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self._entries = {}
            self._lq_refs = []
            return
        entries = data.get("entries", data) if isinstance(data, dict) else {}
        if isinstance(entries, dict):
            self._entries = {str(k): self._clean_entry(v) for k, v in entries.items() if isinstance(v, dict)}
        else:
            self._entries = {}
        raw_lq = data.get("lq_refs", []) if isinstance(data, dict) else []
        self._lq_refs = [
            {
                "id": str(r.get("id") or uuid.uuid4().hex[:8]),
                "label": str(r.get("label") or "").strip()[:80],
                "root_idx": int(r.get("root_idx", 0)),
                "rel_dir": str(r.get("rel_dir") or "").strip("/"),
                "dataset_hint": str(r.get("dataset_hint") or "").strip()[:80],
                "updated_at": r.get("updated_at"),
            }
            for r in raw_lq
            if isinstance(r, dict) and r.get("rel_dir") is not None
        ]

    def _clean_entry(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        cat = str(raw.get("category") or "").strip().lower()
        if cat not in _VALID_CATEGORIES:
            cat = ""
        return {
            "alias": str(raw.get("alias") or "").strip()[:120],
            "notes": str(raw.get("notes") or "").strip()[:2000],
            "tags": _normalize_tags(raw.get("tags")),
            "starred": bool(raw.get("starred", False)),
            "category": cat,
            "updated_at": raw.get("updated_at"),
        }

    def _is_empty(self, entry: Dict[str, Any]) -> bool:
        return (
            not entry.get("alias")
            and not entry.get("notes")
            and not entry.get("tags")
            and not entry.get("starred")
            and not entry.get("category")
        )

    def _save_unlocked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "entries": self._entries, "lq_refs": self._lq_refs}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    def list_lq_refs(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._lq_refs]

    def save_lq_ref(
        self,
        label: str,
        root_idx: int,
        rel_dir: str,
        dataset_hint: str = "",
        ref_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        clean_dir = str(rel_dir or "").strip("/")
        clean_label = str(label or pathlib.PurePosixPath(clean_dir).name or "LQ").strip()[:80]
        clean_hint = str(dataset_hint or "").strip()[:80]
        with self._lock:
            found = None
            for r in self._lq_refs:
                if (ref_id and r["id"] == ref_id) or (r["root_idx"] == int(root_idx) and r["rel_dir"] == clean_dir):
                    found = r
                    break
            if found is not None:
                found["label"] = clean_label
                found["root_idx"] = int(root_idx)
                found["rel_dir"] = clean_dir
                found["dataset_hint"] = clean_hint
                found["updated_at"] = time.time()
            else:
                self._lq_refs.append(
                    {
                        "id": uuid.uuid4().hex[:8],
                        "label": clean_label,
                        "root_idx": int(root_idx),
                        "rel_dir": clean_dir,
                        "dataset_hint": clean_hint,
                        "updated_at": time.time(),
                    }
                )
            self._save_unlocked()
            return [dict(r) for r in self._lq_refs]

    def delete_lq_ref(self, ref_id: str) -> List[Dict[str, Any]]:
        rid = str(ref_id or "").strip()
        with self._lock:
            before = len(self._lq_refs)
            self._lq_refs = [r for r in self._lq_refs if r["id"] != rid]
            if len(self._lq_refs) != before:
                self._save_unlocked()
            return [dict(r) for r in self._lq_refs]

    def get(self, target: pathlib.Path | str) -> Dict[str, Any]:
        key = self._norm_key(target)
        with self._lock:
            entry = self._entries.get(key)
            return dict(entry) if entry is not None else _default_meta()

    def update(self, target: pathlib.Path | str, patch: Dict[str, Any]) -> Dict[str, Any]:
        key = self._norm_key(target)
        with self._lock:
            cur = dict(self._entries.get(key) or _default_meta())
            if "alias" in patch:
                cur["alias"] = str(patch.get("alias") or "").strip()[:120]
            if "notes" in patch:
                cur["notes"] = str(patch.get("notes") or "").strip()[:2000]
            if "tags" in patch:
                cur["tags"] = _normalize_tags(patch.get("tags"))
            if "starred" in patch:
                cur["starred"] = bool(patch.get("starred"))
            if "category" in patch:
                cat = str(patch.get("category") or "").strip().lower()
                cur["category"] = cat if cat in _VALID_CATEGORIES else ""
            if self._is_empty(cur):
                self._entries.pop(key, None)
                out = _default_meta()
            else:
                cur["updated_at"] = time.time()
                self._entries[key] = cur
                out = dict(cur)
            self._save_unlocked()
            return out

    def delete(self, target: pathlib.Path | str) -> None:
        key = self._norm_key(target)
        with self._lock:
            if key in self._entries:
                self._entries.pop(key, None)
                self._save_unlocked()

    def migrate_prefix(self, old_target: pathlib.Path | str, new_target: pathlib.Path | str) -> int:
        old_key = self._norm_key(old_target)
        new_key = self._norm_key(new_target)
        if old_key == new_key:
            return 0
        old_prefix = old_key + os.sep
        moved = 0
        with self._lock:
            updated: Dict[str, Dict[str, Any]] = {}
            for k, v in self._entries.items():
                if k == old_key:
                    updated[new_key] = v
                    moved += 1
                elif k.startswith(old_prefix):
                    updated[new_key + k[len(old_key):]] = v
                    moved += 1
                else:
                    updated[k] = v
            if moved:
                self._entries = updated
                self._save_unlocked()
        return moved

    def all_tags(self) -> List[str]:
        tags = set()
        with self._lock:
            for entry in self._entries.values():
                for t in entry.get("tags") or ():
                    tags.add(t)
        return sorted(tags)


def _companion_assets_dir(path: pathlib.Path) -> Optional[pathlib.Path]:
    if not path.is_file() or path.suffix.lower() != ".html":
        return None
    cand = path.parent / f"{path.stem}_assets"
    return cand if cand.is_dir() else None


def _is_inside_trash(root: pathlib.Path, target: pathlib.Path) -> bool:
    trash = (root / TRASH_DIR_NAME).resolve()
    try:
        target.resolve().relative_to(trash)
        return True
    except ValueError:
        return False


def _validate_single_name(name: str) -> Tuple[Optional[str], str]:
    cleaned = str(name or "").strip()
    if not cleaned or cleaned in (".", ".."):
        return None, "invalid name"
    if "/" in cleaned or "\\" in cleaned or "\x00" in cleaned:
        return None, "name must not contain path separators"
    if cleaned == TRASH_DIR_NAME:
        return None, "reserved name"
    return cleaned, ""


def _path_size_bytes(path: pathlib.Path, max_files: int = 20000) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    total = 0
    seen = 0
    for dirpath, _dirnames, filenames in os.walk(path):
        for fn in filenames:
            seen += 1
            if seen > max_files:
                return total
            try:
                total += os.path.getsize(os.path.join(dirpath, fn))
            except OSError:
                continue
    return total


def _is_running_experiment(state: Any, target: pathlib.Path) -> Optional[str]:
    resolved = target.resolve()
    exps = discover_experiments([str(r) for r in state.roots], max_depth=state.config.max_scan_depth)
    for exp in exps:
        if exp.get("status") != "running":
            continue
        exp_dir = pathlib.Path(exp["exp_dir"]).resolve()
        if resolved == exp_dir:
            return exp["name"]
        try:
            exp_dir.relative_to(resolved)
            return exp["name"]
        except ValueError:
            pass
        try:
            resolved.relative_to(exp_dir)
            return exp["name"]
        except ValueError:
            pass
    return None


def _trash_lock_for(state: Any) -> threading.Lock:
    lock = getattr(state, "_trash_lock", None)
    if lock is None:
        lock = threading.Lock()
        setattr(state, "_trash_lock", lock)
    return lock


def _read_manifest(trash_dir: pathlib.Path) -> List[Dict[str, Any]]:
    mf = trash_dir / _TRASH_MANIFEST
    if not mf.is_file():
        return []
    try:
        data = json.loads(mf.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _write_manifest(trash_dir: pathlib.Path, items: List[Dict[str, Any]]) -> None:
    trash_dir.mkdir(parents=True, exist_ok=True)
    mf = trash_dir / _TRASH_MANIFEST
    tmp = trash_dir / f"{_TRASH_MANIFEST}.tmp"
    tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, mf)


def _move_path(src: pathlib.Path, dst: pathlib.Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))


def _move_target_into_trash(state: Any, root_idx: int, target: pathlib.Path) -> Dict[str, Any]:
    root = state.roots[root_idx]
    trash_dir = root / TRASH_DIR_NAME
    trash_dir.mkdir(parents=True, exist_ok=True)
    rel_orig = target.resolve().relative_to(root).as_posix()
    trash_id = uuid.uuid4().hex[:10]
    stored_name = f"{trash_id}__{target.name}"
    stored_path = trash_dir / stored_name
    size_bytes = _path_size_bytes(target)
    is_dir = target.is_dir()
    assets = _companion_assets_dir(target)
    assets_rel = None
    assets_stored = None
    if assets is not None:
        size_bytes += _path_size_bytes(assets)
        assets_rel = assets.resolve().relative_to(root).as_posix()
        assets_stored = f"{trash_id}__{assets.name}"

    _move_path(target, stored_path)
    if assets is not None and assets_stored is not None:
        _move_path(assets, trash_dir / assets_stored)

    item = {
        "id": trash_id,
        "root_idx": root_idx,
        "name": target.name,
        "orig_rel_path": rel_orig,
        "stored_name": stored_name,
        "assets_orig_rel_path": assets_rel,
        "assets_stored_name": assets_stored,
        "is_dir": is_dir,
        "size_mb": round(size_bytes / (1024.0 * 1024.0), 3),
        "deleted_at": time.time(),
    }
    with _trash_lock_for(state):
        manifest = _read_manifest(trash_dir)
        manifest.append(item)
        _write_manifest(trash_dir, manifest)
    return item


def count_trash_items(state: Any) -> int:
    total = 0
    for root in state.roots:
        trash_dir = root / TRASH_DIR_NAME
        if trash_dir.is_dir():
            total += len(_read_manifest(trash_dir))
    return total


def list_trash(state: Any) -> Tuple[int, Dict[str, Any]]:
    all_items: List[Dict[str, Any]] = []
    total_mb = 0.0
    for idx, root in enumerate(state.roots):
        trash_dir = root / TRASH_DIR_NAME
        if not trash_dir.is_dir():
            continue
        for item in _read_manifest(trash_dir):
            entry = dict(item)
            entry["root_idx"] = idx
            entry["root"] = str(root)
            all_items.append(entry)
            total_mb += float(entry.get("size_mb") or 0.0)
    all_items.sort(key=lambda x: -float(x.get("deleted_at") or 0.0))
    return 200, {"items": all_items, "count": len(all_items), "total_mb": round(total_mb, 3)}


def move_to_trash(state: Any, root_idx: int, rel_path: str) -> Tuple[int, Dict[str, Any]]:
    target, err = state.resolve_safe(root_idx, rel_path)
    if target is None:
        return 403, {"error": err}
    root = state.roots[root_idx]
    if target == root or _is_inside_trash(root, target) or target.name == TRASH_DIR_NAME:
        return 403, {"error": "cannot trash root or recycle bin"}
    if not target.exists():
        return 404, {"error": "path not found"}
    running_name = _is_running_experiment(state, target)
    if running_name:
        return 409, {"error": f"cannot trash running experiment '{running_name}'"}
    item = _move_target_into_trash(state, root_idx, target)
    invalidate_discovery_caches()
    return 200, {"item": item, "trash_count": count_trash_items(state)}


def restore_from_trash(state: Any, root_idx: int, trash_id: str) -> Tuple[int, Dict[str, Any]]:
    if root_idx < 0 or root_idx >= len(state.roots):
        return 400, {"error": "invalid root index"}
    root = state.roots[root_idx]
    trash_dir = root / TRASH_DIR_NAME
    with _trash_lock_for(state):
        manifest = _read_manifest(trash_dir)
        found = next((m for m in manifest if m.get("id") == trash_id), None)
        if found is None:
            return 404, {"error": "trash item not found"}
        dst, err = state.resolve_safe(root_idx, found["orig_rel_path"])
        if dst is None:
            return 403, {"error": err}
        if dst.exists():
            return 409, {"error": f"destination already exists: {found['orig_rel_path']}"}
        src = trash_dir / found["stored_name"]
        if not src.exists():
            return 404, {"error": "stored trash payload missing"}
        _move_path(src, dst)
        if found.get("assets_stored_name") and found.get("assets_orig_rel_path"):
            a_src = trash_dir / found["assets_stored_name"]
            a_dst, _ = state.resolve_safe(root_idx, found["assets_orig_rel_path"])
            if a_src.exists() and a_dst is not None and not a_dst.exists():
                _move_path(a_src, a_dst)
        remaining = [m for m in manifest if m.get("id") != trash_id]
        _write_manifest(trash_dir, remaining)
    invalidate_discovery_caches()
    return 200, {"restored": found, "trash_count": count_trash_items(state)}


def purge_trash(state: Any, root_idx: Optional[int] = None, trash_id: Optional[str] = None, *, confirm: bool = False) -> Tuple[int, Dict[str, Any]]:
    if not confirm:
        return 400, {"error": "permanent deletion requires confirm=true"}
    freed_mb = 0.0
    purged = 0

    def _delete_entry(tdir: pathlib.Path, entry: Dict[str, Any]) -> None:
        nonlocal freed_mb, purged
        for key in ("stored_name", "assets_stored_name"):
            sname = entry.get(key)
            if not sname:
                continue
            p = (tdir / sname).resolve()
            try:
                p.relative_to(tdir.resolve())
            except ValueError:
                continue
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            elif p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass
        freed_mb += float(entry.get("size_mb") or 0.0)
        purged += 1

    indices = [root_idx] if root_idx is not None else list(range(len(state.roots)))
    with _trash_lock_for(state):
        for idx in indices:
            if idx < 0 or idx >= len(state.roots):
                continue
            tdir = state.roots[idx] / TRASH_DIR_NAME
            if not tdir.is_dir():
                continue
            manifest = _read_manifest(tdir)
            if trash_id:
                keep: List[Dict[str, Any]] = []
                for entry in manifest:
                    if entry.get("id") == trash_id:
                        _delete_entry(tdir, entry)
                    else:
                        keep.append(entry)
                _write_manifest(tdir, keep)
            else:
                for entry in manifest:
                    _delete_entry(tdir, entry)
                _write_manifest(tdir, [])
    return 200, {"purged": purged, "freed_mb": round(freed_mb, 3), "trash_count": count_trash_items(state)}


def mkdir_safe(state: Any, root_idx: int, parent_rel: str, name: str) -> Tuple[int, Dict[str, Any]]:
    clean_name, nerr = _validate_single_name(name)
    if clean_name is None:
        return 400, {"error": nerr}
    parent, err = state.resolve_safe(root_idx, parent_rel)
    if parent is None:
        return 403, {"error": err}
    if _is_inside_trash(state.roots[root_idx], parent):
        return 403, {"error": "cannot create directory inside recycle bin"}
    if not parent.is_dir():
        return 404, {"error": "parent directory not found"}
    new_dir = (parent / clean_name).resolve()
    try:
        new_dir.relative_to(state.roots[root_idx])
    except ValueError:
        return 403, {"error": "path traversal blocked"}
    if new_dir.exists():
        return 409, {"error": f"already exists: {clean_name}"}
    new_dir.mkdir(parents=False, exist_ok=False)
    rel = new_dir.relative_to(state.roots[root_idx]).as_posix()
    invalidate_discovery_caches()
    return 200, {"root_idx": root_idx, "rel_path": rel, "name": clean_name}


def _rewrite_html_assets_ref(html_path: pathlib.Path, old_stem: str, new_stem: str) -> None:
    if old_stem == new_stem or html_path.suffix.lower() != ".html":
        return
    try:
        text = html_path.read_text(encoding="utf-8")
    except OSError:
        return
    old_tok = f"{old_stem}_assets"
    new_tok = f"{new_stem}_assets"
    if old_tok in text:
        html_path.write_text(text.replace(old_tok, new_tok), encoding="utf-8")


def rename_safe(state: Any, root_idx: int, rel_path: str, new_name: str) -> Tuple[int, Dict[str, Any]]:
    clean_name, nerr = _validate_single_name(new_name)
    if clean_name is None:
        return 400, {"error": nerr}
    src, err = state.resolve_safe(root_idx, rel_path)
    if src is None:
        return 403, {"error": err}
    root = state.roots[root_idx]
    if src == root or _is_inside_trash(root, src) or src.name == TRASH_DIR_NAME:
        return 403, {"error": "cannot rename root or recycle bin"}
    if not src.exists():
        return 404, {"error": "path not found"}
    running_name = _is_running_experiment(state, src)
    if running_name:
        return 409, {"error": f"cannot rename running experiment '{running_name}'"}
    dst = (src.parent / clean_name).resolve()
    try:
        dst.relative_to(root)
    except ValueError:
        return 403, {"error": "path traversal blocked"}
    if dst.exists():
        return 409, {"error": f"destination already exists: {clean_name}"}

    assets = _companion_assets_dir(src)
    old_stem = src.stem
    src.rename(dst)
    if assets is not None and dst.suffix.lower() == ".html":
        new_assets = dst.parent / f"{dst.stem}_assets"
        if not new_assets.exists():
            assets.rename(new_assets)
            _rewrite_html_assets_ref(dst, old_stem, dst.stem)
            state.meta.migrate_prefix(assets, new_assets)
    state.meta.migrate_prefix(src, dst)
    invalidate_discovery_caches()
    return 200, {"root_idx": root_idx, "old_rel_path": src.relative_to(root).as_posix(), "rel_path": dst.relative_to(root).as_posix(), "name": dst.name}


def move_items_safe(
    state: Any,
    items: Sequence[Dict[str, Any]],
    dst_root_idx: int,
    dst_rel_dir: str,
) -> Tuple[int, Dict[str, Any]]:
    if not items:
        return 400, {"error": "items list is required"}
    dst_dir, derr = state.resolve_safe(dst_root_idx, dst_rel_dir)
    if dst_dir is None:
        return 403, {"error": f"destination: {derr}"}
    if _is_inside_trash(state.roots[dst_root_idx], dst_dir):
        return 403, {"error": "cannot move into recycle bin (use trash endpoint)"}
    dst_dir.mkdir(parents=True, exist_ok=True)
    if not dst_dir.is_dir():
        return 400, {"error": "destination is not a directory"}

    moved: List[Dict[str, str]] = []
    errors: List[Dict[str, str]] = []
    for raw in items:
        r_idx = int(raw.get("root_idx", dst_root_idx))
        rel = str(raw.get("rel_path") or raw.get("path") or "").strip()
        src, err = state.resolve_safe(r_idx, rel)
        if src is None:
            errors.append({"path": rel, "error": err})
            continue
        root = state.roots[r_idx]
        if src == root or _is_inside_trash(root, src) or src.name == TRASH_DIR_NAME:
            errors.append({"path": rel, "error": "cannot move root or recycle bin"})
            continue
        if not src.exists():
            errors.append({"path": rel, "error": "not found"})
            continue
        running_name = _is_running_experiment(state, src)
        if running_name:
            errors.append({"path": rel, "error": f"running experiment '{running_name}'"})
            continue
        if src.is_dir():
            try:
                dst_dir.resolve().relative_to(src.resolve())
                errors.append({"path": rel, "error": "cannot move directory into itself"})
                continue
            except ValueError:
                pass
        dst = dst_dir / src.name
        if dst.resolve() == src.resolve():
            continue
        if dst.exists():
            errors.append({"path": rel, "error": f"target already exists: {dst.name}"})
            continue
        assets = _companion_assets_dir(src)
        _move_path(src, dst)
        state.meta.migrate_prefix(src, dst)
        if assets is not None:
            a_dst = dst_dir / assets.name
            if not a_dst.exists():
                _move_path(assets, a_dst)
                state.meta.migrate_prefix(assets, a_dst)
        moved.append({
            "from": rel,
            "to": dst.resolve().relative_to(state.roots[dst_root_idx]).as_posix(),
        })

    invalidate_discovery_caches()
    return 200, {"moved": moved, "errors": errors, "moved_count": len(moved)}


def preview_file_safe(state: Any, root_idx: int, rel_path: str, max_bytes: int = 131072) -> Tuple[int, Dict[str, Any]]:
    target, err = state.resolve_safe(root_idx, rel_path)
    if target is None:
        return 403, {"error": err}
    if not target.is_file():
        return 404, {"error": "file not found"}
    st = target.stat()
    ext = target.suffix.lower()
    rel = target.resolve().relative_to(state.roots[root_idx]).as_posix()
    file_url = f"/files/{root_idx}/{quote(rel, safe='/')}"
    if ext == ".html":
        return 200, {"kind": "html", "name": target.name, "rel_path": rel, "size_kb": round(st.st_size / 1024.0, 1), "url": file_url}
    if ext in _IMAGE_EXTS:
        return 200, {"kind": "image", "name": target.name, "rel_path": rel, "size_kb": round(st.st_size / 1024.0, 1), "url": file_url}
    if ext in _MODAL_EXTS:
        prev_url = f"/api/preview?root={root_idx}&path={quote(rel, safe='/')}&modality=auto"
        return 200, {"kind": "image", "name": target.name, "rel_path": rel, "size_kb": round(st.st_size / 1024.0, 1), "url": prev_url}
    if ext in _TEXT_EXTS or st.st_size <= 65536:
        try:
            with target.open("rb") as f:
                raw = f.read(max_bytes)
            if b"\x00" in raw[:4096]:
                return 200, {"kind": "binary", "name": target.name, "rel_path": rel, "size_kb": round(st.st_size / 1024.0, 1)}
            text = raw.decode("utf-8", errors="replace")
            return 200, {
                "kind": "text",
                "name": target.name,
                "rel_path": rel,
                "size_kb": round(st.st_size / 1024.0, 1),
                "truncated": st.st_size > max_bytes,
                "content": text,
            }
        except OSError as exc:
            return 500, {"error": str(exc)}
    return 200, {"kind": "binary", "name": target.name, "rel_path": rel, "size_kb": round(st.st_size / 1024.0, 1)}


def _find_exp_config_files(exp_dir: pathlib.Path, max_files: int = 5) -> List[pathlib.Path]:
    found: List[pathlib.Path] = []
    for pat in ("*.yml", "*.yaml", "*.json", "opt.txt"):
        for p in sorted(exp_dir.glob(pat)):
            if p.is_file() and p.name != "passport.json":
                found.append(p)
                if len(found) >= max_files:
                    return found
    return found


def _classify_checkpoint_files(exp_dir: pathlib.Path, *, keep_latest: bool = True, keep_best: bool = True, prune_training_states: bool = True) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    keep: List[Dict[str, Any]] = []
    prune: List[Dict[str, Any]] = []

    models_dir = exp_dir / "models"
    if models_dir.is_dir():
        weight_files = sorted(
            (p for p in models_dir.iterdir() if p.is_file() and p.suffix.lower() in _WEIGHT_EXTS),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        has_named_latest = any("latest" in p.name.lower() for p in weight_files)
        for i, p in enumerate(weight_files):
            low = p.name.lower()
            is_latest = "latest" in low or (keep_latest and not has_named_latest and i == 0)
            is_best = "best" in low
            entry = {
                "name": p.name,
                "rel_path": p.relative_to(exp_dir).as_posix(),
                "full_path": p,
                "size_mb": round(p.stat().st_size / (1024.0 * 1024.0), 2),
                "group": "models",
            }
            if (keep_latest and is_latest) or (keep_best and is_best):
                entry["reason"] = "latest" if is_latest else "best"
                keep.append(entry)
            else:
                entry["reason"] = "old_checkpoint"
                prune.append(entry)

    states_dir = exp_dir / "training_states"
    if states_dir.is_dir():
        state_files = sorted(
            (p for p in states_dir.iterdir() if p.is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for i, p in enumerate(state_files):
            entry = {
                "name": p.name,
                "rel_path": p.relative_to(exp_dir).as_posix(),
                "full_path": p,
                "size_mb": round(p.stat().st_size / (1024.0 * 1024.0), 2),
                "group": "training_states",
            }
            if prune_training_states and i > 0:
                entry["reason"] = "old_training_state"
                prune.append(entry)
            else:
                entry["reason"] = "latest_state" if i == 0 else "kept"
                keep.append(entry)

    return keep, prune


def inspect_experiment(state: Any, root_idx: int, exp_rel_dir: str) -> Tuple[int, Dict[str, Any]]:
    exp_dir, err = state.resolve_safe(root_idx, exp_rel_dir)
    if exp_dir is None:
        return 403, {"error": err}
    if not exp_dir.is_dir():
        return 404, {"error": "experiment directory not found"}

    configs: List[Dict[str, Any]] = []
    for cf in _find_exp_config_files(exp_dir):
        try:
            text = cf.read_text(encoding="utf-8", errors="replace")
            configs.append({
                "name": cf.name,
                "rel_path": cf.relative_to(exp_dir).as_posix(),
                "content": text[:65536],
                "truncated": len(text) > 65536,
            })
        except OSError:
            continue

    mb = float(1024 * 1024)
    total_b = _path_size_bytes(exp_dir)
    models_b = _path_size_bytes(exp_dir / "models") if (exp_dir / "models").is_dir() else 0
    states_b = _path_size_bytes(exp_dir / "training_states") if (exp_dir / "training_states").is_dir() else 0
    vis_b = _path_size_bytes(exp_dir / "visualization") if (exp_dir / "visualization").is_dir() else 0
    other_b = max(0, total_b - models_b - states_b - vis_b)

    keep, prune = _classify_checkpoint_files(exp_dir)
    prune_mb = round(sum(x["size_mb"] for x in prune), 2)

    vis_subdirs: List[Dict[str, Any]] = []
    vis_root = exp_dir / "visualization"
    if vis_root.is_dir():
        root = state.roots[root_idx]
        found_vis: List[Tuple[int, float, str, Dict[str, Any]]] = []
        for sub in (p for p in vis_root.rglob("*") if p.is_dir()):
            if any(f.is_file() and f.suffix.lower() in (_IMAGE_EXTS | _MODAL_EXTS) for f in sub.iterdir()):
                m_it = re.search(r"iter_(\d+)$", sub.name, re.IGNORECASE)
                iter_num = int(m_it.group(1)) if m_it else -1
                try:
                    mtime = sub.stat().st_mtime
                except OSError:
                    mtime = 0.0
                rel_name = sub.relative_to(vis_root).as_posix()
                found_vis.append((
                    iter_num,
                    mtime,
                    rel_name,
                    {
                        "root_idx": root_idx,
                        "rel_dir": sub.resolve().relative_to(root).as_posix(),
                        "name": rel_name,
                    },
                ))
        found_vis.sort(key=lambda t: (-t[0], -t[1], t[2]))
        vis_subdirs = [t[3] for t in found_vis[:30]]

    running_name = _is_running_experiment(state, exp_dir)
    return 200, {
        "root_idx": root_idx,
        "rel_dir": exp_dir.resolve().relative_to(state.roots[root_idx]).as_posix(),
        "name": exp_dir.name,
        "is_running": bool(running_name),
        "meta": state.meta.get(exp_dir),
        "configs": configs,
        "disk": {
            "total_mb": round(total_b / mb, 2),
            "models_mb": round(models_b / mb, 2),
            "training_states_mb": round(states_b / mb, 2),
            "visualization_mb": round(vis_b / mb, 2),
            "other_mb": round(other_b / mb, 2),
        },
        "checkpoints": {
            "keep": [{k: v for k, v in x.items() if k != "full_path"} for x in keep],
            "prune": [{k: v for k, v in x.items() if k != "full_path"} for x in prune],
            "reclaimable_mb": prune_mb,
        },
        "vis_subdirs": vis_subdirs,
    }


def diff_experiment_configs(
    state: Any,
    root_a: int,
    dir_a: str,
    root_b: int,
    dir_b: str,
) -> Tuple[int, Dict[str, Any]]:
    pa, ea = state.resolve_safe(root_a, dir_a)
    if pa is None:
        return 403, {"error": f"exp_a: {ea}"}
    pb, eb = state.resolve_safe(root_b, dir_b)
    if pb is None:
        return 403, {"error": f"exp_b: {eb}"}
    cfa = _find_exp_config_files(pa, max_files=1)
    cfb = _find_exp_config_files(pb, max_files=1)
    if not cfa or not cfb:
        return 404, {"error": "config file (*.yml/*.yaml/*.json) missing in one or both experiments"}
    ta = cfa[0].read_text(encoding="utf-8", errors="replace").splitlines()
    tb = cfb[0].read_text(encoding="utf-8", errors="replace").splitlines()
    diff_lines: List[Dict[str, str]] = []
    for ln in difflib.unified_diff(ta, tb, fromfile=f"{pa.name}/{cfa[0].name}", tofile=f"{pb.name}/{cfb[0].name}", lineterm=""):
        if ln.startswith(("---", "+++", "@@")):
            kind = "hdr"
        elif ln.startswith("+"):
            kind = "add"
        elif ln.startswith("-"):
            kind = "del"
        else:
            kind = "ctx"
        diff_lines.append({"kind": kind, "text": ln})
    return 200, {
        "file_a": f"{pa.name}/{cfa[0].name}",
        "file_b": f"{pb.name}/{cfb[0].name}",
        "identical": len(diff_lines) == 0,
        "lines": diff_lines[:2000],
        "truncated": len(diff_lines) > 2000,
    }


def slim_experiment(
    state: Any,
    root_idx: int,
    exp_rel_dir: str,
    *,
    dry_run: bool = True,
    keep_latest: bool = True,
    keep_best: bool = True,
    prune_training_states: bool = True,
) -> Tuple[int, Dict[str, Any]]:
    exp_dir, err = state.resolve_safe(root_idx, exp_rel_dir)
    if exp_dir is None:
        return 403, {"error": err}
    if not exp_dir.is_dir():
        return 404, {"error": "experiment directory not found"}
    if not dry_run:
        running_name = _is_running_experiment(state, exp_dir)
        if running_name:
            return 409, {"error": f"cannot slim running experiment '{running_name}'"}

    keep, prune = _classify_checkpoint_files(
        exp_dir,
        keep_latest=keep_latest,
        keep_best=keep_best,
        prune_training_states=prune_training_states,
    )
    moved_items: List[Dict[str, Any]] = []
    if not dry_run:
        for entry in prune:
            p = entry["full_path"]
            if p.exists():
                moved_items.append(_move_target_into_trash(state, root_idx, p))
    return 200, {
        "dry_run": dry_run,
        "keep_count": len(keep),
        "prune_count": len(prune),
        "reclaimable_mb": round(sum(x["size_mb"] for x in prune), 2),
        "keep": [{k: v for k, v in x.items() if k != "full_path"} for x in keep],
        "prune": [{k: v for k, v in x.items() if k != "full_path"} for x in prune],
        "trashed_count": len(moved_items),
        "trash_count": count_trash_items(state),
    }


def _guard_tmux_control(session_name: str, confirm_name: str) -> Optional[Tuple[int, Dict[str, Any]]]:
    s = str(session_name or "").strip()
    if not _TMUX_NAME_RE.match(s):
        return 400, {"error": "invalid tmux session name"}
    if s in _PROTECTED_TMUX:
        return 403, {"error": f"refusing to control protected dashboard session '{s}'"}
    if str(confirm_name or "").strip() != s:
        return 400, {"error": "confirmation name does not match session name"}
    return None


def tmux_send_interrupt(session_name: str, confirm_name: str) -> Tuple[int, Dict[str, Any]]:
    guard = _guard_tmux_control(session_name, confirm_name)
    if guard:
        return guard
    rc, out, err = _safe_run(["tmux", "send-keys", "-t", session_name, "C-c"])
    if rc != 0:
        return 500, {"error": (err or out).strip() or "tmux send-keys failed"}
    return 200, {"ok": True, "session": session_name, "action": "interrupt"}


def tmux_kill_session(session_name: str, confirm_name: str) -> Tuple[int, Dict[str, Any]]:
    guard = _guard_tmux_control(session_name, confirm_name)
    if guard:
        return guard
    rc, out, err = _safe_run(["tmux", "kill-session", "-t", session_name])
    if rc != 0:
        return 500, {"error": (err or out).strip() or "tmux kill-session failed"}
    return 200, {"ok": True, "session": session_name, "action": "kill"}
