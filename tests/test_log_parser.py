import json
import os
import pathlib
import tempfile
import time
import unittest

from research_kit.dash.log_parser import (
    infer_total_iter,
    parse_log_summary,
    parse_run_metrics,
    read_log_tail,
)


class TestLogParser(unittest.TestCase):
    def test_basicsr_comma_iter_and_lr_tuple(self):
        with tempfile.TemporaryDirectory() as tmp:
            exp = pathlib.Path(tmp) / "ESDNet_Demo_200k"
            exp.mkdir()
            (exp / "train.yml").write_text("train:\n  total_iter: 200000\n", encoding="utf-8")
            log = exp / "train_demo_20261228.log"
            lines = [
                "2026-12-28 11:22:26,327 INFO: [ESDNe..][epoch: 37, iter: 150,000, lr:(3.014e-05,)] [eta: 6:57:14, time (data): 0.438 (0.046)] l_pix_rgb: 8.1499e-03 l_pix_isp: 2.9543e-02 l_percep: 5.2660e-01",
                "2026-12-28 11:23:30,226 INFO: [ESDNe..][epoch: 37, iter: 151,500, lr:(2.851e-05,)] [eta: 6:44:18, time (data): 0.467 (0.064)] l_pix_rgb: 1.0707e-02 l_pix_isp: 5.9286e-02 l_percep: 1.2223e+00",
                "2026-12-28 11:24:00,000 INFO: Validation val_set",
                "2026-12-28 11:24:01,000 INFO: \t # psnr: 31.4200",
            ]
            log.write_text("\n".join(lines) + "\n", encoding="utf-8")

            summary = parse_log_summary(log, exp_dir=exp)
            self.assertEqual(summary["log_format"], "basicsr")
            self.assertEqual(summary["iter"], 151500)
            self.assertEqual(summary["total_iter"], 200000)
            self.assertAlmostEqual(summary["progress_pct"], 75.75, places=2)
            self.assertAlmostEqual(summary["lr"], 2.851e-05, places=9)
            self.assertEqual(summary["eta"], "6:44:18")
            self.assertAlmostEqual(summary["iter_time"], 0.467, places=3)
            self.assertEqual(summary["status"], "running")

            metrics = parse_run_metrics(log, max_points=100)
            self.assertEqual(metrics["steps"], [150000, 151500])
            self.assertAlmostEqual(metrics["series"]["l_pix_rgb"][1], 0.010707, places=6)
            self.assertIn("val/val_set/psnr", metrics["val_series"])
            self.assertAlmostEqual(metrics["val_series"]["val/val_set/psnr"][0]["value"], 31.42, places=2)

    def test_nan_and_fatal_error_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            exp = pathlib.Path(tmp) / "Run_10k"
            exp.mkdir()
            log_nan = exp / "train_nan.log"
            log_nan.write_text(
                "2026-12-28 11:00:00,000 INFO: [Net][epoch: 1, iter: 1,000, lr:(1e-4,)] [eta: 0:10:00, time (data): 0.1 (0.01)] l_pix: nan\n",
                encoding="utf-8",
            )
            s_nan = parse_log_summary(log_nan, exp_dir=exp)
            self.assertEqual(s_nan["status"], "error")
            self.assertEqual(s_nan["latest_metrics"]["l_pix"], "NaN")

            log_oom = exp / "train_oom.log"
            log_oom.write_text(
                "2026-12-28 11:00:00,000 INFO: [Net][epoch: 1, iter: 500, lr:(1e-4,)] [eta: 0:10:00, time (data): 0.1 (0.01)] l_pix: 0.2\n"
                "RuntimeError: CUDA out of memory. Tried to allocate 2.00 GiB\n",
                encoding="utf-8",
            )
            s_oom = parse_log_summary(log_oom, exp_dir=exp)
            self.assertEqual(s_oom["status"], "error")
            self.assertIn("RuntimeError", s_oom["status_reason"])

    def test_generic_jsonl_and_kv_and_downsampling(self):
        with tempfile.TemporaryDirectory() as tmp:
            exp = pathlib.Path(tmp) / "akr_50k"
            exp.mkdir()
            self.assertEqual(infer_total_iter(exp), 50000)

            jl = exp / "metrics.jsonl"
            with jl.open("w", encoding="utf-8") as f:
                for i in range(0, 1000, 10):
                    f.write(json.dumps({"step": i, "loss": 1.0 / (i + 1), "psnr": 20.0 + i * 0.01}) + "\n")
            metrics = parse_run_metrics(jl, max_points=20)
            self.assertEqual(metrics["log_format"], "jsonl")
            self.assertEqual(metrics["total_points"], 100)
            self.assertEqual(len(metrics["steps"]), 20)
            self.assertEqual(metrics["steps"][0], 0)
            self.assertEqual(metrics["steps"][-1], 990)

            kv = exp / "train.log"
            kv.write_text(
                "2026-12-28 10:00:00 step=100 lr=1e-4 loss=0.5\n"
                "2026-12-28 10:01:00 step=200 lr=1e-4 loss=0.3\n"
                "End of training\n",
                encoding="utf-8",
            )
            s = parse_log_summary(kv, exp_dir=exp)
            self.assertEqual(s["log_format"], "kv")
            self.assertEqual(s["status"], "completed")
            self.assertEqual(s["iter"], 200)

    def test_cache_invalidation_on_append_and_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = pathlib.Path(tmp) / "metrics.jsonl"
            log.write_text(json.dumps({"step": 1, "loss": 0.5}) + "\n", encoding="utf-8")
            m1 = parse_run_metrics(log)
            self.assertEqual(m1["steps"], [1])

            time.sleep(0.01)
            with log.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"step": 2, "loss": 0.25}) + "\n")
            os.utime(log, None)
            m2 = parse_run_metrics(log)
            self.assertEqual(m2["steps"], [1, 2])
            self.assertEqual(len(read_log_tail(log, n_lines=1)), 1)


if __name__ == "__main__":
    unittest.main()
