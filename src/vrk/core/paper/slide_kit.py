"""Zero-CDN offline 16:9 HTML slide deck generator from Markdown (pure Python stdlib)."""
from __future__ import annotations

import base64
import html
import mimetypes
import pathlib
import re
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Union

PathLike = Union[str, pathlib.Path]

_IMG_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")
_CODE_RE = re.compile(r"`([^`]+)`")


@dataclass
class Slide:
    title: str
    bullets: List[str] = field(default_factory=list)
    images: List[tuple] = field(default_factory=list)  # List[(alt, src)]
    table_html: str = ""
    notes: str = ""


def _inline_md(text: str) -> str:
    esc = html.escape(text)
    esc = _BOLD_RE.sub(r"<strong>\1</strong>", esc)
    esc = _CODE_RE.sub(r"<code>\1</code>", esc)
    return esc


def _render_table_html(lines: Sequence[str]) -> str:
    if len(lines) < 2:
        return ""
    rows = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in lines if ln.strip()]
    if len(rows) < 2:
        return ""
    head = rows[0]
    body = [r for r in rows[2:]] if all(set(c) <= {"-", ":", " "} for c in rows[1]) else rows[1:]
    th = "".join(f"<th>{_inline_md(c)}</th>" for c in head)
    trs = "".join("<tr>" + "".join(f"<td>{_inline_md(c)}</td>" for c in r) + "</tr>" for r in body)
    return f'<table class="slide-table"><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table>'


def parse_markdown_slides(md_text: str) -> List[Slide]:
    """Split Markdown by `---` lines into structured `Slide` objects."""
    chunks = re.split(r"(?m)^\s*---\s*$", md_text.strip())
    slides: List[Slide] = []
    for chunk in chunks:
        raw_lines = [ln.rstrip() for ln in chunk.splitlines()]
        if not any(ln.strip() for ln in raw_lines):
            continue
        title = ""
        bullets: List[str] = []
        images: List[tuple] = []
        table_lines: List[str] = []
        notes: List[str] = []
        for ln in raw_lines:
            st = ln.strip()
            if not st:
                continue
            if st.startswith("#") and not title:
                title = st.lstrip("#").strip()
                continue
            if st.startswith(">"):
                notes.append(st[1:].strip())
                continue
            if st.startswith("|") and st.endswith("|"):
                table_lines.append(st)
                continue
            im = _IMG_RE.search(st)
            if im:
                images.append((im.group(1), im.group(2).strip()))
                leftover = _IMG_RE.sub("", st).strip()
                if leftover:
                    bullets.append(leftover)
                continue
            if st.startswith(("- ", "* ")):
                bullets.append(st[2:].strip())
            else:
                bullets.append(st)
        slides.append(Slide(
            title=title or f"Slide {len(slides) + 1}",
            bullets=bullets,
            images=images,
            table_html=_render_table_html(table_lines),
            notes=" ".join(notes),
        ))
    return slides


def _resolve_image_src(src: str, base_dir: Optional[pathlib.Path], embed_images: bool) -> str:
    if src.startswith(("data:", "http://", "https://")):
        return src
    if not embed_images or base_dir is None:
        return src
    p = pathlib.Path(src)
    if not p.is_absolute():
        p = base_dir / src
    if not p.is_file():
        return src
    mime, _ = mimetypes.guess_type(str(p))
    mime = mime or "application/octet-stream"
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def build_slide_deck(
    md_or_slides: Union[str, Sequence[Slide]],
    out_path: PathLike,
    *,
    title: str = "VRK Slide Deck",
    base_dir: Optional[PathLike] = None,
    embed_images: bool = False,
) -> pathlib.Path:
    """Build a standalone zero-CDN 16:9 HTML slide deck with print-to-PDF support."""
    slides = parse_markdown_slides(md_or_slides) if isinstance(md_or_slides, str) else list(md_or_slides)
    bdir = pathlib.Path(base_dir) if base_dir is not None else None
    out = pathlib.Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    sections: List[str] = []
    thumbs: List[str] = []
    for i, sl in enumerate(slides):
        active = " active" if i == 0 else ""
        bullets_html = (
            "<ul>" + "".join(f"<li>{_inline_md(b)}</li>" for b in sl.bullets) + "</ul>"
            if sl.bullets
            else ""
        )
        imgs_html = ""
        if sl.images:
            figs = []
            for alt, raw_src in sl.images:
                src = _resolve_image_src(raw_src, bdir, embed_images)
                cap = f"<figcaption>{html.escape(alt)}</figcaption>" if alt else ""
                figs.append(f'<figure class="slide-fig"><img src="{html.escape(src)}" alt="{html.escape(alt)}" class="zoomable">{cap}</figure>')
            imgs_html = f'<div class="slide-media">{"".join(figs)}</div>'
        notes_html = f'<div class="slide-notes">{_inline_md(sl.notes)}</div>' if sl.notes else ""
        body_cls = "slide-body split" if (sl.images and (sl.bullets or sl.table_html)) else "slide-body"
        sections.append(
            f'<section class="slide{active}" data-idx="{i}">'
            f'<div class="slide-head"><h1>{_inline_md(sl.title)}</h1><span class="slide-num">{i+1} / {len(slides)}</span></div>'
            f'<div class="{body_cls}"><div class="slide-text">{bullets_html}{sl.table_html}</div>{imgs_html}</div>'
            f'{notes_html}'
            f"</section>"
        )
        thumbs.append(f'<button class="ov-card" data-jump="{i}"><strong>{i+1}.</strong> {html.escape(sl.title)}</button>')

    doc = f"""<!doctype html>
<html lang="zh-CN" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
:root {{
  --bg:#0d1117; --card:#161b22; --border:#30363d; --text:#e6edf3; --muted:#8b949e; --accent:#58a6ff;
  --sans:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"PingFang SC","Microsoft YaHei",sans-serif;
  --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
}}
[data-theme="light"] {{
  --bg:#f4f6f9; --card:#ffffff; --border:#d0d7de; --text:#1f2328; --muted:#57606a; --accent:#0969da;
}}
* {{ box-sizing:border-box; }}
html,body {{ margin:0; padding:0; width:100%; height:100%; background:var(--bg); color:var(--text); font-family:var(--sans); }}
.deck {{ display:flex; align-items:center; justify-content:center; width:100vw; height:100vh; padding:18px 18px 54px; }}
.slide {{ display:none; flex-direction:column; width:min(96vw, calc((100vh - 76px) * 16 / 9)); aspect-ratio:16/9; background:var(--card); border:1px solid var(--border); border-radius:14px; padding:34px 44px; overflow:hidden; box-shadow:0 18px 48px rgba(0,0,0,0.28); }}
.slide.active {{ display:flex; }}
.slide-head {{ display:flex; justify-content:space-between; align-items:baseline; border-bottom:1px solid var(--border); padding-bottom:12px; margin-bottom:20px; }}
.slide-head h1 {{ margin:0; font-size:clamp(20px,2.4vw,32px); letter-spacing:-0.01em; }}
.slide-num {{ font-family:var(--mono); font-size:13px; color:var(--muted); }}
.slide-body {{ flex:1; display:flex; flex-direction:column; gap:16px; min-height:0; overflow:auto; }}
.slide-body.split {{ display:grid; grid-template-columns:1.05fr 1fr; align-items:center; gap:24px; }}
.slide-text ul {{ margin:0; padding-left:24px; font-size:clamp(14px,1.45vw,21px); line-height:1.55; }}
.slide-text li {{ margin-bottom:10px; }}
.slide-text code {{ font-family:var(--mono); font-size:0.88em; padding:1px 5px; border-radius:4px; background:rgba(125,135,150,0.2); }}
.slide-table {{ width:100%; border-collapse:collapse; font-size:clamp(12px,1.15vw,16px); margin-top:10px; }}
.slide-table th,.slide-table td {{ border:1px solid var(--border); padding:8px 10px; text-align:left; }}
.slide-table th {{ background:rgba(88,166,255,0.12); }}
.slide-media {{ display:flex; gap:12px; justify-content:center; align-items:center; flex-wrap:wrap; max-height:100%; }}
.slide-fig {{ margin:0; text-align:center; max-width:100%; }}
.slide-fig img {{ max-width:100%; max-height:54vh; border-radius:8px; border:1px solid var(--border); cursor:zoom-in; background:#fff; }}
.slide-fig figcaption {{ margin-top:6px; font-size:12px; color:var(--muted); }}
.slide-notes {{ margin-top:12px; padding-top:8px; border-top:1px dashed var(--border); font-size:12.5px; color:var(--muted); }}
.bar {{ position:fixed; bottom:10px; left:50%; transform:translateX(-50%); display:flex; gap:8px; background:var(--card); border:1px solid var(--border); border-radius:999px; padding:6px 12px; z-index:20; align-items:center; }}
.bar button {{ background:transparent; color:var(--text); border:1px solid var(--border); border-radius:999px; padding:4px 11px; cursor:pointer; font-size:12px; }}
.bar button:hover {{ border-color:var(--accent); color:var(--accent); }}
.overview {{ display:none; position:fixed; inset:0; background:rgba(0,0,0,0.82); padding:32px; overflow:auto; z-index:30; grid-template-columns:repeat(auto-fill,minmax(220px,1fr)); gap:12px; align-content:start; }}
.overview.open {{ display:grid; }}
.ov-card {{ text-align:left; background:var(--card); color:var(--text); border:1px solid var(--border); border-radius:10px; padding:16px; cursor:pointer; font-size:14px; }}
.ov-card:hover {{ border-color:var(--accent); }}
.lightbox {{ display:none; position:fixed; inset:0; background:rgba(0,0,0,0.92); z-index:40; align-items:center; justify-content:center; flex-direction:column; gap:12px; }}
.lightbox.open {{ display:flex; }}
.lightbox img {{ max-width:94vw; max-height:84vh; background:#fff; border-radius:6px; }}
.lightbox img.pixelated {{ image-rendering:pixelated; }}
@media print {{
  html,body {{ background:#fff !important; color:#000 !important; height:auto; }}
  .deck {{ display:block; height:auto; padding:0; }}
  .slide {{ display:flex !important; width:100%; height:100vh; border:none; border-radius:0; box-shadow:none; page-break-after:always; }}
  .bar,.overview,.lightbox {{ display:none !important; }}
}}
</style>
</head>
<body>
<main class="deck">{"".join(sections)}</main>
<nav class="bar">
  <button id="prev">←</button>
  <button id="next">→</button>
  <button id="ov">概览 (O)</button>
  <button id="theme">主题</button>
  <button id="print">打印/PDF</button>
</nav>
<div id="overview" class="overview">{"".join(thumbs)}</div>
<div id="lightbox" class="lightbox">
  <img id="lb-img" alt="">
  <div style="display:flex;gap:8px;">
    <button id="lb-pix" style="padding:5px 12px;cursor:pointer;">像素锐化</button>
    <button id="lb-close" style="padding:5px 12px;cursor:pointer;">关闭 (Esc)</button>
  </div>
</div>
<script>
(() => {{
  const slides = Array.from(document.querySelectorAll(".slide"));
  const ov = document.getElementById("overview");
  const lb = document.getElementById("lightbox");
  const lbImg = document.getElementById("lb-img");
  let idx = 0;
  function show(i) {{
    if (!slides.length) return;
    idx = (i + slides.length) % slides.length;
    slides.forEach((s, j) => s.classList.toggle("active", j === idx));
  }}
  document.getElementById("prev").onclick = () => show(idx - 1);
  document.getElementById("next").onclick = () => show(idx + 1);
  document.getElementById("ov").onclick = () => ov.classList.toggle("open");
  document.getElementById("theme").onclick = () => {{
    const cur = document.documentElement.getAttribute("data-theme");
    document.documentElement.setAttribute("data-theme", cur === "dark" ? "light" : "dark");
  }};
  document.getElementById("print").onclick = () => window.print();
  ov.querySelectorAll("[data-jump]").forEach((b) => b.onclick = () => {{ show(Number(b.dataset.jump)); ov.classList.remove("open"); }});
  document.querySelectorAll(".zoomable").forEach((img) => img.onclick = () => {{
    lbImg.src = img.src; lb.classList.add("open");
  }});
  document.getElementById("lb-pix").onclick = () => lbImg.classList.toggle("pixelated");
  document.getElementById("lb-close").onclick = () => lb.classList.remove("open");
  lb.onclick = (e) => {{ if (e.target === lb) lb.classList.remove("open"); }};
  document.addEventListener("keydown", (e) => {{
    if (e.key === "Escape") {{ ov.classList.remove("open"); lb.classList.remove("open"); return; }}
    if (lb.classList.contains("open")) return;
    if (e.key === "ArrowRight" || e.key === " ") {{ e.preventDefault(); show(idx + 1); }}
    else if (e.key === "ArrowLeft") show(idx - 1);
    else if (e.key === "o" || e.key === "O") ov.classList.toggle("open");
  }});
}})();
</script>
</body>
</html>
"""
    out.write_text(doc, encoding="utf-8")
    return out
