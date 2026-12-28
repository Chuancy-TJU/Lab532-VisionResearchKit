import json
import pathlib
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from research_kit.config import KitConfig
from research_kit.dash.server import DashState, create_server


class TestDashServer(unittest.TestCase):
    def test_path_traversal_guard_unit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            (root / "ok.txt").write_text("hello", encoding="utf-8")
            state = DashState(KitConfig(roots=[str(root)]))
            target, err = state.resolve_safe(0, "ok.txt")
            self.assertEqual(target, root / "ok.txt")
            self.assertEqual(err, "")
            bad, err2 = state.resolve_safe(0, "../../etc/passwd")
            self.assertIsNone(bad)
            self.assertIn("blocked", err2)
            bad_enc, _ = state.resolve_safe(0, "%2e%2e/%2e%2e/etc/passwd")
            self.assertIsNone(bad_enc)
            bad_idx, _ = state.resolve_safe(5, "ok.txt")
            self.assertIsNone(bad_idx)

    def test_http_endpoints_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            exp = root / "exp_demo_10k"
            exp.mkdir()
            (exp / "train_demo.log").write_text(
                "2026-12-28 11:00:00,000 INFO: [D][epoch: 1, iter: 2,500, lr:(1e-4,)] [eta: 0:30:00, time (data): 0.2 (0.02)] l_pix: 0.12\n",
                encoding="utf-8",
            )
            va = root / "visualization" / "a"
            vb = root / "visualization" / "b"
            va.mkdir(parents=True)
            vb.mkdir(parents=True)
            (va / "img1.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            (vb / "img1.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            (root / "visualization" / "viewer.html").write_text("<html><title>Demo Viewer</title></html>", encoding="utf-8")

            cfg = KitConfig(roots=[str(root)], host="127.0.0.1", port=0)
            server = create_server(cfg)
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                with urllib.request.urlopen(base + "/") as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn(b"research-kit", resp.read())

                with urllib.request.urlopen(base + "/api/overview") as resp:
                    ov = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(len(ov["experiments"]), 1)
                    run_id = ov["experiments"][0]["id"]

                with urllib.request.urlopen(base + f"/api/runs/{run_id}/metrics") as resp:
                    met = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(met["steps"], [2500])

                with urllib.request.urlopen(base + "/api/html_files?refresh=1") as resp:
                    hf = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(hf["count"], 1)
                    viewer_url = hf["items"][0]["url"]

                with urllib.request.urlopen(base + viewer_url) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn(b"Demo Viewer", resp.read())

                with urllib.request.urlopen(
                    base + "/api/compare_dirs?root_a=0&dir_a=visualization/a&root_b=0&dir_b=visualization/b"
                ) as resp:
                    cmp_res = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(cmp_res["count"], 1)

                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(base + "/files/0/%2e%2e/%2e%2e/etc/passwd")
                self.assertEqual(ctx.exception.code, 403)
            finally:
                server.shutdown()
                server.server_close()
                t.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
