from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image, ImageOps

from core.align import (
    POSE_WARNING_THRESHOLD_DEGREES,
    align_upright,
    pose_warnings,
)
from core.crop import (
    HeadPose,
    Point,
    TargetSize,
    calculate_crop_box,
    integer_crop_bounds,
)
from core.detect import (
    FaceDetectionResult,
    _LEFT_EYE_LID,
    _RIGHT_EYE_LID,
    detect_face,
    geometry_from_landmarks,
)
from core.export import render_photo
from core.geometry import apply_affine, rotation_matrix


class HeadAlignmentTests(unittest.TestCase):
    TARGET_SIZE = TargetSize(25, 35)

    @staticmethod
    def upright_landmarks(
        center_x: float = 600.0,
        center_y: float = 500.0,
    ) -> np.ndarray:
        points = np.full((478, 2), (center_x, center_y), dtype=float)
        points[10] = (center_x, center_y - 200.0)
        points[152] = (center_x, center_y + 200.0)
        points[_RIGHT_EYE_LID] = (center_x - 100.0, center_y)
        points[_LEFT_EYE_LID] = (center_x + 100.0, center_y)
        points[33] = (center_x - 150.0, center_y)
        points[263] = (center_x + 150.0, center_y)
        return points

    @classmethod
    def detection(
        cls,
        angle: float,
        *,
        center_x: float = 600.0,
        center_y: float = 500.0,
        confidence: float = 1.0,
        pose_roll: float | None = None,
    ) -> FaceDetectionResult:
        upright = cls.upright_landmarks(center_x, center_y)
        rotated = apply_affine(
            rotation_matrix(Point(center_x, center_y), angle),
            upright,
        )
        head_pose = HeadPose(
            yaw=3.0,
            pitch=-2.0,
            roll=angle if pose_roll is None else pose_roll,
            confidence=confidence,
        )
        geometry = geometry_from_landmarks(rotated, head_pose)
        assert geometry is not None
        return FaceDetectionResult(
            geometry=geometry,
            face_count=1,
            landmarks=rotated,
        )

    def test_disabled_alignment_returns_original_objects(self) -> None:
        image = Image.new("RGB", (1200, 1200), "white")
        detection = self.detection(0.757, pose_roll=1.299)

        result = align_upright(
            image,
            detection,
            self.TARGET_SIZE,
            enabled=False,
        )

        self.assertFalse(result.applied)
        self.assertFalse(result.insufficient_space)
        self.assertAlmostEqual(result.roll_degrees, 1.299)
        self.assertIs(result.image, image)
        self.assertIs(result.geometry, detection.geometry)

    def test_roll_at_or_below_threshold_is_not_rotated(self) -> None:
        image = Image.new("RGB", (1200, 1200), "white")
        for landmark_angle, pose_roll in ((0.2, 0.9), (0.3, 1.0)):
            with self.subTest(pose_roll=pose_roll):
                detection = self.detection(
                    landmark_angle,
                    pose_roll=pose_roll,
                )

                result = align_upright(image, detection, self.TARGET_SIZE)

                self.assertFalse(result.applied)
                self.assertFalse(result.insufficient_space)
                self.assertAlmostEqual(result.roll_degrees, pose_roll)
                self.assertIs(result.image, image)
                self.assertIs(result.geometry, detection.geometry)

    def test_missing_landmarks_returns_original_objects(self) -> None:
        image = Image.new("RGB", (1200, 1200), "white")
        detection = self.detection(0.757, pose_roll=1.299)
        without_landmarks = FaceDetectionResult(
            geometry=detection.geometry,
            face_count=1,
            landmarks=None,
        )

        result = align_upright(image, without_landmarks, self.TARGET_SIZE)

        self.assertFalse(result.applied)
        self.assertFalse(result.insufficient_space)
        self.assertAlmostEqual(result.roll_degrees, 1.299)
        self.assertIs(result.image, image)
        self.assertIs(result.geometry, detection.geometry)
        self.assertIsNone(result.landmarks)

    def test_out_of_bounds_crop_falls_back_to_original_image(self) -> None:
        image = Image.new("RGB", (1200, 1200), "white")
        detection = self.detection(0.757, pose_roll=1.299)

        with patch("core.align.corners_within", return_value=False):
            result = align_upright(image, detection, self.TARGET_SIZE)

        self.assertFalse(result.applied)
        self.assertTrue(result.insufficient_space)
        self.assertAlmostEqual(result.roll_degrees, 1.299)
        self.assertIs(result.image, image)
        self.assertIs(result.geometry, detection.geometry)
        self.assertIn(
            "头部倾斜 1.3 度且原图余量不足，建议重拍",
            pose_warnings(result),
        )

    def test_alignment_rebuilds_geometry_with_near_zero_roll(self) -> None:
        image = Image.new("RGB", (1200, 1200), "white")

        result = align_upright(
            image,
            self.detection(5.0),
            self.TARGET_SIZE,
        )

        self.assertTrue(result.applied)
        self.assertAlmostEqual(result.roll_degrees, 5.0)
        self.assertAlmostEqual(result.geometry.roll_degrees, 0.0, delta=0.5)

    def test_alignment_preserves_original_head_pose(self) -> None:
        image = Image.new("RGB", (1200, 1200), "white")
        detection = self.detection(5.0)

        result = align_upright(image, detection, self.TARGET_SIZE)

        self.assertTrue(result.applied)
        self.assertAlmostEqual(result.roll_degrees, 5.0)
        self.assertEqual(result.geometry.head_pose, detection.geometry.head_pose)

    def test_alignment_keeps_native_image_size(self) -> None:
        image = Image.new("RGB", (1200, 1200), "white")

        result = align_upright(
            image,
            self.detection(5.0),
            self.TARGET_SIZE,
        )

        self.assertTrue(result.applied)
        self.assertAlmostEqual(result.roll_degrees, 5.0)
        self.assertEqual(result.image.size, image.size)

    def test_unconfident_pose_falls_back_to_two_point_roll(self) -> None:
        image = Image.new("RGB", (1200, 1200), "white")
        detection = self.detection(5.0, confidence=0.0, pose_roll=0.0)

        result = align_upright(image, detection, self.TARGET_SIZE)

        self.assertTrue(result.applied)
        self.assertAlmostEqual(result.roll_degrees, 5.0)
        self.assertAlmostEqual(result.geometry.roll_degrees, 0.0, delta=0.5)

    def test_pose_warnings_are_not_duplicated_in_ui_or_cli(self) -> None:
        project_root = Path(__file__).resolve().parents[1]
        forbidden_literals = (
            "POSE_WARNING_THRESHOLD_DEGREES = ",
            "头部倾斜",
            "面部侧转",
            "头部俯仰",
        )
        for relative_path in ("ui/main_window.py", "idphoto_cli.py"):
            source = (project_root / relative_path).read_text(encoding="utf-8")
            with self.subTest(path=relative_path):
                for literal in forbidden_literals:
                    self.assertNotIn(literal, source)

    def test_pose_warnings_use_core_pose_threshold(self) -> None:
        geometry = self.detection(0.0).geometry
        geometry = replace(
            geometry,
            head_pose=HeadPose(
                POSE_WARNING_THRESHOLD_DEGREES + 1.2,
                -(POSE_WARNING_THRESHOLD_DEGREES + 2.3),
                0.0,
                1.0,
            ),
        )
        alignment = align_upright(
            Image.new("RGB", (1200, 1200), "white"),
            FaceDetectionResult(geometry, 1, None),
            self.TARGET_SIZE,
        )

        self.assertEqual(
            pose_warnings(alignment),
            [
                "面部侧转 6.2 度，建议正视镜头",
                "头部俯仰 7.3 度，建议平视镜头",
            ],
        )

    @staticmethod
    def _render_crop(
        image: Image.Image,
        geometry,
        target_size: TargetSize,
    ) -> Image.Image:
        crop_result = calculate_crop_box(
            geometry,
            image.width,
            image.height,
            target_size,
        )
        bounds = integer_crop_bounds(
            crop_result.box,
            image.width,
            image.height,
            target_size.width_mm / target_size.height_mm,
        )
        return render_photo(
            image.crop(bounds),
            target_size.width_mm,
            target_size.height_mm,
        )

    @staticmethod
    def _laplacian_variance(image: Image.Image) -> float:
        grayscale = np.asarray(image.convert("L"))
        return float(cv2.Laplacian(grayscale, cv2.CV_64F).var())

    def test_private_samples_keep_at_least_95_percent_sharpness(self) -> None:
        samples_dir = Path(__file__).resolve().parents[1] / "samples"
        sample_paths = sorted(
            path
            for path in samples_dir.iterdir()
            if path.suffix.lower() in {".jpg", ".jpeg", ".png"}
        ) if samples_dir.is_dir() else []
        if len(sample_paths) < 5:
            self.skipTest("private sample photos are not part of this checkout")

        applied_count = 0
        for sample_path in sample_paths:
            with Image.open(sample_path) as source:
                image = ImageOps.exif_transpose(source).convert("RGB")
            detection = detect_face(np.asarray(image))
            self.assertIsNotNone(detection)
            self.assertIsNotNone(detection.landmarks)

            alignment = align_upright(image, detection, self.TARGET_SIZE)
            if not alignment.applied:
                continue
            applied_count += 1
            before = self._render_crop(
                image,
                detection.geometry,
                self.TARGET_SIZE,
            )
            after = self._render_crop(
                alignment.image,
                alignment.geometry,
                self.TARGET_SIZE,
            )
            ratio = self._laplacian_variance(after) / self._laplacian_variance(before)
            print(f"quality {sample_path.name} laplacian_ratio={ratio:.6f}")
            with self.subTest(sample=sample_path.name):
                self.assertGreaterEqual(ratio, 0.95)

        self.assertGreater(applied_count, 0)


if __name__ == "__main__":
    unittest.main()
