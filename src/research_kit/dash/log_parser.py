"""Fast, cached training log parser for BasicSR, generic key=val logs, and JSONL metrics."""
from __future__ import annotations

import hashlib
import json
import math
import pathlib
import re
import time
from typing import Any, Dict, List, Optional, Tuple

# BasicSR format example:
# 2026-12-28 11:33:38,206 INFO: [ESDNe..][epoch: 37, iter: 151,500, lr:(2.851e-05,)] [eta: 6:44:18, time (data): 0.467 (0.064)] l_pix_rgb: 1.0707e-02 ...
_BASICSR_LINE_RE = re.compile(
    r"^(?:(?P<ts>\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})(?:,\d+)?\s+[A-Z]+:\s+)?"
    r"\[[^\]]*\]\[epoch:\s*(?P<epoch>\d+),\s*iter:\s*(?P<iter>[\d,]+),\s*lr:\((?P<lr>[^)]+)\)\]\s*"
    r"\[eta:\s*(?P<eta>[^,\]]+),\s*time\s*\(data\):\s*(?P<iter_time>[0-9.eE+-]+)\s*\((?P<data_time>[0-9.eE+-]+)\)\]\s*"
    r"(?P<rest>.*)$"
)
_KV_COLON_RE = re.compile(r"([A-Za-z][A-Za-z0-9_./-]*):\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?|nan|NaN|NAN|inf|Inf|INF|-inf|-Inf|-INF)")
_KV_EQ_RE = re.compile(r"([A-Za-z][A-Za-z0-9_./-]*)=([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?|nan|NaN|NAN|inf|Inf|INF|-inf|-Inf|-INF)")
_FIRST_FLOAT_RE = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
_VAL_HEADER_RE = re.compile(r"Validation\s+([A-Za-z0-9_.-]+)")
_VAL_METRIC_RE = re.compile(r"#\s*([A-Za-z][A-Za-z0-9_./-]*):\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)")
_YAML_TOTAL_ITER_RE = re.compile(r"^\s*total_iter\s*:\s*(\d+)", re.MULTILINE)
_DIR_K_RE = re.compile(r"_(\d+)k(?:_|$)", re.IGNORECASE)
_FATAL_RE = re.compile(r"(Traceback \(most recent call last\)|RuntimeError:|CUDA out of memory|torch\.OutOfMemoryError|Killed\b|SIGKILL|Segmentation fault)")
_END_RE = re.compile(r"(End of training|Training finished|Finish training)")
_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})")

_CACHE_MAX = 128
_PARSE_CACHE: Dict[Tuple[str, int, int], Dict[str, Any]] = {}


def make_run_id(path: pathlib.Path | str) -> str:
    digest = hashlib.sha1(str(pathlib.Path(path).resolve()).encode("utf-8")).hexdigest()
    return digest[:12]


def _safe_float(raw: str) -> Optional[float]:
    low = raw.lower()
    if low == "nan":
        return math.nan
    if low in ("inf", "+inf"):
        return math.inf
    if low == "-inf":
        return -math.inf
    try:
        return float(raw)
    except ValueError:
        return None


def _is_bad_float(val: Any) -> bool:
    return isinstance(val, float) and (math.isnan(val) or math.isinf(val))


def _sanitize_scalar(val: Any) -> Any:
    if isinstance(val, float):
        if math.isnan(val):
            return "NaN"
        if math.isinf(val):
            return "Inf" if val > 0 else "-Inf"
        return val
    return val


def read_log_tail(log_path: pathlib.Path | str, n_lines: int = 80, max_bytes: int = 131072) -> List[str]:
    """Read last `n_lines` from a text file efficiently without loading the whole file."""
    path = pathlib.Path(log_path)
    if not path.is_file() or n_lines <= 0:
        return []
    with path.open("rb") as f:
        f.seek(0, 2)
        size = f.tell()
        offset = max(0, size - max_bytes)
        f.seek(offset)
        data = f.read().decode("utf-8", errors="replace")
    lines = data.splitlines()
    if offset > 0 and lines:
        lines = lines[1:]
    return lines[-n_lines:]


def infer_total_iter(exp_dir: pathlib.Path | str) -> Optional[int]:
    """Infer total_iter from sibling YAML config or experiment directory name suffix."""
    directory = pathlib.Path(exp_dir)
    if directory.is_file():
        directory = directory.parent
    for pattern in ("*.yml", "*.yaml"):
        for yml in sorted(directory.glob(pattern)):
            try:
                text = yml.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            m = _YAML_TOTAL_ITER_RE.search(text)
            if m:
                try:
                    return int(m.group(1))
                except ValueError:
                    pass
    m_dir = _DIR_K_RE.search(directory.name)
    if m_dir:
        return int(m_dir.group(1)) * 1000
    return None


def _parse_basicsr_line(line: str) -> Optional[Dict[str, Any]]:
    m = _BASICSR_LINE_RE.match(line.strip())
    if not m:
        return None
    lr_match = _FIRST_FLOAT_RE.search(m.group("lr"))
    lr_val = float(lr_match.group(0)) if lr_match else None
    metrics: Dict[str, float] = {}
    has_bad = False
    for km in _KV_COLON_RE.finditer(m.group("rest")):
        key, raw_val = km.group(1), km.group(2)
        val = _safe_float(raw_val)
        if val is not None:
            metrics[key] = val
            if _is_bad_float(val):
                has_bad = True
    return {
        "ts": m.group("ts"),
        "epoch": int(m.group("epoch")),
        "iter": int(m.group("iter").replace(",", "")),
        "lr": lr_val,
        "eta": m.group("eta").strip(),
        "iter_time": _safe_float(m.group("iter_time")),
        "data_time": _safe_float(m.group("data_time")),
        "metrics": metrics,
        "has_bad": has_bad,
    }


def _parse_generic_line(line: str) -> Optional[Dict[str, Any]]:
    stripped = line.strip()
    if not stripped:
        return None
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            return None
        if not isinstance(obj, dict):
            return None
        step = obj.get("iter", obj.get("step", obj.get("global_step")))
        if step is None:
            return None
        try:
            step_int = int(float(step))
        except (TypeError, ValueError):
            return None
        metrics: Dict[str, float] = {}
        has_bad = False
        for k, v in obj.items():
            if k in ("iter", "step", "global_step", "epoch", "ts", "timestamp", "eta", "lr", "iter_time", "data_time"):
                continue
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                fv = float(v)
                metrics[k] = fv
                if _is_bad_float(fv):
                    has_bad = True
            elif isinstance(v, str) and v.lower() in ("nan", "inf", "-inf"):
                fv = _safe_float(v)
                if fv is not None:
                    metrics[k] = fv
                    has_bad = True
        if not metrics:
            return None
        lr_val = obj.get("lr")
        return {
            "ts": str(obj.get("ts") or obj.get("timestamp") or ""),
            "epoch": int(obj["epoch"]) if isinstance(obj.get("epoch"), (int, float)) else None,
            "iter": step_int,
            "lr": float(lr_val) if isinstance(lr_val, (int, float)) else None,
            "eta": str(obj.get("eta")) if obj.get("eta") is not None else None,
            "iter_time": float(obj["iter_time"]) if isinstance(obj.get("iter_time"), (int, float)) else None,
            "data_time": float(obj["data_time"]) if isinstance(obj.get("data_time"), (int, float)) else None,
            "metrics": metrics,
            "has_bad": has_bad,
        }

    pairs = dict(_KV_EQ_RE.findall(stripped))
    if not pairs:
        return None
    step_raw = pairs.get("iter") or pairs.get("step") or pairs.get("global_step")
    if step_raw is None:
        return None
    step_f = _safe_float(step_raw)
    if step_f is None or _is_bad_float(step_f):
        return None
    metrics = {}
    has_bad = False
    for k, raw_v in pairs.items():
        if k in ("iter", "step", "global_step", "epoch", "lr", "time", "iter_time", "data_time"):
            continue
        fv = _safe_float(raw_v)
        if fv is not None:
            metrics[k] = fv
            if _is_bad_float(fv):
                has_bad = True
    if not metrics:
        return None
    ts_m = _TS_RE.match(stripped)
    lr_raw = pairs.get("lr")
    epoch_raw = pairs.get("epoch")
    return {
        "ts": ts_m.group(1) if ts_m else "",
        "epoch": int(float(epoch_raw)) if epoch_raw and not _is_bad_float(_safe_float(epoch_raw)) else None,
        "iter": int(step_f),
        "lr": _safe_float(lr_raw) if lr_raw else None,
        "eta": None,
        "iter_time": _safe_float(pairs["iter_time"]) if "iter_time" in pairs else None,
        "data_time": _safe_float(pairs["data_time"]) if "data_time" in pairs else None,
        "metrics": metrics,
        "has_bad": has_bad,
    }


def _parse_full_log_cached(log_path: pathlib.Path) -> Dict[str, Any]:
    st = log_path.stat()
    key = (str(log_path.resolve()), st.st_mtime_ns, st.st_size)
    if key in _PARSE_CACHE:
        return _PARSE_CACHE[key]

    steps: List[int] = []
    series: Dict[str, List[Optional[float]]] = {}
    val_points: Dict[str, List[Dict[str, Any]]] = {}
    metric_keys: List[str] = []
    metric_key_set = set()
    latest_record: Optional[Dict[str, Any]] = None
    log_format = "unknown"
    pending_val_name: Optional[str] = None
    pending_val_iter: Optional[int] = None
    any_end = False

    with log_path.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            rec = _parse_basicsr_line(line)
            if rec is not None:
                log_format = "basicsr"
                pending_val_name = None
            else:
                # Check validation metrics (BasicSR)
                vm_hdr = _VAL_HEADER_RE.search(line)
                if vm_hdr:
                    pending_val_name = vm_hdr.group(1)
                    pending_val_iter = latest_record["iter"] if latest_record else None
                    continue
                if pending_val_name:
                    vm = _VAL_METRIC_RE.search(line)
                    if vm and pending_val_iter is not None:
                        mkey = f"val/{pending_val_name}/{vm.group(1)}"
                        mval = _safe_float(vm.group(2))
                        if mval is not None:
                            val_points.setdefault(mkey, []).append({"iter": pending_val_iter, "value": mval})
                        continue
                if _END_RE.search(line):
                    any_end = True
                rec = _parse_generic_line(line)
                if rec is not None and log_format == "unknown":
                    log_format = "jsonl" if line.lstrip().startswith("{") else "kv"

            if rec is None:
                continue

            latest_record = rec
            idx = len(steps)
            steps.append(rec["iter"])
            if rec["lr"] is not None:
                if "lr" not in metric_key_set:
                    metric_key_set.add("lr")
                    metric_keys.append("lr")
                    series["lr"] = [None] * idx
                series["lr"].append(rec["lr"])
            if rec["iter_time"] is not None:
                if "time/iter_s" not in metric_key_set:
                    metric_key_set.add("time/iter_s")
                    metric_keys.append("time/iter_s")
                    series["time/iter_s"] = [None] * idx
                series["time/iter_s"].append(rec["iter_time"])
            for k, v in rec["metrics"].items():
                if k not in metric_key_set:
                    metric_key_set.add(k)
                    metric_keys.append(k)
                    series[k] = [None] * idx
                series[k].append(v)
            for k in metric_keys:
                if len(series[k]) < idx + 1:
                    series[k].append(None)

    tail_lines = read_log_tail(log_path, n_lines=40)
    tail_text = "\n".join(tail_lines)
    fatal_match = _FATAL_RE.search(tail_text)
    if _END_RE.search(tail_text):
        any_end = True

    parsed = {
        "log_format": log_format,
        "steps": steps,
        "series": series,
        "val_points": val_points,
        "metric_keys": metric_keys,
        "latest": latest_record,
        "ended": any_end,
        "fatal_error": fatal_match.group(0) if fatal_match else None,
        "mtime": st.st_mtime,
        "size_bytes": st.st_size,
    }
    if len(_PARSE_CACHE) >= _CACHE_MAX:
        # Evict oldest entry
        oldest_key = next(iter(_PARSE_CACHE))
        _PARSE_CACHE.pop(oldest_key, None)
    _PARSE_CACHE[key] = parsed
    return parsed


def _classify_status(
    parsed: Dict[str, Any],
    total_iter: Optional[int],
    now: Optional[float] = None,
) -> Tuple[str, Optional[str]]:
    now = time.time() if now is None else now
    age_s = max(0.0, now - float(parsed["mtime"]))
    latest = parsed["latest"]

    if latest and latest.get("has_bad"):
        return "error", "NaN/Inf detected in latest metrics"
    if parsed.get("fatal_error") and not parsed.get("ended"):
        return "error", str(parsed["fatal_error"])
    if parsed.get("ended"):
        return "completed", None
    if latest and total_iter and latest["iter"] >= total_iter:
        return "completed", None
    if age_s < 600:
        return "running", None
    if age_s < 3600 and latest is not None:
        return "stalled", f"No log update for {int(age_s // 60)} min"
    return "idle", None


def parse_log_summary(log_path: pathlib.Path | str, exp_dir: Optional[pathlib.Path | str] = None, now: Optional[float] = None) -> Dict[str, Any]:
    """Parse summary metadata for one experiment log file."""
    path = pathlib.Path(log_path).resolve()
    directory = pathlib.Path(exp_dir).resolve() if exp_dir else path.parent
    parsed = _parse_full_log_cached(path)
    total_iter = infer_total_iter(directory)
    status, status_reason = _classify_status(parsed, total_iter, now=now)
    latest = parsed["latest"]
    cur_iter = latest["iter"] if latest else None
    progress_pct = None
    if cur_iter is not None and total_iter and total_iter > 0:
        progress_pct = min(100.0, (cur_iter / total_iter) * 100.0)

    latest_metrics = {}
    if latest:
        for k, v in latest["metrics"].items():
            latest_metrics[k] = _sanitize_scalar(v)

    return {
        "id": make_run_id(path),
        "name": directory.name,
        "exp_dir": str(directory),
        "log_path": str(path),
        "log_name": path.name,
        "log_format": parsed["log_format"],
        "status": status,
        "status_reason": status_reason,
        "epoch": latest["epoch"] if latest else None,
        "iter": cur_iter,
        "total_iter": total_iter,
        "progress_pct": round(progress_pct, 2) if progress_pct is not None else None,
        "lr": _sanitize_scalar(latest["lr"]) if latest else None,
        "eta": latest["eta"] if latest else None,
        "iter_time": _sanitize_scalar(latest["iter_time"]) if latest else None,
        "data_time": _sanitize_scalar(latest["data_time"]) if latest else None,
        "last_ts": latest["ts"] if latest else None,
        "mtime": parsed["mtime"],
        "age_sec": round(max(0.0, (time.time() if now is None else now) - parsed["mtime"]), 1),
        "size_kb": round(parsed["size_bytes"] / 1024.0, 1),
        "num_points": len(parsed["steps"]),
        "metric_keys": parsed["metric_keys"] + sorted(parsed["val_points"].keys()),
        "latest_metrics": latest_metrics,
    }


def _downsample_indices(n: int, max_points: int) -> List[int]:
    if max_points <= 0 or n <= max_points:
        return list(range(n))
    if max_points == 1:
        return [n - 1]
    step = (n - 1) / float(max_points - 1)
    indices = [int(round(i * step)) for i in range(max_points - 1)]
    indices.append(n - 1)
    # Ensure strictly non-decreasing unique indices
    out: List[int] = []
    for idx in indices:
        if not out or idx > out[-1]:
            out.append(idx)
    if out[-1] != n - 1:
        out.append(n - 1)
    return out


def parse_run_metrics(log_path: pathlib.Path | str, max_points: int = 400) -> Dict[str, Any]:
    """Return uniformly downsampled metric time-series preserving first and last points."""
    path = pathlib.Path(log_path).resolve()
    parsed = _parse_full_log_cached(path)
    steps = parsed["steps"]
    idxs = _downsample_indices(len(steps), max_points)
    ds_steps = [steps[i] for i in idxs]
    ds_series: Dict[str, List[Any]] = {}
    for k, vals in parsed["series"].items():
        ds_series[k] = [_sanitize_scalar(vals[i]) for i in idxs]
    val_series: Dict[str, List[Dict[str, Any]]] = {}
    for k, pts in parsed["val_points"].items():
        val_series[k] = [{"iter": p["iter"], "value": _sanitize_scalar(p["value"])} for p in pts]
    return {
        "id": make_run_id(path),
        "log_path": str(path),
        "log_format": parsed["log_format"],
        "total_points": len(steps),
        "steps": ds_steps,
        "series": ds_series,
        "val_series": val_series,
        "metric_keys": parsed["metric_keys"] + sorted(val_series.keys()),
    }
