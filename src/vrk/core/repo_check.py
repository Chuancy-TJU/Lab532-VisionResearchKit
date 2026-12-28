"""Sharing-hygiene static scanner (`vrk check-repo`) to prevent leaking local paths, IPs, or secrets."""
from __future__ import annotations

import os
import pathlib
import re
from typing import Dict, List, Pattern, Tuple

_SKIP_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".venv",
    "venv",
    "node_modules",
    "dist",
    "build",
}
_BINARY_EXTS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".bmp",
    ".pdf",
    ".npz",
    ".npy",
    ".pth",
    ".pt",
    ".ckpt",
    ".h5",
    ".hdf5",
    ".zip",
    ".tar",
    ".gz",
    ".rar",
    ".pyc",
}
_PLACEHOLDER_USERS = {"user", "your_user", "username", "example", "alice", "bob", "lab"}

_ABS_USER_PATH_RE: Pattern[str] = re.compile(
    r"(/(?:home|data|Users)/([A-Za-z0-9._-]+)(?:/|$)|[A-Za-z]:\\Users\\([A-Za-z0-9._-]+)\\)"
)
_IPV4_RE: Pattern[str] = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
_SECRET_RE: Pattern[str] = re.compile(
    r"(?i)\b(password|passwd|api[_-]?key|secret[_-]?key|access[_-]?token|ghp_[A-Za-z0-9]{20,})\s*[:=]\s*['\"]?([^\s'\",;]{4,})"
)
_ALLOWED_IPS = {"127.0.0.1", "0.0.0.0", "255.255.255.255"}


def _is_valid_ipv4(ip: str) -> bool:
    parts = ip.split(".")
    if len(parts) != 4:
        return False
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return False
    return all(0 <= n <= 255 for n in nums)


def scan_repo(
    repo_root: str | pathlib.Path,
    max_file_mb: float = 5.0,
) -> Dict[str, object]:
    """Scan a repository directory for personal paths, non-local IPs, secrets, and oversized files."""
    root = pathlib.Path(repo_root).resolve()
    findings: List[Dict[str, object]] = []
    max_bytes = int(float(max_file_mb) * 1024 * 1024)
    files_scanned = 0

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in sorted(dirnames) if d not in _SKIP_DIRS and not d.endswith(".egg-info")]
        cur = pathlib.Path(dirpath)
        for fn in sorted(filenames):
            p = cur / fn
            rel = p.relative_to(root).as_posix()
            # Do not flag repo_check's own regex examples or tests that intentionally craft fake leaks
            try:
                size = p.stat().st_size
            except OSError:
                continue
            files_scanned += 1
            if size > max_bytes:
                findings.append(
                    {
                        "kind": "large_file",
                        "severity": "error",
                        "file": rel,
                        "line": 0,
                        "detail": f"File size {size / (1024 * 1024):.2f} MB exceeds {max_file_mb:.1f} MB limit",
                    }
                )
            if p.suffix.lower() in _BINARY_EXTS:
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue

            is_self_or_test = rel.endswith("core/repo_check.py") or rel.startswith("tests/")
            if is_self_or_test:
                continue

            for lineno, line in enumerate(text.splitlines(), start=1):
                if "vrk:ignore" in line:
                    continue
                for m in _ABS_USER_PATH_RE.finditer(line):
                    user = (m.group(2) or m.group(3) or "").strip()
                    if user.lower() in _PLACEHOLDER_USERS:
                        continue
                    findings.append(
                        {
                            "kind": "personal_path",
                            "severity": "error",
                            "file": rel,
                            "line": lineno,
                            "detail": f"Hardcoded local user path: {m.group(0)}",
                        }
                    )
                for m in _IPV4_RE.finditer(line):
                    ip = m.group(1)
                    if ip in _ALLOWED_IPS or not _is_valid_ipv4(ip):
                        continue
                    findings.append(
                        {
                            "kind": "hardcoded_ip",
                            "severity": "warn",
                            "file": rel,
                            "line": lineno,
                            "detail": f"Hardcoded IPv4 address: {ip}",
                        }
                    )
                for m in _SECRET_RE.finditer(line):
                    val = m.group(2)
                    if val.startswith(("$", "<", "{")):
                        continue
                    findings.append(
                        {
                            "kind": "possible_secret",
                            "severity": "error",
                            "file": rel,
                            "line": lineno,
                            "detail": f"Possible hardcoded secret for '{m.group(1)}'",
                        }
                    )

    errors = sum(1 for f in findings if f["severity"] == "error")
    warnings = sum(1 for f in findings if f["severity"] == "warn")
    return {
        "root": str(root),
        "files_scanned": files_scanned,
        "errors": errors,
        "warnings": warnings,
        "ok": errors == 0,
        "findings": findings,
    }
