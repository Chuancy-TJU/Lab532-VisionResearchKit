"""Unit tests for v0.8.0 hierarchy folding, fuzzy LQ<->pred pairing, and LQ ref presets."""
from __future__ import annotations

import json
import pathlib
import tempfile
import threading
import unittest
import urllib.request

from vrk.config import KitConfig
from vrk.core.dash.collectors import discover_html_files, invalidate_discovery_caches, pair_vis_dirs
from vrk.core.dash.server import create_server
from vrk.core.dash.workspace_ops import WorkspaceMetaStore, inspect_experiment


class TestUxHierarchyBackend(unittest.TestCase):
    def test_html_scene_folding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            insp = root / "outputs" / "insp_a"
            insp.mkdir(parents=True)
            (insp / "index.html").write_text("<title>Inspector A</title>", encoding="utf-8")
            (insp / "001.html").write_text("<title>Scene 001</title>", encoding="utf-8")
            (insp / "002.html").write_text("<title>Scene 002</title>", encoding="utf-8")

            solo = root / "outputs" / "solo"
            solo.mkdir(parents=True)
            (solo / "a.html").write_text("<title>Solo A</title>", encoding="utf-8")
            (solo / "b.html").write_text("<title>Solo B</title>", encoding="utf-8")

            invalidate_discovery_caches()
            items = discover_html_files([str(root)], force=True)
            by_rel = {x["rel_path"]: x for x in items}
            idx = by_rel["outputs/insp_a/index.html"]
            self.assertFalse(idx["is_scene_child"])
            self.assertEqual(len(idx["scene_children"]), 2)
            self.assertTrue(by_rel["outputs/insp_a/001.html"]["is_scene_child"])
            self.assertEqual(by_rel["outputs/insp_a/001.html"]["parent_index"], "outputs/insp_a/index.html")
            self.assertFalse(by_rel["outputs/solo/a.html"]["is_scene_child"])
            self.assertEqual(by_rel["outputs/solo/a.html"]["scene_children"], [])

    def test_fuzzy_lq_pred_pairing_and_ambiguity_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            da = root / "pred"
            db = root / "lq"
            da.mkdir()
            db.mkdir()
            for fn in ("001_200000.png", "002_pred.png", "imgA_ExpV4.png", "ambig_x.png"):
                (da / fn).write_bytes(b"png")
            for fn in ("001.png", "002_lq.png", "imgA.png", "ambig_y1.png", "ambig_y2.png"):
                (db / fn).write_bytes(b"png")

            res = pair_vis_dirs(da, db, 0, "pred", 0, "lq")
            mapped = {p["file_a"]: p["file_b"] for p in res["pairs"]}
            self.assertEqual(mapped.get("001_200000.png"), "001.png")
            self.assertEqual(mapped.get("002_pred.png"), "002_lq.png")
            self.assertEqual(mapped.get("imgA_ExpV4.png"), "imgA.png")
            self.assertNotIn("ambig_x.png", mapped)
            self.assertEqual(res["count"], 3)
            self.assertEqual(res["unmatched_a"], 1)
            self.assertEqual(res["unmatched_b"], 2)

    def test_lq_refs_persistence_and_http(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "project_alpha"
            lq_dir = root / "data" / "val_lq"
            lq_dir.mkdir(parents=True)
            meta_file = pathlib.Path(tmp) / "meta.json"
            # Legacy meta file without `lq_refs` key
            meta_file.write_text(json.dumps({"version": 1, "entries": {}}), encoding="utf-8")

            store = WorkspaceMetaStore(meta_file)
            self.assertEqual(store.list_lq_refs(), [])
            refs = store.save_lq_ref("Val LQ", 0, "data/val_lq")
            self.assertEqual(len(refs), 1)
            rid = refs[0]["id"]
            # Re-saving same (root_idx, rel_dir) updates instead of duplicating
            refs2 = store.save_lq_ref("Val LQ Renamed", 0, "data/val_lq")
            self.assertEqual(len(refs2), 1)
            self.assertEqual(refs2[0]["label"], "Val LQ Renamed")
            self.assertEqual(store.delete_lq_ref(rid), [])

            cfg = KitConfig(roots=[str(root)], host="127.0.0.1", port=0)
            srv = create_server(cfg, meta_path=meta_file, notify_path=pathlib.Path(tmp) / "n.json", queue_path=pathlib.Path(tmp) / "q.json")
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                def _call(path: str, method: str = "GET", body=None):
                    data = json.dumps(body).encode("utf-8") if body is not None else None
                    hdr = {"Content-Type": "application/json"} if body is not None else {}
                    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=hdr, method=method)
                    with urllib.request.urlopen(req, timeout=5.0) as resp:
                        return resp.status, resp.read()

                st, raw = _call("/static/ux_tree.js")
                self.assertEqual(st, 200)
                self.assertIn(b"VRK_UX", raw)

                st, raw = _call("/api/actions/lq/save", "POST", {"label": "Screen LQ", "root_idx": 0, "rel_dir": "data/val_lq"})
                self.assertEqual(st, 200)
                saved = json.loads(raw.decode("utf-8"))["lq_refs"]
                self.assertEqual(len(saved), 1)

                st, raw = _call("/api/overview")
                ov = json.loads(raw.decode("utf-8"))
                self.assertEqual(ov["root_names"], ["project_alpha"])
                self.assertEqual(len(ov["lq_refs"]), 1)

                st, raw = _call("/api/actions/lq/delete", "POST", {"id": saved[0]["id"]})
                self.assertEqual(st, 200)
                self.assertEqual(json.loads(raw.decode("utf-8"))["lq_refs"], [])

                # Root dir comparison (dir_a="") must be allowed
                (root / "sample_01.png").write_bytes(b"png")
                st, raw = _call("/api/compare_dirs?root_a=0&dir_a=&root_b=0&dir_b=data%2Fval_lq")
                self.assertEqual(st, 200)
                self.assertEqual(json.loads(raw.decode("utf-8"))["count"], 0)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_inspect_experiment_sorts_vis_subdirs_by_iter_desc(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            exp = root / "experiments" / "ExpSort"
            for name in ("iter_20000", "iter_100000", "iter_200000", "iter_80000"):
                d = exp / "visualization" / "ds" / name
                d.mkdir(parents=True)
                (d / "001.png").write_bytes(b"png")

            cfg = KitConfig(roots=[str(root)], host="127.0.0.1", port=0)
            srv = create_server(cfg, meta_path=root / "m.json", notify_path=root / "n.json", queue_path=root / "q.json")
            try:
                code, detail = inspect_experiment(srv.dash_state, 0, "experiments/ExpSort")
                self.assertEqual(code, 200)
                names = [x["name"].split("/")[-1] for x in detail["vis_subdirs"]]
                self.assertEqual(names, ["iter_200000", "iter_100000", "iter_80000", "iter_20000"])
            finally:
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
