"""Data-driven builder for offline HTML image inspectors (Slider + Blink + Sync Multi-Grid + Probe + Snapshot).

Pure NumPy + Pillow (zero cv2, zero external CDN). Automatically renders RAW/HDR/Event/Video files
via `vrk.modalities` when file paths are supplied.
"""
from __future__ import annotations

import base64
import html as html_lib
import io
import json
import warnings
from pathlib import Path
from typing import Any, Dict, List, Mapping, Sequence, Tuple

import numpy as np
from PIL import Image

_TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "inspector_template.html"

LITE_IMAGE_FORMAT = "webp"
LITE_QUALITY = 76
LITE_MIN_QUALITY = 52
LITE_QUALITY_STEP = 8
LITE_OVERVIEW_MAX_SIDE = 800
LITE_DETAIL_MAX_SIDE = 1280
LITE_MAX_SCENE_HTML_MB = 2.0
LITE_MAX_STANDALONE_HTML_MB = 4.0
_OVERVIEW_VIEW_IDS = frozenset({"full", "overview", "whole", "global"})
_STANDARD_IMG_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"})

_THEME_FALLBACK_STYLE = """<style>
    :root {
      --background: #f6f7f9;
      --card: #ffffff;
      --border: #dfe3e8;
      --foreground: #14181f;
      --muted-foreground: #5c6573;
      --primary: #0b6ef3;
      --primary-foreground: #ffffff;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --background: #0f1218;
        --card: #171b24;
        --border: #2a3140;
        --foreground: #e8ecf4;
        --muted-foreground: #96a0b2;
        --primary: #3b82f6;
        --primary-foreground: #ffffff;
      }
    }
  </style>"""


def _load_rgb_array(src: np.ndarray | str | Path, ev: float = 0.0) -> np.ndarray:
    if isinstance(src, np.ndarray):
        if src.ndim == 2:
            return np.stack([src, src, src], axis=-1).astype(np.uint8)
        return np.ascontiguousarray(src.astype(np.uint8))
    p = Path(src)
    if not p.exists():
        raise FileNotFoundError(f"Input not found: {p}")
    if p.is_file() and p.suffix.lower() in _STANDARD_IMG_EXTS and abs(float(ev)) < 1e-6:
        return np.asarray(Image.open(str(p)).convert("RGB"), dtype=np.uint8)
    # Delegate RAW / Event / HDR / Video / EV-shifted files to vrk.modalities
    from ...registry import REGISTRY

    mod_name = REGISTRY.detect_modality_for_path(p)
    adapter = REGISTRY.get_modality(mod_name)
    sample = adapter.load(p)
    return np.ascontiguousarray(adapter.to_preview(sample, ev=ev).astype(np.uint8))


def _resolve_max_side(
    max_side: int | Mapping[str, int] | None,
    view_id: str,
    apply_lite_default: bool = True,
) -> int | None:
    def _lite_fallback() -> int | None:
        if not apply_lite_default:
            return None
        return LITE_OVERVIEW_MAX_SIDE if view_id.lower() in _OVERVIEW_VIEW_IDS else LITE_DETAIL_MAX_SIDE

    if max_side is None:
        return _lite_fallback()
    if isinstance(max_side, Mapping):
        val = max_side.get(view_id)
        if val is None:
            return _lite_fallback()
        return None if int(val) <= 0 else int(val)
    return None if int(max_side) <= 0 else int(max_side)


def _encode_image_bytes(
    arr: np.ndarray,
    image_format: str = "webp",
    quality: int = 80,
    subsampling: int = 2,
    max_side: int | None = None,
) -> Tuple[bytes, str, str]:
    """Encode an RGB uint8 array to WebP or JPEG bytes via Pillow."""
    im = Image.fromarray(np.ascontiguousarray(arr), mode="RGB")
    if max_side is not None and max(im.size) > int(max_side):
        sc = float(max_side) / float(max(im.size))
        im = im.resize(
            (max(1, int(round(im.width * sc))), max(1, int(round(im.height * sc)))),
            resample=Image.BOX,
        )
    fmt = image_format.lower().strip()
    buf = io.BytesIO()
    if fmt == "webp":
        im.save(buf, format="WEBP", quality=int(quality), method=4)
        return buf.getvalue(), "webp", "image/webp"
    if fmt in ("jpeg", "jpg"):
        im.save(buf, format="JPEG", quality=int(quality), subsampling=int(subsampling))
        return buf.getvalue(), "jpg", "image/jpeg"
    raise ValueError(f"Unsupported image_format '{image_format}'. Choose 'webp' or 'jpeg'.")


def _render_index_html(
    title: str,
    subtitle: str,
    entries: Sequence[Dict[str, Any]],
    inject_theme_tokens: bool = True,
) -> str:
    theme_css = _THEME_FALLBACK_STYLE if inject_theme_tokens else ""
    cards_html = []
    for e in entries:
        sid = html_lib.escape(str(e["scene_id"]))
        short = html_lib.escape(str(e.get("short_label", "")))
        tag = html_lib.escape(str(e.get("tag", "")))
        tk = html_lib.escape(str(e.get("takeaway", "")))
        size_mb = f"{e['size_bytes'] / 1e6:.2f} MB"
        heading = f"{sid} · {short}" if short else sid
        tag_html = f'<span class="tag">{tag}</span>' if tag else ""
        tk_html = f'<p class="desc">{tk}</p>' if tk else ""
        cards_html.append(
            f'<a class="card" href="./{sid}.html">'
            f'<div class="card-top"><strong>{heading}</strong>{tag_html}</div>'
            f'{tk_html}'
            f'<div class="card-foot"><span>打开独立检视页</span><span class="mono">{size_mb}</span></div>'
            f'</a>'
        )
    cards_str = "\n      ".join(cards_html)
    esc_title = html_lib.escape(title)
    esc_sub = html_lib.escape(subtitle or "按场景拆分为纯离线 WebP 单文件，避免浏览器或 IDE 预览卡顿")
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{esc_title} · 索引</title>
  {theme_css}
  <style>
    *, *::before, *::after {{ box-sizing: border-box; }}
    body {{
      margin: 0; padding: 20px; background: var(--background); color: var(--foreground);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", "Microsoft YaHei", sans-serif;
      font-size: 13px; line-height: 1.5;
    }}
    .wrap {{ max-width: 1080px; margin: 0 auto; }}
    header {{ padding-bottom: 12px; border-bottom: 1px solid var(--border); margin-bottom: 16px; }}
    h1 {{ margin: 0; font-size: 19px; font-weight: 600; }}
    header p {{ margin: 4px 0 0; color: var(--muted-foreground); font-size: 12px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(290px, 1fr)); gap: 12px; }}
    .card {{
      display: flex; flex-direction: column; gap: 8px; padding: 14px; border-radius: 12px;
      background: var(--card); border: 1px solid var(--border); color: var(--foreground);
      text-decoration: none; transition: border-color 0.12s;
    }}
    .card:hover {{ border-color: var(--primary); }}
    .card-top {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; }}
    .tag {{ padding: 2px 8px; border-radius: 999px; font-size: 11px; color: var(--muted-foreground); background: var(--background); border: 1px solid var(--border); white-space: nowrap; }}
    .desc {{ margin: 0; color: var(--muted-foreground); font-size: 12px; flex: 1; }}
    .card-foot {{ display: flex; align-items: center; justify-content: space-between; font-size: 12px; color: var(--primary); padding-top: 6px; border-top: 1px solid var(--border); }}
    .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; color: var(--muted-foreground); }}
  </style>
</head>
<body>
  <div class="wrap">
    <header><h1>{esc_title}</h1><p>{esc_sub}</p></header>
    <div class="grid">{cards_str}</div>
  </div>
</body>
</html>
"""


class InteractiveInspectorBuilder:
    """Build zero-CDN interactive HTML inspectors supporting Slider, Blink, Sync Multi-Grid, Pixel Probe, and PNG Snapshot."""

    def __init__(
        self,
        title: str,
        layers: Sequence[Dict[str, str]],
        views: Sequence[Dict[str, str]] | None = None,
        subtitle: str = "",
        badge: str = "",
        presets: Sequence[Dict[str, str]] | None = None,
        metric_columns: Sequence[Dict[str, str]] | None = None,
        metrics_note: str = "",
        legend_items: Sequence[Dict[str, str]] | None = None,
        default_scene: str | None = None,
        default_view: str | None = None,
        default_layers: Tuple[str, str] | None = None,
        default_mode: str = "slider",
        auto_blink_ms: int = 700,
    ) -> None:
        if not layers:
            raise ValueError("`layers` must be a non-empty list of dicts with 'id' and 'label'.")
        self.title = str(title)
        self.subtitle = str(subtitle)
        self.badge = str(badge)
        self.layers = [dict(l) for l in layers]
        self.views = [dict(v) for v in (views or [{"id": "default", "label": "默认视图"}])]
        self.presets = [dict(p) for p in (presets or [])]
        self.metric_columns = [dict(c) for c in (metric_columns or [])]
        self.metrics_note = str(metrics_note)
        self.legend_items = [dict(it) for it in (legend_items or [])]
        self.default_scene = default_scene
        self.default_view = default_view
        self.default_layers = list(default_layers) if default_layers is not None else None
        self.default_mode = str(default_mode)
        self.auto_blink_ms = int(auto_blink_ms)
        self._scenes: List[Dict[str, Any]] = []
        self._scene_sources: Dict[str, Dict[Tuple[str, str], np.ndarray | Path]] = {}

    def add_scene(
        self,
        scene_id: str,
        images: Mapping[Tuple[str, str], np.ndarray] | Mapping[str, np.ndarray] | None = None,
        image_paths: Mapping[Tuple[str, str], str | Path] | Mapping[str, str | Path] | None = None,
        short_label: str = "",
        tag: str = "",
        takeaway: str = "",
        stats: Sequence[Dict[str, Any]] | None = None,
        metrics_rows: Sequence[Dict[str, Any]] | None = None,
    ) -> "InteractiveInspectorBuilder":
        single_view_id = self.views[0]["id"] if len(self.views) == 1 else None
        src_map: Dict[Tuple[str, str], np.ndarray | Path] = {}

        def _ingest(mapping: Mapping[Any, Any], is_path: bool) -> None:
            for k, v in mapping.items():
                if isinstance(k, tuple) and len(k) == 2:
                    key = (str(k[0]), str(k[1]))
                elif single_view_id is not None and isinstance(k, str):
                    key = (single_view_id, k)
                else:
                    raise ValueError(
                        f"Invalid key {k!r} for scene '{scene_id}'. Use (view_id, layer_id) tuples "
                        "(or plain layer_id when only 1 view is configured)."
                    )
                src_map[key] = Path(v) if is_path else v

        if images:
            _ingest(images, is_path=False)
        if image_paths:
            _ingest(image_paths, is_path=True)

        missing = [(v["id"], l["id"]) for v in self.views for l in self.layers if (v["id"], l["id"]) not in src_map]
        if missing:
            raise ValueError(f"Scene '{scene_id}' missing images for (view, layer): {missing[:8]}")

        self._scenes.append(
            {
                "scene_id": str(scene_id),
                "short_label": str(short_label),
                "tag": str(tag),
                "takeaway": str(takeaway),
                "stats": [dict(x) for x in (stats or [])],
                "metrics_rows": [dict(r) for r in (metrics_rows or [])],
            }
        )
        self._scene_sources[str(scene_id)] = src_map
        return self

    def _base_config(self) -> Dict[str, Any]:
        return {
            "title": self.title,
            "subtitle": self.subtitle,
            "badge": self.badge,
            "scenes": self._scenes,
            "views": self.views,
            "layers": self.layers,
            "presets": self.presets,
            "metric_columns": self.metric_columns,
            "metrics_note": self.metrics_note,
            "legend_items": self.legend_items,
            "default_scene": self.default_scene,
            "default_view": self.default_view,
            "default_layers": self.default_layers,
            "default_mode": self.default_mode,
            "auto_blink_ms": self.auto_blink_ms,
        }

    def _render_html(self, config: Dict[str, Any], inject_theme_tokens: bool) -> str:
        tpl = _TEMPLATE_PATH.read_text(encoding="utf-8")
        theme_css = _THEME_FALLBACK_STYLE if inject_theme_tokens else ""
        html_out = tpl.replace("<!--__THEME_FALLBACK__-->", theme_css)
        cfg_json = json.dumps(config, ensure_ascii=False).replace("</", "<\\/")
        return html_out.replace("<!--__INSPECTOR_CONFIG__-->", cfg_json)

    def _render_inline_html_with_budget(
        self,
        scenes: Sequence[Dict[str, Any]],
        views: Sequence[Dict[str, str]],
        layers: Sequence[Dict[str, str]],
        base_cfg: Dict[str, Any],
        image_format: str,
        quality: int,
        subsampling: int,
        max_side: int | Mapping[str, int] | None,
        max_file_mb: float | None,
        inject_theme_tokens: bool,
        label: str,
        ev: float = 0.0,
    ) -> str:
        cur_quality = int(quality)
        scale_factor = 1.0
        budget_bytes = int(float(max_file_mb) * 1_000_000) if (max_file_mb is not None and max_file_mb > 0) else None

        loaded: Dict[Tuple[str, str, str], np.ndarray] = {}
        for s in scenes:
            sid = s["scene_id"]
            src_map = self._scene_sources[sid]
            for v in views:
                vid = v["id"]
                for l in layers:
                    lid = l["id"]
                    loaded[(sid, vid, lid)] = _load_rgb_array(src_map[(vid, lid)], ev=ev)

        while True:
            inline_assets: Dict[str, str] = {}
            for s in scenes:
                sid = s["scene_id"]
                for v in views:
                    vid = v["id"]
                    resolved = _resolve_max_side(max_side, vid, apply_lite_default=True)
                    for l in layers:
                        lid = l["id"]
                        arr = loaded[(sid, vid, lid)]
                        if scale_factor < 1.0:
                            base_cap = resolved if resolved is not None else max(arr.shape[:2])
                            eff_max = max(64, int(round(base_cap * scale_factor)))
                        else:
                            eff_max = resolved
                        data, _, mime = _encode_image_bytes(
                            arr,
                            image_format=image_format,
                            quality=cur_quality,
                            subsampling=subsampling,
                            max_side=eff_max,
                        )
                        inline_assets[f"{sid}/{vid}_{lid}"] = f"data:{mime};base64," + base64.b64encode(data).decode("ascii")

            cfg = dict(base_cfg)
            cfg["mode"] = "inline"
            cfg["inline_assets"] = inline_assets
            html_str = self._render_html(cfg, inject_theme_tokens=inject_theme_tokens)
            size_bytes = len(html_str.encode("utf-8"))

            if budget_bytes is None or size_bytes <= budget_bytes:
                return html_str

            if cur_quality > LITE_MIN_QUALITY:
                cur_quality = max(LITE_MIN_QUALITY, cur_quality - LITE_QUALITY_STEP)
                continue
            if scale_factor > 0.65:
                scale_factor *= 0.8
                continue

            warnings.warn(
                f"vrk.core.viz guardrail: '{label}' is {size_bytes / 1e6:.2f} MB "
                f"(exceeds max_file_mb={max_file_mb:.2f} MB after auto-compression q={cur_quality}, scale={scale_factor:.2f}).",
                UserWarning,
                stacklevel=3,
            )
            return html_str

    def export_default(self, out_dir: str | Path, **kwargs: Any) -> Dict[str, Path]:
        return self.export_per_scene(out_dir, **kwargs)

    def export_multifile(
        self,
        html_path: str | Path,
        assets_dir: str | Path | None = None,
        image_format: str = "jpeg",
        quality: int = 93,
        subsampling: int = 0,
        max_side: int | Mapping[str, int] | None = None,
        inject_theme_tokens: bool = True,
        ev: float = 0.0,
    ) -> Path:
        if not self._scenes:
            raise ValueError("No scenes added. Call `add_scene(...)` before exporting.")
        out_html = Path(html_path).resolve()
        out_html.parent.mkdir(parents=True, exist_ok=True)
        out_assets = Path(assets_dir).resolve() if assets_dir is not None else out_html.with_name(f"{out_html.stem}_assets")
        out_assets.mkdir(parents=True, exist_ok=True)

        ext_used = "jpg"
        for s in self._scenes:
            sid = s["scene_id"]
            sdir = out_assets / sid
            sdir.mkdir(parents=True, exist_ok=True)
            src_map = self._scene_sources[sid]
            for v in self.views:
                v_max = _resolve_max_side(max_side, v["id"], apply_lite_default=False)
                for l in self.layers:
                    arr = _load_rgb_array(src_map[(v["id"], l["id"])], ev=ev)
                    data, ext, _ = _encode_image_bytes(arr, image_format=image_format, quality=quality, subsampling=subsampling, max_side=v_max)
                    ext_used = ext
                    (sdir / f"{v['id']}_{l['id']}.{ext}").write_bytes(data)

        try:
            rel_dir = out_assets.relative_to(out_html.parent).as_posix()
        except ValueError:
            rel_dir = str(out_assets)
        if not rel_dir.startswith((".", "/")):
            rel_dir = f"./{rel_dir}"

        cfg = self._base_config()
        cfg["mode"] = "url"
        cfg["assets_rel_dir"] = rel_dir
        cfg["asset_ext"] = ext_used
        out_html.write_text(self._render_html(cfg, inject_theme_tokens=inject_theme_tokens), encoding="utf-8")
        return out_html

    def export_standalone(
        self,
        html_path: str | Path,
        image_format: str = LITE_IMAGE_FORMAT,
        quality: int = LITE_QUALITY,
        subsampling: int = 2,
        max_side: int | Mapping[str, int] | None = None,
        max_file_mb: float | None = LITE_MAX_STANDALONE_HTML_MB,
        inject_theme_tokens: bool = True,
        ev: float = 0.0,
    ) -> Path:
        if not self._scenes:
            raise ValueError("No scenes added. Call `add_scene(...)` before exporting.")
        out_html = Path(html_path).resolve()
        out_html.parent.mkdir(parents=True, exist_ok=True)
        html_str = self._render_inline_html_with_budget(
            scenes=self._scenes,
            views=self.views,
            layers=self.layers,
            base_cfg=self._base_config(),
            image_format=image_format,
            quality=quality,
            subsampling=subsampling,
            max_side=max_side,
            max_file_mb=max_file_mb,
            inject_theme_tokens=inject_theme_tokens,
            label=out_html.name,
            ev=ev,
        )
        out_html.write_text(html_str, encoding="utf-8")
        return out_html

    def export_per_scene(
        self,
        out_dir: str | Path,
        image_format: str = LITE_IMAGE_FORMAT,
        quality: int = LITE_QUALITY,
        subsampling: int = 2,
        max_side: int | Mapping[str, int] | None = None,
        max_file_mb: float | None = LITE_MAX_SCENE_HTML_MB,
        layers_subset: Sequence[str] | None = None,
        views_subset: Sequence[str] | None = None,
        index_name: str = "index.html",
        inject_theme_tokens: bool = True,
        ev: float = 0.0,
    ) -> Dict[str, Path]:
        if not self._scenes:
            raise ValueError("No scenes added. Call `add_scene(...)` before exporting.")
        dst_dir = Path(out_dir).resolve()
        dst_dir.mkdir(parents=True, exist_ok=True)

        sel_views = [v for v in self.views if views_subset is None or v["id"] in set(views_subset)]
        if not sel_views:
            raise ValueError("`views_subset` matched no registered views.")
        sel_layers = [l for l in self.layers if layers_subset is None or l["id"] in set(layers_subset)]
        if not sel_layers:
            raise ValueError("`layers_subset` matched no registered layers.")

        sel_layer_ids = {l["id"] for l in sel_layers}
        sel_view_ids = {v["id"] for v in sel_views}
        sel_presets = [p for p in self.presets if p.get("a") in sel_layer_ids and p.get("b") in sel_layer_ids]
        def_view = self.default_view if self.default_view in sel_view_ids else sel_views[0]["id"]
        def_layers = (
            list(self.default_layers)
            if (self.default_layers and all(lid in sel_layer_ids for lid in self.default_layers))
            else [sel_layers[0]["id"], sel_layers[min(1, len(sel_layers) - 1)]["id"]]
        )

        outputs: Dict[str, Path] = {}
        index_entries: List[Dict[str, Any]] = []
        for s in self._scenes:
            sid = s["scene_id"]
            cfg = {
                "title": f"{self.title} · {sid}",
                "subtitle": self.subtitle,
                "badge": self.badge,
                "back_href": f"./{index_name}",
                "scenes": [s],
                "views": sel_views,
                "layers": sel_layers,
                "presets": sel_presets,
                "metric_columns": self.metric_columns,
                "metrics_note": self.metrics_note,
                "legend_items": self.legend_items,
                "default_scene": sid,
                "default_view": def_view,
                "default_layers": def_layers,
                "default_mode": self.default_mode,
                "auto_blink_ms": self.auto_blink_ms,
            }
            out_path = dst_dir / f"{sid}.html"
            html_str = self._render_inline_html_with_budget(
                scenes=[s],
                views=sel_views,
                layers=sel_layers,
                base_cfg=cfg,
                image_format=image_format,
                quality=quality,
                subsampling=subsampling,
                max_side=max_side,
                max_file_mb=max_file_mb,
                inject_theme_tokens=inject_theme_tokens,
                label=out_path.name,
                ev=ev,
            )
            out_path.write_text(html_str, encoding="utf-8")
            outputs[sid] = out_path
            index_entries.append({**s, "size_bytes": out_path.stat().st_size})

        idx_path = dst_dir / index_name
        idx_path.write_text(
            _render_index_html(self.title, self.subtitle, index_entries, inject_theme_tokens=inject_theme_tokens),
            encoding="utf-8",
        )
        outputs["index"] = idx_path
        return outputs


def build_quick_ab_inspector(
    out_html: str | Path,
    pairs: Mapping[str, Tuple[np.ndarray | str | Path, np.ndarray | str | Path]],
    label_a: str = "Before",
    label_b: str = "After",
    title: str = "A/B Interactive Inspector",
    subtitle: str = "拖动拉杆、按 Space 闪切、切换网格同步缩放，支持像素探针与导出 PNG",
    standalone: bool = True,
    per_scene: bool | None = None,
    image_format: str = LITE_IMAGE_FORMAT,
    quality: int = LITE_QUALITY,
    max_side: int | Mapping[str, int] | None = None,
    max_file_mb: float | None = None,
    inject_theme_tokens: bool = True,
    ev: float = 0.0,
) -> Path | Dict[str, Path]:
    """One-call helper generating a zero-CDN interactive A/B inspector from `{scene_id: (img_a, img_b)}`."""
    builder = InteractiveInspectorBuilder(
        title=title,
        subtitle=subtitle,
        layers=[
            {"id": "a", "label": label_a, "short": label_a, "hotkey": "1"},
            {"id": "b", "label": label_b, "short": label_b, "hotkey": "2"},
        ],
        default_layers=("a", "b"),
    )
    for sid, (img_a, img_b) in pairs.items():
        if isinstance(img_a, (str, Path)) and isinstance(img_b, (str, Path)):
            builder.add_scene(sid, image_paths={"a": img_a, "b": img_b})
        else:
            builder.add_scene(sid, images={"a": _load_rgb_array(img_a, ev=ev), "b": _load_rgb_array(img_b, ev=ev)})

    use_per_scene = Path(out_html).suffix.lower() not in (".html", ".htm") if per_scene is None else bool(per_scene)
    if use_per_scene:
        budget = LITE_MAX_SCENE_HTML_MB if max_file_mb is None else max_file_mb
        return builder.export_per_scene(
            out_html, image_format=image_format, quality=quality, max_side=max_side, max_file_mb=budget, inject_theme_tokens=inject_theme_tokens, ev=ev
        )
    if standalone:
        budget = LITE_MAX_STANDALONE_HTML_MB if max_file_mb is None else max_file_mb
        return builder.export_standalone(
            out_html, image_format=image_format, quality=quality, max_side=max_side, max_file_mb=budget, inject_theme_tokens=inject_theme_tokens, ev=ev
        )
    return builder.export_multifile(
        out_html, image_format=image_format, quality=quality, max_side=max_side, inject_theme_tokens=inject_theme_tokens, ev=ev
    )
