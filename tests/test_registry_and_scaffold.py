import pathlib
import tempfile
import unittest

from vrk.core.repo_check import scan_repo
from vrk.registry import REGISTRY, check_optional_deps
from vrk.scaffold import scaffold_modality, scaffold_state, scaffold_task


class TestRegistryAndScaffold(unittest.TestCase):
    def test_builtin_modalities_registered(self):
        mods = {m["name"] for m in REGISTRY.list_modalities()}
        self.assertEqual(mods, {"rgb", "raw", "event", "video"})
        deps = check_optional_deps()
        self.assertTrue(any(d["module"] == "numpy" for d in deps))

    def test_scaffold_task_modality_and_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            t_res = scaffold_task("lowlight_demo", dest_dir=tmp)
            self.assertTrue(t_res["plugin"].is_file())
            self.assertTrue(t_res["test"].is_file())
            m_res = scaffold_modality("thermal_ir", dest_dir=tmp)
            self.assertTrue(m_res["plugin"].is_file())
            self.assertTrue(m_res["test"].is_file())
            st = scaffold_state(pathlib.Path(tmp) / "project_state.yaml")
            self.assertTrue(st.is_file())
            self.assertIn("modality:", st.read_text(encoding="utf-8"))

    def test_repo_check_flags_personal_path_and_ip(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)
            (p / "clean.py").write_text("x = '127.0.0.1'\n", encoding="utf-8")
            rep_ok = scan_repo(p)
            self.assertTrue(rep_ok["ok"])
            self.assertEqual(rep_ok["errors"], 0)
            self.assertEqual(rep_ok["warnings"], 0)

            (p / "leak.py").write_text("DATA = '/home/someone_private/data'\nHOST = '10.20.30.40'\n", encoding="utf-8")
            rep_bad = scan_repo(p)
            self.assertFalse(rep_bad["ok"])
            self.assertEqual(rep_bad["errors"], 1)
            self.assertEqual(rep_bad["warnings"], 1)


if __name__ == "__main__":
    unittest.main()
