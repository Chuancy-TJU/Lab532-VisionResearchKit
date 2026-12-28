"""Hardware & paper-comparable model benchmark cards (pure Python stdlib)."""
from __future__ import annotations

import json
import pathlib
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Union

PathLike = Union[str, pathlib.Path]


@dataclass
class BenchCard:
    name: str
    task: str = ""
    params_m: Optional[float] = None
    macs_g: Optional[float] = None
    latency_ms: Optional[float] = None
    fps: Optional[float] = None
    peak_vram_mb: Optional[float] = None
    device: str = ""
    precision: str = ""
    input_shape: List[int] = field(default_factory=list)
    metrics: Dict[str, float] = field(default_factory=dict)
    notes: str = ""
    created_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BenchCard":
        return cls(
            name=str(data.get("name", "")),
            task=str(data.get("task", "")),
            params_m=float(data["params_m"]) if data.get("params_m") is not None else None,
            macs_g=float(data["macs_g"]) if data.get("macs_g") is not None else None,
            latency_ms=float(data["latency_ms"]) if data.get("latency_ms") is not None else None,
            fps=float(data["fps"]) if data.get("fps") is not None else None,
            peak_vram_mb=float(data["peak_vram_mb"]) if data.get("peak_vram_mb") is not None else None,
            device=str(data.get("device", "")),
            precision=str(data.get("precision", "")),
            input_shape=[int(x) for x in data.get("input_shape", [])],
            metrics={str(k): float(v) for k, v in (data.get("metrics") or {}).items()},
            notes=str(data.get("notes", "")),
            created_at=str(data.get("created_at", "")),
        )


def save_bench_card(card: BenchCard, path: PathLike) -> pathlib.Path:
    out = pathlib.Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(card.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out


def load_bench_cards(paths: Sequence[PathLike]) -> List[BenchCard]:
    cards: List[BenchCard] = []
    for raw in paths:
        p = pathlib.Path(raw)
        if p.is_dir():
            for f in sorted(p.glob("*.json")):
                cards.append(BenchCard.from_dict(json.loads(f.read_text(encoding="utf-8"))))
        elif p.is_file():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, list):
                cards.extend(BenchCard.from_dict(item) for item in data)
            else:
                cards.append(BenchCard.from_dict(data))
        else:
            raise FileNotFoundError(f"Benchmark card path not found: {p}")
    return cards


def _fmt_opt(v: Optional[float], digits: int = 2) -> str:
    return "-" if v is None else f"{v:.{digits}f}"


def compare_bench_cards(cards: Sequence[BenchCard], *, metric_keys: Optional[Sequence[str]] = None) -> str:
    """Render a Markdown comparison table across one or more `BenchCard` entries."""
    if not cards:
        return "_No benchmark cards provided._\n"
    mkeys = list(metric_keys) if metric_keys is not None else sorted({k for c in cards for k in c.metrics})
    headers = ["Model", "Task", "Params (M)", "MACs (G)", "Latency (ms)", "FPS", "VRAM (MB)", "Device/Prec"] + mkeys
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for c in cards:
        env = "/".join(x for x in (c.device, c.precision) if x) or "-"
        row = [
            c.name,
            c.task or "-",
            _fmt_opt(c.params_m, 3),
            _fmt_opt(c.macs_g, 2),
            _fmt_opt(c.latency_ms, 2),
            _fmt_opt(c.fps, 1),
            _fmt_opt(c.peak_vram_mb, 1),
            env,
        ] + [_fmt_opt(c.metrics.get(k), 4) for k in mkeys]
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines) + "\n"
