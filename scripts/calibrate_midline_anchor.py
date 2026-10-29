"""Compare facial-midline anchor point sets and aggregation methods."""

from __future__ import annotations

from dataclasses import replace
from io import BytesIO
from pathlib import Path
import statistics
import sys

import numpy as np
from PIL import Image, ImageEnhance, ImageOps


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.color import to_srgb
from core.crop import TargetSize, calculate_crop_box
from core.detect import detect_face
from core.landmarks import NOSE_BRIDGE_POINTS, NOSE_WING_PAIRS, SYMMETRIC_PAIRS
from core.metrics import measure


_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}
_TARGET_SIZE = TargetSize(25.0, 35.0)
_AGGREGATIONS = ("mean", "trimmed_mean", "median")
_AGGREGATION_LABELS = {
    "mean": "均值",
    "trimmed_mean": "截尾均值",
    "median": "中位数",
}
_CANDIDATE_POINT_SETS = (
    ("P13", tuple(SYMMETRIC_PAIRS), ()),
    ("P13 + 鼻翼", tuple(SYMMETRIC_PAIRS) + tuple(NOSE_WING_PAIRS), ()),
    (
        "P13 + 鼻翼 + 鼻梁",
        tuple(SYMMETRIC_PAIRS) + tuple(NOSE_WING_PAIRS),
        NOSE_BRIDGE_POINTS,
    ),
)

# Backward-compatible test/calibration name for the historical 13-pair set.
P13_PAIRS = SYMMETRIC_PAIRS


def aggregate_anchor_x(values, method: str) -> float:
    """Aggregate candidate midpoint x coordinates with one named method."""
    coordinates = [float(value) for value in values]
    if not coordinates or not np.isfinite(coordinates).all():
        raise ValueError("anchor coordinates must be a non-empty finite sequence")
    if method == "mean":
        return statistics.fmean(coordinates)
    if method == "trimmed_mean":
        if len(coordinates) < 3:
            raise ValueError("trimmed mean requires at least three coordinates")
        ordered = sorted(coordinates)
        return statistics.fmean(ordered[1:-1])
    if method == "median":
        return float(statistics.median(coordinates))
    raise ValueError(f"unknown aggregation method: {method}")


def candidate_anchor_x(
    landmarks: np.ndarray,
    symmetric_pairs,
    midline_points,
    aggregation: str,
) -> float:
    """Return one candidate anchor from paired midpoints and direct midline x values."""
    points = np.asarray(landmarks, dtype=float)
    if points.shape != (478, 2) or not np.isfinite(points).all():
        raise ValueError("landmarks must be a finite (478, 2) array")

    coordinates = [
        float((points[right, 0] + points[left, 0]) / 2.0)
        for right, left in symmetric_pairs
    ]
    coordinates.extend(float(points[index, 0]) for index in midline_points)
    return aggregate_anchor_x(coordinates, aggregation)


def perturbation_variants(image: Image.Image):
    """Return variants as (name, image, actual x scale) for x-coordinate recovery.

    Width and height are rounded independently, so the returned scale only
    restores x coordinates and must not be used to restore y coordinates.
    """
    variants = [("original", image, 1.0)]
    for scale in (0.75, 0.5):
        size = (
            round(image.width * scale),
            round(image.height * scale),
        )
        resized = image.resize(size, Image.Resampling.LANCZOS)
        # Use the achieved width ratio, not the nominal request.  Question
        # image.png reaches 842/1122 = 0.750446 at 0.75x; restoring with 0.75
        # alone contributes a measured 0.134% IOD of false anchor jitter.
        actual_scale = resized.width / image.width
        variants.append(
            (
                f"scale_{scale}",
                resized,
                actual_scale,
            )
        )
    for quality in (90, 75, 60):
        encoded = BytesIO()
        image.save(encoded, format="JPEG", quality=quality)
        encoded.seek(0)
        with Image.open(encoded) as opened:
            jpeg = opened.convert("RGB")
            jpeg.load()
        variants.append((f"jpeg_q{quality}", jpeg, 1.0))
    for brightness in (0.9, 1.1):
        variants.append(
            (
                f"brightness_{brightness}",
                ImageEnhance.Brightness(image).enhance(brightness),
                1.0,
            )
        )
    return variants


def _sample_paths(directory: Path) -> list[Path]:
    return sorted(
        path
        for path in directory.iterdir()
        if path.is_file() and path.suffix.lower() in _IMAGE_SUFFIXES
    )


def _alignment_accuracy(detection, image: Image.Image, anchor_x: float):
    geometry = replace(
        detection.geometry,
        midline_x=anchor_x,
    )
    crop = calculate_crop_box(
        geometry,
        image.width,
        image.height,
        _TARGET_SIZE,
    )
    metrics = measure(
        detection.landmarks,
        crop.box,
        detection.geometry.head_pose,
    )
    return (
        metrics.lower_face_mean_absolute_offset.iod_percent,
        abs(metrics.forehead.iod_percent),
        metrics.inter_ocular_distance,
    )


def _summary(rows):
    lower = [row[0] for row in rows]
    forehead = [row[1] for row in rows]
    jitter = [row[2] for row in rows]
    return {
        "lower_mean": statistics.fmean(lower),
        "lower_worst": max(lower),
        "forehead_mean": statistics.fmean(forehead),
        "forehead_worst": max(forehead),
        "jitter_worst": max(jitter),
    }


def _accuracy_no_worse(candidate, baseline) -> bool:
    fields = ("lower_mean", "lower_worst", "forehead_mean", "forehead_worst")
    return all(candidate[field] <= baseline[field] for field in fields)


def _accuracy_strictly_better(candidate, baseline) -> bool:
    fields = ("lower_mean", "lower_worst", "forehead_mean", "forehead_worst")
    return _accuracy_no_worse(candidate, baseline) and any(
        candidate[field] < baseline[field] for field in fields
    )


def _print_summary(label: str, aggregation: str, summary) -> None:
    print(
        f"{label} | {aggregation} | "
        f"{summary['lower_mean']:.3f}/{summary['lower_worst']:.3f} | "
        f"{summary['forehead_mean']:.3f}/{summary['forehead_worst']:.3f} | "
        f"{summary['jitter_worst']:.3f}"
    )


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    sample_directory = Path(arguments[0]) if arguments else PROJECT_ROOT / "samples"
    if not sample_directory.is_dir():
        raise SystemExit(f"sample directory does not exist: {sample_directory}")
    sample_paths = _sample_paths(sample_directory)
    if not sample_paths:
        raise SystemExit(f"sample directory contains no supported images: {sample_directory}")

    baseline_rows = []
    candidate_rows = {
        (point_set_name, aggregation): []
        for point_set_name, _pairs, _midline in _CANDIDATE_POINT_SETS
        for aggregation in _AGGREGATIONS
    }
    for sample_path in sample_paths:
        with Image.open(sample_path) as source:
            image = to_srgb(ImageOps.exif_transpose(source))

        detections = []
        for variant_name, variant_image, scale in perturbation_variants(image):
            detection = detect_face(np.asarray(variant_image))
            if detection is None:
                raise SystemExit(
                    f"face detection failed: sample={sample_path.name}, "
                    f"variant={variant_name}"
                )
            if detection.landmarks is None:
                raise SystemExit(
                    f"landmarks missing: sample={sample_path.name}, "
                    f"variant={variant_name}"
                )
            detections.append((variant_name, variant_image, scale, detection))

        original_image = detections[0][1]
        original_detection = detections[0][3]
        baseline_lower, baseline_forehead, original_iod = _alignment_accuracy(
            original_detection,
            original_image,
            original_detection.geometry.eyes_center.x,
        )
        baseline_xs = [
            detection.geometry.eyes_center.x / scale
            for _name, _variant_image, scale, detection in detections
        ]
        baseline_jitter = (max(baseline_xs) - min(baseline_xs)) / original_iod * 100.0
        baseline_rows.append((baseline_lower, baseline_forehead, baseline_jitter))
        print(
            f"{sample_path.name} | 眼睑锚点 | - | "
            f"lower={baseline_lower:.3f} forehead={baseline_forehead:.3f} "
            f"jitter={baseline_jitter:.3f}"
        )

        for point_set_name, pairs, midline_points in _CANDIDATE_POINT_SETS:
            for aggregation in _AGGREGATIONS:
                anchor_x = candidate_anchor_x(
                    original_detection.landmarks,
                    pairs,
                    midline_points,
                    aggregation,
                )
                lower, forehead, _iod = _alignment_accuracy(
                    original_detection,
                    original_image,
                    anchor_x,
                )
                restored_xs = [
                    candidate_anchor_x(
                        detection.landmarks,
                        pairs,
                        midline_points,
                        aggregation,
                    )
                    / scale
                    for _name, _variant_image, scale, detection in detections
                ]
                jitter = (max(restored_xs) - min(restored_xs)) / original_iod * 100.0
                candidate_rows[(point_set_name, aggregation)].append(
                    (lower, forehead, jitter)
                )
                print(
                    f"{sample_path.name} | {point_set_name} | "
                    f"{_AGGREGATION_LABELS[aggregation]} | "
                    f"lower={lower:.3f} forehead={forehead:.3f} jitter={jitter:.3f}"
                )

    summaries = {
        key: _summary(rows)
        for key, rows in candidate_rows.items()
    }
    baseline_summary = _summary(baseline_rows)
    print("summary: lower mean/worst | forehead mean/worst | jitter worst (% IOD)")
    _print_summary("眼睑锚点", "-", baseline_summary)
    for point_set_name, _pairs, _midline_points in _CANDIDATE_POINT_SETS:
        for aggregation in _AGGREGATIONS:
            _print_summary(
                point_set_name,
                _AGGREGATION_LABELS[aggregation],
                summaries[(point_set_name, aggregation)],
            )

    default_point_set = "P13 + 鼻翼"
    mean_summary = summaries[(default_point_set, "mean")]
    trimmed_summary = summaries[(default_point_set, "trimmed_mean")]
    selected_aggregation = "mean"
    if (
        _accuracy_strictly_better(trimmed_summary, mean_summary)
        and trimmed_summary["jitter_worst"] < mean_summary["jitter_worst"]
    ):
        selected_aggregation = "trimmed_mean"

    selected_point_set = default_point_set
    candidate_two = summaries[(default_point_set, selected_aggregation)]
    candidate_three_name = "P13 + 鼻翼 + 鼻梁"
    candidate_three = summaries[(candidate_three_name, selected_aggregation)]
    if (
        _accuracy_no_worse(candidate_three, candidate_two)
        and candidate_three["jitter_worst"] <= candidate_two["jitter_worst"]
    ):
        selected_point_set = candidate_three_name

    print(
        "selection: point_set="
        f"{selected_point_set} aggregation={_AGGREGATION_LABELS[selected_aggregation]}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
