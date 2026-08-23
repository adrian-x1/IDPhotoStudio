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
# ICAO 9303's conventional tolerance for ID-photo head pose.  Yaw and pitch
# cannot be corrected by the 2D affine used for in-plane roll alignment.
POSE_WARNING_THRESHOLD_DEGREES = 5.0


@dataclass(frozen=True)
class AlignmentResult:
    image: Image.Image
    geometry: FaceGeometry
    landmarks: Optional[np.ndarray]
    roll_degrees: float
    applied: bool
    insufficient_space: bool


def _alignment_roll_degrees(geometry: FaceGeometry) -> float:
    head_pose = geometry.head_pose
    if head_pose.confidence > 0.0:
        return head_pose.roll
    return geometry.roll_degrees


def _unaligned_result(
    image: Image.Image,
    detection: FaceDetectionResult,
    *,
    roll_degrees: float,
    insufficient_space: bool = False,
) -> AlignmentResult:
    return AlignmentResult(
        image=image,
        geometry=detection.geometry,
        landmarks=detection.landmarks,
        roll_degrees=roll_degrees,
        applied=False,
        insufficient_space=insufficient_space,
    )


def pose_warnings(alignment: AlignmentResult) -> list[str]:
    """Return user-facing pose warnings for one alignment result."""
    geometry = alignment.geometry
    warnings: list[str] = []
    if alignment.insufficient_space:
        warnings.append(
            f"头部倾斜 {abs(alignment.roll_degrees):.1f} 度且原图余量不足，建议重拍"
        )
    head_pose = geometry.head_pose
    if head_pose.confidence > 0.0:
        if abs(head_pose.yaw) > POSE_WARNING_THRESHOLD_DEGREES:
            warnings.append(
                f"面部侧转 {abs(head_pose.yaw):.1f} 度，建议正视镜头"
            )
        if abs(head_pose.pitch) > POSE_WARNING_THRESHOLD_DEGREES:
            warnings.append(
                f"头部俯仰 {abs(head_pose.pitch):.1f} 度，建议平视镜头"
            )
    return warnings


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
    roll = _alignment_roll_degrees(geometry)
    if (
        not enabled
        or detection.landmarks is None
        or abs(roll) <= threshold_degrees
    ):
        return _unaligned_result(
            image,
            detection,
            roll_degrees=roll,
        )

    matrix = rotation_matrix(
        center=geometry.eyes_center,
        degrees=-roll,
    )
    rotated_points = apply_affine(matrix, detection.landmarks)
    rotated_geometry = geometry_from_landmarks(rotated_points, head_pose)
    if rotated_geometry is None:
        return _unaligned_result(
            image,
            detection,
            roll_degrees=roll,
        )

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
            roll_degrees=roll,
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
        roll_degrees=roll,
        applied=True,
        insufficient_space=False,
    )
