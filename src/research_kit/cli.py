"""Unified command-line interface for research-kit (`rkit`)."""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import List, Optional, Sequence

from . import __version__
from .config import DEFAULT_CONFIG_PATH, KitConfig, load_config, save_config

ROADMAP = [
    ("dash", "implemented", "Unified local dashboard (GPU, tmux, disks, curves, HTML viewers, instant A/B)"),
    ("qc", "planned", "Task-agnostic dynamic anomaly & regression miner (Top-K worst / most changed)"),
    ("passport", "planned", "Dataset lineage passport (BLC/LSC/Bayer/stats/split hash) & release packer"),
    ("texlint", "planned", "Deterministic LaTeX static checker + JSON table value cross-verifier"),
    ("paperfig", "planned", "Declarative vector figure helpers + rendered figure lint gate"),
    ("debate", "planned", "Assumption-ledger 2-round dual-AI falsification & divergence brief"),
]


def _apply_overrides(cfg: KitConfig, args: argparse.Namespace) -> KitConfig:
    if getattr(args, "roots", None):
        cfg.roots = list(args.roots)
    if getattr(args, "host", None):
        cfg.host = args.host
    if getattr(args, "port", None) is not None:
        cfg.port = int(args.port)
    return cfg


def _format_bytes_gb(val: float) -> str:
    return f"{val:.1f} GB"


def _cmd_status(args: argparse.Namespace) -> int:
    from .dash.collectors import (
        build_alerts,
        collect_disks,
        collect_gpus,
        collect_tmux,
        discover_experiments,
    )

    cfg = _apply_overrides(load_config(args.config), args)
    roots = cfg.normalized_roots()
    disks = collect_disks(
        cfg.disk_paths,
        warn_gb=cfg.disk_warn_gb,
        crit_gb=cfg.disk_crit_gb,
        warn_pct=cfg.disk_warn_pct,
        crit_pct=cfg.disk_crit_pct,
    )
    gpus = collect_gpus()
    tmux = collect_tmux()
    experiments = discover_experiments(roots, max_depth=cfg.max_scan_depth)
    alerts = build_alerts(disks, gpus, experiments)

    payload = {
        "roots": roots,
        "alerts": alerts,
        "disks": disks,
        "gpus": gpus,
        "tmux": tmux,
        "experiments": experiments,
    }
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    print(f"=== research-kit v{__version__} status ===")
    print("Roots: " + ", ".join(roots))

    if alerts:
        print("\n[ALERTS]")
        for a in alerts:
            lvl = a["level"].upper()
            print(f"  [{lvl}] {a['source']}: {a['message']}")

    print("\n[DISKS]")
    for d in disks:
        flag = {"ok": "OK", "warn": "WARN", "crit": "CRIT"}.get(d["level"], d["level"])
        labels = ",".join(d.get("labels", [d["path"]]))
        print(
            f"  [{flag:4s}] {labels:18s} free={_format_bytes_gb(d['free_gb']):>9s} / "
            f"{_format_bytes_gb(d['total_gb']):>9s} ({d['used_pct']:.1f}% used)"
        )

    print("\n[GPUS]")
    if not gpus.get("available"):
        print(f"  (unavailable: {gpus.get('error', 'unknown')})")
    else:
        for g in gpus["gpus"]:
            hung = " [HUNG?]" if g.get("idle_with_vram") else ""
            temp = f"{g['temp_c']}C" if g.get("temp_c") is not None else "N/A"
            print(
                f"  GPU {g['index']}: {g['name']} | util={g['util_pct']}% | "
                f"vram={g['mem_used_mib']}/{g['mem_total_mib']} MiB | {temp} | "
                f"procs={len(g.get('processes', []))}{hung}"
            )

    print("\n[TMUX]")
    if not tmux.get("available"):
        print(f"  (unavailable: {tmux.get('error', 'unknown')})")
    elif not tmux["sessions"]:
        print("  (no active sessions)")
    else:
        for s in tmux["sessions"]:
            att = "attached" if s["attached"] else "detached"
            print(f"  {s['name']} ({s['windows']} win, {att})")

    print(f"\n[EXPERIMENTS] ({len(experiments)} found)")
    limit = 12
    for exp in experiments[:limit]:
        cur = f"{exp['iter']:,}" if exp.get("iter") is not None else "?"
        tot = f"{exp['total_iter']:,}" if exp.get("total_iter") is not None else "?"
        pct = f" ({exp['progress_pct']:.1f}%)" if exp.get("progress_pct") is not None else ""
        eta = exp.get("eta") or "-"
        loss_str = ""
        latest = exp.get("latest_metrics") or {}
        if latest:
            items = list(latest.items())[:2]
            loss_str = " | " + " ".join(f"{k}={v:.4g}" if isinstance(v, (int, float)) else f"{k}={v}" for k, v in items)
        print(f"  [{exp['status'].upper():9s}] {exp['name']} | {cur}/{tot}{pct} | eta={eta}{loss_str}")
    if len(experiments) > limit:
        print(f"  ... and {len(experiments) - limit} more (use `rkit dash` to browse all)")
    return 0


def _cmd_dash(args: argparse.Namespace) -> int:
    from .dash.server import serve

    cfg = _apply_overrides(load_config(args.config), args)
    serve(cfg)
    return 0


def _cmd_config(args: argparse.Namespace) -> int:
    if args.config_action == "show":
        cfg = load_config(args.config)
        print(json.dumps(cfg.to_dict(), indent=2, ensure_ascii=False))
        return 0
    if args.config_action == "init":
        cfg = load_config(args.config) if (args.config and pathlib.Path(args.config).is_file()) else KitConfig()
        cfg = _apply_overrides(cfg, args)
        saved = save_config(cfg, args.config or DEFAULT_CONFIG_PATH)
        print(f"Saved config to {saved}")
        print(json.dumps(cfg.to_dict(), indent=2, ensure_ascii=False))
        return 0
    return 1


def _cmd_roadmap(_args: argparse.Namespace) -> int:
    print(f"research-kit v{__version__} module roadmap:\n")
    for mod, state, desc in ROADMAP:
        tag = "[DONE]" if state == "implemented" else "[PLAN]"
        print(f"  {tag} {mod:10s} - {desc}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rkit",
        description="Personal ML/CV research engineering toolkit.",
    )
    parser.add_argument("--version", action="version", version=f"research-kit {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_dash = sub.add_parser("dash", help="Launch local web dashboard (GPU, tmux, disks, curves, HTML, A/B)")
    p_dash.add_argument("--roots", nargs="+", help="Workspace directories to watch")
    p_dash.add_argument("--host", default=None, help="Bind address (default: 127.0.0.1)")
    p_dash.add_argument("--port", type=int, default=None, help="Listen port (default: 8765)")
    p_dash.add_argument("--config", default=None, help="Path to config JSON")
    p_dash.set_defaults(func=_cmd_dash)

    p_status = sub.add_parser("status", help="Print quick CLI overview of disks, GPUs, tmux, and runs")
    p_status.add_argument("--roots", nargs="+", help="Workspace directories to watch")
    p_status.add_argument("--config", default=None, help="Path to config JSON")
    p_status.add_argument("--json", action="store_true", help="Output structured JSON")
    p_status.set_defaults(func=_cmd_status)

    p_cfg = sub.add_parser("config", help="Show or initialize research-kit config")
    p_cfg.add_argument("config_action", choices=["show", "init"])
    p_cfg.add_argument("--roots", nargs="+", help="Workspace directories to watch (for init)")
    p_cfg.add_argument("--host", default=None, help="Default dashboard bind host (for init)")
    p_cfg.add_argument("--port", type=int, default=None, help="Default dashboard port (for init)")
    p_cfg.add_argument("--config", default=None, help="Path to config JSON")
    p_cfg.set_defaults(func=_cmd_config)

    p_road = sub.add_parser("roadmap", help="Show implemented and planned toolkit modules")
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


if __name__ == "__main__":
    raise SystemExit(main())
