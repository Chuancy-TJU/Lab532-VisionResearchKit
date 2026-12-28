"""Multi-channel webhook notifier (DingTalk first-class) & background watchdog."""
from __future__ import annotations

import base64
import collections
import dataclasses
import hashlib
import hmac
import json
import os
import pathlib
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from ...config import DEFAULT_NOTIFY_PATH

VALID_CHANNELS = ("dingtalk", "feishu", "wecom", "telegram", "generic")
MASK_SENTINEL = "******"
DEFAULT_EVENTS: Dict[str, bool] = {
    "exp_error": True,
    "exp_completed": True,
    "exp_stalled": True,
    "gpu_idle": True,
    "disk_alert": True,
    "queue_events": True,
}


@dataclasses.dataclass
class NotifyConfig:
    enabled: bool = False
    channel: str = "dingtalk"
    webhook_url: str = ""
    secret: str = ""
    keyword: str = "VRK"
    cooldown_sec: int = 1800
    gpu_idle_alert_sec: int = 300
    events: Dict[str, bool] = dataclasses.field(default_factory=lambda: dict(DEFAULT_EVENTS))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": bool(self.enabled),
            "channel": self.channel if self.channel in VALID_CHANNELS else "dingtalk",
            "webhook_url": str(self.webhook_url or ""),
            "secret": str(self.secret or ""),
            "keyword": str(self.keyword or ""),
            "cooldown_sec": max(30, int(self.cooldown_sec)),
            "gpu_idle_alert_sec": max(30, int(self.gpu_idle_alert_sec)),
            "events": {k: bool(self.events.get(k, DEFAULT_EVENTS[k])) for k in DEFAULT_EVENTS},
        }


def _mask_url(url: str) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    parsed = urllib.parse.urlparse(raw)
    if not parsed.scheme or not parsed.netloc:
        return MASK_SENTINEL
    tail = raw[-8:] if len(raw) > 16 else ""
    return f"{parsed.scheme}://{parsed.netloc}/...{tail}"


def _atomic_write_json(path: pathlib.Path, payload: Dict[str, Any], mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.write("\n")
        try:
            os.chmod(tmp_name, mode)
        except OSError:
            pass
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def sign_dingtalk_url(
    webhook_url: str,
    secret: str,
    timestamp_ms: Optional[int] = None,
) -> str:
    """Append DingTalk HMAC-SHA256 `timestamp` & `sign` query parameters."""
    url = str(webhook_url or "").strip()
    sec = str(secret or "").strip()
    if not sec:
        return url
    ts = int(time.time() * 1000) if timestamp_ms is None else int(timestamp_ms)
    string_to_sign = f"{ts}\n{sec}".encode("utf-8")
    digest = hmac.new(sec.encode("utf-8"), string_to_sign, digestmod=hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(digest))
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}timestamp={ts}&sign={sign}"


def _feishu_sign(secret: str, timestamp_sec: int) -> str:
    key = f"{timestamp_sec}\n{secret}".encode("utf-8")
    digest = hmac.new(key, b"", digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def build_webhook_request(
    cfg: NotifyConfig,
    title: str,
    body_md: str,
    *,
    timestamp_ms: Optional[int] = None,
) -> Tuple[str, Dict[str, Any]]:
    """Build target URL and JSON body for the configured webhook channel."""
    channel = cfg.channel if cfg.channel in VALID_CHANNELS else "dingtalk"
    url = str(cfg.webhook_url or "").strip()
    clean_title = str(title or "VRK Notification").strip()
    clean_body = str(body_md or "").strip()

    if channel == "dingtalk":
        kw = str(cfg.keyword or "").strip()
        if kw and kw not in clean_title and kw not in clean_body:
            full_title = f"[{kw}] {clean_title}"
        else:
            full_title = clean_title
        signed_url = sign_dingtalk_url(url, cfg.secret, timestamp_ms=timestamp_ms)
        text = f"### {full_title}\n\n{clean_body}" if clean_body else f"### {full_title}"
        payload: Dict[str, Any] = {
            "msgtype": "markdown",
            "markdown": {"title": full_title, "text": text},
        }
        return signed_url, payload

    if channel == "feishu":
        text = f"{clean_title}\n{clean_body}" if clean_body else clean_title
        payload = {"msg_type": "text", "content": {"text": text}}
        if str(cfg.secret or "").strip():
            ts = int(time.time()) if timestamp_ms is None else int(timestamp_ms // 1000)
            payload["timestamp"] = str(ts)
            payload["sign"] = _feishu_sign(cfg.secret.strip(), ts)
        return url, payload

    if channel == "wecom":
        content = f"### {clean_title}\n{clean_body}" if clean_body else f"### {clean_title}"
        return url, {"msgtype": "markdown", "markdown": {"content": content}}

    if channel == "telegram":
        text = f"{clean_title}\n\n{clean_body}" if clean_body else clean_title
        return url, {"chat_id": str(cfg.secret or "").strip(), "text": text}

    return url, {
        "title": clean_title,
        "message": clean_body,
        "timestamp": time.time() if timestamp_ms is None else (timestamp_ms / 1000.0),
    }


def _default_urlopen(req: urllib.request.Request, timeout: float = 8.0) -> Tuple[int, str]:
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        code = int(getattr(resp, "status", 200))
        raw = resp.read().decode("utf-8", errors="replace")
        return code, raw


class Notifier:
    """Thread-safe webhook config store, cooldown deduplicator, and sender."""

    def __init__(self, config_path: Optional[pathlib.Path | str] = None) -> None:
        self.path = pathlib.Path(os.path.expanduser(str(config_path))) if config_path else DEFAULT_NOTIFY_PATH
        self._lock = threading.Lock()
        self._cooldowns: Dict[str, float] = {}
        self._history: Deque[Dict[str, Any]] = collections.deque(maxlen=50)
        self.config = self._load_unlocked()

    def _load_unlocked(self) -> NotifyConfig:
        if not self.path.is_file():
            return NotifyConfig()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return NotifyConfig()
        if not isinstance(data, dict):
            return NotifyConfig()
        raw_events = data.get("events") if isinstance(data.get("events"), dict) else {}
        events = {k: bool(raw_events.get(k, DEFAULT_EVENTS[k])) for k in DEFAULT_EVENTS}
        ch = str(data.get("channel") or "dingtalk").strip().lower()
        return NotifyConfig(
            enabled=bool(data.get("enabled", False)),
            channel=ch if ch in VALID_CHANNELS else "dingtalk",
            webhook_url=str(data.get("webhook_url") or ""),
            secret=str(data.get("secret") or ""),
            keyword=str(data.get("keyword") or "VRK"),
            cooldown_sec=max(30, int(data.get("cooldown_sec") or 1800)),
            gpu_idle_alert_sec=max(30, int(data.get("gpu_idle_alert_sec") or 300)),
            events=events,
        )

    def get_public_config(self) -> Dict[str, Any]:
        with self._lock:
            c = self.config
            return {
                "path": str(self.path),
                "enabled": bool(c.enabled),
                "channel": c.channel,
                "webhook_url_masked": _mask_url(c.webhook_url),
                "has_webhook": bool(str(c.webhook_url or "").strip()),
                "has_secret": bool(str(c.secret or "").strip()),
                "keyword": c.keyword,
                "cooldown_sec": int(c.cooldown_sec),
                "gpu_idle_alert_sec": int(c.gpu_idle_alert_sec),
                "events": dict(c.events),
                "history": list(self._history),
            }

    def update_config(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            cur = self.config
            channel = str(patch.get("channel", cur.channel)).strip().lower()
            if channel not in VALID_CHANNELS:
                raise ValueError(f"unsupported channel: {channel}")

            incoming_url = patch.get("webhook_url")
            if incoming_url is None:
                webhook_url = cur.webhook_url
            else:
                s_url = str(incoming_url).strip()
                if s_url == MASK_SENTINEL or (s_url and s_url == _mask_url(cur.webhook_url)):
                    webhook_url = cur.webhook_url
                else:
                    webhook_url = s_url

            incoming_sec = patch.get("secret")
            if incoming_sec is None:
                secret = cur.secret
            else:
                s_sec = str(incoming_sec).strip()
                if s_sec == MASK_SENTINEL or (s_sec == "" and bool(patch.get("keep_secret", False))):
                    secret = cur.secret
                else:
                    secret = s_sec

            raw_events = patch.get("events") if isinstance(patch.get("events"), dict) else cur.events
            events = {k: bool(raw_events.get(k, cur.events.get(k, DEFAULT_EVENTS[k]))) for k in DEFAULT_EVENTS}

            self.config = NotifyConfig(
                enabled=bool(patch.get("enabled", cur.enabled)),
                channel=channel,
                webhook_url=webhook_url,
                secret=secret,
                keyword=str(patch.get("keyword", cur.keyword)).strip(),
                cooldown_sec=max(30, min(86400, int(patch.get("cooldown_sec", cur.cooldown_sec)))),
                gpu_idle_alert_sec=max(30, min(7200, int(patch.get("gpu_idle_alert_sec", cur.gpu_idle_alert_sec)))),
                events=events,
            )
            _atomic_write_json(self.path, self.config.to_dict(), mode=0o600)
        return self.get_public_config()

    def is_event_enabled(self, event_type: str) -> bool:
        with self._lock:
            return bool(self.config.enabled and self.config.events.get(event_type, False))

    def send(
        self,
        title: str,
        body_md: str,
        *,
        event_key: Optional[str] = None,
        event_type: Optional[str] = None,
        force: bool = False,
        now: Optional[float] = None,
        opener: Optional[Callable[..., Tuple[int, str]]] = None,
    ) -> Dict[str, Any]:
        ts = time.time() if now is None else float(now)
        with self._lock:
            cfg = dataclasses.replace(self.config, events=dict(self.config.events))
            if not force:
                if not cfg.enabled:
                    return {"ok": False, "skipped": True, "reason": "disabled"}
                if event_type and not cfg.events.get(event_type, False):
                    return {"ok": False, "skipped": True, "reason": f"event_{event_type}_disabled"}
                if event_key:
                    last = self._cooldowns.get(event_key)
                    if last is not None and (ts - last) < cfg.cooldown_sec:
                        return {"ok": False, "skipped": True, "reason": "cooldown"}
            if not str(cfg.webhook_url or "").strip():
                return {"ok": False, "skipped": True, "reason": "missing_webhook_url"}

        url, payload = build_webhook_request(cfg, title, body_md, timestamp_ms=int(ts * 1000))
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        call = opener if opener is not None else _default_urlopen
        ok = False
        err_msg = ""
        http_code = 0
        try:
            http_code, resp_text = call(req, timeout=8.0)
            ok = 200 <= int(http_code) < 300
            if ok and resp_text.strip().startswith("{"):
                try:
                    rj = json.loads(resp_text)
                    if isinstance(rj, dict):
                        if "errcode" in rj and int(rj.get("errcode") or 0) != 0:
                            ok = False
                            err_msg = str(rj.get("errmsg") or f"errcode={rj['errcode']}")
                        elif "StatusCode" in rj and int(rj.get("StatusCode") or 0) != 0:
                            ok = False
                            err_msg = str(rj.get("StatusMessage") or f"StatusCode={rj['StatusCode']}")
                        elif "ok" in rj and rj["ok"] is False:
                            ok = False
                            err_msg = str(rj.get("description") or "webhook returned ok=false")
                except (ValueError, json.JSONDecodeError):
                    pass
            if not ok and not err_msg:
                err_msg = f"HTTP {http_code}"
        except urllib.error.HTTPError as exc:
            http_code = int(getattr(exc, "code", 0))
            err_msg = f"HTTP {http_code}: {exc.reason}"
        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {exc}"

        entry = {
            "timestamp": ts,
            "channel": cfg.channel,
            "event_type": event_type or ("test" if force else "custom"),
            "event_key": event_key or "",
            "title": title,
            "ok": ok,
            "http_code": http_code,
            "error": err_msg,
        }
        with self._lock:
            if ok and event_key:
                self._cooldowns[event_key] = ts
            self._history.appendleft(entry)
        return entry


class WatchdogMonitor:
    """Detects experiment/GPU/disk state transitions and dispatches alerts via Notifier."""

    def __init__(self, notifier: Notifier) -> None:
        self.notifier = notifier
        self._lock = threading.Lock()
        self._initialized = False
        self._prev_exp_status: Dict[str, Tuple[str, str]] = {}

    def tick(
        self,
        overview: Dict[str, Any],
        *,
        now: Optional[float] = None,
        opener: Optional[Callable[..., Tuple[int, str]]] = None,
    ) -> List[Dict[str, Any]]:
        ts = time.time() if now is None else float(now)
        host = str(overview.get("host") or "server")
        exps = overview.get("experiments") or []
        disks = overview.get("disks") or []
        gpus = (overview.get("gpus") or {}).get("gpus") or []

        pending_msgs: List[Tuple[str, str, str, str]] = []  # (event_type, event_key, title, body)

        with self._lock:
            cur_map: Dict[str, Tuple[str, str]] = {}
            for exp in exps:
                eid = str(exp.get("id") or exp.get("name") or "")
                st = str(exp.get("status") or "")
                rsn = str(exp.get("status_reason") or "")
                cur_map[eid] = (st, rsn)

            if not self._initialized:
                self._prev_exp_status = cur_map
                self._initialized = True
                return []

            idle_thresh = float(self.notifier.config.gpu_idle_alert_sec)
            for exp in exps:
                eid = str(exp.get("id") or exp.get("name") or "")
                name = str(exp.get("name") or eid)
                st, rsn = cur_map[eid]
                prev_st, prev_rsn = self._prev_exp_status.get(eid, ("", ""))
                tmux_s = exp.get("tmux_session") or "-"
                iter_s = exp.get("iter")
                if st == "error" and (prev_st != "error" or rsn != prev_rsn):
                    pending_msgs.append((
                        "exp_error",
                        f"exp_error:{eid}:{rsn[:40]}",
                        f"训练异常 · {name}",
                        f"- **主机**: `{host}`\n- **实验**: `{name}`\n- **tmux**: `{tmux_s}`\n- **Iter**: `{iter_s}`\n- **原因**: {rsn or '检测到异常'}",
                    ))
                elif st == "completed" and prev_st == "running":
                    metrics = exp.get("latest_metrics") or {}
                    m_txt = ", ".join(f"{k}={v}" for k, v in list(metrics.items())[:4]) or "-"
                    pending_msgs.append((
                        "exp_completed",
                        f"exp_completed:{eid}",
                        f"训练完成 · {name}",
                        f"- **主机**: `{host}`\n- **实验**: `{name}`\n- **Iter**: `{iter_s}`\n- **最新指标**: `{m_txt}`",
                    ))
                elif st == "stalled" and prev_st != "stalled":
                    pending_msgs.append((
                        "exp_stalled",
                        f"exp_stalled:{eid}",
                        f"训练停滞 · {name}",
                        f"- **主机**: `{host}`\n- **实验**: `{name}`\n- **tmux**: `{tmux_s}`\n- **Iter**: `{iter_s}`\n- **说明**: {rsn or '日志长时间未更新'}",
                    ))

            self._prev_exp_status = cur_map

            for g in gpus:
                dur = float(g.get("idle_duration_sec") or 0.0)
                if dur >= idle_thresh and int(g.get("mem_used_mib") or 0) > 2000 and int(g.get("util_pct") or 0) <= 2:
                    g_idx = g.get("index", 0)
                    procs_desc = []
                    for p in g.get("processes") or []:
                        tag = f"{p.get('name')}(#{p.get('pid')})"
                        if p.get("user"):
                            tag += f" @{p['user']}"
                        if p.get("tmux_session"):
                            tag += f" tmux:{p['tmux_session']}"
                        if p.get("exp_name"):
                            tag += f" exp:{p['exp_name']}"
                        procs_desc.append(tag)
                    pending_msgs.append((
                        "gpu_idle",
                        f"gpu_idle:{g_idx}",
                        f"GPU {g_idx} 空转告警",
                        f"- **主机**: `{host}`\n- **GPU {g_idx}**: 显存 `{g.get('mem_used_mib')} / {g.get('mem_total_mib')} MiB`, Util `{g.get('util_pct')}%`\n- **持续**: `{int(dur)}s`\n- **进程**: {', '.join(procs_desc) or '未知'}",
                    ))

            for d in disks:
                lvl = str(d.get("level") or "")
                if lvl in ("warn", "crit"):
                    labels = ",".join(d.get("labels") or [d.get("path", "")])
                    pending_msgs.append((
                        "disk_alert",
                        f"disk:{labels}:{lvl}",
                        f"磁盘水位 {lvl.upper()} · {labels}",
                        f"- **主机**: `{host}`\n- **挂载**: `{labels}`\n- **剩余**: `{d.get('free_gb', 0):.1f} GB` ({d.get('used_pct', 0):.1f}% 已用)",
                    ))

        results: List[Dict[str, Any]] = []
        for ev_type, ev_key, title, body in pending_msgs:
            res = self.notifier.send(title, body, event_key=ev_key, event_type=ev_type, now=ts, opener=opener)
            results.append(res)
        return results
