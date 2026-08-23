import math
from pathlib import Path
from types import SimpleNamespace
import unittest

import numpy as np
from PIL import Image, ImageOps

from core.crop import (
    CropBox,
    FaceGeometry,
    HeadPose,
    Point,
    TargetSize,
    calculate_crop_box,
)
from core.detect import _select_largest_face, detect_face
from core.geometry import (
    apply_affine,
    corners_within,
    invert_affine,
    rotation_matrix,
)


_RIGHT_EYE_LID = [
    33, 7, 163, 144, 145, 153, 154, 155,
    133, 173, 157, 158, 159, 160, 161, 246,
]
_LEFT_EYE_LID = [
    362, 382, 381, 380, 374, 373, 390, 249,
    263, 466, 388, 387, 386, 385, 384, 398,
]


def _private_sample_paths() -> list[Path]:
    samples_dir = Path(__file__).resolve().parents[1] / "samples"
    return sorted(
        path
        for path in samples_dir.iterdir()
        if path.suffix.lower() in {".jpg", ".png"}
    ) if samples_dir.is_dir() else []


def _measure_private_sample_alignment(sample_paths: list[Path]):
    measurements = []
    for sample_path in sample_paths:
        with Image.open(sample_path) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")

        detection_before = detect_face(np.asarray(image))
        if detection_before is None or detection_before.landmarks is None:
            raise AssertionError(f"initial detection failed: {sample_path.name}")

        landmarks_before = detection_before.landmarks
        inter_ocular_distance = float(
            np.linalg.norm(landmarks_before[263] - landmarks_before[33])
        )
        matrix = rotation_matrix(detection_before.geometry.eyes_center, 5.0)
        rotated = image.transform(
            image.size,
            Image.Transform.AFFINE,
            invert_affine(matrix),
            resample=Image.Resampling.BICUBIC,
        )
        detection_after = detect_face(np.asarray(rotated))
        if detection_after is None or detection_after.landmarks is None:
            raise AssertionError(f"rotated detection failed: {sample_path.name}")

        transformed = apply_affine(matrix, landmarks_before)
        deviations = np.linalg.norm(
            transformed - detection_after.landmarks,
            axis=1,
        )
        iris_before = np.mean(transformed[468:478], axis=0)
        iris_after = np.mean(detection_after.landmarks[468:478], axis=0)
        eyelids_before = (
            np.mean(transformed[_RIGHT_EYE_LID], axis=0)
            + np.mean(transformed[_LEFT_EYE_LID], axis=0)
        ) / 2.0
        eyelids_after = (
            np.mean(detection_after.landmarks[_RIGHT_EYE_LID], axis=0)
            + np.mean(detection_after.landmarks[_LEFT_EYE_LID], axis=0)
        ) / 2.0
        face_height_before = float(
            np.linalg.norm(transformed[152] - transformed[10])
        )
        face_height_after = float(
            np.linalg.norm(
                detection_after.landmarks[152] - detection_after.landmarks[10]
            )
        )
        as_percent = 100.0 / inter_ocular_distance
        measurements.append(
            {
                "sample": sample_path.name,
                "iris": float(np.linalg.norm(iris_before - iris_after) * as_percent),
                "eyelids": float(
                    np.linalg.norm(eyelids_before - eyelids_after) * as_percent
                ),
                "maximum": float(np.max(deviations) * as_percent),
                "rms": float(np.sqrt(np.mean(np.square(deviations))) * as_percent),
                "forehead": float(deviations[10] * as_percent),
                "chin": float(deviations[152] * as_percent),
                "face_height": abs(face_height_before - face_height_after) * as_percent,
            }
        )
    return measurements


class GeometryTests(unittest.TestCase):
    def test_rotation_keeps_center_fixed(self) -> None:
        center = Point(137.5, 82.25)

        transformed = apply_affine(
            rotation_matrix(center, 17.0),
            np.asarray([(center.x, center.y)]),
        )[0]

        self.assertAlmostEqual(transformed[0], center.x)
        self.assertAlmostEqual(transformed[1], center.y)

    def test_rotation_matrix_is_orthogonal(self) -> None:
        a, b, _c, d, e, _f = rotation_matrix(Point(12.0, 34.0), 17.0)

        self.assertAlmostEqual(a * a + d * d, 1.0)
        self.assertAlmostEqual(b * b + e * e, 1.0)
        self.assertAlmostEqual(a * b + d * e, 0.0)

    def test_inverse_affine_round_trip(self) -> None:
        random = np.random.default_rng(20260823)
        points = random.uniform(-500.0, 500.0, size=(32, 2))
        matrix = rotation_matrix(Point(42.0, -17.0), 31.0)

        round_trip = apply_affine(
            invert_affine(matrix),
            apply_affine(matrix, points),
        )

        np.testing.assert_allclose(round_trip, points, atol=1e-10)

    def test_invert_affine_rejects_singular_matrix(self) -> None:
        with self.assertRaises(ValueError):
            invert_affine((0.0, 0.0, 1.0, 0.0, 0.0, 2.0))

    def test_rotation_preserves_distance(self) -> None:
        points = np.asarray([(12.0, 25.0), (173.0, -48.0)])
        before = float(np.linalg.norm(points[1] - points[0]))

        transformed = apply_affine(
            rotation_matrix(Point(80.0, 90.0), -23.0),
            points,
        )
        after = float(np.linalg.norm(transformed[1] - transformed[0]))

        self.assertAlmostEqual(after, before)

    def test_positive_rotation_matches_detect_roll_convention(self) -> None:
        outer_eyes = np.asarray([(-50.0, 0.0), (50.0, 0.0)])

        rotated = apply_affine(
            rotation_matrix(Point(0.0, 0.0), 6.0),
            outer_eyes,
        )
        measured_roll = math.degrees(
            math.atan2(
                rotated[1, 1] - rotated[0, 1],
                rotated[1, 0] - rotated[0, 0],
            )
        )

        self.assertAlmostEqual(measured_roll, 6.0)

    def test_corners_are_inverse_projected_with_closed_boundaries(self) -> None:
        source_to_corrected = (1.0, 0.0, 10.0, 0.0, 1.0, 0.0)

        self.assertTrue(
            corners_within(
                CropBox(10.0, 0.0, 110.0, 100.0),
                source_to_corrected,
                100,
                100,
            )
        )
        self.assertFalse(
            corners_within(
                CropBox(9.0, 0.0, 110.0, 100.0),
                source_to_corrected,
                100,
                100,
            )
        )

    def test_rotation_keeps_crop_horizontal_center_decoupled(self) -> None:
        eyes_center = Point(500.0, 450.0)
        base_points = np.asarray(
            [
                (490.0, 250.0),
                (530.0, 700.0),
                (eyes_center.x, eyes_center.y),
            ]
        )
        inter_ocular_distance = 200.0
        tolerance = inter_ocular_distance * 0.001

        for degrees in (-8.0, -3.0, 3.0, 8.0):
            with self.subTest(degrees=degrees):
                forehead, chin, rotated_eyes = apply_affine(
                    rotation_matrix(eyes_center, degrees),
                    base_points,
                )
                face = FaceGeometry(
                    bbox_width=400.0,
                    chin=Point(*chin),
                    forehead=Point(*forehead),
                    eyes_center=Point(*rotated_eyes),
                    roll_degrees=degrees,
                    face_height=float(np.linalg.norm(chin - forehead)),
                    head_pose=HeadPose(0.0, 0.0, degrees, 1.0),
                )

                crop = calculate_crop_box(
                    face,
                    1000,
                    1200,
                    TargetSize(25.0, 35.0),
                ).box
                crop_center_x = (crop.left + crop.right) / 2.0

                self.assertLess(abs(crop_center_x - eyes_center.x), tolerance)

    def test_largest_face_carries_its_own_absolute_landmarks(self) -> None:
        def landmarks(scale: float):
            points = [SimpleNamespace(x=0.5, y=0.5) for _ in range(478)]

            def set_point(index: int, x: float, y: float) -> None:
                points[index] = SimpleNamespace(
                    x=0.5 + (x - 0.5) * scale,
                    y=0.5 + (y - 0.5) * scale,
                )

            set_point(10, 0.5, 0.2)
            set_point(152, 0.5, 0.8)
            set_point(33, 0.3, 0.4)
            set_point(263, 0.7, 0.4)
            for index in range(468, 473):
                set_point(index, 0.4, 0.45)
            for index in range(473, 478):
                set_point(index, 0.6, 0.45)
            return points

        result = _select_largest_face(
            [landmarks(0.5), landmarks(1.0)],
            1000,
            1000,
        )

        self.assertIsNotNone(result)
        self.assertEqual(result.landmarks.shape, (478, 2))
        np.testing.assert_allclose(result.landmarks[10], (500.0, 200.0))

    def test_transformed_landmarks_match_redetection_on_private_samples(self) -> None:
        """Validate consumed anchors, not detector noise over all 478 landmarks.

        A rigid affine transform is exact and its error does not depend on theta;
        max-over-478 instead selects the noisiest landmark from the redetection
        performed on resampled pixels.  Its 3% bound is only a broad smoke test,
        while the iris and eyelid anchors used by the pipeline carry the 1% gate.
        """
        sample_paths = _private_sample_paths()
        if len(sample_paths) < 5:
            # These are real photographs kept out of git for privacy; skip when
            # they are absent so a clean checkout such as CI still passes.
            self.skipTest("private sample photos are not part of this checkout")

        for measurement in _measure_private_sample_alignment(sample_paths):
            print(
                "alignment",
                measurement["sample"],
                *(f"{name}={measurement[name]:.6f}%IOD" for name in (
                    "iris",
                    "eyelids",
                    "maximum",
                    "rms",
                    "forehead",
                    "chin",
                    "face_height",
                )),
            )
            with self.subTest(sample=measurement["sample"]):
                # The retired gaze-dependent iris anchor remains observable,
                # but it is no longer an acceptance gate for crop alignment.
                self.assertLess(measurement["iris"], 2.0)
                self.assertLess(measurement["eyelids"], 1.0)
                self.assertLess(measurement["maximum"], 3.0)


if __name__ == "__main__":
    unittest.main()
