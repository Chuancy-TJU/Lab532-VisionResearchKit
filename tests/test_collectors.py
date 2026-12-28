import pathlib
import tempfile
import unittest

from vrk.core.dash.collectors import (
    build_alerts,
    capture_tmux_pane,
    classify_disk_level,
    deduplicate_experiments,
    discover_experiments,
    discover_html_files,
    discover_vis_dirs,
    pair_vis_dirs,
)


class TestCollectors(unittest.TestCase):
    def test_disk_thresholds(self):
        self.assertEqual(classify_disk_level(100.0, 50.0), "ok")
        self.assertEqual(classify_disk_level(25.0, 50.0), "warn")
        self.assertEqual(classify_disk_level(10.0, 50.0), "crit")

    def test_tmux_name_sanitization(self):
        res = capture_tmux_pane("bad;rm -rf /")
        self.assertFalse(res["ok"])

    def test_deduplicate_wrapper_log(self):
        runs = [
            {
                "name": "RealExp_200k",
                "iter": 152000,
                "eta": "6:39:56",
                "total_iter": 200000,
                "num_points": 1520,
                "mtime": 100.0,
                "is_canonical_exp": True,
                "latest_metrics": {"l_pix_rgb": 0.0235, "l_pix_isp": 0.08286},
            },
            {
                "name": "queue_wrapper_20261227",
                "iter": 152000,
                "eta": "6:39:56",
                "total_iter": None,
                "num_points": 1520,
                "mtime": 101.0,
                "is_canonical_exp": False,
                "latest_metrics": {"l_pix_rgb": 0.0235, "l_pix_isp": 0.08286},
            },
        ]
        deduped = deduplicate_experiments(runs)
        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0]["name"], "RealExp_200k")

    def test_html_and_modal_vis_dirs_and_pairing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            out_dir = root / "outputs" / "report"
            out_dir.mkdir(parents=True)
            (out_dir / "compare.html").write_text("<html><head><title>My Compare</title></head></html>", encoding="utf-8")
            assets = out_dir / "compare_assets"
            assets.mkdir()
            (assets / "ignore.html").write_text("<html><title>Ignore</title></html>", encoding="utf-8")

            htmls = discover_html_files([str(root)], force=True)
            self.assertEqual(len(htmls), 1)
            self.assertEqual(htmls[0]["title"], "My Compare")

            va = root / "visualization" / "run_a"
            vb = root / "visualization" / "run_b"
            va.mkdir(parents=True)
            vb.mkdir(parents=True)
            (va / "s01.png").write_bytes(b"png")
            (va / "s02.npz").write_bytes(b"npz")
            (vb / "s01.png").write_bytes(b"png")
            (vb / "s02.npz").write_bytes(b"npz")

            vdirs = discover_vis_dirs([str(root)], force=True)
            self.assertEqual(len(vdirs), 2)
            self.assertTrue(all(d["has_modal_files"] for d in vdirs))

            paired = pair_vis_dirs(va, vb, 0, "visualization/run_a", 0, "visualization/run_b")
            self.assertEqual(paired["count"], 2)
            by_name = {p["name"]: p for p in paired["pairs"]}
            self.assertFalse(by_name["s01"]["is_modal"])
            self.assertTrue(by_name["s02"]["is_modal"])
            self.assertTrue(by_name["s02"]["url_a"].startswith("/api/preview?"))

    def test_discover_experiments_and_alerts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            exp = root / "exp1_10k"
            exp.mkdir()
            (exp / "train_exp1.log").write_text(
                "2026-12-28 11:00:00,000 INFO: [E][epoch: 1, iter: 1,000, lr:(1e-4,)] [eta: 1:00:00, time (data): 0.2 (0.02)] l_pix: nan\n",
                encoding="utf-8",
            )
            exps = discover_experiments([str(root)])
            self.assertEqual(len(exps), 1)
            alerts = build_alerts(
                [{"labels": ["/tmp"], "free_gb": 8.4, "used_pct": 99.0, "level": "crit"}],
                {"available": True, "gpus": [{"index": 0, "util_pct": 0, "mem_used_mib": 12000, "idle_with_vram": True}]},
                exps,
            )
            self.assertEqual(len(alerts), 3)


if __name__ == "__main__":
    unittest.main()
