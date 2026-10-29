from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

import idphoto_cli
from core.crop import (
    FaceGeometry,
    HeadPose,
    Point,
    TargetSize,
    calculate_crop_box,
    integer_crop_bounds,
)
from core.detect import FaceDetectionResult
from core.metrics import POSE_WARNING_THRESHOLD_DEGREES, pose_warnings
from core.units import mm_to_px


class CommandLinePipelineTests(unittest.TestCase):
    def test_build_sheet_writes_300dpi_4r_png(self) -> None:
        face = FaceGeometry(
            bbox_width=400.0,
            chin=Point(500.0, 700.0),
            forehead=Point(500.0, 300.0),
            eyes_center=Point(500.0, 500.0),
            roll_degrees=0.0,
            face_height=400.0,
            head_pose=HeadPose(0.0, 0.0, 0.0, 0.0),
            midline_x=500.0,
        )
        detection = FaceDetectionResult(face, 1)
        with TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            input_path = temp_path / "portrait.jpg"
            output_dir = temp_path / "out"
            Image.new("RGB", (1000, 1200), (80, 100, 120)).save(input_path)

            with (
                patch("idphoto_cli.detect_face", return_value=detection) as detect_face,
                patch(
                    "idphoto_cli.to_srgb",
                    wraps=idphoto_cli.to_srgb,
                ) as to_srgb,
                patch(
                    "idphoto_cli.replace_background",
                    side_effect=lambda image, background: image.convert("RGB"),
                ) as replace_background,
            ):
                output_path = idphoto_cli.build_sheet(
                    input_path,
                    "一寸",
                    "蓝",
                    output_dir=output_dir,
                )

            self.assertEqual(output_path, output_dir / "portrait_一寸_蓝底.png")
            self.assertTrue(output_path.is_file())
            with Image.open(output_path) as sheet:
                self.assertEqual(sheet.size, (mm_to_px(102), mm_to_px(152)))
                self.assertAlmostEqual(sheet.info["dpi"][0], 300, delta=0.1)
                self.assertAlmostEqual(sheet.info["dpi"][1], 300, delta=0.1)

        to_srgb.assert_called_once()
        detected_image = detect_face.call_args.args[0]
        self.assertEqual(detected_image.shape, (1200, 1000, 3))
        self.assertEqual(replace_background.call_args.args[1], "蓝")
        crop_result = calculate_crop_box(face, 1000, 1200, TargetSize(25, 35))
        left, top, right, bottom = integer_crop_bounds(
            crop_result.box,
            1000,
            1200,
            25 / 35,
        )
        self.assertEqual(
            replace_background.call_args.args[0].size,
            (right - left, bottom - top),
        )

    def test_main_passes_output_options_to_build_sheet(self) -> None:
        with patch("idphoto_cli.build_sheet", return_value=Path("sheet.png")) as build:
            self.assertEqual(
                idphoto_cli.main(
                    [
                        "portrait.jpg",
                        "一寸",
                        "蓝",
                        "--no-cut-lines",
                        "--dpi",
                        "200",
                    ]
                ),
                0,
            )
            self.assertFalse(build.call_args.kwargs["draw_cut_lines"])
            self.assertEqual(build.call_args.kwargs["dpi"], 200)
            self.assertNotIn("auto_align", build.call_args.kwargs)

    def test_pose_warnings_match_all_pose_rules(self) -> None:
        geometry = FaceGeometry(
            bbox_width=40.0,
            chin=Point(50.0, 70.0),
            forehead=Point(50.0, 30.0),
            eyes_center=Point(50.0, 50.0),
            roll_degrees=1.0,
            face_height=40.0,
            head_pose=HeadPose(
                POSE_WARNING_THRESHOLD_DEGREES + 1.2,
                -(POSE_WARNING_THRESHOLD_DEGREES + 2.3),
                -6.25,
                1.0,
            ),
            midline_x=50.0,
        )
        self.assertEqual(
            pose_warnings(geometry),
            [
                "头部倾斜 6.2 度，建议重拍",
                "面部侧转 6.2 度，建议正视镜头",
                "头部俯仰 7.3 度，建议平视镜头",
            ],
        )

        no_pose_matrix = replace(
            geometry,
            roll_degrees=-6.25,
            head_pose=HeadPose(20.0, 20.0, 20.0, 0.0),
        )
        self.assertEqual(
            pose_warnings(no_pose_matrix),
            ["头部倾斜 6.2 度，建议重拍"],
        )

    def test_pose_warnings_are_not_duplicated_in_ui_or_cli(self) -> None:
        project_root = Path(__file__).resolve().parents[1]
        forbidden_literals = (
            "POSE_WARNING_THRESHOLD_DEGREES = ",
            "头部倾斜",
            "面部侧转",
            "头部俯仰",
        )
        for relative_path in ("ui/main_window.py", "idphoto_cli.py"):
            source = (project_root / relative_path).read_text(encoding="utf-8")
            with self.subTest(path=relative_path):
                for literal in forbidden_literals:
                    self.assertNotIn(literal, source)


if __name__ == "__main__":
    unittest.main()
