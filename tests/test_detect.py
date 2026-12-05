import importlib.util
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from core.landmarks import MIDLINE_ANCHOR_PAIRS


class FaceDetectionIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        missing = [
            name
            for name in ("cv2", "mediapipe", "numpy")
            if importlib.util.find_spec(name) is None
        ]
        if missing:
            raise unittest.SkipTest("missing integration dependencies: " + ", ".join(missing))

        import cv2
        import numpy as np

        from core import detect as detect_module
        from core.crop import TargetSize, calculate_crop_box
        from core.detect import (
            _candidate_from_landmarks,
            _decompose_head_pose,
            _resolve_model_path,
            _select_largest_face,
            detect_face,
        )

        cls.cv2 = cv2
        cls.np = np
        cls.detect_module = detect_module
        cls.TargetSize = TargetSize
        cls.calculate_crop_box = staticmethod(calculate_crop_box)
        cls.detect_face = staticmethod(detect_face)
        cls.candidate_from_landmarks = staticmethod(_candidate_from_landmarks)
        cls.decompose_head_pose = staticmethod(_decompose_head_pose)
        cls.select_largest_face = staticmethod(_select_largest_face)
        cls.resolve_model_path = staticmethod(_resolve_model_path)

    class FakeLandmarker:
        def __init__(self) -> None:
            self.detect_calls = 0
            self.active_calls = 0
            self.maximum_active_calls = 0
            self.state_lock = threading.Lock()

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def detect(self, _image):
            with self.state_lock:
                self.detect_calls += 1
                self.active_calls += 1
                self.maximum_active_calls = max(
                    self.maximum_active_calls,
                    self.active_calls,
                )
            time.sleep(0.05)
            with self.state_lock:
                self.active_calls -= 1
            return SimpleNamespace(face_landmarks=[])

    @classmethod
    def landmarks(cls, scale: float = 1.0):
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
        for index in cls.detect_module._RIGHT_EYE_LID:
            if index != 33:
                set_point(index, 0.4, 0.44)
        for index in cls.detect_module._LEFT_EYE_LID:
            if index != 263:
                set_point(index, 0.6, 0.44)
        for index, x in zip(range(468, 473), (0.38, 0.39, 0.40, 0.41, 0.42)):
            set_point(index, x, 0.45)
        for index, x in zip(range(473, 478), (0.58, 0.59, 0.60, 0.61, 0.62)):
            set_point(index, x, 0.45)
        return points

    def pose_matrix(self, *, pitch: float, yaw: float, roll: float):
        pitch_radians = math.radians(pitch)
        yaw_radians = math.radians(yaw)
        roll_radians = math.radians(roll)
        rx = self.np.array(
            [
                [1.0, 0.0, 0.0],
                [0.0, math.cos(pitch_radians), -math.sin(pitch_radians)],
                [0.0, math.sin(pitch_radians), math.cos(pitch_radians)],
            ]
        )
        ry = self.np.array(
            [
                [math.cos(yaw_radians), 0.0, math.sin(yaw_radians)],
                [0.0, 1.0, 0.0],
                [-math.sin(yaw_radians), 0.0, math.cos(yaw_radians)],
            ]
        )
        rz = self.np.array(
            [
                [math.cos(roll_radians), -math.sin(roll_radians), 0.0],
                [math.sin(roll_radians), math.cos(roll_radians), 0.0],
                [0.0, 0.0, 1.0],
            ]
        )
        matrix = self.np.eye(4)
        matrix[:3, :3] = rz @ ry @ rx
        return matrix

    def test_decomposes_known_pose_with_mediapipe_roll_sign(self) -> None:
        pose = self.decompose_head_pose(
            self.pose_matrix(pitch=7.0, yaw=11.0, roll=13.0)
        )

        self.assertAlmostEqual(pose.yaw, 11.0)
        self.assertAlmostEqual(pose.pitch, 7.0)
        self.assertAlmostEqual(pose.roll, -13.0)
        self.assertEqual(pose.confidence, 1.0)

    def test_identity_matrix_produces_zero_confident_pose(self) -> None:
        pose = self.decompose_head_pose(self.np.eye(4))

        self.assertEqual(pose.yaw, 0.0)
        self.assertEqual(pose.pitch, 0.0)
        self.assertEqual(pose.roll, 0.0)
        self.assertEqual(pose.confidence, 1.0)

    def test_missing_matrix_falls_back_to_outer_eye_roll(self) -> None:
        landmarks = self.landmarks()
        landmarks[263] = SimpleNamespace(x=0.7, y=0.42)

        candidate = self.candidate_from_landmarks(
            landmarks,
            1000,
            1000,
            transformation_matrix=None,
        )

        self.assertIsNotNone(candidate)
        expected_roll = math.degrees(math.atan2(20.0, 400.0))
        self.assertEqual(candidate.geometry.head_pose.yaw, 0.0)
        self.assertEqual(candidate.geometry.head_pose.pitch, 0.0)
        self.assertAlmostEqual(candidate.geometry.head_pose.roll, expected_roll)
        self.assertEqual(candidate.geometry.head_pose.confidence, 0.0)

    def test_largest_face_uses_its_matching_transformation_matrix(self) -> None:
        result = self.select_largest_face(
            [self.landmarks(scale=0.5), self.landmarks(scale=1.0)],
            1000,
            1000,
            transformation_matrixes=[
                self.pose_matrix(pitch=1.0, yaw=2.0, roll=3.0),
                self.pose_matrix(pitch=7.0, yaw=11.0, roll=13.0),
            ],
        )

        self.assertIsNotNone(result)
        self.assertAlmostEqual(result.geometry.head_pose.yaw, 11.0)
        self.assertAlmostEqual(result.geometry.head_pose.pitch, 7.0)
        self.assertAlmostEqual(result.geometry.head_pose.roll, -13.0)
        self.assertEqual(result.geometry.head_pose.confidence, 1.0)

    def test_landmarker_requests_facial_transformation_matrixes(self) -> None:
        fake = self.FakeLandmarker()

        with (
            patch.object(self.detect_module, "_landmarker", None, create=True),
            patch.object(
                self.detect_module.FaceLandmarker,
                "create_from_options",
                return_value=fake,
            ) as create,
        ):
            self.detect_module._get_landmarker()

        options = create.call_args.args[0]
        self.assertIs(options.output_facial_transformation_matrixes, True)

    def test_landmarks_produce_absolute_eyelid_geometry_and_euclidean_face_height(self) -> None:
        candidate = self.candidate_from_landmarks(
            self.landmarks(),
            image_width=1000,
            image_height=500,
        )

        self.assertIsNotNone(candidate)
        face = candidate.geometry
        self.assertEqual(face.forehead.x, 500.0)
        self.assertEqual(face.forehead.y, 100.0)
        self.assertEqual(face.chin.x, 500.0)
        self.assertEqual(face.chin.y, 400.0)
        self.assertAlmostEqual(face.face_height, 300.0)
        self.assertAlmostEqual(face.eyes_center.x, 500.0)
        self.assertAlmostEqual(face.eyes_center.y, 218.75)
        self.assertAlmostEqual(face.midline_x, 500.0)
        self.assertAlmostEqual(face.roll_degrees, 0.0)
        self.assertGreater(face.bbox_width, 0.0)

    def test_midline_anchor_is_mean_of_configured_pair_midpoints(self) -> None:
        landmarks = self.landmarks()
        expected_normalized_x = 0.53
        for right, left in MIDLINE_ANCHOR_PAIRS:
            right_point = landmarks[right]
            left_point = landmarks[left]
            landmarks[right] = SimpleNamespace(x=0.48, y=right_point.y)
            landmarks[left] = SimpleNamespace(x=0.58, y=left_point.y)

        candidate = self.candidate_from_landmarks(
            landmarks,
            image_width=1000,
            image_height=500,
        )

        self.assertIsNotNone(candidate)
        self.assertAlmostEqual(
            candidate.geometry.midline_x,
            expected_normalized_x * 1000,
        )

    def test_face_height_is_rotation_invariant(self) -> None:
        landmarks = self.landmarks()
        before = self.candidate_from_landmarks(landmarks, 1000, 1000)
        angle = math.radians(10.0)
        cosine = math.cos(angle)
        sine = math.sin(angle)
        rotated = []
        for point in landmarks:
            x = point.x - 0.5
            y = point.y - 0.5
            rotated.append(
                SimpleNamespace(
                    x=0.5 + x * cosine - y * sine,
                    y=0.5 + x * sine + y * cosine,
                )
            )
        after = self.candidate_from_landmarks(rotated, 1000, 1000)

        self.assertIsNotNone(before)
        self.assertIsNotNone(after)
        self.assertAlmostEqual(after.geometry.face_height, before.geometry.face_height)
        self.assertAlmostEqual(after.geometry.roll_degrees, 10.0)

    def test_multiple_faces_select_largest_landmark_envelope(self) -> None:
        result = self.select_largest_face(
            [self.landmarks(scale=0.5), self.landmarks(scale=1.0)],
            image_width=1000,
            image_height=1000,
        )

        self.assertIsNotNone(result)
        self.assertEqual(result.face_count, 2)
        self.assertAlmostEqual(result.geometry.face_height, 600.0)

    def test_model_path_uses_pyinstaller_bundle_root(self) -> None:
        with TemporaryDirectory() as bundle_root:
            with patch.object(sys, "_MEIPASS", bundle_root, create=True):
                model_path = self.resolve_model_path()

        self.assertEqual(
            model_path,
            Path(bundle_root) / "assets" / "models" / "face_landmarker.task",
        )

    def test_windows_passes_model_bytes_to_mediapipe(self) -> None:
        with TemporaryDirectory(prefix="证件照") as folder:
            model_path = Path(folder) / "face_landmarker.task"
            model_path.write_bytes(b"model data")
            with (
                patch.object(self.detect_module.sys, "platform", "win32"),
                patch.object(self.detect_module, "_resolve_model_path", return_value=model_path),
                patch.object(self.detect_module, "_landmarker", None),
                patch.object(self.detect_module.FaceLandmarker, "create_from_options") as create,
            ):
                self.detect_module._get_landmarker()

        model = create.call_args.args[0].base_options
        self.assertIsNone(model.model_asset_path)
        self.assertEqual(model.model_asset_buffer, b"model data")

    def test_blank_image_returns_none(self) -> None:
        blank_rgb = self.np.zeros((480, 640, 3), dtype=self.np.uint8)

        self.assertIsNone(self.detect_face(blank_rgb))

    def test_landmarker_instance_is_created_once_and_reused(self) -> None:
        fake = self.FakeLandmarker()
        image = self.np.zeros((2, 2, 3), dtype=self.np.uint8)

        with (
            patch.object(self.detect_module, "_landmarker", None, create=True),
            patch.object(
                self.detect_module.FaceLandmarker,
                "create_from_options",
                return_value=fake,
            ) as create,
        ):
            self.detect_face(image)
            self.detect_face(image)

        self.assertEqual(create.call_count, 1)
        self.assertEqual(fake.detect_calls, 2)

    def test_shared_landmarker_calls_are_serialized(self) -> None:
        fake = self.FakeLandmarker()
        image = self.np.zeros((2, 2, 3), dtype=self.np.uint8)
        errors = []

        def run_detection() -> None:
            try:
                self.detect_face(image)
            except Exception as error:  # pragma: no cover - assertion aid
                errors.append(error)

        with (
            patch.object(self.detect_module, "_landmarker", None, create=True),
            patch.object(
                self.detect_module.FaceLandmarker,
                "create_from_options",
                return_value=fake,
            ),
        ):
            workers = [threading.Thread(target=run_detection) for _ in range(2)]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join()

        self.assertEqual(errors, [])
        self.assertEqual(fake.detect_calls, 2)
        self.assertEqual(fake.maximum_active_calls, 1)

    def test_private_samples_detect_and_crop_without_overflow(self) -> None:
        samples_dir = Path(__file__).resolve().parents[1] / "samples"
        sample_paths = sorted(
            {
                path
                for pattern in ("*.jpg", "*.jpeg", "*.png")
                for path in samples_dir.glob(pattern)
            }
        )
        if len(sample_paths) < 3:
            # These are real photographs kept out of git for privacy; skip when
            # they are absent so a clean checkout such as CI still passes.
            self.skipTest("private sample photos are not part of this checkout")

        for sample_path in sample_paths:
            with self.subTest(sample=sample_path.name):
                encoded = self.np.fromfile(str(sample_path), dtype=self.np.uint8)
                bgr_image = self.cv2.imdecode(encoded, self.cv2.IMREAD_COLOR)
                self.assertIsNotNone(bgr_image)
                rgb_image = self.cv2.cvtColor(bgr_image, self.cv2.COLOR_BGR2RGB)
                image_height, image_width = rgb_image.shape[:2]

                detection = self.detect_face(rgb_image)

                self.assertIsNotNone(detection)
                face = detection.geometry
                self.assertEqual(detection.face_count, 1)
                self.assertTrue(math.isfinite(face.bbox_width))
                self.assertGreater(face.bbox_width, 0.0)
                self.assertTrue(math.isfinite(face.face_height))
                self.assertGreater(face.face_height, 0.0)
                self.assertTrue(math.isfinite(face.eyes_center.x))
                self.assertTrue(math.isfinite(face.eyes_center.y))
                self.assertGreaterEqual(face.eyes_center.x, 0.0)
                self.assertLessEqual(face.eyes_center.x, image_width)
                self.assertGreaterEqual(face.eyes_center.y, 0.0)
                self.assertLessEqual(face.eyes_center.y, image_height)

                result = self.calculate_crop_box(
                    face,
                    image_width,
                    image_height,
                    self.TargetSize(25, 35),
                )
                self.assertFalse(result.insufficient_space)
                self.assertGreaterEqual(result.box.left, 0.0)
                self.assertGreaterEqual(result.box.top, 0.0)
                self.assertLessEqual(result.box.right, image_width)
                self.assertLessEqual(result.box.bottom, image_height)


if __name__ == "__main__":
    unittest.main()
