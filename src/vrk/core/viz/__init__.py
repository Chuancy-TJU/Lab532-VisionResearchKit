"""Reusable visualization & zero-CDN interactive HTML inspector toolkit (pure NumPy + Pillow)."""
from .animation_gallery import build_animation_gallery
from .crops import (
    make_side_by_side,
    make_split_comparison,
    pick_high_edge_box,
    pick_peak_density_box,
    resize_fit,
)
from .grids import save_image_grid, save_jpeg, save_png
from .overlays import (
    blend_heatmap,
    draw_crop_boxes,
    draw_points_overlay,
    make_abs_diff_heatmap,
    make_region_palette,
    make_signed_residual,
    overlay_segmentation,
)
from .spectra import compute_patch_log_fft, plot_fft_spectrum, plot_freq_scatter
from .web_inspector import (
    LITE_DETAIL_MAX_SIDE,
    LITE_IMAGE_FORMAT,
    LITE_MAX_SCENE_HTML_MB,
    LITE_MAX_STANDALONE_HTML_MB,
    LITE_OVERVIEW_MAX_SIDE,
    LITE_QUALITY,
    InteractiveInspectorBuilder,
    build_quick_ab_inspector,
)

__all__ = [
    "make_region_palette",
    "overlay_segmentation",
    "draw_points_overlay",
    "blend_heatmap",
    "make_signed_residual",
    "make_abs_diff_heatmap",
    "draw_crop_boxes",
    "pick_peak_density_box",
    "pick_high_edge_box",
    "make_split_comparison",
    "make_side_by_side",
    "resize_fit",
    "compute_patch_log_fft",
    "plot_fft_spectrum",
    "plot_freq_scatter",
    "save_jpeg",
    "save_png",
    "save_image_grid",
    "build_animation_gallery",
    "InteractiveInspectorBuilder",
    "build_quick_ab_inspector",
    "LITE_IMAGE_FORMAT",
    "LITE_QUALITY",
    "LITE_OVERVIEW_MAX_SIDE",
    "LITE_DETAIL_MAX_SIDE",
    "LITE_MAX_SCENE_HTML_MB",
    "LITE_MAX_STANDALONE_HTML_MB",
]
