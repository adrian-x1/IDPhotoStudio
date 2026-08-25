"""Pure geometry for the measured ID-photo crop.

``H`` controls rendered head size by scaling forehead-to-chin distance.
``EYE_LINE`` controls vertical placement by fixing the eyes within the crop.
``LOWER_EDGE_LIFT_RATIO`` shifts the entire fixed-ratio crop upward to include
less clothing below the shoulders.  All three are adjustable empirical values.
"""

from dataclasses import dataclass
import math

from core.units import mm_to_px


H = 2.0177
# Calibrated for the bilateral 16-point eyelid-contour anchor; the old 0.42
# corresponded to bilateral iris centroids.  scripts/calibrate_eye_line.py used
# 0.42 + mean(delta_y / crop_height): n=5, mean=0.349%, std=0.042%, observed
# range=[0.280%, 0.395%].  This value is provisional until the larger sample
# set required by the alignment plan's section 12 is available for recalibration.
EYE_LINE = 0.4235
# Fraction of crop height shifted upward to raise the lower edge and reduce
# clothing in frame.  This 5% default is an empirical starting value.
LOWER_EDGE_LIFT_RATIO = 0.05


@dataclass(frozen=True)
class Point:
    x: float
    y: float


@dataclass(frozen=True)
class HeadPose:
    yaw: float
    pitch: float
    roll: float
    confidence: float


@dataclass(frozen=True)
class FaceGeometry:
    bbox_width: float
    chin: Point
    forehead: Point
    eyes_center: Point
    roll_degrees: float
    face_height: float
    head_pose: HeadPose
    midline_x: float


@dataclass(frozen=True)
class TargetSize:
    width_mm: float
    height_mm: float

    @property
    def aspect_ratio(self) -> float:
        return self.width_mm / self.height_mm


@dataclass(frozen=True)
class CropBox:
    left: float
    top: float
    right: float
    bottom: float

    @property
    def width(self) -> float:
        return self.right - self.left

    @property
    def height(self) -> float:
        return self.bottom - self.top


@dataclass(frozen=True)
class CropResult:
    box: CropBox
    insufficient_space: bool
    insufficient_resolution: bool


def integer_crop_bounds(
    box: CropBox,
    image_width: int,
    image_height: int,
    aspect_ratio: float,
) -> tuple[int, int, int, int]:
    """Quantize a floating crop to centered integer bounds at one-pixel granularity.

    Fixing width to ``round(box.width)`` and deriving height from it is an
    intentional contract.  The resulting aspect-ratio error is about
    0.02-0.03% and disappears when ``render_photo`` resizes to the exact
    physical output dimensions.  Reducing width to optimize that negligible
    error can cross the 300 DPI minimum from ``mm_to_px`` and cause a false
    insufficient-resolution warning: 55 mm is 650 px, so even one pixel less
    is below the requirement.
    """
    if image_width <= 0 or image_height <= 0:
        raise ValueError("image dimensions must be positive")
    if aspect_ratio <= 0.0 or not math.isfinite(aspect_ratio):
        raise ValueError("crop aspect ratio must be positive and finite")

    width = min(max(1, round(box.width)), image_width)
    maximum_width_for_height = max(
        1,
        math.floor((image_height + 0.499999999) * aspect_ratio),
    )
    width = min(width, maximum_width_for_height)
    height = round(width / aspect_ratio)
    while height > image_height and width > 1:
        width -= 1
        height = round(width / aspect_ratio)
    if height <= 0 or height > image_height:
        raise ValueError("crop aspect ratio cannot fit inside the image")

    center_x = (box.left + box.right) / 2.0
    center_y = (box.top + box.bottom) / 2.0
    left = round(center_x - width / 2.0)
    top = round(center_y - height / 2.0)
    left = min(max(left, 0), image_width - width)
    top = min(max(top, 0), image_height - height)
    return left, top, left + width, top + height


def is_insufficient_resolution(
    box: CropBox,
    target_size: TargetSize,
) -> bool:
    """Return whether a crop lacks pixels for its 300 DPI target size."""
    return (
        box.width < mm_to_px(target_size.width_mm)
        or box.height < mm_to_px(target_size.height_mm)
    )


def minimum_face_height_for_300dpi(
    target_size: TargetSize,
    *,
    face_height_scale: float = H,
) -> float:
    """Return the measured face height needed for a 300 DPI automatic crop."""
    required_from_height = mm_to_px(target_size.height_mm) / face_height_scale
    required_from_width = (
        mm_to_px(target_size.width_mm)
        * target_size.height_mm
        / (face_height_scale * target_size.width_mm)
    )
    return max(required_from_height, required_from_width)


def calculate_crop_box(
    face: FaceGeometry,
    image_width: float,
    image_height: float,
    target_size: TargetSize,
    *,
    lower_edge_lift_ratio: float = LOWER_EDGE_LIFT_RATIO,
    face_height_scale: float = H,
) -> CropResult:
    """Calculate a fixed-ratio crop from measured face height and eye position."""
    crop_height = face.face_height * face_height_scale
    crop_width = crop_height * target_size.aspect_ratio

    left = face.midline_x - crop_width / 2
    top = face.eyes_center.y - crop_height * (
        EYE_LINE + lower_edge_lift_ratio
    )
    insufficient_space = (
        left < 0
        or top < 0
        or left + crop_width > image_width
        or top + crop_height > image_height
    )

    if crop_width > image_width or crop_height > image_height:
        fit_scale = min(image_width / crop_width, image_height / crop_height)
        crop_width *= fit_scale
        crop_height *= fit_scale
        crop_width = min(crop_width, image_width)
        crop_height = min(crop_height, image_height)
        left = face.midline_x - crop_width / 2
        top = face.eyes_center.y - crop_height * (
            EYE_LINE + lower_edge_lift_ratio
        )

    left = min(max(left, 0.0), image_width - crop_width)
    top = min(max(top, 0.0), image_height - crop_height)
    box = CropBox(
        left=left,
        top=top,
        right=left + crop_width,
        bottom=top + crop_height,
    )

    return CropResult(
        box=box,
        insufficient_space=insufficient_space,
        insufficient_resolution=is_insufficient_resolution(box, target_size),
    )
