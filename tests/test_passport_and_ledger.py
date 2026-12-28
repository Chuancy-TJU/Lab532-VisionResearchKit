import pathlib
import tarfile
import tempfile
import unittest

from vrk.core.passport import (
    ExperimentRecord,
    append_record,
    assert_passport_compatible,
    create_passport,
    export_markdown_table,
    pack_release,
    query_records,
    verify_passport,
)


class TestPassportLedgerPacker(unittest.TestCase):
    def test_passport_create_verify_and_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            train_dir = root / "train"
            test_dir = root / "test"
            train_dir.mkdir()
            test_dir.mkdir()
            (train_dir / "a.bin").write_bytes(b"123")
            (train_dir / "b.bin").write_bytes(b"456")
            (test_dir / "c.bin").write_bytes(b"789")

            pp_train = create_passport(
                train_dir,
                modality="raw",
                calibration={"bayer_pattern": "RGGB", "lsc_applied": True, "black_level": 0.0, "white_level": 16383.0},
                sample_stats_n=0,
            )
            self.assertEqual(pp_train.split["num_files"], 2)
            ok_res = verify_passport(train_dir)
            self.assertTrue(ok_res["ok"])

            # Tamper split
            (train_dir / "extra.bin").write_bytes(b"0")
            bad_split = verify_passport(train_dir)
            self.assertFalse(bad_split["ok"])
            self.assertTrue(any("split manifest mismatch" in e for e in bad_split["errors"]))

            # Calibration mismatch
            create_passport(
                test_dir,
                modality="raw",
                calibration={"bayer_pattern": "RGGB", "lsc_applied": False, "black_level": 0.0, "white_level": 16383.0},
                sample_stats_n=0,
            )
            with self.assertRaises(ValueError):
                assert_passport_compatible(train_dir, test_dir)

            # Exposure drift warning (2.4x darker test)
            pp_train.stats_snapshot = {"mean_luma": 0.104}
            pp_test = create_passport(
                test_dir,
                modality="raw",
                calibration={"bayer_pattern": "RGGB", "lsc_applied": True, "black_level": 0.0, "white_level": 16383.0},
                sample_stats_n=0,
            )
            pp_test.stats_snapshot = {"mean_luma": 0.043}
            import json

            (test_dir / "passport.json").write_text(json.dumps(pp_test.to_dict()), encoding="utf-8")
            drift = verify_passport(test_dir, reference_passport=pp_train, exposure_drift_ratio=1.8)
            self.assertTrue(drift["ok"])
            self.assertTrue(any("exposure/luma drift" in w for w in drift["warnings"]))

    def test_ledger_append_query_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            lp = pathlib.Path(tmp) / "ledger.jsonl"
            append_record(lp, ExperimentRecord.new(name="Base", task="demoire", paper_ref="Table 1", metrics={"psnr": 30.1, "ssim": 0.91}))
            append_record(lp, ExperimentRecord.new(name="Ours", task="demoire", paper_ref="Table 1", metrics={"psnr": 32.4, "ssim": 0.95}))
            recs = query_records(lp, task="demoire", sort_by="psnr", descending=True)
            self.assertEqual([r.name for r in recs], ["Ours", "Base"])
            md = export_markdown_table(recs, higher_is_better={"psnr": True, "ssim": True})
            self.assertIn("**32.4000**", md)
            self.assertIn("Table 1", md)

    def test_pack_release_excludes_junk_and_adds_handover(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = pathlib.Path(tmp) / "my_proj"
            (proj / "src").mkdir(parents=True)
            (proj / "weights").mkdir()
            (proj / "training_states").mkdir()
            (proj / "src" / "main.py").write_text("print('ok')\n", encoding="utf-8")
            (proj / "run.log").write_text("noise\n", encoding="utf-8")
            (proj / "training_states" / "s.state").write_text("state\n", encoding="utf-8")
            (proj / "weights" / "best.pt").write_bytes(b"BEST")
            (proj / "weights" / "old.pt").write_bytes(b"OLD")
            create_passport(proj / "src", modality="rgb", sample_stats_n=0)

            out_tar = pathlib.Path(tmp) / "release.tar.gz"
            info = pack_release(proj, out_tar, checkpoints=["weights/best.pt"])
            self.assertTrue(out_tar.is_file())
            with tarfile.open(str(out_tar), "r:gz") as tf:
                names = set(tf.getnames())
            self.assertIn("my_proj/HANDOVER.md", names)
            self.assertIn("my_proj/src/main.py", names)
            self.assertIn("my_proj/weights/best.pt", names)
            self.assertNotIn("my_proj/weights/old.pt", names)
            self.assertNotIn("my_proj/run.log", names)
            self.assertEqual(len(info["passports"]), 1)


if __name__ == "__main__":
    unittest.main()
