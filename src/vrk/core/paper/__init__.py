"""Publication toolkit: LaTeX lint, declarative figures, benchmark cards, and HTML slides."""
from .bench_card import BenchCard, compare_bench_cards, load_bench_cards, save_bench_card
from .paperfig import CANVAS_PRESETS, SEMANTIC_PALETTE, SUPPORTED_ICONS, FigureCanvas, lint_figure
from .slide_kit import Slide, build_slide_deck, parse_markdown_slides
from .tex_lint import LintFinding, extract_tex_symbols, lint_tex, render_tex_lint_md

__all__ = [
    "BenchCard",
    "CANVAS_PRESETS",
    "FigureCanvas",
    "LintFinding",
    "SEMANTIC_PALETTE",
    "SUPPORTED_ICONS",
    "Slide",
    "build_slide_deck",
    "compare_bench_cards",
    "extract_tex_symbols",
    "lint_figure",
    "lint_tex",
    "load_bench_cards",
    "parse_markdown_slides",
    "render_tex_lint_md",
    "save_bench_card",
]
