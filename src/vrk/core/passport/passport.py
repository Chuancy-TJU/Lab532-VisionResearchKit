"""Dataset lineage passport (`passport.json`) for preventing RAW/LSC/ISP/split mismatches."""
from __future__ import annotations

import dataclasses
import datetime
import hashlib
import importlib.util
import json
import os
import pathlib
import subprocess
import warnings
from typing import Any, Dict, List, Optional, Sequence, Tuple

PASSPORT_FILENAME = "passport.json"
SCHEMA_VERSION = "1.0"
_SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "venv"}
_REQUIRED_CALIB_KEYS = (
    "bayer_pattern",
    "lsc_applied",
    "lsc_table_sha256",
    "black_level",
    "white_level",
)


@dataclasses.dataclass
class DatasetPassport:
    """Lineage metadata describing a dataset directory's modality, calibration, split hash, and stats."""

    schema_version: str = SCHEMA_VERSION
    dataset_name: str = ""
    modality: str = "rgb"
    created_at: str = ""
    git_commit: str = ""
    source_description: str = ""
    calibration: Dict[str, Any] = dataclasses.field(default_factory=dict)
    split: Dict[str, Any] = dataclasses.field(default_factory=dict)
    stats_snapshot: Dict[str, Any] = dataclasses.field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DatasetPassport":
        valid = {f.name for f in dataclasses.fields(cls)}
        filtered = {k: v for k, v in data.items() if k in valid}
        return cls(**filtered)

    def short_hash(self) -> str:
        raw = str(self.split.get("manifest_sha256") or "")
        return raw[:12] if raw else ""


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _try_git_commit(start_dir: pathlib.Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(start_dir), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def compute_file_sha256(path: str | pathlib.Path, chunk_size: int = 1024 * 1024) -> str:
    """Compute SHA256 hex digest of a file."""
    h = hashlib.sha256()
    with pathlib.Path(path).open("rb") as f:
        while True:
            buf = f.read(chunk_size)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def _list_dataset_files(dataset_dir: pathlib.Path, extensions: Optional[Sequence[str]] = None) -> List[pathlib.Path]:
    ext_set = {e.lower() if e.startswith(".") else f".{e.lower()}" for e in extensions} if extensions else None
    files: List[pathlib.Path] = []
    root = dataset_dir.resolve()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in sorted(dirnames) if d not in _SKIP_DIRS and not d.startswith(".")]
        cur = pathlib.Path(dirpath)
        for fn in sorted(filenames):
            if fn.startswith(".") or fn == PASSPORT_FILENAME:
                continue
            p = cur / fn
            if ext_set is not None and p.suffix.lower() not in ext_set:
                continue
            files.append(p)
    files.sort(key=lambda p: p.relative_to(root).as_posix())
    return files


def compute_dir_manifest_hash(
    dataset_dir: str | pathlib.Path,
    extensions: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Compute deterministic split manifest SHA256 over sorted relative file paths."""
    root = pathlib.Path(dataset_dir).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Dataset directory not found: {root}")
    files = _list_dataset_files(root, extensions=extensions)
    h = hashlib.sha256()
    ext_counts: Dict[str, int] = {}
    for p in files:
        rel = p.relative_to(root).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\n")
        ext = p.suffix.lower() or "(none)"
        ext_counts[ext] = ext_counts.get(ext, 0) + 1
    return {
        "num_files": len(files),
        "extensions": dict(sorted(ext_counts.items())),
        "manifest_sha256": h.hexdigest(),
    }


def _compute_stats_snapshot(files: Sequence[pathlib.Path], modality: str, sample_stats_n: int) -> Dict[str, Any]:
    if sample_stats_n <= 0 or not files:
        return {}
    if importlib.util.find_spec("numpy") is None or importlib.util.find_spec("PIL") is None:
        return {}
    from ...registry import REGISTRY

    adapter = REGISTRY.get_modality(modality)
    n_pick = min(len(files), int(sample_stats_n))
    if n_pick == len(files):
        picked = list(files)
    else:
        step = (len(files) - 1) / float(max(n_pick - 1, 1))
        picked = [files[int(round(i * step))] for i in range(n_pick)]

    lumas: List[float] = []
    ch_lists: List[List[float]] = []
    zeros: List[float] = []
    sats: List[float] = []
    c2cs: List[float] = []
    sampled_ok = 0

    for p in picked:
        try:
            sample = adapter.load(p)
            st = adapter.stats(sample)
        except Exception:
            continue
        sampled_ok += 1
        ch = st.get("channel_means_rggb") or st.get("channel_means")
        if isinstance(ch, list) and ch:
            ch_lists.append([float(x) for x in ch])
            lumas.append(sum(float(x) for x in ch) / float(len(ch)))
        if "zero_ratio" in st:
            zeros.append(float(st["zero_ratio"]))
        if "sat_ratio" in st:
            sats.append(float(st["sat_ratio"]))
        if "corner_to_center_ratio" in st:
            c2cs.append(float(st["corner_to_center_ratio"]))

    if sampled_ok == 0:
        return {}
    snap: Dict[str, Any] = {"sampled_files": sampled_ok}
    if lumas:
        snap["mean_luma"] = round(sum(lumas) / len(lumas), 5)
    if ch_lists:
        dim = min(len(c) for c in ch_lists)
        snap["channel_means"] = [round(sum(c[i] for c in ch_lists) / len(ch_lists), 5) for i in range(dim)]
    if zeros:
        snap["zero_ratio"] = round(sum(zeros) / len(zeros), 5)
    if sats:
        snap["sat_ratio"] = round(sum(sats) / len(sats), 5)
    if c2cs:
        snap["corner_to_center_ratio"] = round(sum(c2cs) / len(c2cs), 4)
    return snap


def create_passport(
    dataset_dir: str | pathlib.Path,
    modality: str = "auto",
    name: Optional[str] = None,
    calibration: Optional[Dict[str, Any]] = None,
    source_description: str = "",
    extensions: Optional[Sequence[str]] = None,
    sample_stats_n: int = 16,
    write: bool = True,
    out_path: Optional[str | pathlib.Path] = None,
) -> DatasetPassport:
    """Create (and optionally persist) a `passport.json` for a dataset directory."""
    root = pathlib.Path(dataset_dir).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Dataset directory not found: {root}")

    files = _list_dataset_files(root, extensions=extensions)
    resolved_mod = modality.strip().lower()
    if resolved_mod == "auto":
        if files:
            from ...registry import REGISTRY

            resolved_mod = REGISTRY.detect_modality_for_path(files[0])
        else:
            resolved_mod = "rgb"

    split_info = compute_dir_manifest_hash(root, extensions=extensions)
    stats_snap = _compute_stats_snapshot(files, resolved_mod, sample_stats_n=sample_stats_n)

    passport = DatasetPassport(
        schema_version=SCHEMA_VERSION,
        dataset_name=name or root.name,
        modality=resolved_mod,
        created_at=_utc_now_iso(),
        git_commit=_try_git_commit(root),
        source_description=source_description,
        calibration=dict(calibration or {}),
        split=split_info,
        stats_snapshot=stats_snap,
    )
    if write:
        target = pathlib.Path(out_path).resolve() if out_path else (root / PASSPORT_FILENAME)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(passport.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return passport


def load_passport(path_or_dir: str | pathlib.Path) -> DatasetPassport:
    """Load `passport.json` from either a file path or a dataset directory."""
    p = pathlib.Path(path_or_dir).resolve()
    target = (p / PASSPORT_FILENAME) if p.is_dir() else p
    if not target.is_file():
        raise FileNotFoundError(f"Passport file not found: {target}")
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Invalid passport JSON in {target}: expected object")
    return DatasetPassport.from_dict(data)


def _compare_calibration(
    actual_mod: str,
    actual_cal: Dict[str, Any],
    ref_mod: Optional[str],
    ref_cal: Dict[str, Any],
    label: str,
) -> List[str]:
    errors: List[str] = []
    if ref_mod and actual_mod and actual_mod.lower() != ref_mod.lower():
        errors.append(f"modality mismatch vs {label}: actual={actual_mod} vs expected={ref_mod}")
    keys = sorted(set(_REQUIRED_CALIB_KEYS) | set(ref_cal.keys()))
    for k in keys:
        if k not in ref_cal or ref_cal[k] is None:
            continue
        if k not in actual_cal or actual_cal[k] is None:
            errors.append(f"calibration '{k}' missing (expected {ref_cal[k]!r} from {label})")
            continue
        av, rv = actual_cal[k], ref_cal[k]
        if isinstance(av, (int, float)) and isinstance(rv, (int, float)) and not isinstance(av, bool) and not isinstance(rv, bool):
            if abs(float(av) - float(rv)) > 1e-6:
                errors.append(f"calibration '{k}' mismatch vs {label}: actual={av} vs expected={rv}")
        elif str(av) != str(rv):
            errors.append(f"calibration '{k}' mismatch vs {label}: actual={av!r} vs expected={rv!r}")
    return errors


def verify_passport(
    dataset_dir: str | pathlib.Path,
    passport_path: Optional[str | pathlib.Path] = None,
    expected_calibration: Optional[Dict[str, Any]] = None,
    reference_passport: Optional[DatasetPassport | str | pathlib.Path] = None,
    exposure_drift_ratio: float = 1.8,
) -> Dict[str, Any]:
    """Verify split integrity, calibration contract, and exposure drift for a dataset directory."""
    root = pathlib.Path(dataset_dir).resolve()
    passport = load_passport(passport_path if passport_path else root)
    errors: List[str] = []
    warns: List[str] = []

    current_split = compute_dir_manifest_hash(root)
    expected_sha = passport.split.get("manifest_sha256")
    if expected_sha and current_split["manifest_sha256"] != expected_sha:
        errors.append(
            f"split manifest mismatch: current={current_split['manifest_sha256'][:12]} "
            f"({current_split['num_files']} files) vs passport={str(expected_sha)[:12]} "
            f"({passport.split.get('num_files')} files)"
        )

    if expected_calibration:
        errors.extend(
            _compare_calibration(passport.modality, passport.calibration, None, expected_calibration, "expected_calibration")
        )

    if reference_passport is not None:
        ref = reference_passport if isinstance(reference_passport, DatasetPassport) else load_passport(reference_passport)
        errors.extend(
            _compare_calibration(passport.modality, passport.calibration, ref.modality, ref.calibration, f"ref:{ref.dataset_name}")
        )
        cur_luma = passport.stats_snapshot.get("mean_luma")
        ref_luma = ref.stats_snapshot.get("mean_luma")
        if (
            isinstance(cur_luma, (int, float))
            and isinstance(ref_luma, (int, float))
            and cur_luma > 1e-6
            and ref_luma > 1e-6
        ):
            ratio = float(cur_luma) / float(ref_luma)
            thr = max(1.05, float(exposure_drift_ratio))
            if ratio >= thr or ratio <= (1.0 / thr):
                warns.append(
                    f"exposure/luma drift vs {ref.dataset_name}: ratio={ratio:.2f}x "
                    f"(current={cur_luma:.4f}, ref={ref_luma:.4f})"
                )

    return {
        "ok": len(errors) == 0,
        "dataset_dir": str(root),
        "dataset_name": passport.dataset_name,
        "manifest_sha256": passport.split.get("manifest_sha256", ""),
        "errors": errors,
        "warnings": warns,
        "passport": passport.to_dict(),
    }


def assert_passport_compatible(
    train_dir: str | pathlib.Path,
    test_dir: str | pathlib.Path,
    exposure_drift_ratio: float = 1.8,
) -> Dict[str, Any]:
    """Fail-fast guard for training/eval entrypoints comparing test dataset against train passport."""
    ref = load_passport(train_dir)
    res = verify_passport(test_dir, reference_passport=ref, exposure_drift_ratio=exposure_drift_ratio)
    for w in res["warnings"]:
        warnings.warn(f"vrk.passport warning: {w}", UserWarning, stacklevel=2)
    if not res["ok"]:
        raise ValueError("Dataset passport incompatibility detected:\n  - " + "\n  - ".join(res["errors"]))
    return res
