"""Calibrate EYE_LINE when replacing iris centroids with eyelid contours."""

from __future__ import annotations

from pathlib import Path
import statistics
import sys

import numpy as np
from PIL import Image, ImageOps


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.color import to_srgb
from core.crop import EYE_LINE, H, Point
from core.detect import detect_face
from core.geometry import apply_affine, rotation_matrix
from core.landmarks import LEFT_EYE_LID, RIGHT_EYE_LID


# Historical anchors that are about to be replaced; retained here only for
# calibration comparison with the new eyelid-contour anchors.
_RIGHT_IRIS = range(468, 473)
_LEFT_IRIS = range(473, 478)
_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}


def _bilateral_anchor(
    landmarks: np.ndarray,
    right_indices,
    left_indices,
) -> np.ndarray:
    right = np.mean(landmarks[list(right_indices)], axis=0)
    left = np.mean(landmarks[list(left_indices)], axis=0)
    return (right + left) / 2.0


def _measure_eye_line_offset(
    landmarks: np.ndarray,
    roll_degrees: float,
) -> tuple[float, float, float]:
    points = np.asarray(landmarks, dtype=float)
    if points.shape != (478, 2) or not np.isfinite(points).all():
        raise ValueError("landmarks must be a finite (478, 2) array")

    eyelid_anchor = _bilateral_anchor(
        points,
        RIGHT_EYE_LID,
        LEFT_EYE_LID,
    )
    matrix = rotation_matrix(
        Point(x=float(eyelid_anchor[0]), y=float(eyelid_anchor[1])),
        degrees=-roll_degrees,
    )
    corrected = apply_affine(matrix, points)
    corrected_eyelid = _bilateral_anchor(
        corrected,
        RIGHT_EYE_LID,
        LEFT_EYE_LID,
    )
    corrected_iris = _bilateral_anchor(
        corrected,
        _RIGHT_IRIS,
        _LEFT_IRIS,
    )
    face_height = float(np.linalg.norm(corrected[152] - corrected[10]))
    if face_height <= 0.0:
        raise ValueError("forehead-to-chin distance must be positive")

    crop_height = face_height * H
    delta_y = float(corrected_eyelid[1] - corrected_iris[1])
    return delta_y / crop_height, face_height, delta_y


def eye_line_offset(landmarks: np.ndarray, roll_degrees: float) -> float:
    """Return corrected-frame delta-y divided by crop height."""
    offset, _face_height, _delta_y = _measure_eye_line_offset(
        landmarks,
        roll_degrees,
    )
    return offset


def _sample_paths(directory: Path) -> list[Path]:
    return sorted(
        path
        for path in directory.iterdir()
        if path.is_file() and path.suffix.lower() in _IMAGE_SUFFIXES
    )


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    sample_directory = Path(arguments[0]) if arguments else PROJECT_ROOT / "samples"
    if not sample_directory.is_dir():
        raise SystemExit(f"sample directory does not exist: {sample_directory}")

    offsets: list[float] = []
    uncorrected_offsets: list[float] = []
    for sample_path in _sample_paths(sample_directory):
        with Image.open(sample_path) as source:
            image = to_srgb(ImageOps.exif_transpose(source))
        detection = detect_face(np.asarray(image))
        if detection is None:
            print(f"skip {sample_path.name}: no face detected")
            continue
        if detection.landmarks is None:
            print(f"skip {sample_path.name}: detector returned no landmarks")
            continue

        roll = detection.geometry.head_pose.roll
        offset, face_height, delta_y = _measure_eye_line_offset(
            detection.landmarks,
            roll,
        )
        uncorrected_offset = eye_line_offset(detection.landmarks, 0.0)
        offsets.append(offset)
        uncorrected_offsets.append(uncorrected_offset)
        print(
            f"{sample_path.name}: roll={roll:+.3f}deg "
            f"face_height={face_height:.3f}px crop_height={face_height * H:.3f}px "
            f"delta_y={delta_y:+.3f}px delta_y/crop_height={offset * 100:+.3f}%"
        )

    if not offsets:
        raise SystemExit("no samples produced a calibration measurement")

    mean_offset = statistics.fmean(offsets)
    std_offset = statistics.pstdev(offsets)
    print(
        f"summary: n={len(offsets)} mean={mean_offset * 100:.3f}% "
        f"std={std_offset * 100:.3f}% min={min(offsets) * 100:.3f}% "
        f"max={max(offsets) * 100:.3f}%"
    )
    print(
        "EYE_LINE' = EYE_LINE + mean(delta_y / crop_height) = "
        f"{EYE_LINE:.4f} + {mean_offset:.6f} = {EYE_LINE + mean_offset:.4f}"
    )
    print(
        "uncorrected comparison: mean delta_y/crop_height="
        f"{statistics.fmean(uncorrected_offsets) * 100:.3f}%"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
