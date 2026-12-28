"""End-to-end tests for the `vrk dash` v0.5.0 visual research workbench."""
from __future__ import annotations

import importlib.util
import json
import pathlib
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from vrk.config import KitConfig
from vrk.core.dash.actions import extract_ops_from_text
from vrk.core.dash.server import DashState, create_server
from vrk.core.paper import BenchCard, FigureCanvas, save_bench_card

HAS_VIZ = (
    importlib.util.find_spec("numpy") is not None
    and importlib.util.find_spec("PIL") is not None
)


def _get_json(url: str) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _post_json(url: str, payload: dict) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST", headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class TestWorkbenchHelpers(unittest.TestCase):
    def test_gpu_idle_debounce(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = DashState(KitConfig(roots=[tmp]), gpu_idle_debounce_sec=60.0)
            sample = {"available": True, "gpus": [{"index": 3, "mem_used_mib": 21000, "util_pct": 0}]}
            state.apply_gpu_idle_debounce(sample, now=100.0)
            g = sample["gpus"][0]
            self.assertFalse(g["idle_with_vram"])
            self.assertTrue(g["idle_pending"])

            state.apply_gpu_idle_debounce(sample, now=165.0)
            self.assertTrue(sample["gpus"][0]["idle_with_vram"])
            self.assertFalse(sample["gpus"][0]["idle_pending"])

            sample["gpus"][0]["util_pct"] = 85
            state.apply_gpu_idle_debounce(sample, now=170.0)
            self.assertFalse(sample["gpus"][0]["idle_with_vram"])
            self.assertEqual(sample["gpus"][0]["idle_duration_sec"], 0.0)

    def test_extract_ops_from_torch_repr(self) -> None:
        txt = """MyNet(
  (enc): Sequential(
    (0): Conv2d(3, 64, kernel_size=(3, 3))
    (1): LayerNorm((64,))
    (2): ReLU()
  )
  (fft): FFT()
)"""
        ops = extract_ops_from_text(txt)
        self.assertEqual(ops, ["Conv2d", "LayerNorm", "ReLU", "FFT"])
        self.assertEqual(extract_ops_from_text("Conv2d, ReLU FFT"), ["Conv2d", "ReLU", "FFT"])


class TestWorkbenchServer(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self._tmp.name).resolve()

        # Dataset & paper fixtures
        self.ds_a = self.root / "datasets" / "ds_a"
        self.ds_b = self.root / "datasets" / "ds_b"
        self.ds_a.mkdir(parents=True)
        self.ds_b.mkdir(parents=True)
        (self.ds_a / "s01.bin").write_bytes(b"123456")
        (self.ds_b / "s01.bin").write_bytes(b"123456")

        self.paper_dir = self.root / "paper"
        self.paper_dir.mkdir()
        (self.paper_dir / "main.tex").write_text(
            r"\section{Intro}\label{s1}" "\n" r"See \ref{missing_lbl} and TF32." "\n",
            encoding="utf-8",
        )
        canvas = FigureCanvas.from_preset("icml_single", title="Arch", height=120)
        canvas.add_box(16, 30, 120, 50, "Input", role="input")
        canvas.add_box(180, 30, 120, 50, "Output", role="output")
        canvas.add_arrow(136, 55, 180, 55)
        canvas.save_svg(self.paper_dir / "arch.svg")

        self.bench_dir = self.root / "bench"
        self.bench_dir.mkdir()
        save_bench_card(BenchCard(name="Base", task="demoire", params_m=5.0, metrics={"psnr": 30.0}), self.bench_dir / "a.json")
        save_bench_card(BenchCard(name="Ours", task="demoire", params_m=3.1, metrics={"psnr": 32.1}), self.bench_dir / "b.json")

        self.repo_dir = self.root / "clean_repo"
        self.repo_dir.mkdir()
        (self.repo_dir / "hello.py").write_text("print('clean')\n", encoding="utf-8")

        cfg = KitConfig(roots=[str(self.root)], host="127.0.0.1", port=0)
        self.server = create_server(cfg)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=2)
        self._tmp.cleanup()

    def test_static_browse_plugins_and_traversal(self) -> None:
        with urllib.request.urlopen(self.base + "/static/style.css") as r:
            self.assertEqual(r.status, 200)
            self.assertIn(b"--accent", r.read())
        with urllib.request.urlopen(self.base + "/static/help_data.js") as r:
            self.assertEqual(r.status, 200)
            self.assertIn(b"VRK_HELP_DOCS", r.read())
        with urllib.request.urlopen(self.base + "/static/app.js") as r:
            self.assertEqual(r.status, 200)
            self.assertIn(b"/api/actions/qc", r.read())
        code, _ = _get_json(self.base + "/static/..%2fserver.py")
        self.assertIn(code, (403, 404))

        code, plg = _get_json(self.base + "/api/plugins")
        self.assertEqual(code, 200)
        self.assertGreaterEqual(len(plg["tasks"]), 6)

        code, br = _get_json(self.base + "/api/browse?root=0&path=paper&kind=file&exts=svg")
        self.assertEqual(code, 200)
        self.assertEqual([e["name"] for e in br["entries"]], ["arch.svg"])

        code, _ = _get_json(self.base + "/api/browse?root=0&path=../../etc")
        self.assertEqual(code, 403)

    def test_passport_ledger_paper_hw_debate_and_check_repo(self) -> None:
        # Passport create + verify
        code, pp_a = _post_json(self.base + "/api/actions/passport/create", {
            "root_idx": 0, "dataset_dir": "datasets/ds_a", "modality": "raw", "bayer": "RGGB", "lsc": "true",
        })
        self.assertEqual(code, 200)
        self.assertTrue((self.ds_a / "passport.json").is_file())

        code, _ = _post_json(self.base + "/api/actions/passport/create", {
            "root_idx": 0, "dataset_dir": "datasets/ds_b", "modality": "raw", "bayer": "BGGR", "lsc": "false",
        })
        self.assertEqual(code, 200)

        code, ver = _post_json(self.base + "/api/actions/passport/verify", {
            "root_idx": 0, "dataset_dir": "datasets/ds_b", "ref_root_idx": 0, "ref_passport": "datasets/ds_a/passport.json",
        })
        self.assertEqual(code, 200)
        self.assertFalse(ver["result"]["ok"])

        # Ledger add + load
        code, ld_add = _post_json(self.base + "/api/actions/ledger/add", {
            "root_idx": 0, "ledger_path": "outputs/ledger.jsonl",
            "name": "ExpA", "task": "demoire", "paper_ref": "Table 1", "metrics": "psnr=32.4 ssim=0.95",
        })
        self.assertEqual(code, 200)
        self.assertIn("ExpA", ld_add["markdown"])
        code, ld_load = _post_json(self.base + "/api/actions/ledger/load", {
            "root_idx": 0, "ledger_path": "outputs/ledger.jsonl", "task": "demoire",
        })
        self.assertEqual(code, 200)
        self.assertEqual(len(ld_load["records"]), 1)

        # Paper actions
        code, tl = _post_json(self.base + "/api/actions/paper/texlint", {"root_idx": 0, "target": "paper/main.tex"})
        self.assertEqual(code, 200)
        self.assertFalse(tl["report"]["ok"])

        code, fl = _post_json(self.base + "/api/actions/paper/figlint", {"root_idx": 0, "target": "paper/arch.svg"})
        self.assertEqual(code, 200)
        self.assertTrue(fl["report"]["ok"])
        self.assertEqual(fl["preview_url"], "/files/0/paper/arch.svg")

        code, sl = _post_json(self.base + "/api/actions/paper/slides", {
            "root_idx": 0, "title": "Weekly", "out_path": "outputs/slides/weekly.html",
            "markdown_text": "# Slide 1\n- Hello\n---\n# Slide 2\n- World",
        })
        self.assertEqual(code, 200)
        self.assertEqual(sl["slide_count"], 2)
        self.assertTrue((self.root / "outputs" / "slides" / "weekly.html").is_file())

        code, bn = _post_json(self.base + "/api/actions/paper/bench_compare", {
            "items": [{"root_idx": 0, "path": "bench"}],
        })
        self.assertEqual(code, 200)
        self.assertEqual(len(bn["cards"]), 2)
        self.assertIn("32.1000", bn["markdown"])

        # HW audit
        code, hw = _post_json(self.base + "/api/actions/hw/audit_ops", {
            "text": "Net(\n  (c): Conv2d(3, 8, 3)\n  (f): FFT()\n)",
        })
        self.assertEqual(code, 200)
        self.assertEqual(hw["ops_parsed"], ["Conv2d", "FFT"])
        self.assertEqual(hw["report"]["verdict"], "risky")

        # Debate init + 2 rounds + 3rd round blocked with 409
        code, db = _post_json(self.base + "/api/actions/debate/init", {
            "root_idx": 0, "session_path": "outputs/debate.json",
            "topic": "RAW vs RGB", "assumptions": "RAW is linear",
        })
        self.assertEqual(code, 200)
        code, db1 = _post_json(self.base + "/api/actions/debate/add_round", {
            "root_idx": 0, "session_path": "outputs/debate.json",
            "role": "Advocate", "position": "Use RAW", "hypotheses": "CFA stem",
        })
        self.assertEqual(code, 200)
        self.assertFalse(db1["session"]["circuit_breaker_tripped"])
        code, db2 = _post_json(self.base + "/api/actions/debate/add_round", {
            "root_idx": 0, "session_path": "outputs/debate.json",
            "role": "Skeptic", "position": "Use RGB", "hypotheses": "WB normalization",
        })
        self.assertEqual(code, 200)
        self.assertTrue(db2["session"]["circuit_breaker_tripped"])
        code, db3 = _post_json(self.base + "/api/actions/debate/add_round", {
            "root_idx": 0, "session_path": "outputs/debate.json",
            "role": "Advocate", "position": "Blocked round 3",
        })
        self.assertEqual(code, 409)
        self.assertEqual(len(db3["paradigm_breaks"]), 5)
        self.assertIn("CIRCUIT BREAKER", db3["brief_md"])

        # check-repo
        code, chk = _post_json(self.base + "/api/actions/check_repo", {"root_idx": 0, "path": "clean_repo"})
        self.assertEqual(code, 200)
        self.assertTrue(chk["report"]["ok"])

    @unittest.skipUnless(HAS_VIZ, "Requires optional [viz] deps (numpy + pillow)")
    def test_async_qc_job_end_to_end(self) -> None:
        import numpy as np
        from PIL import Image

        pred = self.root / "vis" / "pred"
        base = self.root / "vis" / "base"
        gt = self.root / "vis" / "gt"
        for d in (pred, base, gt):
            d.mkdir(parents=True)
        rng = np.random.default_rng(7)
        arr_gt = rng.integers(30, 220, size=(64, 64, 3), dtype=np.uint8)
        arr_base = np.clip(arr_gt.astype(np.int16) + rng.integers(-5, 6, size=arr_gt.shape), 0, 255).astype(np.uint8)
        arr_pred = np.clip(arr_gt.astype(np.int16) + rng.integers(-25, 26, size=arr_gt.shape), 0, 255).astype(np.uint8)
        Image.fromarray(arr_gt).save(gt / "s01.png")
        Image.fromarray(arr_base).save(base / "s01.png")
        Image.fromarray(arr_pred).save(pred / "s01.png")

        code, res = _post_json(self.base + "/api/actions/qc", {
            "pred_root_idx": 0, "pred_dir": "vis/pred",
            "baseline_root_idx": 0, "baseline_dir": "vis/base",
            "gt_root_idx": 0, "gt_dir": "vis/gt",
            "task": "denoising", "top_k": 1, "out_dir": "outputs/qc_test",
        })
        self.assertEqual(code, 202)
        job_id = res["job"]["id"]
        job = None
        for _ in range(50):
            _, job = _get_json(self.base + f"/api/jobs/{job_id}")
            if job["status"] != "running":
                break
            time.sleep(0.1)
        self.assertIsNotNone(job)
        self.assertEqual(job["status"], "done", job.get("error"))
        self.assertTrue(job["result"]["inspector_url"].startswith("/files/0/outputs/qc_test/"))


if __name__ == "__main__":
    unittest.main()
