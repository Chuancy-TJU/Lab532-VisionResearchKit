"""2D FFT power-spectrum and frequency-space scatter visualization helpers (lazy matplotlib)."""
from __future__ import annotations

from typing import Any, Dict, List, Sequence, Tuple

import numpy as np

from .overlays import make_region_palette


def _detrend_plane(patch: np.ndarray) -> np.ndarray:
    h, w = patch.shape
    gx = np.linspace(-1.0, 1.0, w, dtype=np.float32)
    gy = np.linspace(-1.0, 1.0, h, dtype=np.float32)
    yy, xx = np.meshgrid(gy, gx, indexing="ij")
    basis = np.column_stack([np.ones(h * w, dtype=np.float32), xx.ravel(), yy.ravel()])
    coef, *_ = np.linalg.lstsq(basis, patch.ravel().astype(np.float32), rcond=None)
    return (patch.ravel().astype(np.float32) - basis @ coef).reshape(h, w)


def compute_patch_log_fft(
    channels: np.ndarray | Dict[str, np.ndarray],
    center_xy: Sequence[float],
    patch_size: int = 96,
    nfft: int = 192,
    detrend: bool = True,
) -> np.ndarray:
    """Compute whitened combined 2D log-power spectrum `log1p(sum_c P_c / median(P_c))`."""
    if isinstance(channels, dict):
        ch_list: List[np.ndarray] = [np.asarray(v, dtype=np.float32) for v in channels.values()]
    else:
        arr = np.asarray(channels, dtype=np.float32)
        if arr.ndim == 2:
            ch_list = [arr]
        elif arr.ndim == 3:
            ch_list = [arr[..., c] for c in range(arr.shape[2])]
        else:
            raise ValueError(f"Expected 2D, 3D array, or dict of 2D arrays; got shape {arr.shape}")

    H, W = ch_list[0].shape[:2]
    ps = min(int(patch_size), H, W)
    half = ps // 2
    x0 = int(np.clip(round(float(center_xy[0]) - half), 0, W - ps))
    y0 = int(np.clip(round(float(center_xy[1]) - half), 0, H - ps))
    fft_n = max(int(nfft), ps)
    hann = np.outer(np.hanning(ps), np.hanning(ps)).astype(np.float32)

    p_sum = np.zeros((fft_n, fft_n), dtype=np.float32)
    for ch in ch_list:
        sub = ch[y0 : y0 + ps, x0 : x0 + ps]
        work = _detrend_plane(sub) if detrend else sub
        sp = np.fft.fftshift(np.fft.fft2(work * hann, s=(fft_n, fft_n)))
        pw = (sp.real ** 2 + sp.imag ** 2).astype(np.float32)
        p_sum += pw / (float(np.median(pw)) + 1e-12)
    return np.log1p(p_sum)


def plot_fft_spectrum(
    ax: Any,
    log_pw: np.ndarray,
    highlight_freqs: Sequence[Tuple[float, float, str]] | None = None,
    ref_freqs: Sequence[Tuple[float, float]] | None = None,
    title: str = "",
    title_color: str = "white",
    cmap: str = "magma",
    freq_limit: float = 0.45,
) -> None:
    """Plot a centered 2D log-power spectrum with conjugate frequency rings (`±f`)."""
    vmin = float(np.percentile(log_pw, 15.0))
    vmax = float(np.percentile(log_pw, 99.8))
    ax.imshow(log_pw, cmap=cmap, extent=[-0.5, 0.5, 0.5, -0.5], vmin=vmin, vmax=vmax)

    if ref_freqs:
        for rfx, rfy in ref_freqs:
            ax.scatter(
                [rfx, -rfx],
                [rfy, -rfy],
                s=110,
                facecolors="none",
                edgecolors="#ffffff",
                linestyles="dashed",
                linewidths=1.2,
                alpha=0.85,
                zorder=4,
            )
    if highlight_freqs:
        for fx, fy, col in highlight_freqs:
            ax.scatter(
                [fx, -fx],
                [fy, -fy],
                s=140,
                facecolors="none",
                edgecolors=col,
                linewidths=2.2,
                zorder=5,
            )

    ax.axhline(0, color="#666", lw=0.5, alpha=0.5)
    ax.axvline(0, color="#666", lw=0.5, alpha=0.5)
    ax.set_xlim(-freq_limit, freq_limit)
    ax.set_ylim(freq_limit, -freq_limit)
    if title:
        ax.set_title(title, color=title_color, fontsize=8.5, pad=3)
    ax.tick_params(colors="#bbb", labelsize=6.5)


def plot_freq_scatter(
    ax: Any,
    groups: Sequence[Dict[str, Any]],
    title: str = "Freq Space",
    xlim: Tuple[float, float] = (-0.02, 0.50),
    ylim: Tuple[float, float] = (-0.50, 0.50),
    palette: np.ndarray | None = None,
    bg_color: str = "#1a1d26",
) -> None:
    """Plot 2D peak frequency scatter grouped by status or colored by region/semantic ID."""
    ax.set_facecolor(bg_color)
    pal = palette if palette is not None else make_region_palette(256)

    has_legend = False
    for g in groups:
        freqs = np.asarray(g.get("freqs", []), dtype=np.float32)
        if freqs.size == 0:
            continue
        if "ids" in g and g["ids"] is not None:
            ids = np.clip(np.asarray(g["ids"], dtype=np.int32), 0, len(pal) - 1)
            cols: Any = pal[ids] / 255.0
        else:
            cols = g.get("color", "#00e5ff")
        lbl = g.get("label")
        if lbl:
            has_legend = True
        ax.scatter(
            freqs[:, 0],
            freqs[:, 1],
            s=g.get("size", 15),
            c=cols,
            marker=g.get("marker", "o"),
            alpha=g.get("alpha", 0.85),
            edgecolors=g.get("edgecolors", "none"),
            linewidths=g.get("linewidths", 0.25),
            label=lbl,
        )

    ax.axhline(0, color="#555", lw=0.6)
    ax.axvline(0, color="#555", lw=0.6)
    ax.set_xlim(*xlim)
    ax.set_ylim(*ylim)
    ax.set_title(title, color="white", fontsize=8.5)
    ax.tick_params(colors="#ccc", labelsize=6.5)
    if has_legend:
        ax.legend(fontsize=6.5, loc="upper right", facecolor=bg_color, edgecolor="#444", labelcolor="white")
