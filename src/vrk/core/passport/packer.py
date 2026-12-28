"""Safe collaborator release packer generating `.tar.gz` bundles with `HANDOVER.md`."""
from __future__ import annotations

import datetime
import io
import json
import os
import pathlib
import tarfile
from typing import Any, Dict, List, Optional, Sequence, Set

from ..repo_check import scan_repo
from .passport import PASSPORT_FILENAME

_DEFAULT_EXCLUDE_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".venv",
    ".venvs",
    "venv",
    "node_modules",
    "training_states",
    "tb_logger",
    ".mypy_cache",
}
_DEFAULT_EXCLUDE_EXTS = {".pyc", ".pyo", ".log", ".state", ".tmp", ".pth", ".pt", ".ckpt"}


def _build_handover_md(
    project_name: str,
    file_count: int,
    total_bytes: int,
    checkpoints: Sequence[str],
    passports: Sequence[Dict[str, str]],
) -> str:
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    ckpt_lines = "\n".join(f"- `{c}`" for c in checkpoints) if checkpoints else "- _(none bundled)_"
    pass_lines = (
        "\n".join(f"- `{p['path']}` (`{p['modality']}`, sha=`{p['sha12']}`)" for p in passports)
        if passports
        else "- _(no passport.json found)_"
    )
    return f"""# Handover Package — {project_name}

- **Generated**: {ts}
- **Files included**: {file_count}
- **Uncompressed size**: {total_bytes / (1024 * 1024):.2f} MB

## Whitelisted Checkpoints
{ckpt_lines}

## Dataset Passports Found
{pass_lines}

## Quick Verification
```bash
# Inspect packaged dataset passports (if vrk is installed)
vrk passport verify <dataset_dir>
```
"""


def pack_release(
    project_dir: str | pathlib.Path,
    out_archive: str | pathlib.Path,
    include: Optional[Sequence[str]] = None,
    checkpoints: Optional[Sequence[str]] = None,
    extra_excludes: Optional[Sequence[str]] = None,
    run_hygiene_check: bool = True,
) -> Dict[str, Any]:
    """Pack a clean, reproducible release tarball excluding junk/state/unwhitelisted weights."""
    root = pathlib.Path(project_dir).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Project directory not found: {root}")

    if run_hygiene_check:
        report = scan_repo(root)
        if not report["ok"]:
            first = report["findings"][0]
            raise ValueError(
                f"Hygiene check failed with {report['errors']} error(s) "
                f"(e.g., {first['file']}:{first['line']} — {first['detail']}). "
                "Fix issues or pass run_hygiene_check=False."
            )

    whitelist_ckpts: Set[pathlib.Path] = set()
    ckpt_rels: List[str] = []
    for raw_c in checkpoints or ():
        cp = pathlib.Path(raw_c)
        full = cp.resolve() if cp.is_absolute() else (root / cp).resolve()
        if not full.is_file():
            raise FileNotFoundError(f"Whitelisted checkpoint not found: {full}")
        whitelist_ckpts.add(full)
        try:
            ckpt_rels.append(full.relative_to(root).as_posix())
        except ValueError:
            ckpt_rels.append(full.name)

    exclude_names = set(_DEFAULT_EXCLUDE_DIRS) | set(extra_excludes or ())
    include_roots: List[pathlib.Path] = []
    if include:
        for item in include:
            p = (root / item).resolve()
            if p.exists():
                include_roots.append(p)
    else:
        include_roots.append(root)

    seen_files: Set[pathlib.Path] = set()
    collected: List[pathlib.Path] = []
    passports: List[Dict[str, str]] = []

    def _consider(p: pathlib.Path) -> None:
        rp = p.resolve()
        if rp in seen_files or not rp.is_file():
            return
        if rp.suffix.lower() in _DEFAULT_EXCLUDE_EXTS and rp not in whitelist_ckpts:
            return
        seen_files.add(rp)
        collected.append(rp)
        if rp.name == PASSPORT_FILENAME:
            try:
                data = json.loads(rp.read_text(encoding="utf-8"))
                passports.append(
                    {
                        "path": rp.relative_to(root).as_posix(),
                        "modality": str(data.get("modality", "?")),
                        "sha12": str((data.get("split") or {}).get("manifest_sha256", ""))[:12],
                    }
                )
            except Exception:
                pass

    for inc in include_roots:
        if inc.is_file():
            _consider(inc)
            continue
        for dirpath, dirnames, filenames in os.walk(inc):
            dirnames[:] = [d for d in sorted(dirnames) if d not in exclude_names and not d.endswith(".egg-info")]
            cur = pathlib.Path(dirpath)
            for fn in sorted(filenames):
                _consider(cur / fn)

    for cp in sorted(whitelist_ckpts):
        _consider(cp)

    collected.sort(key=lambda p: p.as_posix())
    total_bytes = sum(p.stat().st_size for p in collected)
    out_path = pathlib.Path(out_archive).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    handover_text = _build_handover_md(root.name, len(collected), total_bytes, ckpt_rels, passports).encode("utf-8")

    with tarfile.open(str(out_path), "w:gz") as tf:
        for p in collected:
            try:
                arcname = f"{root.name}/{p.relative_to(root).as_posix()}"
            except ValueError:
                arcname = f"{root.name}/checkpoints/{p.name}"
            tf.add(str(p), arcname=arcname)
        ti = tarfile.TarInfo(name=f"{root.name}/HANDOVER.md")
        ti.size = len(handover_text)
        tf.addfile(ti, io.BytesIO(handover_text))

    return {
        "archive": str(out_path),
        "archive_bytes": out_path.stat().st_size,
        "files_packed": len(collected) + 1,
        "uncompressed_bytes": total_bytes + len(handover_text),
        "checkpoints": ckpt_rels,
        "passports": passports,
    }
