from io import BytesIO
from pathlib import Path
import math
import unittest

import numpy as np
from PIL import Image, ImageEnhance, ImageOps

from core.align import align_upright
from core.crop import TargetSize, calculate_crop_box, integer_crop_bounds
from core.detect import detect_face
from core.geometry import corners_within, invert_affine, rotation_matrix
from core.metrics import measure


TARGET_SIZE = TargetSize(25.0, 35.0)


class StabilityIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        samples_dir = Path(__file__).resolve().parents[1] / "samples"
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
            return ImageOps.exif_transpose(opened).convert("RGB")

    @staticmethod
    def _variants(image: Image.Image):
        yield "original", image, 1.0
        for scale in (0.75, 0.5):
            size = (
                round(image.width * scale),
                round(image.height * scale),
            )
            yield (
                f"scale_{scale}",
                image.resize(size, Image.Resampling.LANCZOS),
                scale,
            )
        for quality in (90, 75, 60):
            encoded = BytesIO()
            image.save(encoded, format="JPEG", quality=quality)
            encoded.seek(0)
            with Image.open(encoded) as opened:
                jpeg = opened.convert("RGB")
                jpeg.load()
            yield f"jpeg_q{quality}", jpeg, 1.0
        for brightness in (0.9, 1.1):
            yield (
                f"brightness_{brightness}",
                ImageEnhance.Brightness(image).enhance(brightness),
                1.0,
            )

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
                for variant_name, variant_image, scale in self._variants(image):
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
                            detection.geometry.eyes_center.x / scale,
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

    def test_large_roll_alignment_and_insufficient_space_fallback(self) -> None:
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

        aligned = align_upright(
            rotated,
            large_roll,
            TARGET_SIZE,
        )
        self.assertTrue(aligned.applied)
        self.assertFalse(aligned.insufficient_space)
        aligned_crop = calculate_crop_box(
            aligned.geometry,
            aligned.image.width,
            aligned.image.height,
            TARGET_SIZE,
        )
        aligned_metrics = measure(
            aligned.landmarks,
            aligned_crop.box,
            aligned.geometry.head_pose,
        )
        redetected = self._detect(
            aligned.image,
            sample_path.name,
            "rotation_+18_aligned",
        )
        self.assertLess(abs(redetected.geometry.head_pose.roll), 1.0)
        self.assertLess(aligned_metrics.facial_axis_residual, 0.01)

        narrow_width = math.ceil(
            calculate_crop_box(
                large_roll.geometry,
                rotated.width,
                rotated.height,
                TARGET_SIZE,
            ).box.width
        )
        narrow_left = round(large_roll.geometry.eyes_center.x - narrow_width / 2.0)
        narrow_left = min(max(narrow_left, 0), rotated.width - narrow_width)
        narrow = rotated.crop(
            (narrow_left, 0, narrow_left + narrow_width, rotated.height)
        )
        narrow_detection = self._detect(
            narrow,
            sample_path.name,
            "rotation_+18_narrow",
        )
        narrow_crop = calculate_crop_box(
            narrow_detection.geometry,
            narrow.width,
            narrow.height,
            TARGET_SIZE,
        )
        correction_matrix = rotation_matrix(
            narrow_detection.geometry.eyes_center,
            -narrow_detection.geometry.head_pose.roll,
        )
        self.assertFalse(
            corners_within(
                narrow_crop.box,
                correction_matrix,
                narrow.width,
                narrow.height,
            )
        )

        fallback = align_upright(
            narrow,
            narrow_detection,
            TARGET_SIZE,
        )
        self.assertFalse(fallback.applied)
        self.assertTrue(fallback.insufficient_space)
        self.assertIs(fallback.image, narrow)
        fallback_crop = calculate_crop_box(
            fallback.geometry,
            fallback.image.width,
            fallback.image.height,
            TARGET_SIZE,
        )
        bounds = integer_crop_bounds(
            fallback_crop.box,
            fallback.image.width,
            fallback.image.height,
            TARGET_SIZE.aspect_ratio,
        )
        left, top, right, bottom = bounds
        self.assertGreaterEqual(left, 0)
        self.assertGreaterEqual(top, 0)
        self.assertLessEqual(right, fallback.image.width)
        self.assertLessEqual(bottom, fallback.image.height)
        cropped = fallback.image.crop(bounds).convert("RGB")
        corner_pixels = (
            cropped.getpixel((0, 0)),
            cropped.getpixel((cropped.width - 1, 0)),
            cropped.getpixel((cropped.width - 1, cropped.height - 1)),
            cropped.getpixel((0, cropped.height - 1)),
        )
        for corner in corner_pixels:
            self.assertNotEqual(corner, (0, 0, 0))

        print(
            f"large_roll {sample_path.name} "
            f"detected={large_roll.geometry.head_pose.roll:+.6f}deg "
            f"aligned_roll={redetected.geometry.head_pose.roll:+.6f}deg "
            f"residual={aligned_metrics.facial_axis_residual * 100.0:.6f}%IOD "
            f"fallback={fallback.insufficient_space}"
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
                scale_y = small.height / image.height
                original_anchor = np.asarray(
                    [
                        original.geometry.eyes_center.x,
                        original.geometry.eyes_center.y,
                    ]
                )
                restored_anchor = np.asarray(
                    [
                        detected.geometry.eyes_center.x / scale_x,
                        detected.geometry.eyes_center.y / scale_y,
                    ]
                )
                original_iod = float(
                    np.linalg.norm(original.landmarks[263] - original.landmarks[33])
                )
                anchor_delta = (
                    float(np.linalg.norm(restored_anchor - original_anchor))
                    / original_iod
                    * 100.0
                )

                print(
                    f"low_resolution {sample_path.name} "
                    f"anchor_delta={anchor_delta:.6f}%IOD"
                )
                # Section 8.4 allows 1.2% IOD across eight variants including
                # 0.5x.  Width 480 is more extreme, so 2.0% is conservative.
                self.assertLess(anchor_delta, 2.0)


if __name__ == "__main__":
    unittest.main()
