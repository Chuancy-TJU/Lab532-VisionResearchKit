"""AI-native scaffolder (`vrk new task|modality|state`) for extending Lab532-VisionResearchKit."""
from __future__ import annotations

import pathlib
import re
from typing import Dict

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_TEMPLATES_DIR = pathlib.Path(__file__).resolve().parent.parent.parent / "templates"


def _camel_case(snake: str) -> str:
    return "".join(part.capitalize() for part in snake.split("_"))


def _validate_name(name: str) -> str:
    clean = name.strip().lower().replace("-", "_")
    if not _NAME_RE.match(clean):
        raise ValueError(f"Invalid plugin name '{name}'. Use lowercase letters, digits, and underscores (starting with a letter).")
    return clean


def scaffold_task(name: str, dest_dir: str | pathlib.Path | None = None) -> Dict[str, pathlib.Path]:
    """Generate a task plugin file and a starter unit test."""
    slug = _validate_name(name)
    cls_name = f"{_camel_case(slug)}Task"
    base = pathlib.Path(dest_dir).resolve() if dest_dir else pathlib.Path.cwd() / "custom_plugins"
    plugin_path = base / f"task_{slug}.py"
    test_path = base / f"test_task_{slug}.py"
    base.mkdir(parents=True, exist_ok=True)

    code = f'''"""Custom TaskPlugin: {slug}."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from vrk.registry import register_task
from vrk.tasks.base import DiagnosticItem, MetricResult, TaskPlugin


@register_task("{slug}")
class {cls_name}(TaskPlugin):
    name = "{slug}"
    modalities: Tuple[str, ...] = ("rgb",)
    description = "Custom task plugin for {slug}"

    def compute_metrics(self, pred: Any, gt: Optional[Any] = None, **kwargs: Any) -> List[MetricResult]:
        if gt is None:
            return []
        import math
        import numpy as np  # type: ignore

        p = np.asarray(pred, dtype=np.float32)
        g = np.asarray(gt, dtype=np.float32)
        mse = float(np.mean((p - g) ** 2))
        peak = 255.0 if p.max() > 1.5 or g.max() > 1.5 else 1.0
        psnr = 99.0 if mse < 1e-12 else 10.0 * math.log10((peak * peak) / mse)
        return [MetricResult(name="psnr", value=round(psnr, 4), higher_is_better=True, unit="dB")]

    def diagnose(self, pred: Any, gt: Optional[Any] = None, **kwargs: Any) -> List[DiagnosticItem]:
        return []

    def build_views(self, pred: Any, gt: Optional[Any] = None, inp: Optional[Any] = None, **kwargs: Any) -> Dict[str, Any]:
        views: Dict[str, Any] = {{"pred": pred}}
        if inp is not None:
            views["input"] = inp
        if gt is not None:
            views["gt"] = gt
        return views
'''
    test_code = f'''import unittest

from vrk.registry import REGISTRY


class Test{cls_name}(unittest.TestCase):
    def test_registration(self):
        import task_{slug}  # noqa: F401

        plugin = REGISTRY.get_task("{slug}")
        self.assertEqual(plugin.name, "{slug}")


if __name__ == "__main__":
    unittest.main()
'''
    plugin_path.write_text(code, encoding="utf-8")
    test_path.write_text(test_code, encoding="utf-8")
    return {"plugin": plugin_path, "test": test_path}


def scaffold_modality(name: str, dest_dir: str | pathlib.Path | None = None) -> Dict[str, pathlib.Path]:
    """Generate a modality adapter file and a starter unit test."""
    slug = _validate_name(name)
    cls_name = f"{_camel_case(slug)}Adapter"
    base = pathlib.Path(dest_dir).resolve() if dest_dir else pathlib.Path.cwd() / "custom_plugins"
    plugin_path = base / f"modality_{slug}.py"
    test_path = base / f"test_modality_{slug}.py"
    base.mkdir(parents=True, exist_ok=True)

    code = f'''"""Custom ModalityAdapter: {slug}."""
from __future__ import annotations

import pathlib
from typing import Any, Dict, Tuple

from vrk.modalities.base import ModalityAdapter, ModalitySample, require_numpy_pil
from vrk.registry import register_modality


@register_modality("{slug}")
class {cls_name}(ModalityAdapter):
    name = "{slug}"
    extensions: Tuple[str, ...] = (".npy", ".npz")
    description = "Custom modality adapter for {slug}"

    def load(self, path: str | pathlib.Path, **kwargs: Any) -> ModalitySample:
        np, _ = require_numpy_pil()
        arr = np.load(str(path))
        return ModalitySample(modality=self.name, data=arr, metadata={{}}, source_path=str(path))

    def to_preview(self, sample: ModalitySample, **kwargs: Any) -> Any:
        np, _ = require_numpy_pil()
        arr = np.asarray(sample.data, dtype=np.float32)
        if arr.ndim == 2:
            norm = (arr - arr.min()) / max(float(arr.max() - arr.min()), 1e-6)
            g = np.round(np.clip(norm, 0.0, 1.0) * 255.0).astype(np.uint8)
            return np.stack([g, g, g], axis=-1)
        return np.ascontiguousarray(np.clip(arr[..., :3], 0, 255).astype(np.uint8))

    def stats(self, sample: ModalitySample) -> Dict[str, Any]:
        np, _ = require_numpy_pil()
        arr = np.asarray(sample.data, dtype=np.float32)
        return {{"modality": self.name, "shape": list(arr.shape), "mean": round(float(arr.mean()), 5)}}
'''
    test_code = f'''import unittest

from vrk.registry import REGISTRY


class Test{cls_name}(unittest.TestCase):
    def test_registration(self):
        import modality_{slug}  # noqa: F401

        adapter = REGISTRY.get_modality("{slug}")
        self.assertEqual(adapter.name, "{slug}")


if __name__ == "__main__":
    unittest.main()
'''
    plugin_path.write_text(code, encoding="utf-8")
    test_path.write_text(test_code, encoding="utf-8")
    return {"plugin": plugin_path, "test": test_path}


def scaffold_state(dest_path: str | pathlib.Path | None = None) -> pathlib.Path:
    """Copy the starter project_state.yaml template."""
    target = pathlib.Path(dest_path).resolve() if dest_path else pathlib.Path.cwd() / "project_state.yaml"
    target.parent.mkdir(parents=True, exist_ok=True)
    src = _TEMPLATES_DIR / "project_state.yaml"
    if src.is_file():
        target.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    else:
        target.write_text("project: my_project\nmodality: rgb\ntask: denoising\n", encoding="utf-8")
    return target
