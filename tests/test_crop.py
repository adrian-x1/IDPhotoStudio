import json
from dataclasses import replace
from pathlib import Path
import unittest

from core import crop as crop_module
from core.crop import (
    CropBox,
    EYE_LINE,
    H,
    LOWER_EDGE_LIFT_RATIO,
    FaceGeometry,
    HeadPose,
    Point,
    TargetSize,
    calculate_crop_box,
    integer_crop_bounds,
    is_insufficient_resolution,
    minimum_face_height_for_300dpi,
)
from core.units import mm_to_px


class CropGeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        specs_path = Path(__file__).resolve().parents[1] / "specs.json"
        cls.specs = json.loads(specs_path.read_text(encoding="utf-8"))

    @staticmethod
    def face(bbox_width: float, eyes_center: Point) -> FaceGeometry:
        return FaceGeometry(
            bbox_width=bbox_width,
            chin=Point(eyes_center.x, eyes_center.y + bbox_width / 2),
            forehead=Point(eyes_center.x, eyes_center.y - bbox_width / 2),
            eyes_center=eyes_center,
            roll_degrees=0.0,
            face_height=bbox_width,
            head_pose=HeadPose(0.0, 0.0, 0.0, 0.0),
            midline_x=eyes_center.x,
        )

    def test_all_specs_follow_face_height_geometry(self) -> None:
        face = self.face(1000.0, Point(2000.0, 1500.0))

        for name, spec in self.specs.items():
            with self.subTest(name=name):
                target = TargetSize(spec["width_mm"], spec["height_mm"])
                result = calculate_crop_box(face, 4000, 4000, target)
                box = result.box
                expected_height = face.face_height * H
                expected_width = expected_height * target.aspect_ratio

                self.assertAlmostEqual(box.width, expected_width)
                self.assertAlmostEqual(box.height, expected_height)
                self.assertAlmostEqual((box.left + box.right) / 2, face.eyes_center.x)
                self.assertAlmostEqual(
                    (face.eyes_center.y - box.top) / box.height,
                    EYE_LINE + LOWER_EDGE_LIFT_RATIO,
                )
                self.assertFalse(result.insufficient_space)
                self.assertFalse(result.insufficient_resolution)

    def test_midline_controls_horizontal_crop_without_changing_eye_line(self) -> None:
        face = replace(
            self.face(1000.0, Point(2000.0, 1500.0)),
            midline_x=2150.0,
        )

        box = calculate_crop_box(face, 4000, 4000, TargetSize(25, 35)).box

        self.assertAlmostEqual((box.left + box.right) / 2.0, face.midline_x)
        self.assertAlmostEqual(
            (face.eyes_center.y - box.top) / box.height,
            EYE_LINE + LOWER_EDGE_LIFT_RATIO,
        )

    def test_default_face_height_scale_is_final_target_12_candidate(self) -> None:
        self.assertEqual(H, 2.0177)

    def test_target_size_exposes_its_aspect_ratio(self) -> None:
        self.assertEqual(TargetSize(25, 35).aspect_ratio, 25 / 35)

    def test_lower_edge_lift_is_adjustable_and_preserves_crop_ratio(self) -> None:
        face = self.face(1000.0, Point(2000.0, 1500.0))
        target = TargetSize(25, 35)

        lifted = calculate_crop_box(face, 4000, 4000, target)
        unlifted = calculate_crop_box(
            face,
            4000,
            4000,
            target,
            lower_edge_lift_ratio=0.0,
        )

        expected_lift = lifted.box.height * LOWER_EDGE_LIFT_RATIO
        self.assertEqual(LOWER_EDGE_LIFT_RATIO, 0.05)
        self.assertAlmostEqual(unlifted.box.bottom - lifted.box.bottom, expected_lift)
        self.assertAlmostEqual(unlifted.box.top - lifted.box.top, expected_lift)
        self.assertAlmostEqual(lifted.box.width / lifted.box.height, 25 / 35)

    def test_space_shortage_shifts_box_inside_without_changing_size(self) -> None:
        face = self.face(400.0, Point(100.0, 500.0))

        result = calculate_crop_box(face, 1000, 1200, TargetSize(25, 35))

        self.assertTrue(result.insufficient_space)
        self.assertFalse(result.insufficient_resolution)
        self.assertEqual(result.box.left, 0.0)
        self.assertAlmostEqual(result.box.height, face.face_height * H)
        self.assertAlmostEqual(result.box.width / result.box.height, 25 / 35)
        self.assertLessEqual(result.box.right, 1000)
        self.assertLessEqual(result.box.bottom, 1200)

    def test_oversized_box_scales_down_to_image_without_distortion(self) -> None:
        face = self.face(800.0, Point(500.0, 500.0))

        result = calculate_crop_box(face, 1000, 1000, TargetSize(25, 35))

        self.assertTrue(result.insufficient_space)
        self.assertFalse(result.insufficient_resolution)
        self.assertGreaterEqual(result.box.left, 0.0)
        self.assertGreaterEqual(result.box.top, 0.0)
        self.assertLessEqual(result.box.right, 1000.0)
        self.assertLessEqual(result.box.bottom, 1000.0)
        self.assertAlmostEqual(result.box.width / result.box.height, 25 / 35)

    def test_user_reported_custom_size_stays_inside_image_after_scaling(self) -> None:
        # This is the real user-reported scene: 11 x 10 mm, a 792 x 1109
        # image, and a measured face height of 600 px with centered anchors.
        face = self.face(600.0, Point(792 / 2, 1109 / 2))

        box = calculate_crop_box(
            face,
            792,
            1109,
            TargetSize(11.0, 10.0),
        ).box

        self.assertGreaterEqual(box.left, 0.0)

    def test_custom_size_scan_stays_inside_image_and_preserves_ratio(self) -> None:
        image_sizes = ((792, 1109), (1109, 792), (600, 600))
        face_heights = (300.0, 900.0, 1500.0)
        dimension_values = range(10, 153, 7)
        combination_count = 0

        for width_mm in dimension_values:
            for height_mm in dimension_values:
                target = TargetSize(float(width_mm), float(height_mm))
                for image_width, image_height in image_sizes:
                    for face_height in face_heights:
                        combination_count += 1
                        with self.subTest(
                            width_mm=width_mm,
                            height_mm=height_mm,
                            image_width=image_width,
                            image_height=image_height,
                            face_height=face_height,
                        ):
                            face = self.face(
                                face_height,
                                Point(image_width / 2, image_height / 2),
                            )
                            box = calculate_crop_box(
                                face,
                                image_width,
                                image_height,
                                target,
                            ).box

                            self.assertGreaterEqual(box.left, 0.0)
                            self.assertGreaterEqual(box.top, 0.0)
                            self.assertLessEqual(box.right, image_width)
                            self.assertLessEqual(box.bottom, image_height)
                            relative_ratio_error = abs(
                                box.width / box.height - target.aspect_ratio
                            ) / target.aspect_ratio
                            self.assertLess(relative_ratio_error, 1e-9)

        self.assertEqual(combination_count, 3969)

    def test_fit_clamp_does_not_change_crop_that_already_fits(self) -> None:
        face = self.face(600.0, Point(2000.0, 2000.0))

        box = calculate_crop_box(
            face,
            4000,
            4000,
            TargetSize(25.0, 35.0),
        ).box

        self.assertEqual(
            box,
            CropBox(
                left=1567.6357142857141,
                top=1426.77143,
                right=2432.364285714286,
                bottom=2637.39143,
            ),
        )

    def test_resolution_shortage_is_independent_of_space_shortage(self) -> None:
        face = self.face(100.0, Point(500.0, 500.0))

        result = calculate_crop_box(face, 1000, 1000, TargetSize(25, 35))

        self.assertFalse(result.insufficient_space)
        self.assertTrue(result.insufficient_resolution)

    def test_manual_crop_reuses_core_resolution_requirement(self) -> None:
        check_resolution = getattr(
            crop_module,
            "is_insufficient_resolution",
            None,
        )
        self.assertIsNotNone(check_resolution)
        if check_resolution is None:
            return

        target = TargetSize(25, 35)
        self.assertFalse(
            check_resolution(CropBox(0, 0, 295, 413), target)
        )
        self.assertTrue(
            check_resolution(CropBox(0, 0, 294, 413), target)
        )
        self.assertTrue(
            check_resolution(CropBox(0, 0, 295, 412), target)
        )

    def test_minimum_face_height_is_derived_from_300dpi_target(self) -> None:
        target = TargetSize(55, 84)

        expected = max(
            mm_to_px(target.height_mm) / H,
            mm_to_px(target.width_mm)
            * target.height_mm
            / (H * target.width_mm),
        )

        self.assertAlmostEqual(
            minimum_face_height_for_300dpi(target),
            expected,
        )

    def test_integer_crop_uses_one_pixel_granularity_and_stays_inside_image(self) -> None:
        box = CropBox(900.4, 700.4, 1550.8, 1693.1)

        bounds = integer_crop_bounds(
            box,
            image_width=1800,
            image_height=2000,
            aspect_ratio=55 / 84,
        )

        left, top, right, bottom = bounds
        width = right - left
        height = bottom - top
        self.assertEqual(width, round(box.width))
        self.assertEqual(height, round(width / (55 / 84)))
        self.assertLess(abs(width / height - 55 / 84), 1e-3)
        self.assertGreaterEqual(left, 0)
        self.assertGreaterEqual(top, 0)
        self.assertLessEqual(right, 1800)
        self.assertLessEqual(bottom, 2000)

    def test_integer_three_inch_crop_does_not_snap_below_300dpi(self) -> None:
        target = TargetSize(55, 84)
        width = mm_to_px(target.width_mm)
        box = CropBox(0, 0, width, width / (55 / 84))

        left, top, right, bottom = integer_crop_bounds(
            box,
            image_width=2000,
            image_height=2500,
            aspect_ratio=55 / 84,
        )
        integer_box = CropBox(0, 0, right - left, bottom - top)

        self.assertEqual(integer_box.width, 650)
        self.assertEqual(integer_box.height, 993)
        self.assertFalse(is_insufficient_resolution(integer_box, target))


if __name__ == "__main__":
    unittest.main()
