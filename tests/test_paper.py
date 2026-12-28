"""Unit tests for vrk.core.paper (pure stdlib)."""
from __future__ import annotations

import json
import pathlib
import tempfile
import unittest
import xml.etree.ElementTree as ET

from vrk.core.paper import (
    BenchCard,
    FigureCanvas,
    build_slide_deck,
    compare_bench_cards,
    extract_tex_symbols,
    lint_figure,
    lint_tex,
    load_bench_cards,
    parse_markdown_slides,
    render_tex_lint_md,
    save_bench_card,
)


class TestTexLint(unittest.TestCase):
    def test_detects_jargon_refs_cites_tables_and_logs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            (root / "refs.bib").write_text(
                "@article{good2025, title={Good Paper}, author={A}, year={2025}}\n",
                encoding="utf-8",
            )
            (root / "metrics.json").write_text(
                json.dumps({"ours": {"psnr": 32.5, "ssim": 0.95}, "base": {"psnr": 31.0, "ssim": 0.92}}),
                encoding="utf-8",
            )
            tex = r"""
\section{Method}\label{sec:method}
\label{sec:method}
We train with TF32 and batch_size=8 and ckpt v2_test and seed 42 (a (b (c (d)))) --- foo --- bar.
Repeated 200k 200k 200k 200k details here.
See Sec.~\ref{sec:missing} and \cite{good2025,missing2026}.
% @source: metrics.json
% @lower_is_better: 2
\begin{tabular}{lcc}
% @row: base.psnr, base.ssim
Baseline & \textbf{31.0} & 0.92 \\
% @row: ours.psnr, ours.ssim
Ours & 32.1 & 0.95 \\
\end{tabular}
"""
            tex_path = root / "main.tex"
            tex_path.write_text(tex, encoding="utf-8")
            (root / "main.log").write_text(
                "Overfull \\hbox (12.34pt too wide) in paragraph at lines 10--12\n"
                "LaTeX Warning: Citation `ghost2024' on page 2 undefined on input line 15.\n",
                encoding="utf-8",
            )

            rep = lint_tex(root)
            codes = {f["code"] for f in rep["findings"]}
            self.assertFalse(rep["ok"])
            self.assertIn("jargon_leak", codes)
            self.assertIn("emdash_density", codes)
            self.assertIn("paren_density", codes)
            self.assertIn("repeated_detail", codes)
            self.assertIn("duplicate_label", codes)
            self.assertIn("broken_ref", codes)
            self.assertIn("missing_cite", codes)
            self.assertIn("table_value_mismatch", codes)
            self.assertIn("bold_not_best", codes)
            self.assertIn("latex_log_overfull", codes)
            self.assertIn("latex_log_undef_cite", codes)

            md = render_tex_lint_md(rep)
            self.assertIn("FAIL", md)
            self.assertIn("table_value_mismatch", md)

    def test_extract_tex_symbols(self) -> None:
        syms = extract_tex_symbols(r"We minimize $\mathcal{L}_{iso} + W_k$ over $x_0$.")
        self.assertIn("W_k", syms)
        self.assertIn("x_0", syms)


class TestPaperFig(unittest.TestCase):
    def test_svg_drawio_and_lint(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            c = FigureCanvas.from_preset("icml_double", title="Pipeline", height=160)
            c.add_group(10, 10, 655, 140, label="Overview", role="group")
            c.add_box(24, 52, 120, 56, "Input", sublabel="RAW $x_0$", role="input")
            c.add_box(210, 52, 150, 56, "Encoder", sublabel="Frozen", role="frozen")
            c.add_box(430, 52, 150, 56, "Head", sublabel="Trainable", role="trainable")
            c.add_arrow(144, 80, 210, 80, label="z")
            c.add_arrow(360, 80, 430, 80)
            c.add_icon("snowflake", 336, 56, 16)
            c.add_icon("flame", 556, 56, 16)
            c.add_icon("conv_grid", 600, 70, 22)

            svg_path = c.save_svg(root / "arch.svg")
            dio_path = c.save_drawio_xml(root / "arch.drawio")
            self.assertTrue(svg_path.is_file())
            self.assertTrue(dio_path.is_file())
            ET.fromstring(svg_path.read_text(encoding="utf-8"))
            ET.fromstring(dio_path.read_text(encoding="utf-8"))

            rep = lint_figure(svg_path)
            self.assertTrue(rep["ok"], rep["findings"])

    def test_svg_lint_catches_small_font_overlap_and_clip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            svg_path = pathlib.Path(td) / "bad.svg"
            svg_path.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100">'
                '<rect x="180" y="10" width="40" height="20" fill="#eee"/>'
                '<text x="50" y="50" font-size="5">TinyText</text>'
                '<text x="52" y="51" font-size="10">OverlapText</text>'
                "</svg>",
                encoding="utf-8",
            )
            rep = lint_figure(svg_path, min_font_pt=7.0)
            codes = {f["code"] for f in rep["findings"]}
            self.assertFalse(rep["ok"])
            self.assertIn("font_too_small", codes)
            self.assertIn("text_overlap", codes)
            self.assertIn("element_clipping", codes)


class TestBenchCardAndSlides(unittest.TestCase):
    def test_bench_card_roundtrip_and_compare(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p1 = pathlib.Path(td) / "a.json"
            p2 = pathlib.Path(td) / "b.json"
            save_bench_card(BenchCard(name="Base", task="demoire", params_m=5.0, metrics={"psnr": 30.1}), p1)
            save_bench_card(BenchCard(name="Ours", task="demoire", params_m=3.2, metrics={"psnr": 31.8}), p2)
            cards = load_bench_cards([p1, p2])
            self.assertEqual(len(cards), 2)
            md = compare_bench_cards(cards)
            self.assertIn("Ours", md)
            self.assertIn("31.8000", md)

    def test_slide_deck_zero_cdn_and_embed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            svg = root / "fig.svg"
            svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>', encoding="utf-8")
            md = "# Title\n- Point A\n- Point B\n---\n# Results\n| M | PSNR |\n| --- | --- |\n| Ours | 32.1 |\n![Fig](fig.svg)\n> speaker note"
            slides = parse_markdown_slides(md)
            self.assertEqual(len(slides), 2)
            out = build_slide_deck(md, root / "deck.html", title="Test Talk", base_dir=root, embed_images=True)
            html_text = out.read_text(encoding="utf-8")
            self.assertIn("data:image/svg+xml;base64,", html_text)
            self.assertIn("@media print", html_text)
            self.assertNotIn("https://cdn.", html_text)


if __name__ == "__main__":
    unittest.main()
