# research-kit

Cross-project personal ML/CV research engineering toolkit designed to stay synced across machines via a private GitHub repository.

- **Zero mandatory dependencies** for core CLI and `expdash` (pure Python 3.9+ standard library).
- **Zero external CDNs** in web UIs (works completely offline and over SSH port-forwarding).
- **Works even without `pip`** via `./bin/rkit`.

---

## Multi-Device Sync & Install

```bash
git clone git@github.com:Chuancy-TJU/research-kit.git
cd research-kit

# Option A: zero-install launcher (works with bare system python3)
./bin/rkit --help

# Option B: editable install into a virtualenv
pip install --no-build-isolation --no-deps -e .
rkit --help
```

To update on another device:

```bash
git pull --ff-only
```

---

## Quickstart: `rkit dash` / `rkit status` (Milestone 1)

### 1. Initialize default watched roots (once per machine)

```bash
rkit config init --roots /data/xsb/moirecore-dualgt-training /data/xsb/NLM --port 8765
```

### 2. Fast terminal status check

```bash
rkit status
rkit status --json
```

### 3. Persistent local dashboard (in named `tmux`)

```bash
tmux new-session -d -s rkit-dash "rkit dash --port 8765"
tmux attach -t rkit-dash
```

On your local laptop, forward the single fixed port once:

```bash
ssh -N -L 8765:127.0.0.1:8765 <user>@<server>
```

Then open `http://127.0.0.1:8765/`.

### Features in `expdash`
- **Overview**: Disk alerts (deduplicated by mount device), NVIDIA GPU util/VRAM/PIDs (flags idle GPU holding >2 GiB VRAM as possible hang), clickable `tmux` session tails, and training run table with status (`running`, `stalled`, `error`, `completed`, `idle`), progress, ETA, and log tail drawer.
- **Training Curves**: Multi-run overlay inline SVG chart supporting BasicSR logs, JSONL, and `key=value` logs, with EMA smoothing, Log-Y toggle, and crosshair hover tooltip.
- **HTML Viewers**: Automatic index of `moire_viz` / experiment HTML files under watched roots (one-click open, no temporary `http.server` needed).
- **Instant A/B Compare**: Pick any two image directories for zero-script split-slider & blink comparison (`Space` toggle, `←`/`→` scene step, `1×/2×/3×` zoom, pixelated rendering).

---

## Roadmap

| Command | Status | Description |
| :--- | :--- | :--- |
| `rkit dash` / `status` | **DONE** | Unified local dashboard (GPU, tmux, disks, curves, HTML hub, instant A/B) |
| `rkit qc` | PLAN | Task-agnostic dynamic anomaly & regression miner (Top-K worst / most changed) |
| `rkit passport` | PLAN | Dataset lineage passport (BLC/LSC/Bayer/stats/split hash) & release packer |
| `rkit texlint` | PLAN | Deterministic LaTeX static checker + JSON table numeric cross-verifier |
| `rkit paperfig` | PLAN | Declarative vector figure helpers + rendered figure lint gate |
| `rkit debate` | PLAN | Assumption-ledger 2-round dual-AI falsification & divergence brief |

---

## Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```
