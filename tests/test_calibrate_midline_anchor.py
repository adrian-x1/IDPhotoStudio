import importlib.util
from pathlib import Path
import unittest

import numpy as np
from PIL import Image


class CalibrateMidlineAnchorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        project_root = Path(__file__).resolve().parents[1]
        samples_dir = project_root / "samples"
        sample_paths = sorted(
            {
                path
                for pattern in ("*.jpg", "*.jpeg", "*.png")
                for path in samples_dir.glob(pattern)
            }
        )
        if len(sample_paths) < 3:
            raise unittest.SkipTest("private sample photos are not part of this checkout")

        script_path = project_root / "scripts" / "calibrate_midline_anchor.py"
        spec = importlib.util.spec_from_file_location(
            "scripts._calibrate_midline_anchor_test",
            script_path,
        )
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cls.calibration = module

    def test_candidate_anchor_x_matches_known_symmetric_midpoint_mean(self) -> None:
        target_x = 321.5
        points = np.zeros((478, 2), dtype=float)
        for right, left in self.calibration.P13_PAIRS:
            points[right, 0] = target_x - 10.0
            points[left, 0] = target_x + 10.0

        actual = self.calibration.candidate_anchor_x(
            points,
            self.calibration.P13_PAIRS,
            (),
            "mean",
        )

        self.assertAlmostEqual(actual, target_x)

    def test_aggregation_methods_distinguish_one_outlier(self) -> None:
        midpoint_xs = [10.0, 10.0, 11.0, 12.0, 15.0, 100.0]

        mean = self.calibration.aggregate_anchor_x(midpoint_xs, "mean")
        trimmed = self.calibration.aggregate_anchor_x(
            midpoint_xs,
            "trimmed_mean",
        )
        median = self.calibration.aggregate_anchor_x(midpoint_xs, "median")

        self.assertEqual(len({mean, trimmed, median}), 3)
        self.assertLess(abs(trimmed - median), abs(mean - median))
        self.assertLess(abs(median - 11.0), abs(mean - 11.0))

    def test_half_scale_variant_reports_original_coordinate_scale(self) -> None:
        image = Image.new("RGB", (20, 12), "gray")

        variants = list(self.calibration.perturbation_variants(image))
        _name, half_image, scale = next(
            variant for variant in variants if variant[0] == "scale_0.5"
        )

        self.assertEqual(scale, 0.5)
        self.assertEqual(half_image.size, (10, 6))

    def test_scale_variant_reports_actual_rounded_x_scale(self) -> None:
        image = Image.new("RGB", (1122, 20), "gray")

        variants = list(self.calibration.perturbation_variants(image))
        _name, resized, scale = next(
            variant for variant in variants if variant[0] == "scale_0.75"
        )

        self.assertEqual(resized.width, 842)
        self.assertEqual(scale, resized.width / image.width)
        self.assertNotEqual(scale, 0.75)


if __name__ == "__main__":
    unittest.main()
