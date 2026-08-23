import unittest
from unittest.mock import patch

import numpy as np

from core.crop import HeadPose, Point
from core.detect import eyelid_centers, geometry_from_landmarks
from core.landmarks import LEFT_EYE_LID, RIGHT_EYE_LID


class EyelidCentersTests(unittest.TestCase):
    @staticmethod
    def landmarks() -> np.ndarray:
        points = np.full((478, 2), (500.0, 400.0), dtype=float)
        points[10] = (500.0, 200.0)
        points[152] = (500.0, 700.0)
        points[RIGHT_EYE_LID] = (380.0, 410.0)
        points[LEFT_EYE_LID] = (640.0, 390.0)
        points[33] = (350.0, 400.0)
        points[263] = (650.0, 400.0)
        return points

    def test_returns_right_then_left_eyelid_centroids(self) -> None:
        right, left = eyelid_centers(self.landmarks())

        self.assertEqual(right, Point(378.125, 409.375))
        self.assertEqual(left, Point(640.625, 390.625))

    def test_geometry_reuses_public_eyelid_centers(self) -> None:
        points = self.landmarks()
        head_pose = HeadPose(0.0, 0.0, 0.0, 1.0)

        with patch(
            "core.detect.eyelid_centers",
            wraps=eyelid_centers,
        ) as centers:
            geometry = geometry_from_landmarks(points, head_pose)

        centers.assert_called_once_with(points)
        self.assertIsNotNone(geometry)
        self.assertEqual(geometry.eyes_center, Point(509.375, 400.0))


if __name__ == "__main__":
    unittest.main()
