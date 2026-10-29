"""Render the alignment plan's diagnostic geometry over one source photo."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.color import to_srgb
from core.crop import Point, TargetSize, calculate_crop_box
from core.detect import detect_face, eyelid_centers
from core.metrics import (
    FaceMetrics,
    HorizontalDeviation,
    effective_roll_degrees,
    measure,
)


DEFAULT_SPEC = "一寸"
_ANNOTATION_FONT_PATHS = (
    Path("/Library/Fonts/Arial Unicode.ttf"),
    Path("/System/Library/Fonts/STHeiti Light.ttc"),
    Path("C:/Windows/Fonts/msyh.ttc"),
    Path("C:/Windows/Fonts/simhei.ttf"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
)


def _load_annotation_font():
    for font_path in _ANNOTATION_FONT_PATHS:
        if font_path.is_file():
            try:
                return ImageFont.truetype(str(font_path), size=16)
            except OSError:
                continue
    return ImageFont.load_default()


_ANNOTATION_FONT = _load_annotation_font()


def _load_specs() -> dict[str, dict[str, int]]:
    specs_path = PROJECT_ROOT / "specs.json"
    return json.loads(specs_path.read_text(encoding="utf-8"))


def _draw_marker(
    drawing: ImageDraw.ImageDraw,
    point: Point,
    label: str,
    color: str,
) -> None:
    radius = 6
    drawing.ellipse(
        (
            point.x - radius,
            point.y - radius,
            point.x + radius,
            point.y + radius,
        ),
        fill=color,
        outline="black",
        width=2,
    )
    drawing.text(
        (point.x + 9, point.y - 7),
        label,
        fill=color,
        font=_ANNOTATION_FONT,
        stroke_width=2,
        stroke_fill="black",
    )


def _point(points: np.ndarray, index: int) -> Point:
    return Point(x=float(points[index, 0]), y=float(points[index, 1]))


def _midpoint(points: np.ndarray, first: int, second: int) -> Point:
    midpoint = (points[first] + points[second]) / 2.0
    return Point(x=float(midpoint[0]), y=float(midpoint[1]))


def _format_deviation(
    label: str,
    deviation: HorizontalDeviation,
) -> str:
    return (
        f"{label}: {deviation.iod_percent:+.3f}% IOD "
        f"({deviation.pixels:+.3f} px)"
    )


def _metric_lines(metrics: FaceMetrics, *, roll_degrees: float) -> list[str]:
    roll_source = (
        "pose matrix"
        if metrics.head_pose.confidence > 0.0
        else "two-point fallback"
    )
    return [
        f"yaw: {metrics.head_pose.yaw:+.3f} deg",
        f"pitch: {metrics.head_pose.pitch:+.3f} deg",
        f"roll: {roll_degrees:+.3f} deg ({roll_source})",
        (
            "facial_axis_residual: "
            f"{metrics.facial_axis_residual * 100.0:.3f}% IOD "
            f"({metrics.facial_axis_residual_pixels:.3f} px)"
        ),
        _format_deviation(
            "lower_face_mean_absolute_offset",
            metrics.lower_face_mean_absolute_offset,
        ),
        _format_deviation("eye_midpoint #33/#263", metrics.eye_midpoint),
        _format_deviation("nose_tip #4", metrics.nose_tip),
        _format_deviation("mouth_center #61/#291", metrics.mouth_center),
        _format_deviation("chin #152", metrics.chin),
        _format_deviation("forehead #10", metrics.forehead),
    ]


def _draw_text_block(
    drawing: ImageDraw.ImageDraw,
    lines: list[str],
) -> None:
    font = _ANNOTATION_FONT
    padding = 8
    line_spacing = 3
    line_boxes = [drawing.textbbox((0, 0), line, font=font) for line in lines]
    line_height = max(box[3] - box[1] for box in line_boxes)
    text_width = max(box[2] - box[0] for box in line_boxes)
    block_height = len(lines) * line_height + (len(lines) - 1) * line_spacing
    left = 12
    top = 12
    drawing.rectangle(
        (
            left,
            top,
            left + text_width + padding * 2,
            top + block_height + padding * 2,
        ),
        fill=(0, 0, 0, 210),
        outline="white",
        width=1,
    )
    y = top + padding
    for line in lines:
        drawing.text((left + padding, y), line, font=font, fill="white")
        y += line_height + line_spacing


def build_overlay(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    spec_name: str = DEFAULT_SPEC,
) -> Path:
    """Detect, annotate, and save one diagnostic PNG."""
    specs = _load_specs()
    if spec_name not in specs:
        raise ValueError(f"unknown photo specification: {spec_name}")

    input_path = Path(input_path)
    with Image.open(input_path) as source:
        image = to_srgb(ImageOps.exif_transpose(source))

    detection = detect_face(np.asarray(image))
    if detection is None:
        raise RuntimeError("未检测到人脸，无法生成几何标注图")

    spec = specs[spec_name]
    target_size = TargetSize(spec["width_mm"], spec["height_mm"])
    if detection.landmarks is None:
        raise RuntimeError("人脸检测结果缺少关键点，无法生成几何标注图")

    crop_result = calculate_crop_box(
        detection.geometry,
        image.width,
        image.height,
        target_size,
    )
    metrics = measure(
        detection.landmarks,
        crop_result.box,
        detection.geometry.head_pose,
    )

    overlay = image.copy()
    drawing = ImageDraw.Draw(overlay, "RGBA")
    box = crop_result.box
    drawing.rectangle(
        (box.left, box.top, box.right, box.bottom),
        outline="#ff9f1c",
        width=4,
    )
    horizontal_anchor_x = detection.geometry.midline_x
    drawing.line(
        (
            horizontal_anchor_x,
            box.top,
            horizontal_anchor_x,
            box.bottom,
        ),
        fill="#00e5ff",
        width=4,
    )
    drawing.text(
        (horizontal_anchor_x + 9, box.top + 9),
        "水平锚点（面部中轴）",
        fill="#00e5ff",
        font=_ANNOTATION_FONT,
        stroke_width=2,
        stroke_fill="black",
    )

    midline = metrics.facial_midline
    drawing.line(
        (
            midline.slope * box.top + midline.intercept,
            box.top,
            midline.slope * box.bottom + midline.intercept,
            box.bottom,
        ),
        fill="#ff2d95",
        width=4,
    )

    points = detection.landmarks
    right_eye, left_eye = eyelid_centers(points)
    _draw_marker(drawing, right_eye, "right eyelid center", "#00ff85")
    _draw_marker(drawing, left_eye, "left eyelid center", "#3a86ff")
    _draw_marker(
        drawing,
        detection.geometry.eyes_center,
        "纵向锚点（眼睑质心）",
        "#ffffff",
    )
    _draw_marker(drawing, _point(points, 4), "nose #4", "#ffea00")
    _draw_marker(drawing, _midpoint(points, 61, 291), "mouth #61/#291", "#ff595e")
    _draw_marker(drawing, _point(points, 152), "chin #152", "#8ac926")
    _draw_marker(drawing, _point(points, 10), "forehead #10", "#c77dff")

    _draw_text_block(
        drawing,
        _metric_lines(
            metrics,
            roll_degrees=effective_roll_degrees(detection.geometry),
        ),
    )

    if output_path is None:
        output_path = PROJECT_ROOT / "out" / f"{input_path.stem}_overlay.png"
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    overlay.save(output_path, format="PNG")
    return output_path


def main(argv: list[str] | None = None) -> int:
    specs = _load_specs()
    parser = argparse.ArgumentParser(description="生成证件照几何排查标注图")
    parser.add_argument("input_path", help="输入人像图片路径")
    parser.add_argument("--output", help="输出 PNG 路径")
    parser.add_argument("--spec", choices=tuple(specs), default=DEFAULT_SPEC)
    args = parser.parse_args(argv)

    try:
        result = build_overlay(
            args.input_path,
            args.output,
            spec_name=args.spec,
        )
    except (FileNotFoundError, OSError, RuntimeError, ValueError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1

    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
