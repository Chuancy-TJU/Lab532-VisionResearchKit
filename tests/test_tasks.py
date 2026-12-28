import importlib.util
import unittest

from vrk.registry import REGISTRY

HAS_VIZ = (
    importlib.util.find_spec("numpy") is not None
    and importlib.util.find_spec("PIL") is not None
)


class TestTaskRegistration(unittest.TestCase):
    def test_six_builtin_tasks_registered(self):
        names = {t["name"] for t in REGISTRY.list_tasks()}
        self.assertEqual(names, {"denoising", "super_res", "demoire", "hdr", "raw_compress", "video_restore"})


@unittest.skipUnless(HAS_VIZ, "Requires optional [viz] deps (numpy + pillow)")
class TestBuiltinTasks(unittest.TestCase):
    def _make_textured(self, h=96, w=96):
        import numpy as np

        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        base = 128.0 + 60.0 * np.sin(xx * 0.25) * np.cos(yy * 0.18)
        img = np.stack([base, base * 0.9 + 10.0, base * 0.8 + 20.0], axis=-1)
        return np.clip(img, 0, 255).astype(np.uint8)

    def test_denoising_diagnostics_and_views(self):
        import numpy as np

        gt = self._make_textured()
        # Heavily blurred + purple cast
        blurred = np.full_like(gt, 128)
        blurred[..., 0] = 170
        blurred[..., 2] = 170
        task = REGISTRY.get_task("denoising")
        metrics = {m.name: m.value for m in task.compute_metrics(blurred, gt)}
        self.assertIn("psnr", metrics)
        self.assertIn("ssim", metrics)
        diags = {d.code for d in task.diagnose(blurred, gt)}
        self.assertIn("over_smoothing", diags)
        self.assertIn("color_cast", diags)
        views = task.build_views(blurred, gt=gt, inp=gt)
        self.assertEqual(views["residual_5x"].dtype, np.uint8)

    def test_super_res_metrics_and_views(self):
        gt = self._make_textured()
        pred = gt.copy()
        task = REGISTRY.get_task("super_res")
        m = {x.name: x.value for x in task.compute_metrics(pred, gt)}
        self.assertGreater(m["psnr"], 90.0)
        views = task.build_views(pred, gt=gt)
        self.assertIn("edge_crop_split", views)

    def test_demoire_fft_and_views(self):
        import numpy as np

        gt = self._make_textured()
        yy, xx = np.mgrid[0:96, 0:96].astype(np.float32)
        stripe = (45.0 * np.sin(2.0 * np.pi * (0.18 * xx + 0.12 * yy))).astype(np.float32)
        pred = np.clip(gt.astype(np.float32) + stripe[..., None], 0, 255).astype(np.uint8)
        task = REGISTRY.get_task("demoire")
        diags = {d.code for d in task.diagnose(pred, gt)}
        self.assertIn("achromatic_moire_residual", diags)
        views = task.build_views(pred, gt=gt, inp=pred)
        self.assertEqual(views["fft_spectrum"].dtype, np.uint8)

    def test_hdr_metrics_and_ev_views(self):
        import numpy as np

        rng = np.random.default_rng(0)
        gt = rng.uniform(0.0, 4.0, size=(64, 64, 3)).astype(np.float32)
        pred = gt * 0.95
        task = REGISTRY.get_task("hdr")
        m = {x.name: x.value for x in task.compute_metrics(pred, gt)}
        self.assertIn("psnr_mu", m)
        self.assertIn("psnr_l", m)
        views = task.build_views(pred, gt=gt)
        self.assertIn("pred_neg2ev", views)
        self.assertIn("pred_pos2ev", views)

    def test_raw_compress_and_bd_rate(self):
        import numpy as np
        from vrk.tasks.raw_compress import compute_bd_rate

        gt = np.random.default_rng(1).integers(500, 12000, size=(32, 32, 4), dtype=np.uint16)
        pred = gt.copy()
        pred[..., 0] = np.clip(pred[..., 0].astype(np.int32) + 3500, 0, 16383).astype(np.uint16)
        task = REGISTRY.get_task("raw_compress")
        m = {x.name: x.value for x in task.compute_metrics(pred, gt, bpp=0.5)}
        self.assertIn("isp_psnr", m)
        self.assertIn("raw_psnr", m)
        self.assertEqual(m["bpp"], 0.5)
        diags = {d.code for d in task.diagnose(pred, gt)}
        self.assertIn("post_isp_color_shift", diags)

        # Identical curves yield ~0% BD-Rate; shifted lower rate yields negative BD-Rate
        bdr0 = compute_bd_rate([0.5, 1.0, 2.0, 4.0], [30, 33, 36, 39], [0.5, 1.0, 2.0, 4.0], [30, 33, 36, 39])
        self.assertAlmostEqual(bdr0, 0.0, places=3)
        bdr_better = compute_bd_rate([0.5, 1.0, 2.0, 4.0], [30, 33, 36, 39], [0.4, 0.8, 1.6, 3.2], [30, 33, 36, 39])
        self.assertLess(bdr_better, -15.0)

    def test_video_restore_flicker_and_views(self):
        import numpy as np

        gt = np.full((6, 48, 48, 3), 120, dtype=np.uint8)
        flick = gt.copy()
        for t in range(6):
            flick[t] = 180 if t % 2 == 0 else 60
        task = REGISTRY.get_task("video_restore")
        diags = {d.code for d in task.diagnose(flick, gt)}
        self.assertIn("luma_flicker", diags)
        views = task.build_views(flick, gt=gt)
        self.assertIn("xt_slice_pred", views)
        self.assertIn("temporal_diff_pred", views)


if __name__ == "__main__":
    unittest.main()
