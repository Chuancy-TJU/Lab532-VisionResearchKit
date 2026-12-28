import pathlib
import tempfile
import unittest

from research_kit.dash.collectors import (
    build_alerts,
    capture_tmux_pane,
    classify_disk_level,
    discover_experiments,
    discover_html_files,
    discover_vis_dirs,
    pair_vis_dirs,
)


class TestCollectors(unittest.TestCase):
    def test_disk_thresholds(self):
        self.assertEqual(classify_disk_level(100.0, 50.0), "ok")
        self.assertEqual(classify_disk_level(25.0, 50.0), "warn")
        self.assertEqual(classify_disk_level(100.0, 91.0), "warn")
        self.assertEqual(classify_disk_level(10.0, 50.0), "crit")
        self.assertEqual(classify_disk_level(100.0, 96.0), "crit")

    def test_tmux_name_sanitization(self):
        res = capture_tmux_pane("bad;rm -rf /")
        self.assertFalse(res["ok"])
        self.assertIn("invalid", res["error"])

    def test_html_and_vis_discovery_and_pairing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            # Valid HTML
            out_dir = root / "outputs" / "report"
            out_dir.mkdir(parents=True)
            (out_dir / "compare.html").write_text("<html><head><title>My Compare</title></head></html>", encoding="utf-8")
            # Pruned HTML in assets & .git
            assets = out_dir / "compare_assets"
            assets.mkdir()
            (assets / "ignore.html").write_text("<html><title>Ignore</title></html>", encoding="utf-8")
            git_dir = root / ".git"
            git_dir.mkdir()
            (git_dir / "bad.html").write_text("<html></html>", encoding="utf-8")

            htmls = discover_html_files([str(root)], force=True)
            self.assertEqual(len(htmls), 1)
            self.assertEqual(htmls[0]["title"], "My Compare")

            # Vis dirs and pairing
            va = root / "visualization" / "run_a"
            vb = root / "visualization" / "run_b"
            va.mkdir(parents=True)
            vb.mkdir(parents=True)
            (va / "s01.png").write_bytes(b"png")
            (va / "s02.jpg").write_bytes(b"jpg")
            (va / "only_a.png").write_bytes(b"png")
            (vb / "s01.png").write_bytes(b"png")
            (vb / "s02.webp").write_bytes(b"webp")
            (vb / "only_b.png").write_bytes(b"png")

            vdirs = discover_vis_dirs([str(root)], force=True)
            rels = {d["rel_dir"] for d in vdirs}
            self.assertEqual(rels, {"visualization/run_a", "visualization/run_b"})

            paired = pair_vis_dirs(va, vb, "/files/0/visualization/run_a", "/files/0/visualization/run_b")
            self.assertEqual(paired["count"], 2)
            self.assertEqual(paired["unmatched_a"], 1)
            self.assertEqual(paired["unmatched_b"], 1)
            names = [p["name"] for p in paired["pairs"]]
            self.assertEqual(names, ["s01", "s02"])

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
            self.assertEqual(exps[0]["status"], "error")
            alerts = build_alerts(
                [{"labels": ["/tmp"], "free_gb": 8.4, "used_pct": 99.0, "level": "crit"}],
                {"available": True, "gpus": [{"index": 0, "util_pct": 0, "mem_used_mib": 12000, "idle_with_vram": True}]},
                exps,
            )
            levels = [a["level"] for a in alerts]
            self.assertEqual(levels.count("crit"), 2)
            self.assertEqual(levels.count("warn"), 1)


if __name__ == "__main__":
    unittest.main()
