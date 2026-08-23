import ast
import math
from pathlib import Path
import unittest

import numpy as np

from core.crop import CropBox, HeadPose, Point
from core.geometry import apply_affine, rotation_matrix
from core.landmarks import SYMMETRIC_PAIRS
from core.metrics import measure


class FaceMetricsTests(unittest.TestCase):
    CENTER_X = 500.0
    CENTER_Y = 320.0
    BOX = CropBox(left=300.0, top=20.0, right=700.0, bottom=620.0)
    HEAD_POSE = HeadPose(yaw=0.0, pitch=0.0, roll=0.0, confidence=1.0)

    @classmethod
    def symmetric_landmarks(cls) -> np.ndarray:
        points = np.full((478, 2), (cls.CENTER_X, cls.CENTER_Y), dtype=float)
        for pair_index, (right, left) in enumerate(SYMMETRIC_PAIRS):
            y = 200.0 + pair_index * 20.0
            points[right] = (cls.CENTER_X - 100.0, y)
            points[left] = (cls.CENTER_X + 100.0, y)
        points[4] = (cls.CENTER_X, 300.0)
        points[10] = (cls.CENTER_X, 160.0)
        points[152] = (cls.CENTER_X, 500.0)
        return points

    def test_perfect_symmetry_has_zero_facial_axis_residual(self) -> None:
        metrics = measure(self.symmetric_landmarks(), self.BOX, self.HEAD_POSE)

        self.assertAlmostEqual(metrics.facial_axis_residual_pixels, 0.0)
        self.assertAlmostEqual(metrics.facial_axis_residual, 0.0)

    def test_residual_grows_in_proportion_to_sine_of_roll(self) -> None:
        points = self.symmetric_landmarks()
        ratios = []
        residuals = []
        for angle in (2.0, 5.0, 10.0):
            rotated = apply_affine(
                rotation_matrix(Point(self.CENTER_X, self.CENTER_Y), angle),
                points,
            )
            metrics = measure(
                rotated,
                self.BOX,
                HeadPose(yaw=0.0, pitch=0.0, roll=angle, confidence=1.0),
            )
            residuals.append(metrics.facial_axis_residual)
            ratios.append(metrics.facial_axis_residual / math.sin(math.radians(angle)))

        self.assertLess(residuals[0], residuals[1])
        self.assertLess(residuals[1], residuals[2])
        for ratio in ratios[1:]:
            # Rigid rotation makes the midpoint x displacement exactly
            # proportional to sin(theta); numerical error is near machine epsilon.
            self.assertAlmostEqual(ratio, ratios[0], places=10)

    def test_horizontal_deviation_normalizations_share_one_pixel_value(self) -> None:
        points = self.symmetric_landmarks()
        points[4, 0] = self.CENTER_X + 20.0

        metrics = measure(points, self.BOX, self.HEAD_POSE)
        deviation = metrics.nose_tip

        self.assertAlmostEqual(deviation.pixels, 20.0)
        self.assertAlmostEqual(
            deviation.iod_percent / 100.0 * metrics.inter_ocular_distance,
            deviation.pixels,
        )
        self.assertAlmostEqual(
            deviation.crop_width_percent / 100.0 * metrics.crop_width,
            deviation.pixels,
        )

    def test_lower_face_mean_absolute_offset_is_zero_on_crop_axis(self) -> None:
        metrics = measure(self.symmetric_landmarks(), self.BOX, self.HEAD_POSE)

        offset = metrics.lower_face_mean_absolute_offset
        self.assertAlmostEqual(offset.pixels, 0.0)
        self.assertAlmostEqual(offset.iod_percent, 0.0)
        self.assertAlmostEqual(offset.crop_width_percent, 0.0)

    def test_lower_face_mean_absolute_offset_normalizations_match_known_shift(
        self,
    ) -> None:
        points = self.symmetric_landmarks()
        shift = 20.0
        points[4, 0] += shift
        points[61, 0] += shift
        points[291, 0] += shift
        points[152, 0] += shift

        metrics = measure(points, self.BOX, self.HEAD_POSE)
        offset = metrics.lower_face_mean_absolute_offset

        self.assertAlmostEqual(offset.pixels, shift)
        self.assertAlmostEqual(
            offset.iod_percent / 100.0 * metrics.inter_ocular_distance,
            shift,
        )
        self.assertAlmostEqual(
            offset.crop_width_percent / 100.0 * metrics.crop_width,
            shift,
        )

    def test_lower_face_mean_absolute_offset_does_not_cancel_opposite_signs(
        self,
    ) -> None:
        points = self.symmetric_landmarks()
        magnitude = 18.0
        points[4, 0] -= magnitude
        points[61, 0] += magnitude
        points[291, 0] += magnitude
        points[152, 0] -= magnitude

        metrics = measure(points, self.BOX, self.HEAD_POSE)

        self.assertAlmostEqual(
            metrics.lower_face_mean_absolute_offset.pixels,
            magnitude,
        )

    def test_midline_angle_uses_the_same_sign_as_positive_roll(self) -> None:
        angle = 5.0
        rotated = apply_affine(
            rotation_matrix(Point(self.CENTER_X, self.CENTER_Y), angle),
            self.symmetric_landmarks(),
        )

        metrics = measure(
            rotated,
            self.BOX,
            HeadPose(yaw=0.0, pitch=0.0, roll=angle, confidence=1.0),
        )

        self.assertAlmostEqual(metrics.facial_midline.angle_degrees, angle)

    def test_metrics_module_does_not_import_crop_calculation(self) -> None:
        metrics_path = Path(__file__).resolve().parents[1] / "core" / "metrics.py"
        tree = ast.parse(metrics_path.read_text(encoding="utf-8"))
        crop_imports = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module == "core.crop"
            for alias in node.names
        }

        self.assertNotIn("calculate_crop_box", crop_imports)


if __name__ == "__main__":
    unittest.main()
