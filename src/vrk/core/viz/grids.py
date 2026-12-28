"""Static multi-panel comparison grid rendering and safe RGB JPEG/PNG saving (lazy matplotlib)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence, Tuple

import numpy as np
from PIL import Image


def save_jpeg(
    rgb: np.ndarray,
    path: str | Path,
    quality: int = 93,
    subsampling: int = 0,
) -> Path:
    """Save an RGB (or grayscale) uint8 NumPy array to JPEG with automatic directory creation."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    arr = np.ascontiguousarray(rgb)
    mode = "L" if arr.ndim == 2 else "RGB"
    Image.fromarray(arr, mode=mode).save(
        str(out), format="JPEG", quality=int(quality), subsampling=int(subsampling)
    )
    return out


def save_png(rgb: np.ndarray, path: str | Path) -> Path:
    """Save an RGB (or grayscale) uint8 NumPy array losslessly to PNG."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    arr = np.ascontiguousarray(rgb)
    mode = "L" if arr.ndim == 2 else "RGB"
    Image.fromarray(arr, mode=mode).save(str(out), format="PNG")
    return out


def save_image_grid(
    rows: Sequence[Sequence[Any]],
    out_path: str | Path,
    col_titles: Sequence[str] | None = None,
    row_labels: Sequence[str] | None = None,
    suptitle: str = "",
    figsize_per_cell: Tuple[float, float] = (4.2, 3.1),
    dpi: int = 130,
    bg_color: str = "#12141a",
    text_color: str = "white",
) -> Path:
    """Save a multi-row × multi-column comparison grid image (requires optional `plots` extra)."""
    try:
        import matplotlib  # type: ignore

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt  # type: ignore
    except ImportError as exc:
        raise ImportError(
            'save_image_grid requires matplotlib. Install with: pip install -e ".[plots]"'
        ) from exc

    if not rows or not rows[0]:
        raise ValueError("`rows` must be a non-empty 2D sequence.")
    n_rows = len(rows)
    n_cols = len(rows[0])
    fw = float(figsize_per_cell[0]) * n_cols
    fh = float(figsize_per_cell[1]) * n_rows

    fig, axes = plt.subplots(n_rows, n_cols, figsize=(fw, fh), dpi=int(dpi), squeeze=False)
    fig.patch.set_facecolor(bg_color)

    for ri, row in enumerate(rows):
        for ci, cell in enumerate(row):
            ax = axes[ri, ci]
            sub = ""
            scol = text_color
            if isinstance(cell, tuple):
                img = cell[0]
                if len(cell) >= 2 and cell[1]:
                    sub = str(cell[1])
                if len(cell) >= 3 and cell[2]:
                    scol = str(cell[2])
            else:
                img = cell

            if img.ndim == 2:
                ax.imshow(img, cmap="gray")
            else:
                ax.imshow(img)

            title_parts = []
            if ri == 0 and col_titles is not None and ci < len(col_titles) and col_titles[ci]:
                title_parts.append(str(col_titles[ci]))
            if sub:
                title_parts.append(sub)
            if title_parts:
                ax.set_title("\n".join(title_parts), color=scol, fontsize=8.4, pad=4)

            ax.set_xticks([])
            ax.set_yticks([])
            for spine in ax.spines.values():
                spine.set_visible(False)

        if row_labels is not None and ri < len(row_labels) and row_labels[ri]:
            axes[ri, 0].set_ylabel(
                str(row_labels[ri]), color=text_color, fontsize=9.5, fontweight="bold"
            )

    if suptitle:
        fig.suptitle(suptitle, color=text_color, fontsize=13, y=0.995)
        plt.tight_layout(rect=[0, 0, 1, 0.98])
    else:
        plt.tight_layout()

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(str(out), facecolor=fig.get_facecolor(), bbox_inches="tight")
    plt.close(fig)
    return out
