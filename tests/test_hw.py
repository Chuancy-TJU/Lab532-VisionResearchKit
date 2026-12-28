"""Unit tests for vrk.core.hw (stdlib op audit + optional torch profiler)."""
from __future__ import annotations

import importlib.util
import unittest

from vrk.core.hw import audit_operator_list, format_hw_report_md, profile_torch_model

HAS_TORCH = importlib.util.find_spec("torch") is not None


class TestHwAudit(unittest.TestCase):
    def test_audit_operator_classification(self) -> None:
        rep = audit_operator_list(["Conv2d", "Conv2d", "ReLU", "LayerNorm", "FFT", "CustomMagicOp"])
        self.assertEqual(rep["total_op_instances"], 6)
        self.assertEqual(rep["unique_ops"], 5)
        self.assertEqual({x["op"] for x in rep["ok"]}, {"Conv2d", "ReLU"})
        self.assertEqual({x["op"] for x in rep["warn"]}, {"LayerNorm"})
        self.assertEqual({x["op"] for x in rep["risk"]}, {"FFT"})
        self.assertEqual({x["op"] for x in rep["unknown"]}, {"CustomMagicOp"})
        md = format_hw_report_md(rep)
        self.assertIn("Operator Audit", md)
        self.assertIn("FFT", md)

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
        self.assertEqual(rep["op_audit"]["verdict"], "friendly")
        md = format_hw_report_md(rep)
        self.assertIn("Params:", md)


if __name__ == "__main__":
    unittest.main()
