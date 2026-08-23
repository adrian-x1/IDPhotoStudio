import importlib.util
import math
from pathlib import Path
import unittest

import numpy as np

from core.crop import H, Point
from core.detect import _LEFT_EYE_LID, _RIGHT_EYE_LID
from core.geometry import apply_affine, rotation_matrix


class CalibrateEyeLineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        script_path = (
            Path(__file__).resolve().parents[1] / "scripts" / "calibrate_eye_line.py"
        )
        spec = importlib.util.spec_from_file_location(
            "scripts._calibrate_eye_line_test",
            script_path,
        )
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cls.eye_line_offset = staticmethod(module.eye_line_offset)

    @staticmethod
    def landmarks() -> np.ndarray:
        points = np.full((478, 2), (500.0, 500.0), dtype=float)
        points[10] = (500.0, 200.0)
        points[152] = (500.0, 600.0)
        points[_RIGHT_EYE_LID] = (400.0, 300.0)
        points[_LEFT_EYE_LID] = (600.0, 300.0)
        points[list(range(468, 473))] = (400.0, 290.0)
        points[list(range(473, 478))] = (600.0, 290.0)
        return points

    def test_known_offset_matches_delta_y_over_crop_height(self) -> None:
        expected = (300.0 - 290.0) / (400.0 * H)

        actual = self.eye_line_offset(self.landmarks(), 0.0)

        self.assertAlmostEqual(actual, expected)

    def test_offset_is_invariant_after_matching_roll_correction(self) -> None:
        points = self.landmarks()
        angle = 27.0
        rotated = apply_affine(
            rotation_matrix(Point(x=123.0, y=456.0), angle),
            points,
        )

        before = self.eye_line_offset(points, 0.0)
        after = self.eye_line_offset(rotated, angle)

        self.assertTrue(math.isfinite(after))
        self.assertAlmostEqual(after, before)


if __name__ == "__main__":
    unittest.main()
