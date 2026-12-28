"""End-to-end tests for `vrk dash` v0.6.0 asset organizer & control center."""
from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from vrk.config import KitConfig
from vrk.core.dash.server import create_server

HAS_VIZ = (
    importlib.util.find_spec("numpy") is not None
    and importlib.util.find_spec("PIL") is not None
)


def _get_json(url: str) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _post_json(url: str, payload: dict) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST", headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class TestWorkspaceOps(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base_tmp = pathlib.Path(self._tmp.name).resolve()
        self.root = self.base_tmp / "workspace"
        self.root.mkdir()
        self.meta_path = self.base_tmp / "workspace_meta.json"

        # Completed experiment A
        self.exp_a = self.root / "experiments" / "exp_a_10k"
        (self.exp_a / "models").mkdir(parents=True)
        (self.exp_a / "training_states").mkdir(parents=True)
        (self.exp_a / "visualization" / "val_set").mkdir(parents=True)
        (self.exp_a / "opt.yml").write_text("name: exp_a\nlr: 1e-4\ntotal_iter: 10000\n", encoding="utf-8")
        log_a = self.exp_a / "train_a.log"
        log_a.write_text(
            "2026-01-01 00:00:00,000 INFO: [A][epoch: 10, iter: 10,000, lr:(1e-5,)] [eta: 0:00:00, time (data): 0.2 (0.01)] l_pix: 0.05\n"
            "2026-01-01 00:01:00,000 INFO: End of training.\n",
            encoding="utf-8",
        )
        old_ts = time.time() - 3600
        os.utime(log_a, (old_ts, old_ts))
        (self.exp_a / "models" / "net_g_2000.pth").write_bytes(b"a" * 4096)
        (self.exp_a / "models" / "net_g_5000.pth").write_bytes(b"b" * 4096)
        (self.exp_a / "models" / "net_g_latest.pth").write_bytes(b"c" * 4096)
        (self.exp_a / "models" / "net_g_best.pth").write_bytes(b"d" * 4096)
        os.utime(self.exp_a / "models" / "net_g_2000.pth", (old_ts - 200, old_ts - 200))
        os.utime(self.exp_a / "models" / "net_g_5000.pth", (old_ts - 100, old_ts - 100))
        (self.exp_a / "training_states" / "2000.state").write_bytes(b"s" * 2048)
        (self.exp_a / "training_states" / "5000.state").write_bytes(b"t" * 2048)
        os.utime(self.exp_a / "training_states" / "2000.state", (old_ts - 200, old_ts - 200))
        (self.exp_a / "visualization" / "val_set" / "img1.png").write_bytes(b"\x89PNG\r\n\x1a\n")

        # Completed experiment B (for config diff)
        self.exp_b = self.root / "experiments" / "exp_b_10k"
        self.exp_b.mkdir(parents=True)
        (self.exp_b / "opt.yml").write_text("name: exp_b\nlr: 2e-4\ntotal_iter: 10000\n", encoding="utf-8")
        log_b = self.exp_b / "train_b.log"
        log_b.write_text("2026-01-01 00:01:00,000 INFO: End of training.\n", encoding="utf-8")
        os.utime(log_b, (old_ts, old_ts))

        # Running experiment (must be protected against physical mutations)
        self.exp_run = self.root / "experiments" / "exp_running_10k"
        self.exp_run.mkdir(parents=True)
        (self.exp_run / "train_run.log").write_text(
            "2026-12-28 12:00:00,000 INFO: [R][epoch: 1, iter: 500, lr:(1e-4,)] [eta: 1:00:00, time (data): 0.2 (0.01)] l_pix: 0.1\n",
            encoding="utf-8",
        )

        # HTML report with companion *_assets dir
        self.html_dir = self.root / "reports"
        self.html_dir.mkdir()
        (self.html_dir / "demo_view.html").write_text(
            '<html><title>Demo</title><img src="demo_view_assets/a.png"></html>',
            encoding="utf-8",
        )
        (self.html_dir / "demo_view_assets").mkdir()
        (self.html_dir / "demo_view_assets" / "a.png").write_bytes(b"img")

        cfg = KitConfig(roots=[str(self.root)], host="127.0.0.1", port=0)
        self.server = create_server(cfg, meta_path=self.meta_path)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=2)
        self._tmp.cleanup()

    def test_meta_rename_move_preview_and_trash_cycle(self) -> None:
        with urllib.request.urlopen(self.base + "/static/control_center.js") as r:
            self.assertEqual(r.status, 200)
            self.assertIn(b"VRK_CC", r.read())

        # Metadata update & overview enrichment
        code, mu = _post_json(self.base + "/api/actions/meta/update", {
            "root_idx": 0, "rel_path": "reports/demo_view.html",
            "alias": "Main Demo", "tags": "#V4, paper", "starred": True, "category": "archived", "notes": "keep me",
        })
        self.assertEqual(code, 200)
        self.assertEqual(mu["meta"]["tags"], ["V4", "paper"])
        self.assertTrue(mu["meta"]["starred"])

        # Rename HTML -> companion *_assets renamed & ref rewritten & meta migrated
        code, rn = _post_json(self.base + "/api/actions/fs/rename", {
            "root_idx": 0, "rel_path": "reports/demo_view.html", "new_name": "renamed_view.html",
        })
        self.assertEqual(code, 200)
        new_html = self.html_dir / "renamed_view.html"
        self.assertTrue(new_html.is_file())
        self.assertTrue((self.html_dir / "renamed_view_assets" / "a.png").is_file())
        self.assertIn("renamed_view_assets/a.png", new_html.read_text(encoding="utf-8"))

        # Metadata followed rename
        code, br = _get_json(self.base + "/api/browse?root=0&path=reports&file_type=html")
        self.assertEqual(code, 200)
        self.assertEqual(br["entries"][0]["meta"]["alias"], "Main Demo")

        # mkdir + batch move (carries companion *_assets)
        code, _ = _post_json(self.base + "/api/actions/fs/mkdir", {"root_idx": 0, "parent_path": "reports", "name": "archive"})
        self.assertEqual(code, 200)
        code, mv = _post_json(self.base + "/api/actions/fs/move", {
            "items": [{"root_idx": 0, "rel_path": "reports/renamed_view.html"}],
            "dst_root_idx": 0, "dst_dir": "reports/archive",
        })
        self.assertEqual(code, 200)
        self.assertEqual(mv["moved_count"], 1)
        self.assertTrue((self.html_dir / "archive" / "renamed_view.html").is_file())
        self.assertTrue((self.html_dir / "archive" / "renamed_view_assets").is_dir())

        # Self-nesting directory move must fail cleanly
        code, mv_bad = _post_json(self.base + "/api/actions/fs/move", {
            "items": [{"root_idx": 0, "rel_path": "reports"}],
            "dst_root_idx": 0, "dst_dir": "reports/archive",
        })
        self.assertEqual(code, 200)
        self.assertEqual(mv_bad["moved_count"], 0)
        self.assertEqual(len(mv_bad["errors"]), 1)

        # Text preview
        code, pv = _post_json(self.base + "/api/actions/fs/preview", {
            "root_idx": 0, "rel_path": "experiments/exp_a_10k/opt.yml",
        })
        self.assertEqual(code, 200)
        self.assertEqual(pv["kind"], "text")
        self.assertIn("lr: 1e-4", pv["content"])

        # Trash move -> hidden from discovery -> restore -> purge confirm guard
        code, tr = _post_json(self.base + "/api/actions/trash/move", {
            "root_idx": 0, "rel_path": "reports/archive/renamed_view.html",
        })
        self.assertEqual(code, 200)
        trash_id = tr["item"]["id"]
        self.assertFalse((self.html_dir / "archive" / "renamed_view.html").exists())
        self.assertFalse((self.html_dir / "archive" / "renamed_view_assets").exists())

        code, hf = _get_json(self.base + "/api/html_files?refresh=1")
        self.assertEqual(code, 200)
        self.assertEqual(hf["count"], 0)

        code, tl = _post_json(self.base + "/api/actions/trash/list", {})
        self.assertEqual(code, 200)
        self.assertEqual(tl["count"], 1)

        code, _ = _post_json(self.base + "/api/actions/trash/restore", {"root_idx": 0, "id": trash_id})
        self.assertEqual(code, 200)
        self.assertTrue((self.html_dir / "archive" / "renamed_view.html").is_file())
        self.assertTrue((self.html_dir / "archive" / "renamed_view_assets").is_dir())

        code, tr2 = _post_json(self.base + "/api/actions/trash/move", {
            "root_idx": 0, "rel_path": "reports/archive/renamed_view.html",
        })
        self.assertEqual(code, 200)
        code, _ = _post_json(self.base + "/api/actions/trash/purge", {"root_idx": 0, "id": tr2["item"]["id"], "confirm": False})
        self.assertEqual(code, 400)
        code, pg = _post_json(self.base + "/api/actions/trash/purge", {"root_idx": 0, "id": tr2["item"]["id"], "confirm": True})
        self.assertEqual(code, 200)
        self.assertEqual(pg["purged"], 1)
        self.assertEqual(pg["trash_count"], 0)

    def test_exp_detail_diff_slim_running_guard_and_tmux_guard(self) -> None:
        # Overview exposes trash_count & meta
        code, ov = _get_json(self.base + "/api/overview")
        self.assertEqual(code, 200)
        self.assertIn("trash_count", ov)
        self.assertIn("meta_path", ov)

        # Detail
        code, det = _post_json(self.base + "/api/actions/exp/detail", {"root_idx": 0, "rel_dir": "experiments/exp_a_10k"})
        self.assertEqual(code, 200)
        self.assertEqual(det["configs"][0]["name"], "opt.yml")
        self.assertEqual(len(det["checkpoints"]["prune"]), 3)  # 2000, 5000 pth + 2000.state
        self.assertGreater(det["disk"]["models_mb"], 0)

        # Diff
        code, df = _post_json(self.base + "/api/actions/exp/diff", {
            "root_a": 0, "dir_a": "experiments/exp_a_10k",
            "root_b": 0, "dir_b": "experiments/exp_b_10k",
        })
        self.assertEqual(code, 200)
        self.assertFalse(df["identical"])
        self.assertTrue(any(l["kind"] == "add" and "2e-4" in l["text"] for l in df["lines"]))

        # Slim dry_run then real move to trash (protects latest/best)
        code, dry = _post_json(self.base + "/api/actions/exp/slim", {"root_idx": 0, "rel_dir": "experiments/exp_a_10k", "dry_run": True})
        self.assertEqual(code, 200)
        self.assertEqual(dry["prune_count"], 3)
        self.assertTrue((self.exp_a / "models" / "net_g_2000.pth").exists())

        code, real = _post_json(self.base + "/api/actions/exp/slim", {"root_idx": 0, "rel_dir": "experiments/exp_a_10k", "dry_run": False})
        self.assertEqual(code, 200)
        self.assertEqual(real["trashed_count"], 3)
        self.assertTrue((self.exp_a / "models" / "net_g_latest.pth").exists())
        self.assertTrue((self.exp_a / "models" / "net_g_best.pth").exists())
        self.assertFalse((self.exp_a / "models" / "net_g_2000.pth").exists())

        # Running experiment protection
        code, _ = _post_json(self.base + "/api/actions/fs/rename", {"root_idx": 0, "rel_path": "experiments/exp_running_10k", "new_name": "oops"})
        self.assertEqual(code, 409)
        code, _ = _post_json(self.base + "/api/actions/trash/move", {"root_idx": 0, "rel_path": "experiments/exp_running_10k"})
        self.assertEqual(code, 409)
        code, _ = _post_json(self.base + "/api/actions/exp/slim", {"root_idx": 0, "rel_dir": "experiments/exp_running_10k", "dry_run": False})
        self.assertEqual(code, 409)

        # Tmux safety guards
        code, _ = _post_json(self.base + "/api/actions/tmux/kill", {"session": "vrk-dash", "confirm": "vrk-dash"})
        self.assertEqual(code, 403)
        code, _ = _post_json(self.base + "/api/actions/tmux/interrupt", {"session": "train_0", "confirm": "wrong"})
        self.assertEqual(code, 400)

    @unittest.skipUnless(HAS_VIZ, "Requires optional [viz] deps (numpy + pillow)")
    def test_viz_export_ab_async(self) -> None:
        import numpy as np
        from PIL import Image

        va = self.root / "vis" / "a"
        vb = self.root / "vis" / "b"
        va.mkdir(parents=True)
        vb.mkdir(parents=True)
        arr = np.full((32, 32, 3), 120, dtype=np.uint8)
        Image.fromarray(arr).save(va / "s1.png")
        Image.fromarray(arr).save(vb / "s1.png")

        code, res = _post_json(self.base + "/api/actions/viz/export_ab", {
            "root_a": 0, "dir_a": "vis/a", "root_b": 0, "dir_b": "vis/b",
            "label_a": "A", "label_b": "B", "out_dir": "outputs/ab_export",
        })
        self.assertEqual(code, 202)
        job_id = res["job"]["id"]
        job = None
        for _ in range(50):
            _, job = _get_json(self.base + f"/api/jobs/{job_id}")
            if job["status"] != "running":
                break
            time.sleep(0.1)
        self.assertIsNotNone(job)
        self.assertEqual(job["status"], "done", job.get("error"))
        self.assertTrue(job["result"]["inspector_url"].startswith("/files/0/outputs/ab_export/"))


if __name__ == "__main__":
    unittest.main()
