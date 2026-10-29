import importlib.util
from pathlib import Path
import unittest

import numpy as np
from PIL import Image, ImageOps

from core.color import to_srgb
from core.crop import TargetSize, calculate_crop_box
from core.detect import detect_face
from core.geometry import invert_affine, rotation_matrix
from core.metrics import measure, pose_warnings


TARGET_SIZE = TargetSize(25.0, 35.0)


class StabilityIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        project_root = Path(__file__).resolve().parents[1]
        script_path = project_root / "scripts" / "calibrate_midline_anchor.py"
        spec = importlib.util.spec_from_file_location(
            "scripts._stability_midline_calibration",
            script_path,
        )
        if spec is None or spec.loader is None:
            raise RuntimeError("could not load calibrate_midline_anchor.py")
        calibration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(calibration)
        cls.perturbation_variants = staticmethod(calibration.perturbation_variants)

        samples_dir = project_root / "samples"
        cls.sample_paths = sorted(
            {
                path
                for pattern in ("*.jpg", "*.jpeg", "*.png")
                for path in samples_dir.glob(pattern)
            }
        )
        if len(cls.sample_paths) < 3:
            # These are real photographs kept out of git for privacy; skip when
            # they are absent so a clean checkout such as CI still passes.
            raise unittest.SkipTest("private sample photos are not part of this checkout")

    @staticmethod
    def _load_image(sample_path: Path) -> Image.Image:
        with Image.open(sample_path) as opened:
            return to_srgb(ImageOps.exif_transpose(opened))

    def _detect(self, image: Image.Image, sample: str, variant: str):
        detection = detect_face(np.asarray(image))
        self.assertIsNotNone(
            detection,
            f"detection failed: sample={sample}, variant={variant}",
        )
        self.assertIsNotNone(
            detection.landmarks,
            f"landmarks missing: sample={sample}, variant={variant}",
        )
        return detection

    def _sample_ending_with(self, suffix: str) -> Path:
        for sample_path in self.sample_paths:
            if sample_path.name.endswith(suffix):
                return sample_path
        self.fail(f"required private regression sample is missing: *{suffix}")

    def test_eight_variant_measurements_stay_within_plan_thresholds(self) -> None:
        for sample_path in self.sample_paths:
            with self.subTest(sample=sample_path.name):
                image = self._load_image(sample_path)
                measurements = []
                for variant_name, variant_image, scale in self.perturbation_variants(image):
                    detection = self._detect(
                        variant_image,
                        sample_path.name,
                        variant_name,
                    )
                    crop = calculate_crop_box(
                        detection.geometry,
                        variant_image.width,
                        variant_image.height,
                        TARGET_SIZE,
                    )
                    metrics = measure(
                        detection.landmarks,
                        crop.box,
                        detection.geometry.head_pose,
                    )
                    measurements.append(
                        (
                            detection.geometry.midline_x / scale,
                            detection.geometry.head_pose.roll,
                            metrics.crop_center.x / scale,
                            metrics.inter_ocular_distance / scale,
                            metrics.crop_width / scale,
                        )
                    )

                original_iod = measurements[0][3]
                original_crop_width = measurements[0][4]
                anchor_jitter = (
                    max(value[0] for value in measurements)
                    - min(value[0] for value in measurements)
                ) / original_iod * 100.0
                roll_jitter = (
                    max(value[1] for value in measurements)
                    - min(value[1] for value in measurements)
                )
                crop_center_jitter = (
                    max(value[2] for value in measurements)
                    - min(value[2] for value in measurements)
                ) / original_crop_width * 100.0

                print(
                    f"stability {sample_path.name} "
                    f"anchor_x={anchor_jitter:.6f}%IOD "
                    f"roll={roll_jitter:.6f}deg "
                    f"crop_center_x={crop_center_jitter:.6f}%cropWidth"
                )
                # Section 8.4 thresholds are about twice the observed ranges
                # recorded in the alignment plan's verified-facts table.
                self.assertLessEqual(anchor_jitter, 1.2)
                self.assertLessEqual(roll_jitter, 1.5)
                self.assertLessEqual(crop_center_jitter, 1.0)

    def test_positive_eight_degree_rotation_preserves_roll_delta(self) -> None:
        for sample_path in self.sample_paths:
            with self.subTest(sample=sample_path.name):
                image = self._load_image(sample_path)
                original = self._detect(image, sample_path.name, "original")
                matrix = rotation_matrix(original.geometry.eyes_center, 8.0)
                rotated = image.transform(
                    image.size,
                    Image.Transform.AFFINE,
                    invert_affine(matrix),
                    resample=Image.Resampling.BICUBIC,
                )
                detected = self._detect(rotated, sample_path.name, "rotation_+8")
                expected_roll = original.geometry.head_pose.roll + 8.0
                error = detected.geometry.head_pose.roll - expected_roll

                print(
                    f"roll_restore {sample_path.name} "
                    f"error={error:+.6f}deg"
                )
                self.assertLessEqual(abs(error), 0.5)

    def test_large_roll_is_detected_and_warned(self) -> None:
        sample_path = self._sample_ending_with("_8_290.jpg")
        image = self._load_image(sample_path)
        original = self._detect(image, sample_path.name, "original")
        synthetic_matrix = rotation_matrix(original.geometry.eyes_center, 18.0)
        rotated = image.transform(
            image.size,
            Image.Transform.AFFINE,
            invert_affine(synthetic_matrix),
            resample=Image.Resampling.BICUBIC,
        )
        large_roll = self._detect(rotated, sample_path.name, "rotation_+18")
        self.assertGreater(abs(large_roll.geometry.head_pose.roll), 15.0)
        self.assertTrue(
            any(
                "头部倾斜" in warning
                for warning in pose_warnings(large_roll.geometry)
            )
        )

        print(
            f"large_roll {sample_path.name} "
            f"detected={large_roll.geometry.head_pose.roll:+.6f}deg "
            "warned=True"
        )

    def test_480px_anchor_matches_original_coordinate_system(self) -> None:
        for sample_path in self.sample_paths:
            with self.subTest(sample=sample_path.name):
                image = self._load_image(sample_path)
                original = self._detect(image, sample_path.name, "original")
                requested_scale = 480.0 / image.width
                small = image.resize(
                    (480, round(image.height * requested_scale)),
                    Image.Resampling.LANCZOS,
                )
                detected = self._detect(small, sample_path.name, "width_480")
                scale_x = small.width / image.width
                original_anchor = original.geometry.midline_x
                restored_anchor = detected.geometry.midline_x / scale_x
                original_iod = float(
                    np.linalg.norm(original.landmarks[263] - original.landmarks[33])
                )
                anchor_delta = (
                    abs(restored_anchor - original_anchor)
                    / original_iod
                    * 100.0
                )

                print(
                    f"low_resolution {sample_path.name} "
                    f"anchor_delta={anchor_delta:.6f}%IOD"
                )
                # Section 8.4 allows 1.2% IOD across the eight standard
                # variants.  Width 480 is more extreme, so 2.0% is conservative.
                self.assertLess(anchor_delta, 2.0)


if __name__ == "__main__":
    unittest.main()
