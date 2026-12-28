"""Configuration loading and saving for Lab532-VisionResearchKit (`vrk`)."""
from __future__ import annotations

import dataclasses
import json
import os
import pathlib
from typing import List, Optional

DEFAULT_CONFIG_PATH = pathlib.Path.home() / ".config" / "lab532-vrk" / "config.json"
DEFAULT_META_PATH = pathlib.Path.home() / ".config" / "lab532-vrk" / "workspace_meta.json"
DEFAULT_NOTIFY_PATH = pathlib.Path.home() / ".config" / "lab532-vrk" / "notify.json"
DEFAULT_QUEUE_PATH = pathlib.Path.home() / ".config" / "lab532-vrk" / "queue.json"
LEGACY_CONFIG_PATH = pathlib.Path.home() / ".config" / "research-kit" / "config.json"


@dataclasses.dataclass
class KitConfig:
    roots: List[str] = dataclasses.field(default_factory=lambda: [str(pathlib.Path.cwd())])
    host: str = "127.0.0.1"
    port: int = 8765
    disk_paths: List[str] = dataclasses.field(default_factory=lambda: ["/", "/tmp", "/data"])
    disk_warn_gb: float = 30.0
    disk_crit_gb: float = 15.0
    disk_warn_pct: float = 90.0
    disk_crit_pct: float = 95.0
    max_scan_depth: int = 6
    max_vis_depth: int = 7

    def normalized_roots(self) -> List[str]:
        seen = set()
        out: List[str] = []
        for raw in self.roots:
            expanded = os.path.expanduser(str(raw))
            resolved = str(pathlib.Path(expanded).resolve())
            if resolved not in seen:
                seen.add(resolved)
                out.append(resolved)
        return out

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)


def _resolve_config_path(config_path: Optional[str | pathlib.Path] = None) -> Optional[pathlib.Path]:
    if config_path:
        return pathlib.Path(os.path.expanduser(str(config_path)))
    for local_name in ("vrk.json", "rkit.json"):
        local = pathlib.Path.cwd() / local_name
        if local.is_file():
            return local
    if DEFAULT_CONFIG_PATH.is_file():
        return DEFAULT_CONFIG_PATH
    if LEGACY_CONFIG_PATH.is_file():
        return LEGACY_CONFIG_PATH
    return None


def load_config(config_path: Optional[str | pathlib.Path] = None) -> KitConfig:
    """Load config from explicit path, ./vrk.json, ~/.config/lab532-vrk/config.json, or defaults."""
    target = _resolve_config_path(config_path)
    if target is None or not target.is_file():
        return KitConfig()
    with target.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"Invalid config JSON in {target}: expected object")
    valid_fields = {f.name for f in dataclasses.fields(KitConfig)}
    filtered = {k: v for k, v in data.items() if k in valid_fields}
    return KitConfig(**filtered)


def save_config(cfg: KitConfig, config_path: Optional[str | pathlib.Path] = None) -> pathlib.Path:
    """Persist config as formatted JSON."""
    target = pathlib.Path(os.path.expanduser(str(config_path))) if config_path else DEFAULT_CONFIG_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as f:
        json.dump(cfg.to_dict(), f, indent=2, ensure_ascii=False)
        f.write("\n")
    return target
