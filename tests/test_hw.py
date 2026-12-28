"""Unit tests for vrk.core.hw (PyTorch model efficiency profiler)."""
from __future__ import annotations

import importlib.util
import unittest

from vrk.core.hw import format_hw_report_md, profile_torch_model

HAS_TORCH = importlib.util.find_spec("torch") is not None


class TestHwProfiler(unittest.TestCase):
    def test_format_hw_report_md(self) -> None:
        md = format_hw_report_md({
            "device": "cpu",
            "dtype": "float32",
            "input_shape": [1, 3, 32, 32],
            "params": 240,
            "params_m": 0.0002,
            "macs_g": 0.0003,
            "latency_ms": 1.25,
            "fps": 800.0,
            "peak_vram_mb": 12.5,
        })
        self.assertIn("Model Efficiency Profile", md)
        self.assertIn("12.50 MB", md)

    @unittest.skipUnless(HAS_TORCH, "torch not installed")
    def test_profile_torch_model(self) -> None:
        import torch.nn as nn

        net = nn.Sequential(
            nn.Conv2d(3, 8, 3, padding=1),
            nn.ReLU(),
            nn.Conv2d(8, 3, 1),
        )
        rep = profile_torch_model(net, input_shape=(1, 3, 32, 32), device="cpu", warmup=1, runs=2)
        self.assertGreater(rep["params"], 0)
        self.assertGreater(rep["macs"], 0)
        md = format_hw_report_md(rep)
        self.assertIn("Params:", md)


if __name__ == "__main__":
    unittest.main()
