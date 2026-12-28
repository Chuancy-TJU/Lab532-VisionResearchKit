"""Zero-CDN interactive HTML gallery for animated GIF / WebP / APNG comparisons (pure stdlib)."""
from __future__ import annotations

import base64
import html
import mimetypes
import os
from pathlib import Path
from typing import Any, Sequence


def _encode_data_uri(path: Path) -> str:
    mime, _ = mimetypes.guess_type(str(path))
    if not mime:
        ext = path.suffix.lower()
        mime = {
            ".gif": "image/gif",
            ".webp": "image/webp",
            ".png": "image/png",
            ".apng": "image/apng",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
        }.get(ext, "application/octet-stream")
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{data}"


def _resolve_src(raw_src: str | Path, out_dir: Path, standalone: bool) -> str:
    s = str(raw_src)
    if s.startswith(("data:", "http://", "https://")):
        return s
    p = Path(s)
    if not p.is_absolute():
        p = (out_dir / p).resolve()
    if standalone:
        return _encode_data_uri(p)
    try:
        rel = os.path.relpath(p, out_dir.resolve())
        return Path(rel).as_posix()
    except ValueError:
        return p.as_posix()


def build_animation_gallery(
    out_html: str | Path,
    sections: Sequence[dict[str, Any]],
    title: str = "Animation Gallery",
    subtitle: str = "",
    badge: str = "",
    columns: int = 2,
    standalone: bool = False,
) -> Path:
    """Build a pure-offline, zero-CDN HTML gallery for side-by-side animated GIF/WebP comparisons."""
    out_path = Path(out_html).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    default_cols = 1 if int(columns) <= 1 else 2

    sec_html_parts: list[str] = []
    card_idx = 0
    for sec in sections:
        sec_title = html.escape(str(sec.get("title", "")))
        sec_sub = html.escape(str(sec.get("subtitle", "")))
        sec_cols = int(sec.get("columns", default_cols))
        col_cls = "cols-1" if sec_cols <= 1 else "cols-2"

        cards_html: list[str] = []
        for item in sec.get("items", []):
            item_title = html.escape(str(item.get("title", f"Item {card_idx + 1}")))
            item_badge = str(item.get("badge", "")).strip()
            item_cap = html.escape(str(item.get("caption", "")))
            item_tags = item.get("tags") or []
            src = _resolve_src(item["src"], out_path.parent, standalone=standalone)
            src_esc = html.escape(src, quote=True)

            badge_html = f'<span class="card-badge">{html.escape(item_badge)}</span>' if item_badge else ""
            tags_html = (
                '<div class="tags">'
                + "".join(f'<span class="tag">{html.escape(str(t))}</span>' for t in item_tags)
                + "</div>"
                if item_tags
                else ""
            )
            cap_html = f'<p class="caption">{item_cap}</p>' if item_cap else ""
            cards_html.append(
                f"""
        <article class="card" data-card-id="{card_idx}">
          <div class="card-head">
            <div class="card-title-wrap">
              <h3 class="card-title">{item_title}</h3>
              {badge_html}
            </div>
            <div class="card-actions">
              <button class="btn btn-sm freeze-btn" type="button" data-action="freeze" title="冻结/恢复当前帧">冻结</button>
              <button class="btn btn-sm" type="button" data-action="zoom" title="放大检视">放大</button>
            </div>
          </div>
          <div class="media-wrap" data-action="zoom">
            <img class="anim-img" src="{src_esc}" data-base-src="{src_esc}" alt="{item_title}" loading="lazy" decoding="async" />
            <canvas class="freeze-canvas" hidden></canvas>
          </div>
          {cap_html}
          {tags_html}
        </article>"""
            )
            card_idx += 1

        sec_sub_html = f'<p class="section-sub">{sec_sub}</p>' if sec_sub else ""
        sec_html_parts.append(
            f"""
    <section class="section">
      <div class="section-head">
        <h2>{sec_title}</h2>
        {sec_sub_html}
      </div>
      <div class="grid {col_cls}" data-default-cols="{sec_cols}">
        {''.join(cards_html)}
      </div>
    </section>"""
        )

    sub_html = f'<p class="subtitle">{html.escape(subtitle)}</p>' if subtitle else ""
    badge_html = f'<span class="badge">{html.escape(badge)}</span>' if badge else ""
    active_1 = " active" if default_cols == 1 else ""
    active_2 = " active" if default_cols >= 2 else ""

    page_html = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)}</title>
  <style>
    :root {{ --bg:#f6f7fb; --surface:#fff; --surface-2:#eef1f7; --border:#d9dee8; --text:#18202c; --muted:#5a6678; --accent:#2563eb; --accent-soft:rgba(37,99,235,0.12); }}
    @media (prefers-color-scheme: dark) {{ :root {{ --bg:#0f1218; --surface:#171b24; --surface-2:#1f2532; --border:#2c3547; --text:#eef2f8; --muted:#98a4b8; --accent:#60a5fa; --accent-soft:rgba(96,165,250,0.16); }} }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif; background:var(--bg); color:var(--text); line-height:1.45; }}
    .wrap {{ max-width:1680px; margin:0 auto; padding:20px 22px 48px; }}
    .topbar {{ display:flex; flex-wrap:wrap; align-items:flex-start; justify-content:space-between; gap:14px; padding-bottom:16px; border-bottom:1px solid var(--border); margin-bottom:22px; }}
    .title-row {{ display:flex; align-items:center; flex-wrap:wrap; gap:10px; }}
    h1 {{ margin:0; font-size:21px; font-weight:700; }}
    .badge {{ padding:2px 9px; border-radius:999px; font-size:12px; font-weight:600; color:var(--accent); background:var(--accent-soft); border:1px solid var(--accent); }}
    .subtitle {{ margin:6px 0 0; font-size:13px; color:var(--muted); }}
    .toolbar {{ display:flex; flex-wrap:wrap; gap:8px; }}
    .btn {{ border:1px solid var(--border); background:var(--surface); color:var(--text); padding:6px 12px; border-radius:8px; font-size:12.5px; font-weight:600; cursor:pointer; }}
    .btn:hover {{ background:var(--surface-2); }}
    .btn.active {{ background:var(--accent-soft); border-color:var(--accent); color:var(--accent); }}
    .btn-sm {{ padding:3px 9px; font-size:11.5px; border-radius:6px; }}
    .section {{ margin-bottom:28px; }}
    .section-head h2 {{ margin:0; font-size:16.5px; font-weight:700; }}
    .section-sub {{ margin:3px 0 0; font-size:12.5px; color:var(--muted); }}
    .grid {{ display:grid; gap:16px; align-items:start; }}
    .grid.cols-1 {{ grid-template-columns:1fr; }}
    .grid.cols-2 {{ grid-template-columns:repeat(2,minmax(0,1fr)); }}
    @media (max-width:980px) {{ .grid.cols-2 {{ grid-template-columns:1fr; }} }}
    .card {{ background:var(--surface); border:1px solid var(--border); border-radius:12px; padding:12px; min-width:0; }}
    .card-head {{ display:flex; align-items:center; justify-content:space-between; gap:10px; margin-bottom:9px; }}
    .card-title-wrap {{ display:flex; align-items:center; flex-wrap:wrap; gap:8px; min-width:0; }}
    .card-title {{ margin:0; font-size:14px; font-weight:650; }}
    .card-badge {{ font-size:11px; font-weight:600; padding:1px 7px; border-radius:999px; background:var(--surface-2); color:var(--muted); border:1px solid var(--border); }}
    .card-actions {{ display:flex; gap:6px; flex-shrink:0; }}
    .media-wrap {{ background:#101319; border-radius:8px; overflow:hidden; cursor:zoom-in; border:1px solid var(--border); }}
    .media-wrap img, .media-wrap canvas {{ display:block; width:100%; height:auto; }}
    body.crisp img, body.crisp canvas {{ image-rendering:pixelated; image-rendering:crisp-edges; }}
    .caption {{ margin:9px 0 0; font-size:12.5px; color:var(--muted); }}
    .tags {{ display:flex; flex-wrap:wrap; gap:6px; margin-top:8px; }}
    .tag {{ font-size:11px; padding:1px 7px; border-radius:6px; background:var(--surface-2); color:var(--muted); }}
    .lightbox {{ position:fixed; inset:0; background:rgba(8,10,14,0.88); display:none; align-items:center; justify-content:center; padding:24px; z-index:999; }}
    .lightbox.open {{ display:flex; }}
    .lightbox-inner {{ max-width:96vw; max-height:94vh; display:flex; flex-direction:column; gap:10px; align-items:center; }}
    .lightbox-head {{ width:100%; display:flex; justify-content:space-between; align-items:center; color:#f1f5f9; font-size:14px; font-weight:600; gap:16px; }}
    .lightbox img {{ max-width:96vw; max-height:84vh; width:auto; height:auto; border-radius:8px; border:1px solid #334155; background:#101319; }}
  </style>
</head>
<body>
  <div class="wrap">
    <header class="topbar">
      <div><div class="title-row"><h1>{html.escape(title)}</h1>{badge_html}</div>{sub_html}</div>
      <div class="toolbar">
        <button class="btn{active_1}" id="btn-col-1" type="button">1 列大图</button>
        <button class="btn{active_2}" id="btn-col-2" type="button">2 列并排</button>
        <button class="btn" id="btn-crisp" type="button">像素锐化</button>
        <button class="btn" id="btn-sync" type="button">同步重播</button>
      </div>
    </header>
    {''.join(sec_html_parts)}
  </div>
  <div class="lightbox" id="lightbox" role="dialog" aria-modal="true">
    <div class="lightbox-inner">
      <div class="lightbox-head"><span id="lb-title"></span><button class="btn btn-sm" id="lb-close" type="button">关闭 (Esc)</button></div>
      <img id="lb-img" alt="" />
    </div>
  </div>
  <script>
    (function () {{
      const grids = Array.from(document.querySelectorAll('.grid'));
      const btn1 = document.getElementById('btn-col-1');
      const btn2 = document.getElementById('btn-col-2');
      const btnCrisp = document.getElementById('btn-crisp');
      const btnSync = document.getElementById('btn-sync');
      const lb = document.getElementById('lightbox');
      const lbImg = document.getElementById('lb-img');
      const lbTitle = document.getElementById('lb-title');
      function setCols(n) {{
        grids.forEach(g => {{ g.classList.toggle('cols-1', n === 1); g.classList.toggle('cols-2', n === 2); }});
        btn1.classList.toggle('active', n === 1); btn2.classList.toggle('active', n === 2);
      }}
      btn1.addEventListener('click', () => setCols(1));
      btn2.addEventListener('click', () => setCols(2));
      btnCrisp.addEventListener('click', () => {{ btnCrisp.classList.toggle('active', document.body.classList.toggle('crisp')); }});
      function unfreezeCard(card) {{
        const img = card.querySelector('.anim-img'), cvs = card.querySelector('.freeze-canvas'), fb = card.querySelector('.freeze-btn');
        if (!img || !cvs) return; cvs.hidden = true; img.hidden = false; if (fb) {{ fb.textContent = '冻结'; fb.classList.remove('active'); }}
      }}
      btnSync.addEventListener('click', () => {{
        const ts = Date.now();
        document.querySelectorAll('.card').forEach(card => {{
          unfreezeCard(card); const img = card.querySelector('.anim-img'); const base = img.dataset.baseSrc || img.src;
          if (base.startsWith('data:')) {{ img.src = ''; requestAnimationFrame(() => {{ img.src = base; }}); }}
          else {{ img.src = base + (base.includes('?') ? '&' : '?') + '_sync=' + ts; }}
        }});
      }});
      document.querySelectorAll('.card').forEach(card => {{
        const img = card.querySelector('.anim-img'), cvs = card.querySelector('.freeze-canvas'), fb = card.querySelector('.freeze-btn');
        if (fb) fb.addEventListener('click', (e) => {{
          e.stopPropagation();
          if (!cvs.hidden) {{ unfreezeCard(card); return; }}
          if (!img.complete || img.naturalWidth === 0) return;
          cvs.width = img.naturalWidth; cvs.height = img.naturalHeight;
          cvs.getContext('2d').drawImage(img, 0, 0); img.hidden = true; cvs.hidden = false;
          fb.textContent = '恢复'; fb.classList.add('active');
        }});
        card.querySelectorAll('[data-action="zoom"]').forEach(el => el.addEventListener('click', () => {{
          lbTitle.textContent = card.querySelector('.card-title').textContent; lbImg.src = img.src; lb.classList.add('open');
        }}));
      }});
      function closeLb() {{ lb.classList.remove('open'); lbImg.removeAttribute('src'); }}
      document.getElementById('lb-close').addEventListener('click', closeLb);
      lb.addEventListener('click', (e) => {{ if (e.target === lb) closeLb(); }});
      document.addEventListener('keydown', (e) => {{ if (e.key === 'Escape') closeLb(); }});
    }})();
  </script>
</body>
</html>
"""
    out_path.write_text(page_html, encoding="utf-8")
    return out_path
