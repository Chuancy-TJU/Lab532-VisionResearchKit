"""Unified command-line interface for Lab532-VisionResearchKit (`vrk`)."""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import Any, Dict, Optional, Sequence, Tuple

from . import __version__
from .config import DEFAULT_CONFIG_PATH, KitConfig, load_config, save_config
from .registry import REGISTRY, check_optional_deps

ROADMAP = [
    ("dash", "DONE", "Unified dashboard + visual workbench (QC, passport, ledger, paper, hw, debate, check-repo, GPU debounce)"),
    ("viz", "DONE", "Zero-cv2 / zero-CDN interactive inspector (Slider, Blink, Multi-Grid, Probe, PNG export)"),
    ("modalities", "DONE", "Unified adapters for RGB/HDR, RAW (+minimal ISP), Event, and Video"),
    ("tasks", "DONE", "6 built-in plugins: denoising, super_res, demoire, hdr, raw_compress, video_restore"),
    ("qc", "DONE", "Task-agnostic dynamic anomaly & regression miner (Top-K worst / most regressed)"),
    ("passport", "DONE", "Dataset lineage passport (BLC/LSC/Bayer/stats/split hash) & release packer"),
    ("ledger", "DONE", "Append-only experiment ledger (`ledger.jsonl`) & Markdown table exporter"),
    ("new", "DONE", "AI-native scaffolder for custom tasks, modalities, and project_state.yaml"),
    ("check-repo", "DONE", "Sharing-hygiene scanner (personal paths, hardcoded IPs, secrets, large files)"),
    ("paper", "DONE", "tex_lint + JSON table verifier, paperfig SVG/Draw.io + lint, slide_kit, bench_card"),
    ("hw", "DONE", "Model Params/MACs/latency & FPGA/edge operator friendliness profiler"),
    ("debate", "DONE", "Assumption-ledger 2-round circuit breaker & paradigm-break brief"),
]


def _apply_overrides(cfg: KitConfig, args: argparse.Namespace) -> KitConfig:
    if getattr(args, "roots", None):
        cfg.roots = list(args.roots)
    if getattr(args, "host", None):
        cfg.host = args.host
    if getattr(args, "port", None) is not None:
        cfg.port = int(args.port)
    return cfg


def _parse_kv_pairs(raw_items: Optional[Sequence[str]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for item in raw_items or ():
        if "=" not in item:
            raise ValueError(f"Expected key=value, got '{item}'")
        k, v = item.split("=", 1)
        k = k.strip()
        try:
            out[k] = float(v)
        except ValueError:
            out[k] = v
    return out


def _cmd_status(args: argparse.Namespace) -> int:
    from .core.dash.collectors import build_alerts, collect_disks, collect_gpus, collect_tmux, discover_experiments

    cfg = _apply_overrides(load_config(args.config), args)
    roots = cfg.normalized_roots()
    disks = collect_disks(cfg.disk_paths, cfg.disk_warn_gb, cfg.disk_crit_gb, cfg.disk_warn_pct, cfg.disk_crit_pct)
    gpus = collect_gpus()
    tmux = collect_tmux()
    experiments = discover_experiments(roots, max_depth=cfg.max_scan_depth)
    alerts = build_alerts(disks, gpus, experiments)
    payload = {"roots": roots, "alerts": alerts, "disks": disks, "gpus": gpus, "tmux": tmux, "experiments": experiments}
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    print(f"=== Lab532-VisionResearchKit v{__version__} status ===")
    print("Roots: " + ", ".join(roots))
    if alerts:
        print("\n[ALERTS]")
        for a in alerts:
            print(f"  [{a['level'].upper()}] {a['source']}: {a['message']}")
    print("\n[DISKS]")
    for d in disks:
        labels = ",".join(d.get("labels", [d["path"]]))
        print(f"  [{d['level'].upper():4s}] {labels:18s} free={d['free_gb']:7.1f} GB / {d['total_gb']:7.1f} GB ({d['used_pct']:.1f}% used)")
    print("\n[GPUS]")
    if not gpus.get("available"):
        print(f"  (unavailable: {gpus.get('error', 'unknown')})")
    else:
        for g in gpus["gpus"]:
            hung = " [HUNG?]" if g.get("idle_with_vram") else ""
            temp = f"{g['temp_c']}C" if g.get("temp_c") is not None else "N/A"
            print(f"  GPU {g['index']}: {g['name']} | util={g['util_pct']}% | vram={g['mem_used_mib']}/{g['mem_total_mib']} MiB | {temp} | procs={len(g.get('processes', []))}{hung}")
    print("\n[TMUX]")
    if not tmux.get("available"):
        print(f"  (unavailable: {tmux.get('error', 'unknown')})")
    elif not tmux["sessions"]:
        print("  (no active sessions)")
    else:
        for s in tmux["sessions"]:
            print(f"  {s['name']} ({s['windows']} win, {'attached' if s['attached'] else 'detached'})")
    print(f"\n[EXPERIMENTS] ({len(experiments)} unique found)")
    for exp in experiments[:12]:
        cur = f"{exp['iter']:,}" if exp.get("iter") is not None else "?"
        tot = f"{exp['total_iter']:,}" if exp.get("total_iter") is not None else "?"
        pct = f" ({exp['progress_pct']:.1f}%)" if exp.get("progress_pct") is not None else ""
        eta = exp.get("eta") or "-"
        latest = list((exp.get("latest_metrics") or {}).items())[:2]
        mstr = (" | " + " ".join(f"{k}={v:.4g}" if isinstance(v, (int, float)) else f"{k}={v}" for k, v in latest)) if latest else ""
        print(f"  [{exp['status'].upper():9s}] {exp['name']} | {cur}/{tot}{pct} | eta={eta}{mstr}")
    if len(experiments) > 12:
        print(f"  ... and {len(experiments) - 12} more (use `vrk dash` to browse all)")
    return 0


def _cmd_dash(args: argparse.Namespace) -> int:
    from .core.dash.server import serve

    serve(_apply_overrides(load_config(args.config), args))
    return 0


def _cmd_config(args: argparse.Namespace) -> int:
    if args.config_action == "show":
        print(json.dumps(load_config(args.config).to_dict(), indent=2, ensure_ascii=False))
        return 0
    cfg = load_config(args.config) if (args.config and pathlib.Path(args.config).is_file()) else KitConfig()
    cfg = _apply_overrides(cfg, args)
    saved = save_config(cfg, args.config or DEFAULT_CONFIG_PATH)
    print(f"Saved config to {saved}")
    print(json.dumps(cfg.to_dict(), indent=2, ensure_ascii=False))
    return 0


def _cmd_plugins(_args: argparse.Namespace) -> int:
    print(f"Lab532-VisionResearchKit v{__version__} plugins & optional deps\n")
    print("[MODALITIES]")
    for m in REGISTRY.list_modalities():
        print(f"  - {m['name']:10s} {','.join(m['extensions']):34s} {m['description']}")
    print("\n[TASKS]")
    for t in REGISTRY.list_tasks():
        print(f"  - {t['name']:15s} [{','.join(t['modalities'])}] {t['description']}")
    print("\n[OPTIONAL DEPENDENCIES]")
    for dep in check_optional_deps():
        tag = "OK     " if dep["available"] else "MISSING"
        print(f"  [{tag}] {dep['module']:12s} (extra: [{dep['extra']}]) — {dep['purpose']}")
    return 0


def _cmd_preview(args: argparse.Namespace) -> int:
    p = pathlib.Path(args.path)
    if not p.exists():
        print(f"Error: path not found: {p}", file=sys.stderr)
        return 1
    mod_name = REGISTRY.detect_modality_for_path(p) if args.modality == "auto" else args.modality
    adapter = REGISTRY.get_modality(mod_name)
    load_kw = {"bayer_pattern": args.bayer} if (mod_name == "raw" and args.bayer) else {}
    sample = adapter.load(p, **load_kw)
    print(json.dumps(adapter.stats(sample), indent=2, ensure_ascii=False))
    if not args.stats_only and args.output:
        from .core.viz.grids import save_png

        rgb = adapter.to_preview(sample, ev=args.ev, bayer_pattern=args.bayer or None)
        out = save_png(rgb, args.output)
        print(f"Saved preview to {out}")
    return 0


def _cmd_viz_ab(args: argparse.Namespace) -> int:
    from .core.viz.web_inspector import build_quick_ab_inspector

    dir_a, dir_b = pathlib.Path(args.dir_a), pathlib.Path(args.dir_b)
    if not dir_a.is_dir() or not dir_b.is_dir():
        print("Error: both dir_a and dir_b must be existing directories.", file=sys.stderr)
        return 1
    exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".npy", ".npz", ".dng", ".h5", ".hdf5"}
    files_a = sorted(f for f in dir_a.iterdir() if f.is_file() and f.suffix.lower() in exts)
    map_b: Dict[str, pathlib.Path] = {f.name: f for f in dir_b.iterdir() if f.is_file() and f.suffix.lower() in exts}
    map_b_stem: Dict[str, pathlib.Path] = {}
    for f in map_b.values():
        map_b_stem.setdefault(f.stem, f)
    pairs: Dict[str, Tuple[pathlib.Path, pathlib.Path]] = {}
    for fa in files_a:
        fb = map_b.get(fa.name) or map_b_stem.get(fa.stem)
        if fb is not None:
            pairs[fa.stem] = (fa, fb)
    if not pairs:
        print("Error: no matching filenames/stems found between directories.", file=sys.stderr)
        return 1
    res = build_quick_ab_inspector(args.output, pairs=pairs, label_a=args.label_a, label_b=args.label_b, title=args.title, ev=args.ev)
    print(f"Exported {len(pairs)} paired scenes to: {res['index'] if isinstance(res, dict) else res}")
    return 0


def _cmd_qc(args: argparse.Namespace) -> int:
    from .core.qc import run_qc

    report = run_qc(
        pred_dir=args.pred_dir,
        task=args.task,
        baseline_dir=args.baseline,
        gt_dir=args.gt,
        modality=args.modality,
        primary_metric=args.primary_metric,
        top_k=args.top_k,
        out_dir=args.output,
        ev=args.ev,
        build_html=not args.no_html,
        label_pred=args.label_pred,
        label_baseline=args.label_baseline,
    )
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    print(f"=== VRK Dynamic QC ({report['task']}, n={report['num_samples']}) ===")
    for k, st in report["aggregate_metrics"].items():
        print(f"  {k:22s} mean={st['mean']:.4f} median={st['median']:.4f} p10={st['p10']:.4f}")
    if report["diagnostic_counts"]:
        print("Diagnostics:", ", ".join(f"{k}={v}" for k, v in sorted(report["diagnostic_counts"].items())))
    top_list = report["worst_regressions"] if report.get("baseline_dir") else report["worst_samples"]
    label = "Top Worst Regressions" if report.get("baseline_dir") else "Top Worst Anomalies"
    print(f"\n[{label}]")
    for r in top_list:
        tags = ",".join(d["code"] for d in r["diagnostics"]) or "-"
        print(f"  - {r['sample_id']:24s} anom={r['anomaly_score']:.2f} reg={r['regression_score']:+.3f} [{tags}]")
    if report.get("summary_md"):
        print(f"\nSummary: {report['summary_md']}")
    if report.get("inspector_index"):
        print(f"Inspector: {report['inspector_index']}")
    return 0


def _cmd_passport(args: argparse.Namespace) -> int:
    from .core.passport import compute_file_sha256, create_passport, pack_release, verify_passport

    if args.passport_cmd == "create":
        cal: Dict[str, Any] = {}
        if args.bayer:
            cal["bayer_pattern"] = args.bayer.upper()
        if args.lsc_applied:
            cal["lsc_applied"] = True
        elif args.no_lsc:
            cal["lsc_applied"] = False
        if args.lsc_table:
            cal["lsc_table_sha256"] = compute_file_sha256(args.lsc_table)
        if args.black_level is not None:
            cal["black_level"] = args.black_level
        if args.white_level is not None:
            cal["white_level"] = args.white_level
        pp = create_passport(
            args.dataset_dir,
            modality=args.modality,
            name=args.name,
            calibration=cal,
            source_description=args.source,
            sample_stats_n=args.sample_n,
            write=True,
            out_path=args.output,
        )
        print(json.dumps(pp.to_dict(), indent=2, ensure_ascii=False))
        return 0

    if args.passport_cmd == "verify":
        res = verify_passport(
            args.dataset_dir,
            passport_path=args.passport,
            reference_passport=args.ref,
            exposure_drift_ratio=args.exposure_drift,
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"[{'PASS' if res['ok'] else 'FAIL'}] {res['dataset_name']} (sha={res['manifest_sha256'][:12]})")
            for err in res["errors"]:
                print(f"  [ERROR] {err}")
            for w in res["warnings"]:
                print(f"  [WARN ] {w}")
        return 0 if res["ok"] else 1

    if args.passport_cmd == "pack":
        info = pack_release(
            args.project_dir,
            args.output,
            include=args.include,
            checkpoints=args.checkpoints,
            run_hygiene_check=not args.skip_hygiene,
        )
        print(json.dumps(info, indent=2, ensure_ascii=False))
        return 0
    return 1


def _cmd_ledger(args: argparse.Namespace) -> int:
    from .core.passport import ExperimentRecord, append_record, export_markdown_table, query_records

    if args.ledger_cmd == "add":
        rec = ExperimentRecord.new(
            name=args.name,
            task=args.task or "",
            project=args.project or "",
            modality=args.modality or "",
            checkpoint=args.checkpoint or "",
            dataset_passport_sha=args.passport_sha or "",
            paper_ref=args.paper_ref or "",
            command=args.command_str or "",
            metrics=_parse_kv_pairs(args.metric),
            notes=args.notes or "",
        )
        append_record(args.ledger_path, rec)
        print(json.dumps(rec.to_dict(), indent=2, ensure_ascii=False))
        return 0

    records = query_records(args.ledger_path, task=args.task, paper_ref=args.paper_ref, sort_by=args.sort_by)
    if args.ledger_cmd == "list":
        if args.json:
            print(json.dumps([r.to_dict() for r in records], indent=2, ensure_ascii=False))
        else:
            print(export_markdown_table(records))
        return 0

    if args.ledger_cmd == "export":
        md = export_markdown_table(records)
        if args.output:
            out = pathlib.Path(args.output)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(md, encoding="utf-8")
            print(f"Exported {len(records)} record(s) to {out}")
        else:
            print(md)
        return 0
    return 1


def _cmd_new(args: argparse.Namespace) -> int:
    from .scaffold import scaffold_modality, scaffold_state, scaffold_task

    if args.kind == "state":
        print(f"Created project state template: {scaffold_state(args.dest)}")
        return 0
    if not args.name:
        print(f"Error: name is required for `vrk new {args.kind}`", file=sys.stderr)
        return 1
    res = scaffold_task(args.name, args.dest) if args.kind == "task" else scaffold_modality(args.name, args.dest)
    print(f"Created {args.kind} plugin: {res['plugin']}")
    print(f"Created unit test:      {res['test']}")
    return 0


def _cmd_check_repo(args: argparse.Namespace) -> int:
    from .core.repo_check import scan_repo

    report = scan_repo(args.path, max_file_mb=args.max_mb)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"[{'PASS' if report['ok'] else 'FAIL'}] Scanned {report['files_scanned']} files under {report['root']} (errors={report['errors']}, warnings={report['warnings']})")
        for f in report["findings"]:
            loc = f"{f['file']}:{f['line']}" if f["line"] else str(f["file"])
            print(f"  [{str(f['severity']).upper():5s}] {f['kind']:15s} {loc} — {f['detail']}")
    return 0 if report["ok"] else 1


def _cmd_paper(args: argparse.Namespace) -> int:
    from .core.paper import (
        BenchCard,
        build_slide_deck,
        compare_bench_cards,
        lint_figure,
        lint_tex,
        load_bench_cards,
        render_tex_lint_md,
        save_bench_card,
    )

    if args.paper_cmd == "texlint":
        report = lint_tex(args.target, max_pages=args.max_pages, long_sentence_words=args.long_sentence)
        if args.json:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            print(render_tex_lint_md(report))
        if args.output:
            out = pathlib.Path(args.output)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(
                json.dumps(report, indent=2, ensure_ascii=False) if args.json else render_tex_lint_md(report),
                encoding="utf-8",
            )
        return 0 if report["ok"] else 1

    if args.paper_cmd == "figlint":
        report = lint_figure(
            args.target,
            tex_dir=args.tex_dir,
            min_font_pt=args.min_font_pt,
            max_whitespace_ratio=args.max_whitespace,
        )
        if args.json:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            status = "PASS" if report["ok"] else "FAIL"
            print(
                f"[{status}] {report['path']} ({report['kind']}, {report['width']}x{report['height']}, "
                f"whitespace={report['whitespace_ratio']:.2f}, errors={report['errors']}, warnings={report['warnings']})"
            )
            for f in report["findings"]:
                print(f"  [{f['severity'].upper():5s}] {f['code']}: {f['message']}")
        return 0 if report["ok"] else 1

    if args.paper_cmd == "slides":
        src = pathlib.Path(args.markdown_path)
        if not src.is_file():
            raise FileNotFoundError(f"Slide markdown not found: {src}")
        out = build_slide_deck(
            src.read_text(encoding="utf-8"),
            args.output,
            title=args.title,
            base_dir=src.parent,
            embed_images=args.embed_images,
        )
        print(f"Built slide deck: {out}")
        return 0

    if args.paper_cmd == "bench":
        if args.bench_cmd == "add":
            card = BenchCard(
                name=args.name,
                task=args.task or "",
                params_m=args.params_m,
                macs_g=args.macs_g,
                latency_ms=args.latency_ms,
                fps=args.fps,
                peak_vram_mb=args.peak_vram_mb,
                device=args.device or "",
                precision=args.precision or "",
                input_shape=[int(x) for x in args.input_shape] if args.input_shape else [],
                metrics={k: float(v) for k, v in _parse_kv_pairs(args.metric).items() if isinstance(v, (int, float))},
                notes=args.notes or "",
            )
            out = save_bench_card(card, args.output)
            print(f"Saved benchmark card to {out}")
            return 0
        if args.bench_cmd == "compare":
            cards = load_bench_cards(args.paths)
            md = compare_bench_cards(cards, metric_keys=args.metrics)
            if args.output:
                out = pathlib.Path(args.output)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(md, encoding="utf-8")
                print(f"Exported benchmark comparison ({len(cards)} cards) to {out}")
            else:
                print(md)
            return 0
    return 1


def _cmd_hw(args: argparse.Namespace) -> int:
    from .core.hw import audit_operator_list, format_hw_report_md, profile_torch_model

    if args.hw_cmd == "audit-ops":
        report = audit_operator_list(args.ops)
        if args.json:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            print(format_hw_report_md(report))
        return 0

    if args.hw_cmd == "profile":
        import importlib

        if ":" not in args.factory:
            raise ValueError("Expected module:callable format for --factory (e.g. mypkg.models:build_net)")
        mod_name, attr_name = args.factory.split(":", 1)
        mod = importlib.import_module(mod_name)
        factory = getattr(mod, attr_name)
        model = factory() if callable(factory) else factory
        report = profile_torch_model(
            model,
            input_shape=tuple(int(x) for x in args.input_shape),
            device=args.device,
            warmup=args.warmup,
            runs=args.runs,
            dtype=args.dtype,
        )
        if args.json:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            print(format_hw_report_md(report))
        return 0
    return 1


def _cmd_debate(args: argparse.Namespace) -> int:
    from .core.debate import init_debate, load_debate, record_round, render_decision_brief, save_debate

    if args.debate_cmd == "init":
        sess = init_debate(
            args.topic,
            assumptions=args.assumption,
            max_rounds=args.max_rounds,
            out_path=args.output,
        )
        print(f"Initialized debate session: {args.output} (max_rounds={sess.max_rounds}, assumptions={len(sess.assumptions)})")
        return 0

    if args.debate_cmd == "add-round":
        sess = load_debate(args.session_path)
        rnd = record_round(
            sess,
            role=args.role,
            position=args.position,
            objections=args.objection,
            new_hypotheses=args.hypothesis,
            suggested_experiment=args.experiment or "",
        )
        save_debate(sess, args.session_path)
        status = f"TRIPPED ({sess.breaker_reason})" if sess.circuit_breaker_tripped else "OPEN"
        print(f"Recorded round {rnd.round_num}/{sess.max_rounds} — breaker: {status}")
        return 0

    if args.debate_cmd == "brief":
        sess = load_debate(args.session_path)
        md = render_decision_brief(sess)
        if args.output:
            out = pathlib.Path(args.output)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(md, encoding="utf-8")
            print(f"Wrote decision brief to {out}")
        else:
            print(md)
        return 0
    return 1


def _cmd_roadmap(_args: argparse.Namespace) -> int:
    print(f"Lab532-VisionResearchKit v{__version__} roadmap:\n")
    for mod, state, desc in ROADMAP:
        print(f"  [{state}] {mod:12s} — {desc}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vrk", description="Lab532-VisionResearchKit CLI.")
    parser.add_argument("--version", action="version", version=f"Lab532-VisionResearchKit {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_dash = sub.add_parser("dash", help="Launch unified local web dashboard")
    p_dash.add_argument("--roots", nargs="+")
    p_dash.add_argument("--host", default=None)
    p_dash.add_argument("--port", type=int, default=None)
    p_dash.add_argument("--config", default=None)
    p_dash.set_defaults(func=_cmd_dash)

    p_status = sub.add_parser("status", help="Show CLI summary of disks, GPUs, tmux, and runs")
    p_status.add_argument("--roots", nargs="+")
    p_status.add_argument("--config", default=None)
    p_status.add_argument("--json", action="store_true")
    p_status.set_defaults(func=_cmd_status)

    p_cfg = sub.add_parser("config", help="Show or initialize user config")
    p_cfg.add_argument("config_action", choices=["show", "init"])
    p_cfg.add_argument("--roots", nargs="+")
    p_cfg.add_argument("--host", default=None)
    p_cfg.add_argument("--port", type=int, default=None)
    p_cfg.add_argument("--config", default=None)
    p_cfg.set_defaults(func=_cmd_config)

    p_plg = sub.add_parser("plugins", help="List registered modalities, tasks, and optional dependencies")
    p_plg.set_defaults(func=_cmd_plugins)

    p_prev = sub.add_parser("preview", help="Inspect stats & render preview PNG for any RGB/RAW/Event/Video input")
    p_prev.add_argument("path")
    p_prev.add_argument("-o", "--output", default=None)
    p_prev.add_argument("--modality", default="auto", choices=["auto", "rgb", "raw", "event", "video"])
    p_prev.add_argument("--ev", type=float, default=0.0)
    p_prev.add_argument("--bayer", default=None)
    p_prev.add_argument("--stats-only", action="store_true")
    p_prev.set_defaults(func=_cmd_preview)

    p_viz = sub.add_parser("viz", help="Interactive visualization builders")
    viz_sub = p_viz.add_subparsers(dest="viz_cmd", required=True)
    p_ab = viz_sub.add_parser("ab", help="Build offline A/B inspector from two directories")
    p_ab.add_argument("dir_a")
    p_ab.add_argument("dir_b")
    p_ab.add_argument("-o", "--output", required=True)
    p_ab.add_argument("--label-a", default="A")
    p_ab.add_argument("--label-b", default="B")
    p_ab.add_argument("--title", default="A/B Interactive Inspector")
    p_ab.add_argument("--ev", type=float, default=0.0)
    p_ab.set_defaults(func=_cmd_viz_ab)

    p_qc = sub.add_parser("qc", help="Dynamic Worst-K / Top-Regression quality audit")
    p_qc.add_argument("pred_dir")
    p_qc.add_argument("--task", default="denoising")
    p_qc.add_argument("--baseline", default=None)
    p_qc.add_argument("--gt", default=None)
    p_qc.add_argument("--modality", default="auto")
    p_qc.add_argument("--primary-metric", default=None)
    p_qc.add_argument("--top-k", type=int, default=8)
    p_qc.add_argument("-o", "--output", default=None)
    p_qc.add_argument("--ev", type=float, default=0.0)
    p_qc.add_argument("--no-html", action="store_true")
    p_qc.add_argument("--label-pred", default="Candidate")
    p_qc.add_argument("--label-baseline", default="Baseline")
    p_qc.add_argument("--json", action="store_true")
    p_qc.set_defaults(func=_cmd_qc)

    p_pp = sub.add_parser("passport", help="Dataset lineage passport & collaborator release packer")
    pp_sub = p_pp.add_subparsers(dest="passport_cmd", required=True)
    pp_c = pp_sub.add_parser("create", help="Generate passport.json for a dataset directory")
    pp_c.add_argument("dataset_dir")
    pp_c.add_argument("--modality", default="auto")
    pp_c.add_argument("--name", default=None)
    pp_c.add_argument("--bayer", default=None)
    pp_c.add_argument("--lsc-applied", action="store_true")
    pp_c.add_argument("--no-lsc", action="store_true")
    pp_c.add_argument("--lsc-table", default=None)
    pp_c.add_argument("--black-level", type=float, default=None)
    pp_c.add_argument("--white-level", type=float, default=None)
    pp_c.add_argument("--source", default="")
    pp_c.add_argument("--sample-n", type=int, default=16)
    pp_c.add_argument("-o", "--output", default=None)
    pp_c.set_defaults(func=_cmd_passport)

    pp_v = pp_sub.add_parser("verify", help="Verify split integrity, calibration, and exposure drift")
    pp_v.add_argument("dataset_dir")
    pp_v.add_argument("--passport", default=None)
    pp_v.add_argument("--ref", default=None)
    pp_v.add_argument("--exposure-drift", type=float, default=1.8)
    pp_v.add_argument("--json", action="store_true")
    pp_v.set_defaults(func=_cmd_passport)

    pp_p = pp_sub.add_parser("pack", help="Pack a clean collaborator release tarball with HANDOVER.md")
    pp_p.add_argument("project_dir")
    pp_p.add_argument("-o", "--output", required=True)
    pp_p.add_argument("--include", nargs="*", default=None)
    pp_p.add_argument("--checkpoints", nargs="*", default=None)
    pp_p.add_argument("--skip-hygiene", action="store_true")
    pp_p.set_defaults(func=_cmd_passport)

    p_ld = sub.add_parser("ledger", help="Append-only experiment ledger (`ledger.jsonl`)")
    ld_sub = p_ld.add_subparsers(dest="ledger_cmd", required=True)
    ld_a = ld_sub.add_parser("add", help="Append one experiment record")
    ld_a.add_argument("ledger_path")
    ld_a.add_argument("--name", required=True)
    ld_a.add_argument("--task", default="")
    ld_a.add_argument("--project", default="")
    ld_a.add_argument("--modality", default="")
    ld_a.add_argument("--checkpoint", default="")
    ld_a.add_argument("--passport-sha", default="")
    ld_a.add_argument("--paper-ref", default="")
    ld_a.add_argument("--command-str", default="")
    ld_a.add_argument("--notes", default="")
    ld_a.add_argument("--metric", nargs="*", default=None, help="key=value pairs")
    ld_a.set_defaults(func=_cmd_ledger)

    ld_l = ld_sub.add_parser("list", help="List/filter ledger records")
    ld_l.add_argument("ledger_path")
    ld_l.add_argument("--task", default=None)
    ld_l.add_argument("--paper-ref", default=None)
    ld_l.add_argument("--sort-by", default=None)
    ld_l.add_argument("--json", action="store_true")
    ld_l.set_defaults(func=_cmd_ledger)

    ld_e = ld_sub.add_parser("export", help="Export ledger records as Markdown table")
    ld_e.add_argument("ledger_path")
    ld_e.add_argument("-o", "--output", default=None)
    ld_e.add_argument("--task", default=None)
    ld_e.add_argument("--paper-ref", default=None)
    ld_e.add_argument("--sort-by", default=None)
    ld_e.set_defaults(func=_cmd_ledger)

    p_new = sub.add_parser("new", help="Scaffold a custom task, modality, or project_state.yaml")
    p_new.add_argument("kind", choices=["task", "modality", "state"])
    p_new.add_argument("name", nargs="?", default=None)
    p_new.add_argument("--dest", default=None)
    p_new.set_defaults(func=_cmd_new)

    p_chk = sub.add_parser("check-repo", help="Scan repo for leaked personal paths, IPs, secrets, or large files")
    p_chk.add_argument("path", nargs="?", default=".")
    p_chk.add_argument("--max-mb", type=float, default=5.0)
    p_chk.add_argument("--json", action="store_true")
    p_chk.set_defaults(func=_cmd_check_repo)

    p_paper = sub.add_parser("paper", help="Publication toolkit (texlint, figlint, slides, bench)")
    paper_sub = p_paper.add_subparsers(dest="paper_cmd", required=True)
    p_tl = paper_sub.add_parser("texlint", help="Deterministic static linter for LaTeX papers/logs/tables")
    p_tl.add_argument("target")
    p_tl.add_argument("--max-pages", type=int, default=None)
    p_tl.add_argument("--long-sentence", type=int, default=45)
    p_tl.add_argument("-o", "--output", default=None)
    p_tl.add_argument("--json", action="store_true")
    p_tl.set_defaults(func=_cmd_paper)

    p_fl = paper_sub.add_parser("figlint", help="Static publication linter for SVG or raster figures")
    p_fl.add_argument("target")
    p_fl.add_argument("--tex-dir", default=None)
    p_fl.add_argument("--min-font-pt", type=float, default=7.0)
    p_fl.add_argument("--max-whitespace", type=float, default=0.48)
    p_fl.add_argument("--json", action="store_true")
    p_fl.set_defaults(func=_cmd_paper)

    p_sl = paper_sub.add_parser("slides", help="Build zero-CDN 16:9 HTML slide deck from Markdown")
    p_sl.add_argument("markdown_path")
    p_sl.add_argument("-o", "--output", required=True)
    p_sl.add_argument("--title", default="VRK Slide Deck")
    p_sl.add_argument("--embed-images", action="store_true")
    p_sl.set_defaults(func=_cmd_paper)

    p_bn = paper_sub.add_parser("bench", help="Benchmark cards for comparable model reporting")
    bn_sub = p_bn.add_subparsers(dest="bench_cmd", required=True)
    p_bna = bn_sub.add_parser("add", help="Save a BenchCard JSON file")
    p_bna.add_argument("output")
    p_bna.add_argument("--name", required=True)
    p_bna.add_argument("--task", default="")
    p_bna.add_argument("--params-m", type=float, default=None)
    p_bna.add_argument("--macs-g", type=float, default=None)
    p_bna.add_argument("--latency-ms", type=float, default=None)
    p_bna.add_argument("--fps", type=float, default=None)
    p_bna.add_argument("--peak-vram-mb", type=float, default=None)
    p_bna.add_argument("--device", default="")
    p_bna.add_argument("--precision", default="")
    p_bna.add_argument("--input-shape", nargs="*", type=int, default=None)
    p_bna.add_argument("--metric", nargs="*", default=None)
    p_bna.add_argument("--notes", default="")
    p_bna.set_defaults(func=_cmd_paper)

    p_bnc = bn_sub.add_parser("compare", help="Compare BenchCard JSON files as a Markdown table")
    p_bnc.add_argument("paths", nargs="+")
    p_bnc.add_argument("--metrics", nargs="*", default=None)
    p_bnc.add_argument("-o", "--output", default=None)
    p_bnc.set_defaults(func=_cmd_paper)

    p_hw = sub.add_parser("hw", help="Hardware/FPGA operator audit & optional PyTorch profiler")
    hw_sub = p_hw.add_subparsers(dest="hw_cmd", required=True)
    p_hao = hw_sub.add_parser("audit-ops", help="Audit a list of operator names for edge/FPGA friendliness")
    p_hao.add_argument("ops", nargs="+")
    p_hao.add_argument("--json", action="store_true")
    p_hao.set_defaults(func=_cmd_hw)

    p_hpr = hw_sub.add_parser("profile", help="Profile a PyTorch model from module:callable factory")
    p_hpr.add_argument("--factory", required=True, help="Import spec 'pkg.module:builder_fn'")
    p_hpr.add_argument("--input-shape", nargs="+", type=int, default=[1, 3, 256, 256])
    p_hpr.add_argument("--device", default="cpu")
    p_hpr.add_argument("--dtype", default=None, choices=["fp32", "fp16", "bf16"])
    p_hpr.add_argument("--warmup", type=int, default=2)
    p_hpr.add_argument("--runs", type=int, default=5)
    p_hpr.add_argument("--json", action="store_true")
    p_hpr.set_defaults(func=_cmd_hw)

    p_deb = sub.add_parser("debate", help="Structured assumption-ledger debate with 2-round circuit breaker")
    deb_sub = p_deb.add_subparsers(dest="debate_cmd", required=True)
    p_di = deb_sub.add_parser("init", help="Initialize a debate session JSON")
    p_di.add_argument("topic")
    p_di.add_argument("-o", "--output", required=True)
    p_di.add_argument("--assumption", action="append", default=[])
    p_di.add_argument("--max-rounds", type=int, default=2)
    p_di.set_defaults(func=_cmd_debate)

    p_dr = deb_sub.add_parser("add-round", help="Record a debate round (enforces 2-round / low-gain breaker)")
    p_dr.add_argument("session_path")
    p_dr.add_argument("--role", required=True)
    p_dr.add_argument("--position", required=True)
    p_dr.add_argument("--objection", action="append", default=[])
    p_dr.add_argument("--hypothesis", action="append", default=[])
    p_dr.add_argument("--experiment", default="")
    p_dr.set_defaults(func=_cmd_debate)

    p_db = deb_sub.add_parser("brief", help="Render Markdown decision brief with paradigm-break lenses")
    p_db.add_argument("session_path")
    p_db.add_argument("-o", "--output", default=None)
    p_db.set_defaults(func=_cmd_debate)

    p_road = sub.add_parser("roadmap", help="Show toolkit roadmap")
    p_road.set_defaults(func=_cmd_roadmap)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    except (ImportError, FileNotFoundError, KeyError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
