# Lab532-VisionResearchKit — AI Agent Extension Guide

This file tells AI coding assistants how to cleanly extend and use **Lab532-VisionResearchKit (`vrk`)** without breaking modularity or leaking private data.

## 4-Layer Architecture

1. **`src/vrk/core/`** — 100% task- and modality-agnostic infrastructure (`dash`, `viz`, `qc`, `passport`, `paper`, `hw`, `repo_check`).
   - Do **not** import task-specific logic into `core/`.
   - Keep `core/dash` (`server.py`, `actions.py`, `workspace_ops.py`, `notifier.py`, `gpu_queue.py`, `ab_analysis.py`, `collectors.py`, `log_parser.py`, `static/{index.html,style.css,app.js,control_center.js,productivity.js,ux_tree.js,help_data.js}`), `core/passport`, `core/paper` (SVG/TeX/slides/bench), `core/hw` (lazy `torch`), and `cli.py` **pure Python stdlib** (zero mandatory dependencies; lazy-import `fitz`, `torch`, `numpy`, `PIL`).
   - Keep all exported HTML **zero external CDN** and reuse `vrk.core.viz` instead of hand-writing HTML/JS.
2. **`src/vrk/modalities/`** — Unified data adapters (`rgb`, `raw`, `event`, `video`).
   - Every adapter inherits `ModalityAdapter` and implements `load`, `to_preview` (returns contiguous `uint8 (H, W, 3)` RGB), and `stats`.
   - Use `require_numpy_pil()` inside methods — **never** import `numpy`, `PIL`, `matplotlib`, `rawpy`, or `h5py` at module import time.
   - **No `cv2` hard dependency** inside `vrk.core.viz` or `vrk.modalities`.
3. **`src/vrk/tasks/`** — Task-specific plugins (`denoising`, `super_res`, `demoire`, `hdr`, `raw_compress`, `video_restore`).
   - Every task inherits `TaskPlugin` and implements `compute_metrics`, `diagnose`, and `build_views`.
4. **`templates/`** — Copy-ready blueprints invoked by `vrk new task|modality|state`.

## Rules When Extending This Repo

- Generate new plugins with `vrk new task <name>` or `vrk new modality <name>`, then customize the generated file and its unit test.
- Never commit absolute personal paths (use `/path/to/project` and `<user>@<server>`), hardcoded IP addresses, passwords/tokens, dataset files, or weights.
- Before committing, run:
  1. `PYTHONPATH=src python3 -m unittest discover -s tests -v` (must pass on bare system Python with optional tests cleanly skipped).
  2. `PYTHONPATH=src <venv-python> -m unittest discover -s tests -v` (must pass with 0 skips when `[viz]` is installed).
  3. `./bin/vrk check-repo .` (must exit 0).
