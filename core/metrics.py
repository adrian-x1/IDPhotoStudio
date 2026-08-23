"""Read-only facial alignment metrics in source-image pixel coordinates."""

from dataclasses import dataclass
import math

import numpy as np

from core.crop import CropBox, FaceGeometry, HeadPose, Point


# ICAO 9303's conventional tolerance for ID-photo head pose.  Roll, yaw, and
# pitch share the same warning threshold.
POSE_WARNING_THRESHOLD_DEGREES = 5.0


_SYMMETRIC_PAIRS = [
    (33, 263),   # outer eye corners
    (133, 362),  # inner eye corners
    (61, 291),   # mouth corners
    (46, 276),   # outer brows
    (105, 334),  # middle brows
    (107, 336),  # inner brows
    (234, 454),  # outer cheeks
    (58, 288),   # jaw
    (172, 397),  # jaw
    (136, 365),  # jaw
    (150, 379),  # jaw
    (176, 400),  # jaw
    (132, 361),  # preauricular points
]


def effective_roll_degrees(geometry: FaceGeometry) -> float:
    """Use matrix roll (measured 3.5x more accurate), else the two-point estimate."""
    head_pose = geometry.head_pose
    if head_pose.confidence > 0.0:
        return head_pose.roll
    return geometry.roll_degrees


def pose_warnings(geometry: FaceGeometry) -> list[str]:
    """Return user-facing pose warnings for one detected face."""
    warnings: list[str] = []
    roll = effective_roll_degrees(geometry)
    if abs(roll) > POSE_WARNING_THRESHOLD_DEGREES:
        warnings.append(f"头部倾斜 {abs(roll):.1f} 度，建议重拍")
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


@dataclass(frozen=True)
class HorizontalDeviation:
    pixels: float
    iod_percent: float
    crop_width_percent: float


@dataclass(frozen=True)
class FacialMidline:
    slope: float
    intercept: float
    angle_degrees: float


@dataclass(frozen=True)
class FaceMetrics:
    # Diagnostic only, not an acceptance gate.  Once crop_center.x uses the
    # mean of the same 13 symmetric midpoints, this is their standard deviation
    # by construction and measures facial asymmetry rather than anchor accuracy.
    facial_axis_residual: float
    facial_axis_residual_pixels: float
    inter_ocular_distance: float
    # Outer-corner midpoint (#33/#263), not the 16-point eyelid-contour anchor
    # stored as FaceGeometry.eyes_center.  The distinction is intentional: the
    # anchor defines crop_center.x, so measuring it against that center would be
    # identically zero by construction rather than an independent validation.
    eye_midpoint: HorizontalDeviation
    nose_tip: HorizontalDeviation
    mouth_center: HorizontalDeviation
    chin: HorizontalDeviation
    # Unsigned mean absolute offset of nose tip #4, mouth center (#61/#291),
    # and chin #152: the lower-face features people actually judge for centering.
    lower_face_mean_absolute_offset: HorizontalDeviation
    forehead: HorizontalDeviation
    facial_midline: FacialMidline
    head_pose: HeadPose
    crop_center: Point
    crop_width: float
    crop_height: float


def _midpoint(points: np.ndarray, first: int, second: int) -> np.ndarray:
    return (points[first] + points[second]) / 2.0


def _horizontal_deviation(
    point_x: float,
    center_x: float,
    inter_ocular_distance: float,
    crop_width: float,
) -> HorizontalDeviation:
    pixels = float(point_x - center_x)
    return HorizontalDeviation(
        pixels=pixels,
        iod_percent=pixels / inter_ocular_distance * 100.0,
        crop_width_percent=pixels / crop_width * 100.0,
    )


def _mean_absolute_horizontal_deviation(
    point_xs: tuple[float, ...],
    center_x: float,
    inter_ocular_distance: float,
    crop_width: float,
) -> HorizontalDeviation:
    pixels = float(np.mean([abs(point_x - center_x) for point_x in point_xs]))
    return HorizontalDeviation(
        pixels=pixels,
        iod_percent=pixels / inter_ocular_distance * 100.0,
        crop_width_percent=pixels / crop_width * 100.0,
    )


def measure(
    landmarks: np.ndarray,
    box: CropBox,
    head_pose: HeadPose,
) -> FaceMetrics:
    """Measure facial alignment without changing landmarks or crop geometry."""
    points = np.asarray(landmarks, dtype=float)
    if points.shape != (478, 2) or not np.isfinite(points).all():
        raise ValueError("landmarks must be a finite (478, 2) array")

    box_values = (box.left, box.top, box.right, box.bottom)
    if not all(math.isfinite(value) for value in box_values):
        raise ValueError("crop box must contain finite coordinates")
    if box.width <= 0.0 or box.height <= 0.0:
        raise ValueError("crop box dimensions must be positive")

    crop_center = Point(
        x=(box.left + box.right) / 2.0,
        y=(box.top + box.bottom) / 2.0,
    )
    inter_ocular_distance = float(np.linalg.norm(points[263] - points[33]))
    if inter_ocular_distance <= 0.0:
        raise ValueError("outer eye corners must have positive separation")

    symmetric_midpoints = np.asarray(
        [_midpoint(points, right, left) for right, left in _SYMMETRIC_PAIRS],
        dtype=float,
    )
    axis_offsets = symmetric_midpoints[:, 0] - crop_center.x
    residual_pixels = float(np.sqrt(np.mean(np.square(axis_offsets))))

    design_matrix = np.column_stack(
        (symmetric_midpoints[:, 1], np.ones(len(symmetric_midpoints)))
    )
    slope, intercept = np.linalg.lstsq(
        design_matrix,
        symmetric_midpoints[:, 0],
        rcond=None,
    )[0]
    facial_midline = FacialMidline(
        slope=float(slope),
        intercept=float(intercept),
        angle_degrees=-math.degrees(math.atan(float(slope))),
    )

    # Appendix A's eyeMidpoint uses the outer corners (#33/#263).  It is
    # deliberately independent from the eyelid-centroid crop anchor.
    eye_midpoint = _midpoint(points, 33, 263)
    mouth_center = _midpoint(points, 61, 291)
    deviation_arguments = (
        crop_center.x,
        inter_ocular_distance,
        box.width,
    )
    return FaceMetrics(
        facial_axis_residual=residual_pixels / inter_ocular_distance,
        facial_axis_residual_pixels=residual_pixels,
        inter_ocular_distance=inter_ocular_distance,
        eye_midpoint=_horizontal_deviation(
            float(eye_midpoint[0]),
            *deviation_arguments,
        ),
        nose_tip=_horizontal_deviation(
            float(points[4, 0]),
            *deviation_arguments,
        ),
        mouth_center=_horizontal_deviation(
            float(mouth_center[0]),
            *deviation_arguments,
        ),
        chin=_horizontal_deviation(
            float(points[152, 0]),
            *deviation_arguments,
        ),
        lower_face_mean_absolute_offset=_mean_absolute_horizontal_deviation(
            (
                float(points[4, 0]),
                float(mouth_center[0]),
                float(points[152, 0]),
            ),
            *deviation_arguments,
        ),
        forehead=_horizontal_deviation(
            float(points[10, 0]),
            *deviation_arguments,
        ),
        facial_midline=facial_midline,
        head_pose=head_pose,
        crop_center=crop_center,
        crop_width=box.width,
        crop_height=box.height,
    )
