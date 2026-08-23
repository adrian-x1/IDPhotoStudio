from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

import idphoto_cli
from core.align import (
    AlignmentResult,
    POSE_WARNING_THRESHOLD_DEGREES,
    pose_warnings,
)
from core.crop import (
    FaceGeometry,
    HeadPose,
    Point,
    TargetSize,
    calculate_crop_box,
    integer_crop_bounds,
)
from core.detect import FaceDetectionResult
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
                    "idphoto_cli.align_upright",
                    wraps=idphoto_cli.align_upright,
                ) as align_upright,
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

        detected_image = detect_face.call_args.args[0]
        self.assertEqual(detected_image.shape, (1200, 1000, 3))
        self.assertEqual(replace_background.call_args.args[1], "蓝")
        self.assertTrue(align_upright.call_args.kwargs["enabled"])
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

    def test_main_defaults_to_auto_align_and_flag_disables_it(self) -> None:
        with patch("idphoto_cli.build_sheet", return_value=Path("sheet.png")) as build:
            self.assertEqual(
                idphoto_cli.main(["portrait.jpg", "一寸", "蓝"]),
                0,
            )
            self.assertTrue(build.call_args.kwargs["auto_align"])

            self.assertEqual(
                idphoto_cli.main(
                    ["portrait.jpg", "一寸", "蓝", "--no-auto-align"]
                ),
                0,
            )
            self.assertFalse(build.call_args.kwargs["auto_align"])

    def test_pose_warnings_match_all_alignment_rules(self) -> None:
        image = Image.new("RGB", (100, 120))
        geometry = FaceGeometry(
            bbox_width=40.0,
            chin=Point(50.0, 70.0),
            forehead=Point(50.0, 30.0),
            eyes_center=Point(50.0, 50.0),
            roll_degrees=-6.25,
            face_height=40.0,
            head_pose=HeadPose(
                POSE_WARNING_THRESHOLD_DEGREES + 1.2,
                -(POSE_WARNING_THRESHOLD_DEGREES + 2.3),
                -6.25,
                1.0,
            ),
        )
        alignment = AlignmentResult(
            image,
            geometry,
            None,
            roll_degrees=-6.25,
            applied=False,
            insufficient_space=True,
        )
        self.assertEqual(
            pose_warnings(alignment),
            [
                "头部倾斜 6.2 度且原图余量不足，建议重拍",
                "面部侧转 6.2 度，建议正视镜头",
                "头部俯仰 7.3 度，建议平视镜头",
            ],
        )

        applied = AlignmentResult(
            image,
            geometry,
            None,
            roll_degrees=-6.25,
            applied=True,
            insufficient_space=False,
        )
        self.assertNotIn(
            "头部倾斜",
            "".join(pose_warnings(applied)),
        )

        no_pose_matrix = AlignmentResult(
            image,
            replace(
                geometry,
                head_pose=HeadPose(20.0, 20.0, -6.25, 0.0),
            ),
            None,
            roll_degrees=-6.25,
            applied=False,
            insufficient_space=False,
        )
        self.assertEqual(
            pose_warnings(no_pose_matrix),
            [],
        )


if __name__ == "__main__":
    unittest.main()
