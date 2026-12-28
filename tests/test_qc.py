import importlib.util
import pathlib
import tempfile
import unittest

HAS_VIZ = (
    importlib.util.find_spec("numpy") is not None
    and importlib.util.find_spec("PIL") is not None
)


@unittest.skipUnless(HAS_VIZ, "Requires optional [viz] deps (numpy + pillow)")
class TestQCMining(unittest.TestCase):
    def test_dynamic_regression_mining_ranks_worst_first(self):
        import numpy as np
        from PIL import Image
        from vrk.core.qc import run_qc

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            gt_d = root / "gt"
            base_d = root / "base"
            pred_d = root / "pred"
            out_d = root / "qc_out"
            for d in (gt_d, base_d, pred_d):
                d.mkdir()

            yy, xx = np.mgrid[0:64, 0:64].astype(np.float32)
            tex = np.clip(128.0 + 50.0 * np.sin(xx * 0.2) * np.cos(yy * 0.2), 0, 255).astype(np.uint8)
            rgb = np.stack([tex, tex, tex], axis=-1)

            for name in ("scene_ok1", "scene_ok2", "scene_bad"):
                Image.fromarray(rgb).save(gt_d / f"{name}.png")
                Image.fromarray(rgb).save(base_d / f"{name}.png")
                if name == "scene_bad":
                    # Plant severe purple shift + flat blur regression
                    bad = np.full_like(rgb, 128)
                    bad[..., 0] = 200
                    bad[..., 2] = 200
                    Image.fromarray(bad).save(pred_d / f"{name}.png")
                else:
                    Image.fromarray(np.clip(rgb.astype(np.int16) + 1, 0, 255).astype(np.uint8)).save(pred_d / f"{name}.png")

            report = run_qc(
                pred_dir=pred_d,
                baseline_dir=base_d,
                gt_dir=gt_d,
                task="denoising",
                top_k=2,
                out_dir=out_d,
                build_html=True,
                label_pred="NewModel",
                label_baseline="BaseModel",
            )
            self.assertEqual(report["num_samples"], 3)
            self.assertEqual(report["worst_regressions"][0]["sample_id"], "scene_bad")
            self.assertEqual(report["worst_samples"][0]["sample_id"], "scene_bad")
            self.assertTrue((out_d / "qc_report.json").is_file())
            self.assertTrue((out_d / "qc_summary.md").is_file())
            self.assertTrue((out_d / "inspector" / "index.html").is_file())


if __name__ == "__main__":
    unittest.main()
