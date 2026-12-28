"""Safe, stdlib-only workbench action handlers & background jobs for `vrk dash`.

All filesystem inputs and outputs are strictly confined to `state.roots` via
`state.resolve_safe()`. Heavy/optional modules (`qc`, `passport`, `paper`, `repo_check`)
are lazy-imported inside individual action functions so bare Python stays clean.
"""
from __future__ import annotations

import pathlib
import re
import shlex
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote

from .collectors import _PRUNE_DIRS, invalidate_discovery_caches
from .workspace_ops import (
    classify_file_type,
    diff_experiment_configs,
    inspect_experiment,
    list_trash,
    mkdir_safe,
    move_items_safe,
    move_to_trash,
    preview_file_safe,
    purge_trash,
    rename_safe,
    restore_from_trash,
    slim_experiment,
    tmux_kill_session,
    tmux_send_interrupt,
)

_DEFAULT_OUTPUT_BASE = "outputs/vrk_workbench"


class JobManager:
    """Thread-safe in-memory background job runner (keeps latest 50 jobs)."""

    def __init__(self, max_keep: int = 50) -> None:
        self._lock = threading.Lock()
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._order: List[str] = []
        self._max_keep = max(5, int(max_keep))

    def submit(
        self,
        kind: str,
        label: str,
        fn: Callable[[], Dict[str, Any]],
        *,
        cli_cmd: str = "",
    ) -> Dict[str, Any]:
        job_id = uuid.uuid4().hex[:12]
        now = time.time()
        record: Dict[str, Any] = {
            "id": job_id,
            "kind": kind,
            "label": label,
            "status": "running",
            "created_at": now,
            "finished_at": None,
            "duration_sec": None,
            "result": None,
            "error": None,
            "cli_cmd": cli_cmd,
        }
        with self._lock:
            self._jobs[job_id] = record
            self._order.append(job_id)
            while len(self._order) > self._max_keep:
                old_id = self._order.pop(0)
                self._jobs.pop(old_id, None)

        def _runner() -> None:
            t0 = time.perf_counter()
            try:
                res = fn()
                with self._lock:
                    rec = self._jobs.get(job_id)
                    if rec is not None:
                        rec["status"] = "done"
                        rec["result"] = res
                        rec["finished_at"] = time.time()
                        rec["duration_sec"] = round(time.perf_counter() - t0, 3)
            except Exception as exc:  # pragma: no cover - surfaced to job caller
                with self._lock:
                    rec = self._jobs.get(job_id)
                    if rec is not None:
                        rec["status"] = "error"
                        rec["error"] = f"{type(exc).__name__}: {exc}"
                        rec["finished_at"] = time.time()
                        rec["duration_sec"] = round(time.perf_counter() - t0, 3)

        t = threading.Thread(target=_runner, name=f"vrk-job-{job_id}", daemon=True)
        t.start()
        return self._snapshot(record)

    def _snapshot(self, rec: Dict[str, Any]) -> Dict[str, Any]:
        return dict(rec)

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            rec = self._jobs.get(job_id)
            return self._snapshot(rec) if rec is not None else None

    def list_jobs(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [self._snapshot(self._jobs[jid]) for jid in reversed(self._order) if jid in self._jobs]


def _parse_root_idx(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _parse_kv_metrics(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        out: Dict[str, Any] = {}
        for k, v in raw.items():
            ks = str(k).strip()
            if not ks:
                continue
            try:
                out[ks] = float(v)
            except (TypeError, ValueError):
                out[ks] = v
        return out
    out = {}
    for item in re.split(r"[\s,;]+", str(raw or "").strip()):
        if not item or "=" not in item:
            continue
        k, v = item.split("=", 1)
        k = k.strip()
        if not k:
            continue
        try:
            out[k] = float(v)
        except ValueError:
            out[k] = v
    return out


def _slugify(name: str, fallback: str = "output") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name or "").strip()).strip("_")
    return cleaned[:64] if cleaned else fallback


def resolve_safe_output(state: Any, root_idx: int, rel_path: str) -> Tuple[Optional[pathlib.Path], str]:
    """Resolve an output path inside `state.roots[root_idx]` (may not exist yet)."""
    raw = str(rel_path or "").strip()
    if not raw:
        return None, "output path is required"
    return state.resolve_safe(root_idx, raw)


def path_to_file_url(state: Any, path: Optional[pathlib.Path]) -> Optional[str]:
    """Convert a resolved path inside any configured root into a `/files/{i}/...` URL."""
    if path is None:
        return None
    try:
        resolved = path.resolve()
    except OSError:
        return None
    for idx, root in enumerate(state.roots):
        try:
            rel = resolved.relative_to(root).as_posix()
            return f"/files/{idx}/{quote(rel, safe='/')}"
        except ValueError:
            continue
    return None


def browse_directory(
    state: Any,
    root_idx: int,
    rel_path: str = "",
    kind: str = "all",
    exts: Optional[Sequence[str]] = None,
    file_type: Optional[str] = None,
    max_entries: int = 300,
) -> Tuple[int, Dict[str, Any]]:
    """List directory contents strictly inside `state.roots[root_idx]`."""
    target, err = state.resolve_safe(root_idx, rel_path)
    if target is None:
        return 403, {"error": err}
    if not target.exists():
        return 404, {"error": "path not found"}
    if not target.is_dir():
        return 400, {"error": "path is not a directory"}

    root = state.roots[root_idx]
    cur_rel = target.relative_to(root).as_posix()
    if cur_rel == ".":
        cur_rel = ""
    parent_rel = ""
    if cur_rel:
        parent_rel = str(pathlib.PurePosixPath(cur_rel).parent)
        if parent_rel == ".":
            parent_rel = ""

    ext_set = {("." + e.lower().lstrip(".")) for e in exts if e.strip()} if exts else set()
    want_type = str(file_type or "").strip().lower()
    dirs: List[Dict[str, Any]] = []
    files: List[Dict[str, Any]] = []

    try:
        children = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    except OSError as exc:
        return 500, {"error": f"cannot list directory: {exc}"}

    for child in children:
        name = child.name
        if name.startswith(".") or name in _PRUNE_DIRS:
            continue
        try:
            is_dir = child.is_dir()
            st = child.stat()
        except OSError:
            continue
        child_rel = child.relative_to(root).as_posix()
        ftype = classify_file_type(child, is_dir)
        if want_type and want_type != "all" and ftype != want_type:
            continue
        meta = state.meta.get(child) if hasattr(state, "meta") else {}
        if is_dir:
            dirs.append({
                "name": name, "rel_path": child_rel, "is_dir": True,
                "file_type": ftype, "size_kb": None, "mtime": st.st_mtime, "meta": meta,
            })
        elif kind != "dir":
            if ext_set and child.suffix.lower() not in ext_set:
                continue
            files.append({
                "name": name, "rel_path": child_rel, "is_dir": False,
                "file_type": ftype, "size_kb": round(st.st_size / 1024.0, 1), "mtime": st.st_mtime, "meta": meta,
            })

    combined = dirs + files
    truncated = len(combined) > max_entries
    entries = combined[:max_entries]
    return 200, {
        "root_idx": root_idx,
        "root": str(root),
        "rel_path": cur_rel,
        "parent_path": parent_rel,
        "entries": entries,
        "count": len(combined),
        "truncated": truncated,
    }


def _resolve_req_path(state: Any, root_idx: int, rel_path: str, label: str) -> Tuple[Optional[pathlib.Path], Optional[Tuple[int, Dict[str, Any]]]]:
    if not str(rel_path or "").strip():
        return None, (400, {"error": f"{label} is required"})
    target, err = state.resolve_safe(root_idx, rel_path)
    if target is None:
        return None, (403, {"error": f"{label}: {err}"})
    return target, None


def action_qc(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    pred_root = _parse_root_idx(body.get("pred_root_idx"), 0)
    pred_dir, err = _resolve_req_path(state, pred_root, body.get("pred_dir", ""), "pred_dir")
    if err:
        return err
    assert pred_dir is not None
    if not pred_dir.is_dir():
        return 404, {"error": "pred_dir not found"}

    baseline_dir: Optional[pathlib.Path] = None
    if str(body.get("baseline_dir") or "").strip():
        b_root = _parse_root_idx(body.get("baseline_root_idx"), pred_root)
        baseline_dir, err = _resolve_req_path(state, b_root, body["baseline_dir"], "baseline_dir")
        if err:
            return err
        assert baseline_dir is not None
        if not baseline_dir.is_dir():
            return 404, {"error": "baseline_dir not found"}

    gt_dir: Optional[pathlib.Path] = None
    if str(body.get("gt_dir") or "").strip():
        g_root = _parse_root_idx(body.get("gt_root_idx"), pred_root)
        gt_dir, err = _resolve_req_path(state, g_root, body["gt_dir"], "gt_dir")
        if err:
            return err
        assert gt_dir is not None
        if not gt_dir.is_dir():
            return 404, {"error": "gt_dir not found"}

    task = str(body.get("task") or "denoising").strip() or "denoising"
    modality = str(body.get("modality") or "auto").strip() or "auto"
    top_k = max(1, min(int(body.get("top_k") or 8), 50))
    ev = max(-6.0, min(6.0, float(body.get("ev") or 0.0)))
    label_pred = str(body.get("label_pred") or "Candidate").strip() or "Candidate"
    label_base = str(body.get("label_baseline") or "Baseline").strip() or "Baseline"
    build_html = bool(body.get("build_html", True))

    out_root = _parse_root_idx(body.get("out_root_idx"), pred_root)
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime())
    out_rel = str(body.get("out_dir") or "").strip() or f"{_DEFAULT_OUTPUT_BASE}/qc_{_slugify(task)}_{stamp}"
    out_dir, out_err = resolve_safe_output(state, out_root, out_rel)
    if out_dir is None:
        return 403, {"error": f"out_dir: {out_err}"}

    cmd_parts = ["vrk", "qc", shlex.quote(str(pred_dir)), "--task", shlex.quote(task), "--top-k", str(top_k), "-o", shlex.quote(str(out_dir))]
    if baseline_dir is not None:
        cmd_parts += ["--baseline", shlex.quote(str(baseline_dir))]
    if gt_dir is not None:
        cmd_parts += ["--gt", shlex.quote(str(gt_dir))]
    if modality != "auto":
        cmd_parts += ["--modality", shlex.quote(modality)]
    if abs(ev) > 1e-6:
        cmd_parts += ["--ev", f"{ev:.1f}"]
    cli_cmd = " ".join(cmd_parts)

    def _run() -> Dict[str, Any]:
        from ..qc import run_qc

        report = run_qc(
            pred_dir=pred_dir,
            task=task,
            baseline_dir=baseline_dir,
            gt_dir=gt_dir,
            modality=modality,
            top_k=top_k,
            out_dir=out_dir,
            ev=ev,
            build_html=build_html,
            label_pred=label_pred,
            label_baseline=label_base,
        )
        out_data = dict(report)
        if report.get("inspector_index"):
            out_data["inspector_url"] = path_to_file_url(state, pathlib.Path(report["inspector_index"]))
        if report.get("summary_md"):
            out_data["summary_url"] = path_to_file_url(state, pathlib.Path(report["summary_md"]))
        if report.get("report_json"):
            out_data["report_url"] = path_to_file_url(state, pathlib.Path(report["report_json"]))
        out_data["out_rel_dir"] = out_rel
        return out_data

    job = state.jobs.submit("qc", f"QC ({task}): {pred_dir.name}", _run, cli_cmd=cli_cmd)
    return 202, {"job": job, "cli_cmd": cli_cmd}


def action_passport_create(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    root_idx = _parse_root_idx(body.get("root_idx"), 0)
    ds_dir, err = _resolve_req_path(state, root_idx, body.get("dataset_dir", ""), "dataset_dir")
    if err:
        return err
    assert ds_dir is not None
    if not ds_dir.is_dir():
        return 404, {"error": "dataset_dir not found"}

    modality = str(body.get("modality") or "auto").strip() or "auto"
    name = str(body.get("name") or "").strip() or None
    source = str(body.get("source") or "").strip()
    sample_n = max(1, min(int(body.get("sample_n") or 16), 32))
    cal: Dict[str, Any] = {}
    if str(body.get("bayer") or "").strip():
        cal["bayer_pattern"] = str(body["bayer"]).strip().upper()
    lsc_mode = str(body.get("lsc") or "unset").strip().lower()
    if lsc_mode in ("true", "applied", "yes", "1"):
        cal["lsc_applied"] = True
    elif lsc_mode in ("false", "no", "0", "none"):
        cal["lsc_applied"] = False
    if body.get("black_level") not in (None, ""):
        cal["black_level"] = float(body["black_level"])
    if body.get("white_level") not in (None, ""):
        cal["white_level"] = float(body["white_level"])

    from ..passport import create_passport

    pp = create_passport(
        ds_dir,
        modality=modality,
        name=name,
        calibration=cal,
        source_description=source,
        sample_stats_n=sample_n,
        write=True,
    )
    pp_path = ds_dir / "passport.json"
    cmd = ["vrk", "passport", "create", shlex.quote(str(ds_dir)), "--modality", shlex.quote(modality)]
    if cal.get("bayer_pattern"):
        cmd += ["--bayer", cal["bayer_pattern"]]
    if cal.get("lsc_applied") is True:
        cmd.append("--lsc-applied")
    elif cal.get("lsc_applied") is False:
        cmd.append("--no-lsc")
    if "black_level" in cal:
        cmd += ["--black-level", str(cal["black_level"])]
    if "white_level" in cal:
        cmd += ["--white-level", str(cal["white_level"])]
    return 200, {
        "passport": pp.to_dict(),
        "passport_path": str(pp_path),
        "passport_url": path_to_file_url(state, pp_path),
        "cli_cmd": " ".join(cmd),
    }


def action_passport_verify(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    root_idx = _parse_root_idx(body.get("root_idx"), 0)
    ds_dir, err = _resolve_req_path(state, root_idx, body.get("dataset_dir", ""), "dataset_dir")
    if err:
        return err
    assert ds_dir is not None
    if not ds_dir.is_dir():
        return 404, {"error": "dataset_dir not found"}

    ref_path: Optional[pathlib.Path] = None
    if str(body.get("ref_passport") or "").strip():
        r_root = _parse_root_idx(body.get("ref_root_idx"), root_idx)
        ref_path, err = _resolve_req_path(state, r_root, body["ref_passport"], "ref_passport")
        if err:
            return err
        assert ref_path is not None
        if not ref_path.is_file():
            return 404, {"error": "ref_passport not found"}

    drift = max(1.05, float(body.get("exposure_drift") or 1.8))
    from ..passport import verify_passport

    res = verify_passport(ds_dir, reference_passport=ref_path, exposure_drift_ratio=drift)
    cmd = ["vrk", "passport", "verify", shlex.quote(str(ds_dir))]
    if ref_path is not None:
        cmd += ["--ref", shlex.quote(str(ref_path))]
    return 200, {"result": res, "cli_cmd": " ".join(cmd)}


def action_ledger_load(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    root_idx = _parse_root_idx(body.get("root_idx"), 0)
    rel_path = str(body.get("ledger_path") or f"{_DEFAULT_OUTPUT_BASE}/ledger.jsonl").strip()
    target, err = resolve_safe_output(state, root_idx, rel_path)
    if target is None:
        return 403, {"error": err}
    task = str(body.get("task") or "").strip() or None
    paper_ref = str(body.get("paper_ref") or "").strip() or None
    sort_by = str(body.get("sort_by") or "").strip() or None

    cmd = ["vrk", "ledger", "list", shlex.quote(str(target))]
    if task:
        cmd += ["--task", shlex.quote(task)]
    if paper_ref:
        cmd += ["--paper-ref", shlex.quote(paper_ref)]

    if not target.is_file():
        return 200, {"exists": False, "ledger_path": rel_path, "records": [], "markdown": "_Ledger file does not exist yet. Add a record to create it._\n", "cli_cmd": " ".join(cmd)}

    from ..passport import export_markdown_table, query_records

    recs = query_records(target, task=task, paper_ref=paper_ref, sort_by=sort_by)
    md = export_markdown_table(recs)
    return 200, {
        "exists": True,
        "ledger_path": rel_path,
        "records": [r.to_dict() for r in recs],
        "markdown": md,
        "cli_cmd": " ".join(cmd),
    }


def action_ledger_add(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    root_idx = _parse_root_idx(body.get("root_idx"), 0)
    rel_path = str(body.get("ledger_path") or f"{_DEFAULT_OUTPUT_BASE}/ledger.jsonl").strip()
    target, err = resolve_safe_output(state, root_idx, rel_path)
    if target is None:
        return 403, {"error": err}
    name = str(body.get("name") or "").strip()
    if not name:
        return 400, {"error": "name is required"}

    metrics = _parse_kv_metrics(body.get("metrics"))
    from ..passport import ExperimentRecord, append_record, export_markdown_table, query_records

    rec = ExperimentRecord.new(
        name=name,
        task=str(body.get("task") or "").strip(),
        project=str(body.get("project") or "").strip(),
        modality=str(body.get("modality") or "").strip(),
        checkpoint=str(body.get("checkpoint") or "").strip(),
        dataset_passport_sha=str(body.get("passport_sha") or "").strip(),
        paper_ref=str(body.get("paper_ref") or "").strip(),
        command=str(body.get("command") or "").strip(),
        metrics=metrics,
        notes=str(body.get("notes") or "").strip(),
    )
    append_record(target, rec)
    recs = query_records(target)
    cmd = ["vrk", "ledger", "add", shlex.quote(str(target)), "--name", shlex.quote(name)]
    if rec.task:
        cmd += ["--task", shlex.quote(rec.task)]
    if rec.paper_ref:
        cmd += ["--paper-ref", shlex.quote(rec.paper_ref)]
    if metrics:
        cmd += ["--metric"] + [f"{k}={v}" for k, v in metrics.items()]
    return 200, {
        "added": rec.to_dict(),
        "records": [r.to_dict() for r in recs],
        "markdown": export_markdown_table(recs),
        "cli_cmd": " ".join(cmd),
    }


def action_paper_texlint(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    root_idx = _parse_root_idx(body.get("root_idx"), 0)
    target, err = _resolve_req_path(state, root_idx, body.get("target", ""), "target")
    if err:
        return err
    assert target is not None
    if not target.exists():
        return 404, {"error": "target not found"}
    max_pages = int(body["max_pages"]) if body.get("max_pages") not in (None, "") else None
    long_sent = max(15, int(body.get("long_sentence_words") or 45))

    from ..paper import lint_tex, render_tex_lint_md

    report = lint_tex(target, max_pages=max_pages, long_sentence_words=long_sent)
    md = render_tex_lint_md(report)
    cmd = ["vrk", "paper", "texlint", shlex.quote(str(target))]
    if max_pages is not None:
        cmd += ["--max-pages", str(max_pages)]
    return 200, {"report": report, "markdown": md, "cli_cmd": " ".join(cmd)}


def action_paper_figlint(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    root_idx = _parse_root_idx(body.get("root_idx"), 0)
    target, err = _resolve_req_path(state, root_idx, body.get("target", ""), "target")
    if err:
        return err
    assert target is not None
    if not target.is_file():
        return 404, {"error": "figure file not found"}

    tex_dir: Optional[pathlib.Path] = None
    if str(body.get("tex_dir") or "").strip():
        t_root = _parse_root_idx(body.get("tex_root_idx"), root_idx)
        tex_dir, err = _resolve_req_path(state, t_root, body["tex_dir"], "tex_dir")
        if err:
            return err

    min_font_pt = float(body.get("min_font_pt") or 7.0)
    max_ws = float(body.get("max_whitespace") or 0.48)

    from ..paper import lint_figure

    report = lint_figure(target, tex_dir=tex_dir, min_font_pt=min_font_pt, max_whitespace_ratio=max_ws)
    cmd = ["vrk", "paper", "figlint", shlex.quote(str(target)), "--min-font-pt", f"{min_font_pt:g}"]
    if tex_dir is not None:
        cmd += ["--tex-dir", shlex.quote(str(tex_dir))]
    return 200, {
        "report": report,
        "preview_url": path_to_file_url(state, target),
        "cli_cmd": " ".join(cmd),
    }


def action_paper_slides(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    root_idx = _parse_root_idx(body.get("root_idx"), 0)
    title = str(body.get("title") or "VRK Slide Deck").strip() or "VRK Slide Deck"
    embed_images = bool(body.get("embed_images", False))
    md_text = body.get("markdown_text")
    md_path: Optional[pathlib.Path] = None
    base_dir: Optional[pathlib.Path] = state.roots[root_idx] if 0 <= root_idx < len(state.roots) else None

    if str(body.get("markdown_path") or "").strip():
        md_path, err = _resolve_req_path(state, root_idx, body["markdown_path"], "markdown_path")
        if err:
            return err
        assert md_path is not None
        if not md_path.is_file():
            return 404, {"error": "markdown_path not found"}
        if not str(md_text or "").strip():
            md_text = md_path.read_text(encoding="utf-8", errors="ignore")
        base_dir = md_path.parent

    if not str(md_text or "").strip():
        return 400, {"error": "markdown_text or markdown_path is required"}

    out_rel = str(body.get("out_path") or "").strip() or f"{_DEFAULT_OUTPUT_BASE}/slides/{_slugify(title, 'deck')}.html"
    out_path, out_err = resolve_safe_output(state, root_idx, out_rel)
    if out_path is None:
        return 403, {"error": f"out_path: {out_err}"}

    from ..paper import build_slide_deck, parse_markdown_slides

    slides = parse_markdown_slides(str(md_text))
    built = build_slide_deck(slides, out_path, title=title, base_dir=base_dir, embed_images=embed_images)
    src_label = shlex.quote(str(md_path)) if md_path is not None else "talk.md"
    cmd = ["vrk", "paper", "slides", src_label, "-o", shlex.quote(str(built)), "--title", shlex.quote(title)]
    if embed_images:
        cmd.append("--embed-images")
    return 200, {
        "out_rel_path": out_rel,
        "preview_url": path_to_file_url(state, built),
        "slide_count": len(slides),
        "cli_cmd": " ".join(cmd),
    }


def action_paper_bench_compare(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    items = body.get("items") or []
    if not isinstance(items, list) or not items:
        return 400, {"error": "items list is required"}
    resolved_paths: List[pathlib.Path] = []
    for item in items:
        if isinstance(item, dict):
            r_idx = _parse_root_idx(item.get("root_idx"), 0)
            rel = str(item.get("path") or "").strip()
        else:
            r_idx = _parse_root_idx(body.get("root_idx"), 0)
            rel = str(item or "").strip()
        if not rel:
            continue
        p, err = state.resolve_safe(r_idx, rel)
        if p is None:
            return 403, {"error": err}
        if not p.exists():
            return 404, {"error": f"path not found: {rel}"}
        resolved_paths.append(p)
    if not resolved_paths:
        return 400, {"error": "no valid paths provided"}

    metric_keys = body.get("metrics") or None
    from ..paper import compare_bench_cards, load_bench_cards

    cards = load_bench_cards(resolved_paths)
    md = compare_bench_cards(cards, metric_keys=metric_keys)
    cmd = "vrk paper bench compare " + " ".join(shlex.quote(str(p)) for p in resolved_paths)
    return 200, {"cards": [c.to_dict() for c in cards], "markdown": md, "cli_cmd": cmd}


def action_check_repo(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    root_idx = _parse_root_idx(body.get("root_idx"), 0)
    rel_path = str(body.get("path") or "").strip()
    target, err = state.resolve_safe(root_idx, rel_path)
    if target is None:
        return 403, {"error": err}
    if not target.is_dir():
        return 404, {"error": "directory not found"}
    max_mb = max(0.5, float(body.get("max_mb") or 5.0))

    from ..repo_check import scan_repo

    report = scan_repo(target, max_file_mb=max_mb)
    cli_cmd = f"vrk check-repo {shlex.quote(str(target))} --max-mb {max_mb:g}"
    return 200, {"report": report, "cli_cmd": cli_cmd}


def action_meta_update(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    root_idx = _parse_root_idx(body.get("root_idx"), 0)
    target, err = _resolve_req_path(state, root_idx, body.get("rel_path", body.get("path", "")), "path")
    if err:
        return err
    assert target is not None
    patch: Dict[str, Any] = {}
    for k in ("alias", "notes", "tags", "starred", "category"):
        if k in body:
            patch[k] = body[k]
    entry = state.meta.update(target, patch)
    return 200, {"meta": entry, "all_tags": state.meta.all_tags(), "meta_path": str(state.meta.path)}


def action_fs_mkdir(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    root_idx = _parse_root_idx(body.get("root_idx"), 0)
    return mkdir_safe(state, root_idx, str(body.get("parent_path") or ""), str(body.get("name") or ""))


def action_fs_rename(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    root_idx = _parse_root_idx(body.get("root_idx"), 0)
    return rename_safe(state, root_idx, str(body.get("rel_path") or body.get("path") or ""), str(body.get("new_name") or ""))


def action_fs_move(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    items = body.get("items") or []
    dst_root_idx = _parse_root_idx(body.get("dst_root_idx"), 0)
    dst_rel_dir = str(body.get("dst_dir") or "")
    return move_items_safe(state, items, dst_root_idx, dst_rel_dir)


def action_fs_preview(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    root_idx = _parse_root_idx(body.get("root_idx"), 0)
    return preview_file_safe(state, root_idx, str(body.get("rel_path") or body.get("path") or ""))


def action_trash_move(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    # Support single path or batch `items`
    items = body.get("items")
    if isinstance(items, list) and items:
        trashed = []
        errors = []
        for raw in items:
            r_idx = _parse_root_idx(raw.get("root_idx"), 0)
            rel = str(raw.get("rel_path") or raw.get("path") or "")
            code, payload = move_to_trash(state, r_idx, rel)
            if code == 200:
                trashed.append(payload["item"])
            else:
                errors.append({"path": rel, "error": payload.get("error", f"HTTP {code}")})
        from .workspace_ops import count_trash_items

        return 200, {"items": trashed, "errors": errors, "trashed_count": len(trashed), "trash_count": count_trash_items(state)}
    root_idx = _parse_root_idx(body.get("root_idx"), 0)
    return move_to_trash(state, root_idx, str(body.get("rel_path") or body.get("path") or ""))


def action_trash_list(state: Any, _body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    return list_trash(state)


def action_trash_restore(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    root_idx = _parse_root_idx(body.get("root_idx"), 0)
    return restore_from_trash(state, root_idx, str(body.get("id") or ""))


def action_trash_purge(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    root_idx = _parse_root_idx(body["root_idx"], 0) if body.get("root_idx") not in (None, "") else None
    trash_id = str(body.get("id") or "").strip() or None
    confirm = bool(body.get("confirm", False))
    return purge_trash(state, root_idx=root_idx, trash_id=trash_id, confirm=confirm)


def action_exp_detail(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    root_idx = _parse_root_idx(body.get("root_idx"), 0)
    return inspect_experiment(state, root_idx, str(body.get("rel_dir") or ""))


def action_exp_diff(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    return diff_experiment_configs(
        state,
        _parse_root_idx(body.get("root_a"), 0),
        str(body.get("dir_a") or ""),
        _parse_root_idx(body.get("root_b"), 0),
        str(body.get("dir_b") or ""),
    )


def action_exp_slim(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    return slim_experiment(
        state,
        _parse_root_idx(body.get("root_idx"), 0),
        str(body.get("rel_dir") or ""),
        dry_run=bool(body.get("dry_run", True)),
        keep_latest=bool(body.get("keep_latest", True)),
        keep_best=bool(body.get("keep_best", True)),
        prune_training_states=bool(body.get("prune_training_states", True)),
    )


def action_viz_export_ab(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    root_a = _parse_root_idx(body.get("root_a"), 0)
    root_b = _parse_root_idx(body.get("root_b"), root_a)
    dir_a, err = _resolve_req_path(state, root_a, body.get("dir_a", ""), "dir_a")
    if err:
        return err
    dir_b, err = _resolve_req_path(state, root_b, body.get("dir_b", ""), "dir_b")
    if err:
        return err
    assert dir_a is not None and dir_b is not None
    if not dir_a.is_dir() or not dir_b.is_dir():
        return 404, {"error": "dir_a or dir_b not found"}

    label_a = str(body.get("label_a") or dir_a.name).strip() or "A"
    label_b = str(body.get("label_b") or dir_b.name).strip() or "B"
    title = str(body.get("title") or f"{label_a} vs {label_b}").strip() or "A/B Inspector"
    ev = max(-6.0, min(6.0, float(body.get("ev") or 0.0)))
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime())
    out_rel = str(body.get("out_dir") or "").strip() or f"{_DEFAULT_OUTPUT_BASE}/ab_{_slugify(label_a)}_{_slugify(label_b)}_{stamp}"
    out_dir, out_err = resolve_safe_output(state, root_a, out_rel)
    if out_dir is None:
        return 403, {"error": f"out_dir: {out_err}"}

    cli_cmd = (
        f"vrk viz ab {shlex.quote(str(dir_a))} {shlex.quote(str(dir_b))} "
        f"-o {shlex.quote(str(out_dir))} --label-a {shlex.quote(label_a)} --label-b {shlex.quote(label_b)}"
    )

    def _run() -> Dict[str, Any]:
        from ..viz.web_inspector import build_quick_ab_inspector

        exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".npy", ".npz", ".dng", ".h5", ".hdf5"}
        files_a = sorted(f for f in dir_a.iterdir() if f.is_file() and f.suffix.lower() in exts)
        map_b = {f.name: f for f in dir_b.iterdir() if f.is_file() and f.suffix.lower() in exts}
        map_b_stem: Dict[str, pathlib.Path] = {}
        for f in map_b.values():
            map_b_stem.setdefault(f.stem, f)
        pairs = {}
        for fa in files_a:
            fb = map_b.get(fa.name) or map_b_stem.get(fa.stem)
            if fb is not None:
                pairs[fa.stem] = (fa, fb)
        if not pairs:
            raise ValueError("No matching filenames/stems found between dir_a and dir_b")
        res = build_quick_ab_inspector(out_dir, pairs=pairs, label_a=label_a, label_b=label_b, title=title, ev=ev)
        idx_path = pathlib.Path(res["index"]) if isinstance(res, dict) else pathlib.Path(res)
        invalidate_discovery_caches()
        return {
            "count": len(pairs),
            "out_rel_dir": out_rel,
            "inspector_index": str(idx_path),
            "inspector_url": path_to_file_url(state, idx_path),
        }

    job = state.jobs.submit("viz_export", f"Export A/B: {label_a} vs {label_b}", _run, cli_cmd=cli_cmd)
    return 202, {"job": job, "cli_cmd": cli_cmd}


def action_tmux_interrupt(_state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    return tmux_send_interrupt(str(body.get("session") or ""), str(body.get("confirm") or ""))


def action_tmux_kill(_state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    return tmux_kill_session(str(body.get("session") or ""), str(body.get("confirm") or ""))


def action_notify_save(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    try:
        cfg = state.notifier.update_config(body)
        return 200, {"config": cfg}
    except (TypeError, ValueError) as exc:
        return 400, {"error": str(exc)}


def action_notify_test(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    host = getattr(state, "hostname", "server")
    title = str(body.get("title") or f"测试告警 · {host}").strip()
    msg = str(body.get("message") or f"这是一条来自 **Lab532-VisionResearchKit** (`{host}`) 的测试通知。\n\n- 时间: `{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime())}`").strip()
    res = state.notifier.send(title, msg, event_type="test", force=True)
    return (200 if res.get("ok") else 502), {"result": res, "config": state.notifier.get_public_config()}


def action_queue_add(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    return state.queue.add_job(state, body)


def action_queue_cancel(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    return state.queue.cancel_job(str(body.get("id") or ""))


def action_queue_remove(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    return state.queue.remove_job(str(body.get("id") or ""))


def action_queue_move(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    return state.queue.move_job(str(body.get("id") or ""), str(body.get("direction") or "up"))


def action_queue_pause(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    paused = bool(body.get("paused", False))
    return 200, {"state": state.queue.set_paused(paused)}


def action_lq_save(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    root_idx = _parse_root_idx(body.get("root_idx"), 0)
    rel_dir = str(body.get("rel_dir") or "").strip()
    target, err = state.resolve_safe(root_idx, rel_dir)
    if target is None:
        return 403, {"error": err}
    if not target.is_dir():
        return 404, {"error": "LQ directory not found"}
    label = str(body.get("label") or target.name or "LQ").strip()
    dataset_hint = str(body.get("dataset_hint") or "").strip()
    ref_id = str(body.get("id") or "").strip() or None
    refs = state.meta.save_lq_ref(
        label=label,
        root_idx=root_idx,
        rel_dir=rel_dir.strip("/"),
        dataset_hint=dataset_hint,
        ref_id=ref_id,
    )
    return 200, {"lq_refs": refs}


def action_lq_delete(state: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    ref_id = str(body.get("id") or "").strip()
    if not ref_id:
        return 400, {"error": "id is required"}
    refs = state.meta.delete_lq_ref(ref_id)
    return 200, {"lq_refs": refs}


ACTION_ROUTES: Dict[str, Callable[[Any, Dict[str, Any]], Tuple[int, Dict[str, Any]]]] = {
    "/api/actions/qc": action_qc,
    "/api/actions/passport/create": action_passport_create,
    "/api/actions/passport/verify": action_passport_verify,
    "/api/actions/ledger/load": action_ledger_load,
    "/api/actions/ledger/add": action_ledger_add,
    "/api/actions/paper/texlint": action_paper_texlint,
    "/api/actions/paper/figlint": action_paper_figlint,
    "/api/actions/paper/slides": action_paper_slides,
    "/api/actions/paper/bench_compare": action_paper_bench_compare,
    "/api/actions/check_repo": action_check_repo,
    "/api/actions/meta/update": action_meta_update,
    "/api/actions/fs/mkdir": action_fs_mkdir,
    "/api/actions/fs/rename": action_fs_rename,
    "/api/actions/fs/move": action_fs_move,
    "/api/actions/fs/preview": action_fs_preview,
    "/api/actions/trash/move": action_trash_move,
    "/api/actions/trash/list": action_trash_list,
    "/api/actions/trash/restore": action_trash_restore,
    "/api/actions/trash/purge": action_trash_purge,
    "/api/actions/exp/detail": action_exp_detail,
    "/api/actions/exp/diff": action_exp_diff,
    "/api/actions/exp/slim": action_exp_slim,
    "/api/actions/viz/export_ab": action_viz_export_ab,
    "/api/actions/tmux/interrupt": action_tmux_interrupt,
    "/api/actions/tmux/kill": action_tmux_kill,
    "/api/actions/notify/save": action_notify_save,
    "/api/actions/notify/test": action_notify_test,
    "/api/actions/queue/add": action_queue_add,
    "/api/actions/queue/cancel": action_queue_cancel,
    "/api/actions/queue/remove": action_queue_remove,
    "/api/actions/queue/move": action_queue_move,
    "/api/actions/queue/pause": action_queue_pause,
    "/api/actions/lq/save": action_lq_save,
    "/api/actions/lq/delete": action_lq_delete,
}
