"""Isolated unit tests for v0.7.0 productivity features (zero network/tmux calls)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import importlib.util
import json
import pathlib
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request

from vrk.config import KitConfig
from vrk.core.dash.collectors import enrich_process_links
from vrk.core.dash.gpu_queue import GPUQueueManager
from vrk.core.dash.notifier import (
    Notifier,
    NotifyConfig,
    WatchdogMonitor,
    build_webhook_request,
    sign_dingtalk_url,
)
from vrk.core.dash.server import DashState, create_server

_HAS_NUMPY_PIL = importlib.util.find_spec("numpy") is not None and importlib.util.find_spec("PIL") is not None


class TestNotifierAndWatchdog(unittest.TestCase):
    def test_dingtalk_hmac_signature(self) -> None:
        url = "https://example.invalid/robot/send?access_token=abc"
        secret = "SECtestsecret"
        ts_ms = 1700000000000
        signed = sign_dingtalk_url(url, secret, timestamp_ms=ts_ms)
        parsed = urllib.parse.urlparse(signed)
        qs = urllib.parse.parse_qs(parsed.query)
        self.assertEqual(qs["timestamp"], [str(ts_ms)])
        expected = base64.b64encode(
            hmac.new(secret.encode("utf-8"), f"{ts_ms}\n{secret}".encode("utf-8"), hashlib.sha256).digest()
        ).decode("ascii")
        self.assertEqual(qs["sign"], [expected])

    def test_build_webhook_request_channels(self) -> None:
        cfg_dt = NotifyConfig(
            enabled=True,
            channel="dingtalk",
            webhook_url="https://example.invalid/hook",
            secret="SEC123",
            keyword="VRK",
        )
        url, body = build_webhook_request(cfg_dt, "Train Error", "OOM on GPU 0", timestamp_ms=1000)
        self.assertIn("timestamp=1000", url)
        self.assertIn("sign=", url)
        self.assertEqual(body["msgtype"], "markdown")
        self.assertIn("VRK", body["markdown"]["title"])

        for ch in ("feishu", "wecom", "telegram", "generic"):
            cfg = NotifyConfig(enabled=True, channel=ch, webhook_url="https://example.invalid/hook", secret="sec")
            u, p = build_webhook_request(cfg, "Hello", "World", timestamp_ms=2000)
            self.assertEqual(u, "https://example.invalid/hook")
            self.assertIsInstance(p, dict)

    def test_notifier_masking_cooldown_and_errcode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "notify.json"
            n = Notifier(path)
            pub = n.update_config({
                "enabled": True,
                "channel": "dingtalk",
                "webhook_url": "https://example.invalid/robot?token=xyz987654",
                "secret": "SECmysecret",
                "keyword": "VRK",
                "cooldown_sec": 120,
            })
            self.assertTrue(pub["has_secret"])
            self.assertNotIn("SECmysecret", json.dumps(pub))
            self.assertTrue(pub["webhook_url_masked"].endswith("yz987654"))

            # Preserve secret when masked/empty with keep_secret
            pub2 = n.update_config({"enabled": True, "webhook_url": pub["webhook_url_masked"], "secret": "", "keep_secret": True})
            self.assertTrue(pub2["has_secret"])
            self.assertEqual(n.config.secret, "SECmysecret")

            calls = []

            def ok_opener(req, timeout=8.0):
                calls.append(req)
                return 200, json.dumps({"errcode": 0, "errmsg": "ok"})

            r1 = n.send("Alert", "Body", event_key="k1", event_type="exp_error", now=100.0, opener=ok_opener)
            self.assertTrue(r1["ok"])
            r2 = n.send("Alert", "Body", event_key="k1", event_type="exp_error", now=150.0, opener=ok_opener)
            self.assertTrue(r2["skipped"])
            self.assertEqual(r2["reason"], "cooldown")
            self.assertEqual(len(calls), 1)

            r3 = n.send("Alert", "Body", event_key="k1", event_type="exp_error", now=250.0, opener=ok_opener)
            self.assertTrue(r3["ok"])
            self.assertEqual(len(calls), 2)

            def err_opener(_req, timeout=8.0):
                return 200, json.dumps({"errcode": 310000, "errmsg": "keywords not in content"})

            r4 = n.send("Bad", "Body", force=True, now=300.0, opener=err_opener)
            self.assertFalse(r4["ok"])
            self.assertIn("keywords", r4["error"])

    def test_watchdog_seeds_then_triggers_transitions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            n = Notifier(pathlib.Path(tmp) / "notify.json")
            n.update_config({
                "enabled": True,
                "channel": "dingtalk",
                "webhook_url": "https://example.invalid/hook",
                "gpu_idle_alert_sec": 120,
                "cooldown_sec": 60,
            })
            sent = []

            def fake_opener(req, timeout=8.0):
                sent.append(json.loads(req.data.decode("utf-8")))
                return 200, '{"errcode":0,"errmsg":"ok"}'

            wd = WatchdogMonitor(n)
            ov1 = {
                "host": "srv",
                "experiments": [
                    {"id": "e1", "name": "Exp1", "status": "running", "iter": 100},
                    {"id": "e_old", "name": "OldErr", "status": "error", "status_reason": "old"},
                ],
                "gpus": {"gpus": [{"index": 0, "mem_used_mib": 12000, "mem_total_mib": 24000, "util_pct": 0, "idle_duration_sec": 150}]},
                "disks": [{"labels": ["/data"], "level": "ok", "free_gb": 500.0, "used_pct": 50.0}],
            }
            # First tick seeds state without firing
            self.assertEqual(wd.tick(ov1, now=10.0, opener=fake_opener), [])

            ov2 = {
                "host": "srv",
                "experiments": [
                    {"id": "e1", "name": "Exp1", "status": "completed", "iter": 200, "latest_metrics": {"psnr": 32.1}},
                    {"id": "e_old", "name": "OldErr", "status": "error", "status_reason": "old"},
                    {"id": "e2", "name": "Exp2", "status": "error", "status_reason": "NaN loss"},
                ],
                "gpus": {"gpus": [{"index": 0, "mem_used_mib": 12000, "mem_total_mib": 24000, "util_pct": 0, "idle_duration_sec": 180, "processes": [{"name": "python", "pid": 9, "user": "alice", "tmux_session": "t1"}]}]},
                "disks": [{"labels": ["/data"], "level": "warn", "free_gb": 20.0, "used_pct": 92.0}],
            }
            res = wd.tick(ov2, now=40.0, opener=fake_opener)
            self.assertEqual(sum(1 for r in res if r.get("ok")), 4)
            titles = " ".join(m["markdown"]["title"] for m in sent)
            self.assertIn("Exp1", titles)
            self.assertIn("Exp2", titles)
            self.assertIn("GPU 0", titles)
            self.assertIn("/data", titles)


class TestProcessLinksAndQueue(unittest.TestCase):
    def test_enrich_process_links(self) -> None:
        gpus = {
            "available": True,
            "gpus": [
                {"index": 2, "processes": [{"pid": 200, "name": "python", "mem_mib": 10000}]},
            ],
        }
        tmux = {"available": True, "sessions": [{"name": "train_exp1", "windows": 1, "attached": False}]}
        exps = [{"id": "id1", "name": "MyExp_V4", "exp_dir": "/proj/experiments/MyExp_V4", "rel_dir": "experiments/MyExp_V4", "root_idx": 0, "eta": "1:20:00"}]
        pane_map = {100: {"session": "train_exp1", "cwd": "/proj"}}
        procs = {
            200: {"pid": 200, "ppid": 100, "user": "bob", "cwd": "/proj", "cmdline": "python train.py -opt experiments/MyExp_V4/cfg.yml"},
            100: {"pid": 100, "ppid": 1, "user": "bob", "cwd": "/proj", "cmdline": "bash"},
        }
        enrich_process_links(gpus, tmux, exps, pane_map=pane_map, proc_reader=lambda pid: procs.get(pid, {"pid": pid, "ppid": None}))
        p = gpus["gpus"][0]["processes"][0]
        self.assertEqual(p["user"], "bob")
        self.assertEqual(p["tmux_session"], "train_exp1")
        self.assertEqual(p["exp_id"], "id1")
        self.assertEqual(tmux["sessions"][0]["gpu_indices"], [2])
        self.assertEqual(exps[0]["gpu_indices"], [2])
        self.assertEqual(exps[0]["tmux_session"], "train_exp1")

    def test_gpu_queue_stability_snapshot_and_after_tmux(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "ws"
            root.mkdir()
            cfg = KitConfig(roots=[str(root)], port=0)
            st = DashState(cfg, meta_path=root / "meta.json", notify_path=root / "notify.json", queue_path=root / "queue.json")
            q: GPUQueueManager = st.queue

            code, payload = q.add_job(st, {
                "name": "job_a",
                "root_idx": 0,
                "work_rel_dir": "",
                "command": "echo hi",
                "trigger_mode": "gpu_free",
                "gpu_selector": "any",
                "min_free_mib": 16000,
                "max_util_pct": 20,
                "stable_sec": 30,
            })
            self.assertEqual(code, 200)
            job_a_id = payload["job"]["id"]

            code, p2 = q.add_job(st, {
                "name": "job_b",
                "root_idx": 0,
                "work_rel_dir": "",
                "command": "echo next",
                "trigger_mode": "after_tmux",
                "wait_tmux": "job_a",
                "min_free_mib": 0,
                "stable_sec": 0,
            })
            self.assertEqual(code, 200)
            job_b_id = p2["job"]["id"]

            # Reorder up/down
            q.move_job(job_b_id, "up")
            self.assertEqual(q.list_state()["jobs"][0]["id"], job_b_id)
            q.move_job(job_b_id, "down")
            self.assertEqual(q.list_state()["jobs"][0]["id"], job_a_id)

            launched = []

            def fake_launch(job, work_dir, matched_gpus):
                launched.append((job.name, matched_gpus))
                return True, ""

            gpus_free = {
                "available": True,
                "gpus": [
                    {"index": 0, "mem_used_mib": 20000, "mem_total_mib": 24000, "util_pct": 90},
                    {"index": 1, "mem_used_mib": 1000, "mem_total_mib": 24000, "util_pct": 0},
                ],
            }
            tmux_empty = {"available": True, "sessions": []}

            # First tick starts waiting_stable
            ev1 = q.tick(st, gpus_free, tmux_empty, now=100.0, launcher=fake_launch)
            self.assertEqual(ev1, [])
            self.assertEqual(q.list_state()["jobs"][0]["status"], "waiting_stable")

            # After stable_sec=30, job_a launches on GPU 1 with snapshot
            ev2 = q.tick(st, gpus_free, tmux_empty, now=135.0, launcher=fake_launch)
            self.assertEqual(ev2[0]["event"], "started")
            self.assertEqual(launched, [("job_a", [1])])
            ja = q.list_state()["jobs"][0]
            self.assertEqual(ja["status"], "running")
            self.assertTrue(ja["snapshot_rel_path"])
            self.assertTrue((root / ja["snapshot_rel_path"]).is_file())

            # While job_a tmux is still active, job_b does not start
            tmux_with_a = {"available": True, "sessions": [{"name": "job_a"}]}
            ev3 = q.tick(st, gpus_free, tmux_with_a, now=150.0, launcher=fake_launch)
            self.assertEqual(ev3, [])

            # Once job_a finishes (disappears from tmux), job_a->finished and job_b launches
            ev4 = q.tick(st, gpus_free, tmux_empty, now=180.0, launcher=fake_launch)
            kinds = [e["event"] for e in ev4]
            self.assertIn("finished", kinds)
            self.assertIn("started", kinds)
            self.assertEqual(launched[-1][0], "job_b")


class TestProductivityHTTPAndAnalysis(unittest.TestCase):
    def _req(self, url: str, method: str = "GET", body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, dict(resp.headers), resp.read()

    def test_queue_and_notify_http_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cfg = KitConfig(roots=[str(root)], host="127.0.0.1", port=0)
            srv = create_server(
                cfg,
                meta_path=root / "meta.json",
                notify_path=root / "notify.json",
                queue_path=root / "queue.json",
                start_background=False,
            )
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                st, _, raw = self._req(f"http://127.0.0.1:{port}/api/overview")
                self.assertEqual(st, 200)
                ov = json.loads(raw.decode("utf-8"))
                self.assertIn("queue_summary", ov)
                self.assertIn("notify_enabled", ov)

                st, _, raw = self._req(f"http://127.0.0.1:{port}/api/actions/notify/save", "POST", {
                    "enabled": False,
                    "channel": "dingtalk",
                    "webhook_url": "https://example.invalid/hook",
                    "keyword": "VRK",
                })
                self.assertEqual(st, 200)

                st, _, raw = self._req(f"http://127.0.0.1:{port}/api/actions/queue/add", "POST", {
                    "name": "qtest",
                    "root_idx": 0,
                    "work_rel_dir": "",
                    "command": "echo ok",
                })
                self.assertEqual(st, 200)
                jid = json.loads(raw.decode("utf-8"))["job"]["id"]

                st, _, raw = self._req(f"http://127.0.0.1:{port}/api/queue")
                self.assertEqual(st, 200)
                self.assertEqual(json.loads(raw.decode("utf-8"))["queued_count"], 1)

                st, _, _ = self._req(f"http://127.0.0.1:{port}/api/actions/queue/cancel", "POST", {"id": jid})
                self.assertEqual(st, 200)
                st, _, _ = self._req(f"http://127.0.0.1:{port}/api/actions/queue/remove", "POST", {"id": jid})
                self.assertEqual(st, 200)
            finally:
                srv.shutdown()
                srv.server_close()

    @unittest.skipUnless(_HAS_NUMPY_PIL, "numpy and pillow required for A/B analysis tests")
    def test_ab_residual_probe_and_fft_endpoints(self) -> None:
        import numpy as np  # type: ignore
        from PIL import Image  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            y, x = np.mgrid[0:64, 0:64]
            a = np.zeros((64, 64, 3), dtype=np.uint8)
            a[..., 0] = np.clip(128 + 60 * np.sin(x / 3.0), 0, 255).astype(np.uint8)
            a[..., 1] = 100
            a[..., 2] = 80
            b = a.copy()
            b[..., 0] = np.clip(a[..., 0].astype(np.int32) + 25, 0, 255).astype(np.uint8)
            Image.fromarray(a).save(root / "a.png")
            Image.fromarray(b).save(root / "b.png")

            cfg = KitConfig(roots=[str(root)], host="127.0.0.1", port=0)
            srv = create_server(cfg, meta_path=root / "meta.json", notify_path=root / "notify.json", queue_path=root / "queue.json")
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                st, hdrs, png = self._req(f"http://127.0.0.1:{port}/api/ab/residual?root_a=0&path_a=a.png&root_b=0&path_b=b.png&gain=5")
                self.assertEqual(st, 200)
                self.assertTrue(png.startswith(b"\x89PNG"))
                stats = json.loads(hdrs["X-VRK-Stats"])
                self.assertGreater(stats["mae"], 0.0)

                st, _, raw = self._req(f"http://127.0.0.1:{port}/api/ab/probe?root_a=0&path_a=a.png&root_b=0&path_b=b.png&x=0.5&y=0.5")
                self.assertEqual(st, 200)
                probe = json.loads(raw.decode("utf-8"))
                self.assertEqual(probe["width"], 64)
                self.assertGreater(probe["abs_diff"][0], 0)

                st, _, raw = self._req(f"http://127.0.0.1:{port}/api/ab/fft?root_a=0&path_a=a.png&root_b=0&path_b=b.png&x=0&y=0&w=1&h=1")
                self.assertEqual(st, 200)
                fft_d = json.loads(raw.decode("utf-8"))
                self.assertTrue(fft_d["fft_a_b64"].startswith("data:image/png;base64,"))
                self.assertTrue(fft_d["fft_diff_b64"].startswith("data:image/png;base64,"))
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
