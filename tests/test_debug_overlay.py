from contextlib import redirect_stderr
from importlib import util
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = PROJECT_ROOT / "scripts" / "debug_overlay.py"


def load_debug_overlay():
    spec = util.spec_from_file_location("scripts._debug_overlay_test", SCRIPT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("could not load debug_overlay.py")
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DebugOverlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.overlay = load_debug_overlay()

    def test_exposes_build_and_command_line_entry_points(self) -> None:
        self.assertTrue(callable(self.overlay.build_overlay))
        self.assertTrue(callable(self.overlay.main))

    def test_no_face_exits_nonzero_without_a_traceback(self) -> None:
        with TemporaryDirectory() as directory:
            input_path = Path(directory) / "empty.png"
            Image.new("RGB", (32, 32), "gray").save(input_path)
            errors = StringIO()
            with (
                patch.object(self.overlay, "detect_face", return_value=None),
                redirect_stderr(errors),
            ):
                result = self.overlay.main([str(input_path)])

        self.assertEqual(result, 1)
        self.assertIn("未检测到人脸", errors.getvalue())
        self.assertNotIn("Traceback", errors.getvalue())

    def test_private_sample_smoke(self) -> None:
        samples_dir = PROJECT_ROOT / "samples"
        sample_paths = sorted(
            {
                path
                for pattern in ("*.jpg", "*.jpeg", "*.png")
                for path in samples_dir.glob(pattern)
            }
        )
        if not sample_paths:
            # These are real photographs kept out of git for privacy; skip when
            # they are absent so a clean checkout such as CI still passes.
            self.skipTest("private sample photos are not part of this checkout")

        with TemporaryDirectory() as directory:
            output_path = Path(directory) / "overlay.png"
            result = self.overlay.build_overlay(
                sample_paths[0],
                output_path,
            )

            self.assertEqual(result, output_path)
            self.assertTrue(output_path.is_file())
            self.assertGreater(output_path.stat().st_size, 0)
            with Image.open(output_path) as image:
                self.assertGreater(image.width, 0)
                self.assertGreater(image.height, 0)
                extrema = image.convert("RGB").getextrema()
                self.assertNotEqual(extrema, ((0, 0), (0, 0), (0, 0)))
                self.assertNotEqual(extrema, ((255, 255), (255, 255), (255, 255)))


if __name__ == "__main__":
    unittest.main()
