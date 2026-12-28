import importlib.util
import pathlib
import tempfile
import unittest

HAS_VIZ = (
    importlib.util.find_spec("numpy") is not None
    and importlib.util.find_spec("PIL") is not None
)


@unittest.skipUnless(HAS_VIZ, "Requires optional [viz] deps (numpy + pillow)")
class TestModalities(unittest.TestCase):
    def test_rgb_hdr_transforms(self):
        import numpy as np
        from vrk.modalities.rgb import RGBAdapter, linear_to_srgb, rgb_to_lab, rgb_to_yuv, srgb_to_linear, tonemap

        hdr = np.random.default_rng(0).uniform(0.0, 4.0, size=(32, 32, 3)).astype(np.float32)
        for m in ("linear", "reinhard", "mu_law", "aces"):
            tm = tonemap(hdr, method=m, ev=0.5)
            self.assertEqual(tm.dtype, np.uint8)
            self.assertEqual(tm.shape, (32, 32, 3))

        srgb = np.linspace(0, 1, 30, dtype=np.float32).reshape(2, 5, 3)
        self.assertTrue(np.allclose(linear_to_srgb(srgb_to_linear(srgb)), srgb, atol=1e-4))
        self.assertEqual(rgb_to_yuv(srgb).shape, srgb.shape)
        self.assertEqual(rgb_to_lab(srgb).shape, srgb.shape)

        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp) / "hdr_sample.npy"
            np.save(str(p), hdr)
            adapter = RGBAdapter()
            sample = adapter.load(p)
            self.assertTrue(sample.metadata["is_hdr"])
            self.assertEqual(adapter.to_preview(sample, ev=-1.0).shape, (32, 32, 3))
            st = adapter.stats(sample)
            self.assertGreater(st["dynamic_range_stops"], 0.0)

    def test_raw_mosaic_and_packed_isp(self):
        import numpy as np
        from vrk.modalities.raw import RAWAdapter, pack_bayer, render_raw_preview, unpack_bayer

        mosaic = np.random.default_rng(1).integers(100, 15000, size=(64, 64), dtype=np.uint16)
        packed = pack_bayer(mosaic, "RGGB")
        self.assertEqual(packed.shape, (32, 32, 4))
        self.assertTrue(np.array_equal(unpack_bayer(packed, "RGGB"), mosaic))

        prev = render_raw_preview(mosaic, bayer_pattern="RGGB", white_level=16383.0, ev=1.0)
        self.assertEqual(prev.dtype, np.uint8)
        self.assertEqual(prev.shape, (64, 64, 3))

        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp) / "raw_4ch.npz"
            np.savez(str(p), raw=packed, white_level=16383.0, bayer_pattern="RGGB")
            adapter = RAWAdapter()
            sample = adapter.load(p)
            self.assertEqual(adapter.to_preview(sample, ev=0.5).shape, (64, 64, 3))
            st = adapter.stats(sample)
            self.assertEqual(st["layout"], "packed_4ch")
            self.assertIn("corner_to_center_ratio", st)

    def test_event_stream_and_voxel(self):
        import numpy as np
        from vrk.modalities.event import EventAdapter, overlay_events_on_image, render_voxel_slices

        rng = np.random.default_rng(2)
        n = 500
        x = rng.integers(0, 64, size=n)
        y = rng.integers(0, 48, size=n)
        t = np.sort(rng.uniform(0, 10000, size=n))
        p_ev = rng.choice([0, 1], size=n)

        with tempfile.TemporaryDirectory() as tmp:
            sp = pathlib.Path(tmp) / "events_demo.npz"
            np.savez(str(sp), x=x, y=y, t=t, p=p_ev, sensor_hw=[48, 64])
            adapter = EventAdapter()
            sample = adapter.load(sp)
            prev = adapter.to_preview(sample)
            self.assertEqual(prev.shape, (48, 64, 3))
            base = np.full((48, 64, 3), 120, dtype=np.uint8)
            ov = overlay_events_on_image(base, prev)
            self.assertEqual(ov.shape, (48, 64, 3))
            st = adapter.stats(sample)
            self.assertEqual(st["representation"], "stream")
            self.assertEqual(st["num_events"], n)

            vox = rng.normal(0.0, 1.0, size=(5, 48, 64)).astype(np.float32)
            strip = render_voxel_slices(vox, max_bins=5)
            self.assertEqual(strip.shape, (48, 64 * 5, 3))

    def test_video_sequence_helpers(self):
        import numpy as np
        from vrk.modalities.video import (
            VideoAdapter,
            compute_flicker_index,
            compute_temporal_diff,
            make_xt_slice,
            save_animated_preview,
        )

        frames = np.zeros((6, 32, 48, 3), dtype=np.uint8)
        for i in range(6):
            frames[i, :, i * 4 : i * 4 + 8, 0] = 200
            frames[i, :, :, 1] = 40 + i * 5

        diff = compute_temporal_diff(frames)
        self.assertEqual(diff.shape, (5, 32, 48, 3))
        xt = make_xt_slice(frames, axis="x", scale_t=2)
        self.assertEqual(xt.shape, (12, 48, 3))
        fl = compute_flicker_index(frames)
        self.assertGreater(fl["mean_abs_diff"], 0.0)

        with tempfile.TemporaryDirectory() as tmp:
            vp = pathlib.Path(tmp) / "clip.npy"
            np.save(str(vp), frames)
            adapter = VideoAdapter()
            sample = adapter.load(vp)
            self.assertEqual(adapter.to_preview(sample, mode="xt_slice").shape[1], 48)
            anim_out = save_animated_preview(frames, pathlib.Path(tmp) / "anim.webp", fps=10)
            self.assertTrue(anim_out.is_file())
            self.assertGreater(anim_out.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
