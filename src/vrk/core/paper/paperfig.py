"""Declarative publication figure builder (SVG + Draw.io XML) and static figure linter.

Pure Python stdlib core (zero mandatory deps). Optional raster whitespace/bleed checks
lazy-import `[viz]` (`numpy`, `PIL`) only when linting raster images.
"""
from __future__ import annotations

import pathlib
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union
from xml.sax.saxutils import escape

from .tex_lint import extract_tex_symbols

PathLike = Union[str, pathlib.Path]

CANVAS_PRESETS: Dict[str, Tuple[int, int]] = {
    "icml_single": (325, 220),
    "icml_double": (675, 260),
    "cvpr_single": (328, 220),
    "cvpr_double": (687, 260),
    "slide_16x9": (960, 540),
}

SEMANTIC_PALETTE: Dict[str, Dict[str, str]] = {
    "input": {"fill": "#EEF4FF", "stroke": "#3B82F6", "text": "#1E3A8A"},
    "frozen": {"fill": "#F1F5F9", "stroke": "#64748B", "text": "#334155"},
    "trainable": {"fill": "#FFF4E5", "stroke": "#F59E0B", "text": "#78350F"},
    "loss": {"fill": "#FEF2F2", "stroke": "#EF4444", "text": "#7F1D1D"},
    "output": {"fill": "#ECFDF5", "stroke": "#10B981", "text": "#065F46"},
    "group": {"fill": "#F8FAFC", "stroke": "#94A3B8", "text": "#334155"},
    "accent": {"fill": "#F5F3FF", "stroke": "#8B5CF6", "text": "#4C1D95"},
    "neutral": {"fill": "#FFFFFF", "stroke": "#475569", "text": "#0F172A"},
}

SUPPORTED_ICONS: Tuple[str, ...] = (
    "snowflake",
    "flame",
    "conv_grid",
    "noise_patch",
    "histogram_bars",
    "orth_transform",
    "switch_gate",
)


def _palette(role: str) -> Dict[str, str]:
    return SEMANTIC_PALETTE.get(role, SEMANTIC_PALETTE["neutral"])


@dataclass
class FigureCanvas:
    """Declarative vector canvas exporting both clean SVG and editable Draw.io XML."""

    width: float
    height: float
    title: str = "Figure"
    bg_color: str = "#FFFFFF"
    font_family: str = "Helvetica, Arial, sans-serif"
    elements: List[Dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_preset(cls, preset: str, *, title: str = "Figure", height: Optional[float] = None) -> "FigureCanvas":
        if preset not in CANVAS_PRESETS:
            raise KeyError(f"Unknown preset '{preset}'. Choose from {sorted(CANVAS_PRESETS)}")
        w, h = CANVAS_PRESETS[preset]
        return cls(width=w, height=h if height is None else height, title=title)

    def add_group(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        label: str = "",
        *,
        role: str = "group",
        dashed: bool = True,
        font_size: float = 9.0,
        rx: float = 8.0,
    ) -> None:
        self.elements.append({
            "kind": "group", "x": x, "y": y, "w": w, "h": h, "label": label,
            "role": role, "dashed": dashed, "font_size": font_size, "rx": rx,
        })

    def add_box(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        label: str,
        *,
        sublabel: str = "",
        role: str = "neutral",
        font_size: float = 10.0,
        rx: float = 6.0,
        stroke_width: float = 1.4,
    ) -> Tuple[float, float, float, float]:
        self.elements.append({
            "kind": "box", "x": x, "y": y, "w": w, "h": h,
            "label": label, "sublabel": sublabel, "role": role,
            "font_size": font_size, "rx": rx, "stroke_width": stroke_width,
        })
        return (x, y, w, h)

    def add_arrow(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        *,
        label: str = "",
        color: str = "#475569",
        stroke_width: float = 1.4,
        dashed: bool = False,
        font_size: float = 8.5,
    ) -> None:
        self.elements.append({
            "kind": "arrow", "x1": x1, "y1": y1, "x2": x2, "y2": y2,
            "label": label, "color": color, "stroke_width": stroke_width,
            "dashed": dashed, "font_size": font_size,
        })

    def add_icon(
        self,
        icon_name: str,
        x: float,
        y: float,
        size: float = 20.0,
        *,
        color: Optional[str] = None,
    ) -> None:
        if icon_name not in SUPPORTED_ICONS:
            raise KeyError(f"Unknown icon '{icon_name}'. Supported: {SUPPORTED_ICONS}")
        default_colors = {
            "snowflake": "#3B82F6",
            "flame": "#F97316",
            "conv_grid": "#334155",
            "noise_patch": "#64748B",
            "histogram_bars": "#10B981",
            "orth_transform": "#8B5CF6",
            "switch_gate": "#0EA5E9",
        }
        self.elements.append({
            "kind": "icon", "name": icon_name, "x": x, "y": y,
            "size": size, "color": color or default_colors[icon_name],
        })

    def add_text(
        self,
        x: float,
        y: float,
        text: str,
        *,
        font_size: float = 9.5,
        color: str = "#0F172A",
        anchor: str = "middle",
        bold: bool = False,
    ) -> None:
        self.elements.append({
            "kind": "text", "x": x, "y": y, "text": text,
            "font_size": font_size, "color": color, "anchor": anchor, "bold": bold,
        })

    def _render_icon_svg(self, el: Dict[str, Any]) -> str:
        name = el["name"]
        x, y, s, c = float(el["x"]), float(el["y"]), float(el["size"]), el["color"]
        cx, cy = x + s / 2.0, y + s / 2.0
        r = s * 0.42
        if name == "snowflake":
            return (
                f'<g stroke="{c}" stroke-width="1.5" stroke-linecap="round" fill="none">'
                f'<line x1="{cx-r:.1f}" y1="{cy:.1f}" x2="{cx+r:.1f}" y2="{cy:.1f}"/>'
                f'<line x1="{cx:.1f}" y1="{cy-r:.1f}" x2="{cx:.1f}" y2="{cy+r:.1f}"/>'
                f'<line x1="{cx-r*0.7:.1f}" y1="{cy-r*0.7:.1f}" x2="{cx+r*0.7:.1f}" y2="{cy+r*0.7:.1f}"/>'
                f'<line x1="{cx-r*0.7:.1f}" y1="{cy+r*0.7:.1f}" x2="{cx+r*0.7:.1f}" y2="{cy-r*0.7:.1f}"/>'
                f"</g>"
            )
        if name == "flame":
            return (
                f'<path d="M{cx:.1f},{y+s*0.1:.1f} '
                f'C{x+s*0.85:.1f},{y+s*0.42:.1f} {x+s*0.88:.1f},{y+s*0.88:.1f} {cx:.1f},{y+s*0.92:.1f} '
                f'C{x+s*0.12:.1f},{y+s*0.88:.1f} {x+s*0.15:.1f},{y+s*0.42:.1f} {cx:.1f},{y+s*0.1:.1f} Z" '
                f'fill="{c}" stroke="none"/>'
            )
        if name == "conv_grid":
            cell = s / 3.0
            rects = []
            for row in range(3):
                for col in range(3):
                    op = 0.25 + 0.2 * ((row + col) % 3)
                    rects.append(
                        f'<rect x="{x+col*cell:.1f}" y="{y+row*cell:.1f}" width="{cell-1:.1f}" '
                        f'height="{cell-1:.1f}" fill="{c}" fill-opacity="{op:.2f}" stroke="{c}" stroke-width="0.7"/>'
                    )
            return "<g>" + "".join(rects) + "</g>"
        if name == "noise_patch":
            cell = s / 4.0
            shades = (0.15, 0.75, 0.35, 0.9, 0.6, 0.2, 0.85, 0.4, 0.3, 0.8, 0.25, 0.65, 0.9, 0.35, 0.55, 0.2)
            rects = [
                f'<rect x="{x+(i%4)*cell:.1f}" y="{y+(i//4)*cell:.1f}" width="{cell:.1f}" '
                f'height="{cell:.1f}" fill="{c}" fill-opacity="{sh:.2f}"/>'
                for i, sh in enumerate(shades)
            ]
            return f'<g><rect x="{x:.1f}" y="{y:.1f}" width="{s:.1f}" height="{s:.1f}" fill="#FFF" stroke="{c}" stroke-width="0.8"/>' + "".join(rects) + "</g>"
        if name == "histogram_bars":
            heights = (0.35, 0.85, 0.60, 0.95, 0.45)
            bw = s / (len(heights) * 1.25)
            bars = [
                f'<rect x="{x + i*bw*1.25:.1f}" y="{y + s*(1-h):.1f}" width="{bw:.1f}" height="{s*h:.1f}" fill="{c}" rx="1"/>'
                for i, h in enumerate(heights)
            ]
            return "<g>" + "".join(bars) + "</g>"
        if name == "orth_transform":
            return (
                f'<g stroke="{c}" stroke-width="1.5" fill="none">'
                f'<line x1="{x+s*0.2:.1f}" y1="{y+s*0.8:.1f}" x2="{x+s*0.85:.1f}" y2="{y+s*0.8:.1f}"/>'
                f'<line x1="{x+s*0.2:.1f}" y1="{y+s*0.8:.1f}" x2="{x+s*0.2:.1f}" y2="{y+s*0.15:.1f}"/>'
                f'<line x1="{x+s*0.2:.1f}" y1="{y+s*0.8:.1f}" x2="{x+s*0.72:.1f}" y2="{y+s*0.28:.1f}" stroke-dasharray="2.5,2"/>'
                f'<rect x="{x+s*0.2:.1f}" y="{y+s*0.64:.1f}" width="{s*0.16:.1f}" height="{s*0.16:.1f}"/>'
                f"</g>"
            )
        # switch_gate
        return (
            f'<g stroke="{c}" stroke-width="1.5" fill="none">'
            f'<circle cx="{x+s*0.2:.1f}" cy="{cy:.1f}" r="{s*0.1:.1f}" fill="{c}"/>'
            f'<circle cx="{x+s*0.8:.1f}" cy="{y+s*0.28:.1f}" r="{s*0.09:.1f}"/>'
            f'<circle cx="{x+s*0.8:.1f}" cy="{y+s*0.72:.1f}" r="{s*0.09:.1f}"/>'
            f'<line x1="{x+s*0.28:.1f}" y1="{cy:.1f}" x2="{x+s*0.72:.1f}" y2="{y+s*0.32:.1f}"/>'
            f"</g>"
        )

    def to_svg(self) -> str:
        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width:g}" height="{self.height:g}" viewBox="0 0 {self.width:g} {self.height:g}">',
            f'<title>{escape(self.title)}</title>',
            '<defs>'
            '<marker id="vrk-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
            '<path d="M 0 0 L 10 5 L 0 10 z" fill="#475569"/>'
            '</marker>'
            '</defs>',
            f'<rect x="0" y="0" width="{self.width:g}" height="{self.height:g}" fill="{self.bg_color}"/>',
        ]
        for el in self.elements:
            k = el["kind"]
            if k == "group":
                pal = _palette(el["role"])
                dash = ' stroke-dasharray="5,4"' if el["dashed"] else ""
                parts.append(
                    f'<rect x="{el["x"]:g}" y="{el["y"]:g}" width="{el["w"]:g}" height="{el["h"]:g}" '
                    f'rx="{el["rx"]:g}" fill="{pal["fill"]}" stroke="{pal["stroke"]}" stroke-width="1.2"{dash}/>'
                )
                if el["label"]:
                    parts.append(
                        f'<text x="{el["x"]+8:g}" y="{el["y"]+el["font_size"]+4:g}" '
                        f'font-family="{self.font_family}" font-size="{el["font_size"]:g}" font-weight="600" '
                        f'fill="{pal["text"]}">{escape(el["label"])}</text>'
                    )
            elif k == "box":
                pal = _palette(el["role"])
                cx = el["x"] + el["w"] / 2.0
                cy = el["y"] + el["h"] / 2.0
                parts.append(
                    f'<rect x="{el["x"]:g}" y="{el["y"]:g}" width="{el["w"]:g}" height="{el["h"]:g}" '
                    f'rx="{el["rx"]:g}" fill="{pal["fill"]}" stroke="{pal["stroke"]}" stroke-width="{el["stroke_width"]:g}"/>'
                )
                if el["sublabel"]:
                    parts.append(
                        f'<text x="{cx:g}" y="{cy-2:g}" text-anchor="middle" font-family="{self.font_family}" '
                        f'font-size="{el["font_size"]:g}" font-weight="600" fill="{pal["text"]}">{escape(el["label"])}</text>'
                    )
                    sub_fs = max(7.0, el["font_size"] - 1.5)
                    parts.append(
                        f'<text x="{cx:g}" y="{cy+sub_fs+2:g}" text-anchor="middle" font-family="{self.font_family}" '
                        f'font-size="{sub_fs:g}" fill="{pal["text"]}" opacity="0.82">{escape(el["sublabel"])}</text>'
                    )
                else:
                    parts.append(
                        f'<text x="{cx:g}" y="{cy+el["font_size"]*0.35:g}" text-anchor="middle" font-family="{self.font_family}" '
                        f'font-size="{el["font_size"]:g}" font-weight="600" fill="{pal["text"]}">{escape(el["label"])}</text>'
                    )
            elif k == "arrow":
                dash = ' stroke-dasharray="4,3"' if el["dashed"] else ""
                parts.append(
                    f'<line x1="{el["x1"]:g}" y1="{el["y1"]:g}" x2="{el["x2"]:g}" y2="{el["y2"]:g}" '
                    f'stroke="{el["color"]}" stroke-width="{el["stroke_width"]:g}"{dash} marker-end="url(#vrk-arrow)"/>'
                )
                if el["label"]:
                    mx = (el["x1"] + el["x2"]) / 2.0
                    my = (el["y1"] + el["y2"]) / 2.0 - 4.0
                    parts.append(
                        f'<text x="{mx:g}" y="{my:g}" text-anchor="middle" font-family="{self.font_family}" '
                        f'font-size="{el["font_size"]:g}" fill="{el["color"]}">{escape(el["label"])}</text>'
                    )
            elif k == "icon":
                parts.append(self._render_icon_svg(el))
            elif k == "text":
                weight = "700" if el["bold"] else "400"
                parts.append(
                    f'<text x="{el["x"]:g}" y="{el["y"]:g}" text-anchor="{el["anchor"]}" '
                    f'font-family="{self.font_family}" font-size="{el["font_size"]:g}" font-weight="{weight}" '
                    f'fill="{el["color"]}">{escape(el["text"])}</text>'
                )
        parts.append("</svg>")
        return "\n".join(parts) + "\n"

    def save_svg(self, out_path: PathLike) -> pathlib.Path:
        out = pathlib.Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(self.to_svg(), encoding="utf-8")
        return out

    def to_drawio_xml(self) -> str:
        """Export editable Draw.io (`mxfile`) XML with matching boxes, groups, and arrows."""
        cells = [
            '<mxCell id="0"/>',
            '<mxCell id="1" parent="0"/>',
        ]
        cid = 2
        for el in self.elements:
            k = el["kind"]
            if k in ("group", "box"):
                pal = _palette(el["role"])
                lbl = el["label"] if not el.get("sublabel") else f"{el['label']}\n{el['sublabel']}"
                dashed = "dashed=1;" if el.get("dashed") else ""
                valign = "verticalAlign=top;align=left;spacingLeft=8;" if k == "group" else "verticalAlign=middle;align=center;"
                style = (
                    f"rounded=1;whiteSpace=wrap;html=0;fillColor={pal['fill']};strokeColor={pal['stroke']};"
                    f"fontColor={pal['text']};fontSize={el['font_size']:g};{dashed}{valign}"
                )
                cells.append(
                    f'<mxCell id="{cid}" value="{escape(lbl)}" style="{style}" vertex="1" parent="1">'
                    f'<mxGeometry x="{el["x"]:g}" y="{el["y"]:g}" width="{el["w"]:g}" height="{el["h"]:g}" as="geometry"/>'
                    f"</mxCell>"
                )
                cid += 1
            elif k == "arrow":
                dashed = "dashed=1;" if el["dashed"] else ""
                style = f"endArrow=block;strokeColor={el['color']};strokeWidth={el['stroke_width']:g};{dashed}fontSize={el['font_size']:g};"
                cells.append(
                    f'<mxCell id="{cid}" value="{escape(el["label"])}" style="{style}" edge="1" parent="1">'
                    f'<mxGeometry relative="1" as="geometry">'
                    f'<mxPoint x="{el["x1"]:g}" y="{el["y1"]:g}" as="sourcePoint"/>'
                    f'<mxPoint x="{el["x2"]:g}" y="{el["y2"]:g}" as="targetPoint"/>'
                    f"</mxGeometry></mxCell>"
                )
                cid += 1
            elif k == "text":
                style = f"text;strokeColor=none;fillColor=none;fontColor={el['color']};fontSize={el['font_size']:g};align=center;"
                cells.append(
                    f'<mxCell id="{cid}" value="{escape(el["text"])}" style="{style}" vertex="1" parent="1">'
                    f'<mxGeometry x="{el["x"]-40:g}" y="{el["y"]-10:g}" width="80" height="20" as="geometry"/>'
                    f"</mxCell>"
                )
                cid += 1
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<mxfile host="vrk.paperfig"><diagram name="{escape(self.title)}">'
            f'<mxGraphModel page="1" pageWidth="{int(self.width)}" pageHeight="{int(self.height)}">'
            f'<root>{"".join(cells)}</root>'
            "</mxGraphModel></diagram></mxfile>\n"
        )

    def save_drawio_xml(self, out_path: PathLike) -> pathlib.Path:
        out = pathlib.Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(self.to_drawio_xml(), encoding="utf-8")
        return out


def _estimate_text_bbox(text: str, x: float, y: float, font_size: float, anchor: str) -> Tuple[float, float, float, float]:
    w = max(font_size * 0.6, len(text) * font_size * 0.56)
    h = font_size * 1.15
    if anchor == "middle":
        x0 = x - w / 2.0
    elif anchor == "end":
        x0 = x - w
    else:
        x0 = x
    return (x0, y - font_size * 0.85, x0 + w, y - font_size * 0.85 + h)


def _boxes_overlap(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float]) -> bool:
    return (a[0] < b[2] - 1.0) and (b[0] < a[2] - 1.0) and (a[1] < b[3] - 1.0) and (b[1] < a[3] - 1.0)


def _parse_float_attr(val: Optional[str], default: float = 0.0) -> float:
    if not val:
        return default
    m = re.search(r"[-+]?\d+(?:\.\d+)?", val)
    return float(m.group(0)) if m else default


def _lint_svg(
    svg_path: pathlib.Path,
    *,
    tex_dir: Optional[PathLike] = None,
    min_font_pt: float = 7.0,
    max_whitespace_ratio: float = 0.48,
) -> Dict[str, Any]:
    raw = svg_path.read_text(encoding="utf-8", errors="ignore")
    root = ET.fromstring(raw)
    findings: List[Dict[str, Any]] = []

    vb = root.attrib.get("viewBox")
    if vb:
        parts = [float(p) for p in re.split(r"[\s,]+", vb.strip()) if p]
        cw, ch = (parts[2], parts[3]) if len(parts) == 4 else (0.0, 0.0)
    else:
        cw = _parse_float_attr(root.attrib.get("width"))
        ch = _parse_float_attr(root.attrib.get("height"))

    text_boxes: List[Tuple[str, Tuple[float, float, float, float]]] = []
    svg_labels: List[str] = []
    occupied_rects: List[Tuple[float, float, float, float]] = []

    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag == "rect":
            rx = _parse_float_attr(elem.attrib.get("x"))
            ry = _parse_float_attr(elem.attrib.get("y"))
            rw = _parse_float_attr(elem.attrib.get("width"))
            rh = _parse_float_attr(elem.attrib.get("height"))
            # Ignore full-canvas background rect
            if cw > 0 and ch > 0 and rw >= cw * 0.98 and rh >= ch * 0.98:
                continue
            if rw > 0 and rh > 0:
                occupied_rects.append((rx, ry, rx + rw, ry + rh))
                if cw > 0 and ch > 0 and (rx < -0.5 or ry < -0.5 or rx + rw > cw + 0.5 or ry + rh > ch + 0.5):
                    findings.append({
                        "code": "element_clipping",
                        "severity": "error",
                        "message": f"Rect ({rx:.1f},{ry:.1f},{rw:.1f},{rh:.1f}) extends outside canvas ({cw:g}x{ch:g})",
                    })
        elif tag == "text":
            txt = "".join(elem.itertext()).strip()
            if not txt:
                continue
            svg_labels.append(txt)
            fs = _parse_float_attr(elem.attrib.get("font-size"), 10.0)
            if fs < min_font_pt:
                findings.append({
                    "code": "font_too_small",
                    "severity": "error",
                    "message": f"Text '{txt[:30]}' font-size {fs:g}pt < min {min_font_pt:g}pt",
                })
            tx = _parse_float_attr(elem.attrib.get("x"))
            ty = _parse_float_attr(elem.attrib.get("y"))
            anchor = elem.attrib.get("text-anchor", "start")
            tb = _estimate_text_bbox(txt, tx, ty, fs, anchor)
            occupied_rects.append(tb)
            if cw > 0 and ch > 0 and (tb[0] < -1.0 or tb[1] < -1.0 or tb[2] > cw + 1.0 or tb[3] > ch + 1.0):
                findings.append({
                    "code": "text_clipping",
                    "severity": "warn",
                    "message": f"Text '{txt[:30]}' may clip canvas boundary ({cw:g}x{ch:g})",
                })
            for prev_txt, prev_tb in text_boxes:
                if _boxes_overlap(tb, prev_tb):
                    findings.append({
                        "code": "text_overlap",
                        "severity": "error",
                        "message": f"Text '{txt[:20]}' overlaps '{prev_txt[:20]}'",
                    })
            text_boxes.append((txt, tb))

    whitespace_ratio = 1.0
    if cw > 0 and ch > 0 and occupied_rects:
        min_x = max(0.0, min(b[0] for b in occupied_rects))
        min_y = max(0.0, min(b[1] for b in occupied_rects))
        max_x = min(cw, max(b[2] for b in occupied_rects))
        max_y = min(ch, max(b[3] for b in occupied_rects))
        bbox_area = max(0.0, max_x - min_x) * max(0.0, max_y - min_y)
        whitespace_ratio = max(0.0, min(1.0, 1.0 - bbox_area / (cw * ch)))
        if whitespace_ratio > max_whitespace_ratio:
            findings.append({
                "code": "excessive_whitespace",
                "severity": "warn",
                "message": f"Whitespace margin ratio {whitespace_ratio:.2f} exceeds {max_whitespace_ratio:.2f}",
            })

    # Optional cross-check of math-like symbols in SVG labels vs .tex directory
    symbol_mismatches: List[str] = []
    if tex_dir is not None:
        td = pathlib.Path(tex_dir)
        tex_paths = [td] if td.is_file() else sorted(td.rglob("*.tex")) if td.is_dir() else []
        if tex_paths:
            all_tex = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in tex_paths)
            tex_syms = extract_tex_symbols(all_tex)
            for lbl in svg_labels:
                if "_" in lbl or "\\" in lbl:
                    norm = lbl.replace("{", "").replace("}", "").strip()
                    if norm not in tex_syms and not any(tok in tex_syms for tok in re.findall(r"\\[a-zA-Z]+|[A-Za-z]+_[A-Za-z0-9]+", norm)):
                        symbol_mismatches.append(norm)
            for sym in symbol_mismatches:
                findings.append({
                    "code": "symbol_not_in_tex",
                    "severity": "info",
                    "message": f"Figure symbol '{sym}' not matched in scanned .tex math expressions",
                })

    errors = sum(1 for f in findings if f["severity"] == "error")
    warnings = sum(1 for f in findings if f["severity"] == "warn")
    return {
        "ok": errors == 0,
        "path": str(svg_path),
        "kind": "svg",
        "width": cw,
        "height": ch,
        "whitespace_ratio": round(whitespace_ratio, 4),
        "text_count": len(text_boxes),
        "errors": errors,
        "warnings": warnings,
        "findings": findings,
    }


def _lint_raster(path: pathlib.Path, *, max_whitespace_ratio: float = 0.48) -> Dict[str, Any]:
    from ..viz._deps import require_numpy_pil

    np, Image = require_numpy_pil()
    arr = np.asarray(Image.open(path).convert("RGB"))
    h, w, _ = arr.shape
    non_white = (arr.min(axis=2) < 245)
    occupied_frac = float(non_white.mean())
    ys, xs = np.where(non_white)
    findings: List[Dict[str, Any]] = []
    if ys.size == 0:
        bbox_ws = 1.0
        findings.append({"code": "blank_image", "severity": "error", "message": "Image appears completely blank/white"})
    else:
        bbox_area = float((ys.max() - ys.min() + 1) * (xs.max() - xs.min() + 1))
        bbox_ws = max(0.0, 1.0 - bbox_area / float(h * w))
        if bbox_ws > max_whitespace_ratio:
            findings.append({
                "code": "excessive_whitespace",
                "severity": "warn",
                "message": f"White margin ratio {bbox_ws:.2f} exceeds {max_whitespace_ratio:.2f}",
            })
        edge_touch = int(non_white[0, :].sum() + non_white[-1, :].sum() + non_white[:, 0].sum() + non_white[:, -1].sum())
        if edge_touch > (w + h) * 0.05:
            findings.append({
                "code": "edge_bleed",
                "severity": "warn",
                "message": f"Content touches image borders ({edge_touch} dark border pixels)",
            })
    errors = sum(1 for f in findings if f["severity"] == "error")
    warnings = sum(1 for f in findings if f["severity"] == "warn")
    return {
        "ok": errors == 0,
        "path": str(path),
        "kind": "raster",
        "width": w,
        "height": h,
        "occupied_pixel_ratio": round(occupied_frac, 4),
        "whitespace_ratio": round(bbox_ws, 4),
        "errors": errors,
        "warnings": warnings,
        "findings": findings,
    }


def lint_figure(
    path: PathLike,
    *,
    tex_dir: Optional[PathLike] = None,
    min_font_pt: float = 7.0,
    max_whitespace_ratio: float = 0.48,
) -> Dict[str, Any]:
    """Lint an SVG (pure stdlib) or raster image (lazy `[viz]`) for publication defects."""
    p = pathlib.Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Figure file not found: {p}")
    if p.suffix.lower() == ".svg":
        return _lint_svg(p, tex_dir=tex_dir, min_font_pt=min_font_pt, max_whitespace_ratio=max_whitespace_ratio)
    return _lint_raster(p, max_whitespace_ratio=max_whitespace_ratio)
