import importlib.util
import pathlib
import tempfile
import unittest

HAS_VIZ = (
    importlib.util.find_spec("numpy") is not None
    and importlib.util.find_spec("PIL") is not None
)


@unittest.skipUnless(HAS_VIZ, "Requires optional [viz] deps (numpy + pillow)")
class TestViz(unittest.TestCase):
    def test_overlays_crops_and_spectra(self):
        import numpy as np
        from vrk.core.viz import (
            blend_heatmap,
            compute_patch_log_fft,
            draw_crop_boxes,
            draw_points_overlay,
            make_abs_diff_heatmap,
            make_side_by_side,
            make_signed_residual,
            make_split_comparison,
            overlay_segmentation,
            pick_high_edge_box,
            resize_fit,
        )

        img = np.random.default_rng(0).integers(0, 255, size=(128, 128, 3), dtype=np.uint8)
        seg = np.zeros((128, 128), dtype=np.int32)
        seg[10:60, 10:60] = 1
        seg[60:110, 60:110] = 2

        self.assertEqual(overlay_segmentation(img, seg).shape, (128, 128, 3))
        self.assertEqual(draw_points_overlay(img, [(20, 30)], labels=["p"]).shape, (128, 128, 3))
        self.assertEqual(blend_heatmap(img, np.linspace(0, 1, 64 * 64).reshape(64, 64)).shape, (128, 128, 3))
        self.assertEqual(make_signed_residual(img, img // 2).shape, (128, 128, 3))
        self.assertEqual(make_abs_diff_heatmap(img, img // 2).shape, (128, 128, 3))
        self.assertEqual(draw_crop_boxes(img, [(5, 40, 5, 40)], labels=["ROI"]).shape, (128, 128, 3))

        box = pick_high_edge_box(img, crop_size=48)
        self.assertEqual(box[1] - box[0], 48)
        self.assertEqual(box[3] - box[2], 48)
        self.assertEqual(make_split_comparison(img, img).shape, (128, 128, 3))
        self.assertEqual(make_side_by_side(img, img).shape, (128, 256, 3))
        self.assertEqual(resize_fit(img, 100, 80).shape, (80, 100, 3))

        pw = compute_patch_log_fft(img.astype(np.float32), center_xy=(64, 64), patch_size=64, nfft=96)
        self.assertEqual(pw.shape, (96, 96))

    def test_inspector_exports_and_new_controls(self):
        import numpy as np
        from vrk.core.viz import InteractiveInspectorBuilder, build_animation_gallery, build_quick_ab_inspector

        a = np.full((64, 64, 3), 80, dtype=np.uint8)
        b = np.full((64, 64, 3), 180, dtype=np.uint8)

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            builder = InteractiveInspectorBuilder(
                title="Test Inspector",
                layers=[
                    {"id": "in", "label": "Input", "short": "In", "hotkey": "1"},
                    {"id": "out", "label": "Output", "short": "Out", "hotkey": "2"},
                ],
                default_layers=("in", "out"),
            )
            builder.add_scene("S01", images={"in": a, "out": b}, short_label="Demo", takeaway="OK")

            ps = builder.export_per_scene(root / "per_scene")
            self.assertTrue(ps["index"].is_file())
            self.assertTrue(ps["S01"].is_file())
            html_text = ps["S01"].read_text(encoding="utf-8")
            self.assertIn("modeGridBtn", html_text)
            self.assertIn("probeReadout", html_text)
            self.assertIn("exportPngBtn", html_text)
            self.assertNotIn("cdn.tailwindcss.com", html_text)

            st = builder.export_standalone(root / "standalone.html")
            self.assertTrue(st.is_file())

            mf = builder.export_multifile(root / "multi.html")
            self.assertTrue(mf.is_file())

            qa = build_quick_ab_inspector(root / "quick_ab", {"S01": (a, b)})
            self.assertTrue(qa["index"].is_file())

            # Test animation gallery
            from vrk.modalities.video import save_animated_preview

            frames = np.stack([a, b], axis=0)
            gif_p = save_animated_preview(frames, root / "demo.gif", fps=4)
            gal = build_animation_gallery(
                root / "gallery.html",
                sections=[{"title": "Sec1", "items": [{"title": "Anim1", "src": gif_p}]}],
                standalone=True,
            )
            self.assertTrue(gal.is_file())


if __name__ == "__main__":
    unittest.main()
