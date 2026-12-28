"""Task-agnostic dynamic anomaly & regression miner (`vrk qc`).

Ranks samples dynamically (never uses hardcoded bad-case filenames) and exports:
  - `qc_report.json` (structured aggregates + full per-sample metrics/diagnostics)
  - `qc_summary.md` (concise human-readable Markdown report with Worst-K / Top-Regressions)
  - `inspector/` (Worst-K-first zero-CDN WebP interactive inspector via `vrk.core.viz`)
"""
from __future__ import annotations

import dataclasses
import datetime
import json
import pathlib
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ...registry import REGISTRY

_SUPPORTED_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".npy", ".npz", ".dng", ".arw", ".cr2", ".nef", ".h5", ".hdf5"}
_SEV_WEIGHT = {"crit": 3.0, "warn": 1.0, "info": 0.2}


@dataclasses.dataclass
class SampleQCRecord:
    sample_id: str
    pred_path: str
    baseline_path: Optional[str] = None
    gt_path: Optional[str] = None
    metrics: Dict[str, float] = dataclasses.field(default_factory=dict)
    baseline_metrics: Dict[str, float] = dataclasses.field(default_factory=dict)
    deltas: Dict[str, float] = dataclasses.field(default_factory=dict)
    diagnostics: List[Dict[str, Any]] = dataclasses.field(default_factory=list)
    anomaly_score: float = 0.0
    regression_score: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return dataclasses.asdict(self)


def _list_samples(directory: pathlib.Path) -> Dict[str, Tuple[str, pathlib.Path]]:
    """Return mapping `stem -> (filename, path)` for files or video frame subdirs."""
    out: Dict[str, Tuple[str, pathlib.Path]] = {}
    for entry in sorted(directory.iterdir()):
        if entry.name.startswith("."):
            continue
        if entry.is_file() and entry.suffix.lower() in _SUPPORTED_EXTS:
            out.setdefault(entry.stem, (entry.name, entry))
        elif entry.is_dir():
            has_frames = any(f.is_file() and f.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"} for f in entry.iterdir())
            if has_frames:
                out.setdefault(entry.name, (entry.name, entry))
    return out


def _load_sample_data(path: pathlib.Path, modality: str = "auto", task_name: str = ""):
    mod = REGISTRY.detect_modality_for_path(path) if modality == "auto" else modality
    adapter = REGISTRY.get_modality(mod)
    sample = adapter.load(path)
    return sample, adapter


def _diagnostic_score(diags: Sequence[Any]) -> float:
    return round(sum(_SEV_WEIGHT.get(str(d.severity).lower(), 0.2) for d in diags), 4)


def _aggregate_metrics(records: Sequence[SampleQCRecord]) -> Dict[str, Dict[str, float]]:
    import math

    keys: List[str] = []
    seen = set()
    for r in records:
        for k in r.metrics:
            if k not in seen:
                seen.add(k)
                keys.append(k)
    agg: Dict[str, Dict[str, float]] = {}
    for k in keys:
        vals = sorted(float(r.metrics[k]) for r in records if k in r.metrics and math.isfinite(float(r.metrics[k])))
        if not vals:
            continue
        n = len(vals)
        p10_idx = max(0, min(n - 1, int(round(0.10 * (n - 1)))))
        mid = n // 2
        med = vals[mid] if n % 2 == 1 else 0.5 * (vals[mid - 1] + vals[mid])
        agg[k] = {
            "mean": round(sum(vals) / n, 4),
            "median": round(med, 4),
            "min": round(vals[0], 4),
            "p10": round(vals[p10_idx], 4),
            "max": round(vals[-1], 4),
        }
    return agg


def _render_summary_md(report: Dict[str, Any]) -> str:
    lines = [
        f"# Dynamic QC Report — `{report['task']}`",
        "",
        f"- **Generated**: {report['generated_at']}",
        f"- **Samples evaluated**: {report['num_samples']}",
        f"- **Candidate dir**: `{report['pred_dir']}`",
    ]
    if report.get("baseline_dir"):
        lines.append(f"- **Baseline dir**: `{report['baseline_dir']}`")
    if report.get("gt_dir"):
        lines.append(f"- **GT dir**: `{report['gt_dir']}`")
    if report.get("primary_metric"):
        lines.append(f"- **Primary metric**: `{report['primary_metric']}`")

    lines.extend(["", "## Aggregate Metrics", "", "| Metric | Mean | Median | P10 | Min | Max |", "| --- | ---: | ---: | ---: | ---: | ---: |"])
    for k, st in report["aggregate_metrics"].items():
        lines.append(f"| `{k}` | {st['mean']:.4f} | {st['median']:.4f} | {st['p10']:.4f} | {st['min']:.4f} | {st['max']:.4f} |")

    diag_counts = report.get("diagnostic_counts") or {}
    lines.extend(["", "## Diagnostic Frequencies", ""])
    if diag_counts:
        for code, cnt in sorted(diag_counts.items(), key=lambda kv: -kv[1]):
            lines.append(f"- `{code}`: {cnt} / {report['num_samples']} samples")
    else:
        lines.append("- _No diagnostic flags triggered._")

    def _tbl(title: str, items: Sequence[Dict[str, Any]], score_key: str) -> None:
        lines.extend(["", f"## {title}", ""])
        if not items:
            lines.append("- _(none)_")
            return
        pm = report.get("primary_metric")
        lines.append(f"| Sample | {score_key} | Primary ({pm or '-'}) | Δ vs Base | Diagnostics |")
        lines.append("| --- | ---: | ---: | ---: | --- |")
        for it in items:
            pv = it["metrics"].get(pm, "-") if pm else "-"
            dv = it["deltas"].get(pm, "-") if pm else "-"
            tags = ", ".join(f"{d['code']}({d['severity']})" for d in it["diagnostics"]) or "-"
            pv_s = f"{pv:.4f}" if isinstance(pv, (int, float)) else str(pv)
            dv_s = f"{dv:+.4f}" if isinstance(dv, (int, float)) else str(dv)
            lines.append(f"| `{it['sample_id']}` | {it[score_key]:.3f} | {pv_s} | {dv_s} | {tags} |")

    if report.get("baseline_dir"):
        _tbl(f"Top-{len(report['worst_regressions'])} Worst Regressions (Candidate vs Baseline)", report["worst_regressions"], "regression_score")
    _tbl(f"Top-{len(report['worst_samples'])} Worst Anomaly Samples", report["worst_samples"], "anomaly_score")
    return "\n".join(lines) + "\n"


def _build_qc_inspector(
    selected: Sequence[SampleQCRecord],
    task_name: str,
    modality: str,
    primary_metric: Optional[str],
    label_pred: str,
    label_baseline: str,
    out_dir: pathlib.Path,
    ev: float,
) -> Optional[pathlib.Path]:
    if not selected:
        return None
    from ..viz.overlays import make_abs_diff_heatmap, make_signed_residual
    from ..viz.web_inspector import InteractiveInspectorBuilder

    has_base = any(r.baseline_path for r in selected)
    has_gt = any(r.gt_path for r in selected)
    layers = []
    if has_gt:
        layers.append({"id": "gt", "label": "GT", "short": "GT", "hotkey": "1"})
    if has_base:
        layers.append({"id": "base", "label": label_baseline, "short": label_baseline, "hotkey": "2"})
    layers.append({"id": "pred", "label": label_pred, "short": label_pred, "hotkey": "3"})
    layers.append({"id": "diff", "label": "5× Residual" if (has_base or has_gt) else "Abs Diff", "short": "Resid", "hotkey": "4"})

    default_pair = ("base", "pred") if has_base else (("gt", "pred") if has_gt else ("pred", "diff"))
    metric_cols = [{"key": primary_metric, "label": primary_metric}] if primary_metric else []
    if any("delta_e" in r.metrics for r in selected):
        metric_cols.append({"key": "delta_e", "label": "ΔE↓"})
    elif any("flat_noise_std" in r.metrics for r in selected):
        metric_cols.append({"key": "flat_noise_std", "label": "Noise↓"})

    builder = InteractiveInspectorBuilder(
        title=f"VRK Dynamic QC · {task_name}",
        subtitle="按最差异常 / 最大退步自动置顶排序（零外网 CDN WebP）",
        badge=f"Top-{len(selected)}",
        layers=layers,
        default_layers=default_pair,
        metric_columns=metric_cols,
    )

    for rec in selected:
        p_sample, p_ad = _load_sample_data(pathlib.Path(rec.pred_path), modality=modality, task_name=task_name)
        p_rgb = p_ad.to_preview(p_sample, ev=ev)
        imgs: Dict[str, Any] = {"pred": p_rgb}
        ref_rgb = None
        if has_gt and rec.gt_path:
            g_sample, g_ad = _load_sample_data(pathlib.Path(rec.gt_path), modality=modality, task_name=task_name)
            g_rgb = g_ad.to_preview(g_sample, ev=ev)
            imgs["gt"] = g_rgb
            ref_rgb = g_rgb
        if has_base and rec.baseline_path:
            b_sample, b_ad = _load_sample_data(pathlib.Path(rec.baseline_path), modality=modality, task_name=task_name)
            b_rgb = b_ad.to_preview(b_sample, ev=ev)
            imgs["base"] = b_rgb
            if ref_rgb is None:
                ref_rgb = b_rgb
        if ref_rgb is not None:
            imgs["diff"] = make_signed_residual(p_rgb, ref_rgb, gain=5.0)
        else:
            imgs["diff"] = make_abs_diff_heatmap(p_rgb, p_rgb, base_rgb=p_rgb, scale_max=10.0)

        tag = ", ".join(d["code"] for d in rec.diagnostics[:2]) or "clean"
        takeaway = "; ".join(d["message"] for d in rec.diagnostics[:3]) or f"anomaly={rec.anomaly_score:.2f}"
        stats = [{"label": "Anomaly", "value": f"{rec.anomaly_score:.2f}"}]
        if rec.baseline_path:
            stats.append({"label": "Regress", "value": f"{rec.regression_score:+.3f}"})
        if primary_metric and primary_metric in rec.metrics:
            stats.append({"label": primary_metric, "value": f"{rec.metrics[primary_metric]:.3f}"})

        m_rows = []
        if has_base and rec.baseline_metrics:
            m_rows.append(
                {
                    "label": label_baseline,
                    "values": {c["key"]: f"{rec.baseline_metrics[c['key']]:.3f}" if c["key"] in rec.baseline_metrics else "-" for c in metric_cols},
                }
            )
        m_rows.append(
            {
                "label": label_pred,
                "highlight": True,
                "values": {c["key"]: f"{rec.metrics[c['key']]:.3f}" if c["key"] in rec.metrics else "-" for c in metric_cols},
            }
        )
        builder.add_scene(
            rec.sample_id,
            images=imgs,
            tag=tag,
            takeaway=takeaway,
            stats=stats,
            metrics_rows=m_rows if metric_cols else None,
        )

    outputs = builder.export_default(out_dir / "inspector")
    return outputs.get("index")


def run_qc(
    pred_dir: str | pathlib.Path,
    task: str = "denoising",
    baseline_dir: Optional[str | pathlib.Path] = None,
    gt_dir: Optional[str | pathlib.Path] = None,
    modality: str = "auto",
    primary_metric: Optional[str] = None,
    top_k: int = 8,
    out_dir: Optional[str | pathlib.Path] = None,
    ev: float = 0.0,
    build_html: bool = True,
    label_pred: str = "Candidate",
    label_baseline: str = "Baseline",
) -> Dict[str, Any]:
    """Run dynamic Worst-K / Top-Regression QC over a directory of outputs."""
    pred_root = pathlib.Path(pred_dir).resolve()
    if not pred_root.is_dir():
        raise FileNotFoundError(f"pred_dir not found: {pred_root}")
    base_root = pathlib.Path(baseline_dir).resolve() if baseline_dir else None
    gt_root = pathlib.Path(gt_dir).resolve() if gt_dir else None
    if base_root is not None and not base_root.is_dir():
        raise FileNotFoundError(f"baseline_dir not found: {base_root}")
    if gt_root is not None and not gt_root.is_dir():
        raise FileNotFoundError(f"gt_dir not found: {gt_root}")

    plugin = REGISTRY.get_task(task)
    pred_map = _list_samples(pred_root)
    base_map = _list_samples(base_root) if base_root else {}
    gt_map = _list_samples(gt_root) if gt_root else {}

    sample_ids = sorted(pred_map.keys())
    if base_root is not None:
        sample_ids = [sid for sid in sample_ids if sid in base_map]
    if gt_root is not None:
        sample_ids = [sid for sid in sample_ids if sid in gt_map]
    if not sample_ids:
        raise ValueError("No matching sample files found across the supplied directories.")

    records: List[SampleQCRecord] = []
    metric_dir_hib: Dict[str, bool] = {}
    chosen_pm: Optional[str] = primary_metric

    for sid in sample_ids:
        p_path = pred_map[sid][1]
        p_sample, p_ad = _load_sample_data(p_path, modality=modality, task_name=task)
        p_in = p_sample.data if task in ("video_restore", "raw_compress", "hdr") else p_ad.to_preview(p_sample, ev=ev)

        g_in = None
        g_path_str = None
        if gt_root is not None:
            gp = gt_map[sid][1]
            g_path_str = str(gp)
            g_sample, g_ad = _load_sample_data(gp, modality=modality, task_name=task)
            g_in = g_sample.data if task in ("video_restore", "raw_compress", "hdr") else g_ad.to_preview(g_sample, ev=ev)

        p_metrics_list = plugin.compute_metrics(p_in, g_in)
        p_metrics = {m.name: float(m.value) for m in p_metrics_list}
        for m in p_metrics_list:
            metric_dir_hib[m.name] = bool(m.higher_is_better)
        if chosen_pm is None and p_metrics_list:
            chosen_pm = p_metrics_list[0].name

        p_diags = plugin.diagnose(p_in, g_in)
        anom = _diagnostic_score(p_diags)

        b_metrics: Dict[str, float] = {}
        deltas: Dict[str, float] = {}
        reg_score = 0.0
        b_path_str = None
        if base_root is not None:
            bp = base_map[sid][1]
            b_path_str = str(bp)
            b_sample, b_ad = _load_sample_data(bp, modality=modality, task_name=task)
            b_in = b_sample.data if task in ("video_restore", "raw_compress", "hdr") else b_ad.to_preview(b_sample, ev=ev)
            b_metrics_list = plugin.compute_metrics(b_in, g_in)
            b_metrics = {m.name: float(m.value) for m in b_metrics_list}
            b_diags = plugin.diagnose(b_in, g_in)
            b_anom = _diagnostic_score(b_diags)
            for k, v in p_metrics.items():
                if k in b_metrics:
                    deltas[k] = round(v - b_metrics[k], 4)
            if chosen_pm and chosen_pm in deltas:
                hib = metric_dir_hib.get(chosen_pm, True)
                reg_score = round((-deltas[chosen_pm]) if hib else deltas[chosen_pm], 4)
            else:
                reg_score = round(anom - b_anom, 4)

        records.append(
            SampleQCRecord(
                sample_id=sid,
                pred_path=str(p_path),
                baseline_path=b_path_str,
                gt_path=g_path_str,
                metrics=p_metrics,
                baseline_metrics=b_metrics,
                deltas=deltas,
                diagnostics=[dataclasses.asdict(d) for d in p_diags],
                anomaly_score=anom,
                regression_score=reg_score,
            )
        )

    def _worst_sort_key(r: SampleQCRecord):
        pm_val = r.metrics.get(chosen_pm) if chosen_pm else None
        hib = metric_dir_hib.get(chosen_pm, True) if chosen_pm else True
        pm_bad = (-pm_val if hib else pm_val) if pm_val is not None else 0.0
        return (r.anomaly_score, pm_bad)

    k = max(1, int(top_k))
    worst_samples = sorted(records, key=_worst_sort_key, reverse=True)[:k]
    worst_regressions = sorted(records, key=lambda r: r.regression_score, reverse=True)[:k] if base_root else []
    best_improvements = sorted(records, key=lambda r: r.regression_score)[:k] if base_root else []

    diag_counts: Dict[str, int] = {}
    for r in records:
        seen_codes = {d["code"] for d in r.diagnostics}
        for c in seen_codes:
            diag_counts[c] = diag_counts.get(c, 0) + 1

    report: Dict[str, Any] = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "task": task,
        "modality": modality,
        "pred_dir": str(pred_root),
        "baseline_dir": str(base_root) if base_root else None,
        "gt_dir": str(gt_root) if gt_root else None,
        "primary_metric": chosen_pm,
        "num_samples": len(records),
        "aggregate_metrics": _aggregate_metrics(records),
        "diagnostic_counts": diag_counts,
        "worst_samples": [r.to_dict() for r in worst_samples],
        "worst_regressions": [r.to_dict() for r in worst_regressions],
        "best_improvements": [r.to_dict() for r in best_improvements],
        "samples": [r.to_dict() for r in records],
    }

    if out_dir is not None:
        dst = pathlib.Path(out_dir).resolve()
        dst.mkdir(parents=True, exist_ok=True)
        report_json = dst / "qc_report.json"
        summary_md = dst / "qc_summary.md"
        report_json.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        summary_md.write_text(_render_summary_md(report), encoding="utf-8")
        report["report_json"] = str(report_json)
        report["summary_md"] = str(summary_md)
        if build_html:
            chosen_recs = worst_regressions if base_root else worst_samples
            idx_path = _build_qc_inspector(
                chosen_recs,
                task_name=task,
                modality=modality,
                primary_metric=chosen_pm,
                label_pred=label_pred,
                label_baseline=label_baseline,
                out_dir=dst,
                ev=ev,
            )
            if idx_path is not None:
                report["inspector_index"] = str(idx_path)

    return report
