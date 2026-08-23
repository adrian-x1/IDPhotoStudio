"""Shared native-resolution head-uprighting orchestration."""

from dataclasses import dataclass
from typing import Optional

import numpy as np
from PIL import Image

from core.crop import FaceGeometry, TargetSize, calculate_crop_box
from core.detect import FaceDetectionResult, geometry_from_landmarks
from core.geometry import (
    apply_affine,
    corners_within,
    invert_affine,
    rotation_matrix,
)


# Alignment plan assumption #2: 1.0 degrees is about 1.5x the measured
# 0.69-degree roll noise ceiling.  HivisionIDPhotos uses 2 degrees; this project
# follows its own measured noise floor instead.
ALIGN_ROLL_THRESHOLD_DEGREES = 1.0


@dataclass(frozen=True)
class AlignmentResult:
    image: Image.Image
    geometry: FaceGeometry
    landmarks: Optional[np.ndarray]
    applied: bool
    insufficient_space: bool


def _unaligned_result(
    image: Image.Image,
    detection: FaceDetectionResult,
    *,
    insufficient_space: bool = False,
) -> AlignmentResult:
    return AlignmentResult(
        image=image,
        geometry=detection.geometry,
        landmarks=detection.landmarks,
        applied=False,
        insufficient_space=insufficient_space,
    )


def align_upright(
    image: Image.Image,
    detection: FaceDetectionResult,
    target_size: TargetSize,
    *,
    enabled: bool = True,
    threshold_degrees: float = ALIGN_ROLL_THRESHOLD_DEGREES,
) -> AlignmentResult:
    """Rotate a valid crop at native resolution or return the inputs unchanged."""
    geometry = detection.geometry
    head_pose = geometry.head_pose
    roll = head_pose.roll if head_pose.confidence > 0.0 else geometry.roll_degrees
    if (
        not enabled
        or detection.landmarks is None
        or abs(roll) <= threshold_degrees
    ):
        return _unaligned_result(image, detection)

    matrix = rotation_matrix(
        center=geometry.eyes_center,
        degrees=-roll,
    )
    rotated_points = apply_affine(matrix, detection.landmarks)
    rotated_geometry = geometry_from_landmarks(rotated_points, head_pose)
    if rotated_geometry is None:
        return _unaligned_result(image, detection)

    crop_result = calculate_crop_box(
        rotated_geometry,
        image.width,
        image.height,
        target_size,
    )
    if not corners_within(
        crop_result.box,
        matrix,
        image.width,
        image.height,
    ):
        return _unaligned_result(
            image,
            detection,
            insufficient_space=True,
        )

    rotated_image = image.transform(
        image.size,
        Image.Transform.AFFINE,
        invert_affine(matrix),
        resample=Image.Resampling.BICUBIC,
    )
    return AlignmentResult(
        image=rotated_image,
        geometry=rotated_geometry,
        landmarks=rotated_points,
        applied=True,
        insufficient_space=False,
    )
