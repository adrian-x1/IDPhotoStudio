import os
import random
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication

from core.crop import (
    CropBox,
    FaceGeometry,
    HeadPose,
    Point,
    TargetSize,
    calculate_crop_box,
    integer_crop_bounds,
)
from ui.crop_view import CropView


class CropViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.image = Image.new("RGB", (1000, 1200), (80, 100, 120))
        self.auto_box = CropBox(200, 200, 600, 760)
        self.view = CropView()
        # A 500x600 content area keeps the image at exactly half scale, so
        # widget drags map to whole image pixels.
        inset = 2 * CropView.STAGE_INSET
        self.view.resize(500 + inset, 600 + inset)
        self.view.show()
        self.target = TargetSize(25, 35)
        self.view.set_content(
            self.image,
            self.auto_box,
            5 / 7,
            target_size=self.target,
        )
        self.app.processEvents()

    def tearDown(self) -> None:
        self.view.close()
        self.view.deleteLater()
        self.app.processEvents()

    def image_point(self, x: float, y: float):
        return self.view._image_to_widget(QPointF(x, y)).toPoint()

    def drag(self, start, end) -> None:
        QTest.mousePress(
            self.view,
            Qt.MouseButton.LeftButton,
            pos=start,
        )
        QTest.mouseMove(self.view, end)
        QTest.mouseRelease(
            self.view,
            Qt.MouseButton.LeftButton,
            pos=end,
        )
        self.app.processEvents()

    def wheel(
        self,
        steps: int,
        modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
    ) -> None:
        position = QPointF(self.view.rect().center())
        event = QWheelEvent(
            position,
            self.view.mapToGlobal(position.toPoint()),
            QPoint(),
            QPoint(0, 120 * steps),
            Qt.MouseButton.NoButton,
            modifiers,
            Qt.ScrollPhase.ScrollUpdate,
            False,
        )
        self.app.sendEvent(self.view, event)
        self.app.processEvents()

    def test_whole_box_drag_emits_live_and_finished_updates(self) -> None:
        changed = QSignalSpy(self.view.cropBoxChanged)
        finished = QSignalSpy(self.view.interactionFinished)

        self.drag(
            self.image_point(400, 480),
            self.image_point(500, 580),
        )

        self.assertEqual(self.view.crop_box, CropBox(300, 300, 700, 860))
        self.assertGreaterEqual(changed.count(), 1)
        self.assertEqual(finished.count(), 1)

    def test_whole_box_drag_is_clamped_to_image_boundary(self) -> None:
        self.drag(
            self.image_point(400, 480),
            self.image_point(1400, 1480),
        )

        box = self.view.crop_box
        self.assertEqual(box.right, self.image.width)
        self.assertEqual(box.bottom, self.image.height)
        self.assertEqual(box.width / box.height, 5 / 7)

    def test_each_corner_resizes_with_locked_ratio_and_fixed_opposite_corner(self) -> None:
        cases = {
            "top_left": ((200, 200), (240, 256), (600, 760)),
            "top_right": ((600, 200), (560, 256), (200, 760)),
            "bottom_right": ((600, 760), (560, 704), (200, 200)),
            "bottom_left": ((200, 760), (240, 704), (600, 200)),
        }
        for name, (start, end, fixed_corner) in cases.items():
            with self.subTest(corner=name):
                self.view.set_content(
                    self.image,
                    self.auto_box,
                    5 / 7,
                    target_size=self.target,
                )
                self.drag(self.image_point(*start), self.image_point(*end))

                box = self.view.crop_box
                self.assertAlmostEqual(box.width / box.height, 5 / 7)
                self.assertGreaterEqual(box.left, 0)
                self.assertGreaterEqual(box.top, 0)
                self.assertLessEqual(box.right, self.image.width)
                self.assertLessEqual(box.bottom, self.image.height)
                corners = {
                    "top_left": (box.right, box.bottom),
                    "top_right": (box.left, box.bottom),
                    "bottom_right": (box.left, box.top),
                    "bottom_left": (box.right, box.top),
                }
                actual_fixed = corners[name]
                self.assertAlmostEqual(actual_fixed[0], fixed_corner[0])
                self.assertAlmostEqual(actual_fixed[1], fixed_corner[1])

    def test_corner_resize_cannot_cross_image_boundary(self) -> None:
        self.drag(
            self.image_point(600, 760),
            self.image_point(1400, 1600),
        )

        box = self.view.crop_box
        self.assertAlmostEqual(box.width / box.height, 5 / 7)
        self.assertLessEqual(box.right, self.image.width)
        self.assertEqual(box.bottom, self.image.height)

    def test_reset_restores_automatic_box_and_emits_finish(self) -> None:
        self.drag(
            self.image_point(400, 480),
            self.image_point(500, 580),
        )
        finished = QSignalSpy(self.view.interactionFinished)

        self.view.reset_to_auto()

        self.assertEqual(self.view.crop_box, self.auto_box)
        self.assertEqual(finished.count(), 1)

    def test_restored_content_shows_its_box_but_resets_to_the_automatic_one(
        self,
    ) -> None:
        manual_box = CropBox(250, 260, 650, 820)
        changed = QSignalSpy(self.view.cropBoxChanged)

        self.view.set_content(
            self.image,
            self.auto_box,
            5 / 7,
            target_size=self.target,
            crop_box=manual_box,
        )
        self.assertEqual(self.view.crop_box, manual_box)
        self.assertEqual(changed.count(), 0)

        self.view.reset_to_auto()
        self.assertEqual(self.view.crop_box, self.auto_box)

        with self.assertRaises(ValueError):
            self.view.set_content(
                self.image,
                self.auto_box,
                5 / 7,
                crop_box=CropBox(250, 260, 650, 700),
            )

    def test_is_dragging_only_while_the_mouse_holds_the_box(self) -> None:
        start = self.image_point(400, 480)
        self.assertFalse(self.view.is_dragging)
        QTest.mousePress(self.view, Qt.MouseButton.LeftButton, pos=start)
        self.assertTrue(self.view.is_dragging)
        QTest.mouseRelease(self.view, Qt.MouseButton.LeftButton, pos=start)
        self.assertFalse(self.view.is_dragging)

    def test_new_content_replaces_ratio_and_automatic_box(self) -> None:
        new_box = CropBox(100, 100, 500, 700)

        self.view.set_content(
            self.image,
            new_box,
            2 / 3,
            target_size=TargetSize(2, 3),
        )

        self.assertEqual(self.view.crop_box, new_box)
        self.assertAlmostEqual(
            self.view.crop_box.width / self.view.crop_box.height,
            2 / 3,
        )
        self.assertFalse(self.view.pixmap().isNull())

    def test_scaled_edge_crop_is_accepted_by_set_content(self) -> None:
        image = Image.new("RGB", (792, 1109), (80, 100, 120))
        center = Point(image.width / 2, image.height / 2)
        face = FaceGeometry(
            bbox_width=600.0,
            chin=Point(center.x, center.y + 300.0),
            forehead=Point(center.x, center.y - 300.0),
            eyes_center=center,
            roll_degrees=0.0,
            face_height=600.0,
            head_pose=HeadPose(0.0, 0.0, 0.0, 0.0),
            midline_x=center.x,
        )
        target = TargetSize(11.0, 10.0)
        box = calculate_crop_box(
            face,
            image.width,
            image.height,
            target,
        ).box

        self.view.set_content(
            image,
            box,
            target.aspect_ratio,
            target_size=target,
        )

        self.assertIsNotNone(self.view.crop_pixel_size)

    def test_crop_overlay_uses_dark_mask_and_white_corner_marks(self) -> None:
        rendered = self.view.grab().toImage()
        ratio = rendered.devicePixelRatio()

        def sample(point):
            # Widget coordinates are logical pixels; grab() uses device pixels.
            return rendered.pixelColor(
                round(point.x() * ratio), round(point.y() * ratio)
            )

        outside = sample(self.image_point(100, 100))
        inside = sample(self.image_point(400, 480))
        corner = self.image_point(200, 200)
        corner_mark = sample(corner)
        diagonal_inside = sample(corner + QPoint(3, 3))

        self.assertAlmostEqual(CropView.MASK_OPACITY, 0.55)
        self.assertAlmostEqual(CropView.FRAME_OPACITY, 0.70)
        self.assertEqual(CropView.CORNER_MARK_LENGTH, 18.0)
        self.assertEqual(CropView.CORNER_MARK_WIDTH, 2.5)
        for actual, expected in zip(outside.getRgb()[:3], (36, 45, 54)):
            self.assertAlmostEqual(actual, expected, delta=2)
        self.assertEqual(inside.getRgb()[:3], (80, 100, 120))
        self.assertGreater(min(corner_mark.getRgb()[:3]), 230)
        self.assertEqual(diagonal_inside.getRgb()[:3], (80, 100, 120))

    def test_empty_state_exposes_title_and_helper_text(self) -> None:
        self.assertEqual(CropView.EMPTY_TITLE, "拖入照片")
        self.assertEqual(
            CropView.EMPTY_HELPER,
            "或点击选择 JPG / PNG / WEBP 等",
        )

    def test_empty_state_emits_activation_on_left_click(self) -> None:
        self.view.clear_image()
        activated = QSignalSpy(self.view.emptyStateActivated)

        QTest.mouseClick(
            self.view,
            Qt.MouseButton.LeftButton,
            pos=self.view.rect().center(),
        )

        self.assertEqual(activated.count(), 1)

    def test_empty_state_emits_activation_on_enter(self) -> None:
        self.view.clear_image()
        activated = QSignalSpy(self.view.emptyStateActivated)

        QTest.keyClick(self.view, Qt.Key.Key_Return)

        self.assertEqual(activated.count(), 1)

    def test_loaded_image_click_does_not_activate_empty_state(self) -> None:
        activated = QSignalSpy(self.view.emptyStateActivated)

        QTest.mouseClick(
            self.view,
            Qt.MouseButton.LeftButton,
            pos=self.image_point(400, 480),
        )

        self.assertEqual(activated.count(), 0)

    def test_wheel_scales_from_center_and_emits_both_discrete_signals(self) -> None:
        changed = QSignalSpy(self.view.cropBoxChanged)
        finished = QSignalSpy(self.view.interactionFinished)
        center_before = (
            (self.auto_box.left + self.auto_box.right) / 2,
            (self.auto_box.top + self.auto_box.bottom) / 2,
        )

        self.wheel(1)

        box = self.view.crop_box
        self.assertAlmostEqual(box.width, self.auto_box.width * 1.02)
        self.assertAlmostEqual(box.height, box.width / (5 / 7))
        self.assertAlmostEqual((box.left + box.right) / 2, center_before[0])
        self.assertAlmostEqual((box.top + box.bottom) / 2, center_before[1])
        self.assertEqual(changed.count(), 1)
        self.assertEqual(finished.count(), 1)

        self.view.set_content(
            self.image,
            self.auto_box,
            5 / 7,
            target_size=self.target,
        )
        self.wheel(1, Qt.KeyboardModifier.ShiftModifier)
        self.assertAlmostEqual(self.view.crop_box.width, self.auto_box.width * 1.005)

    def test_trackpad_pixel_scroll_streams_live_updates_and_finishes_once(self) -> None:
        changed = QSignalSpy(self.view.cropBoxChanged)
        finished = QSignalSpy(self.view.interactionFinished)
        position = QPointF(self.view.rect().center())
        global_pos = QPointF(self.view.mapToGlobal(position.toPoint()))

        for delta in (4, 6, 8):
            event = QWheelEvent(
                position,
                global_pos,
                QPoint(0, delta),
                QPoint(0, delta * 2),
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.ScrollUpdate,
                False,
            )
            self.app.sendEvent(self.view, event)
        self.app.processEvents()

        self.assertEqual(changed.count(), 3)
        self.assertEqual(finished.count(), 0)
        self.assertTrue(self.view.is_wheel_active)

        end_event = QWheelEvent(
            position,
            global_pos,
            QPoint(),
            QPoint(),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.ScrollEnd,
            False,
        )
        self.app.sendEvent(self.view, end_event)
        self.app.processEvents()

        self.assertFalse(self.view.is_wheel_active)
        self.assertEqual(finished.count(), 1)

    def test_arrow_keys_move_in_image_pixels_and_emit_both_signals(self) -> None:
        changed = QSignalSpy(self.view.cropBoxChanged)
        finished = QSignalSpy(self.view.interactionFinished)

        QTest.keyClick(self.view, Qt.Key.Key_Left)
        QTest.keyClick(
            self.view,
            Qt.Key.Key_Down,
            Qt.KeyboardModifier.ShiftModifier,
        )
        self.app.processEvents()

        self.assertEqual(self.view.crop_box, CropBox(199, 210, 599, 770))
        self.assertEqual(changed.count(), 2)
        self.assertEqual(finished.count(), 2)

    def test_crop_size_text_matches_shared_integer_bounds_and_warns_below_300dpi(self) -> None:
        bounds = integer_crop_bounds(
            self.auto_box,
            self.image.width,
            self.image.height,
            5 / 7,
        )

        self.assertEqual(
            self.view.crop_pixel_size,
            (bounds[2] - bounds[0], bounds[3] - bounds[1]),
        )
        self.assertEqual(self.view.crop_size_text, "400 × 560")
        self.assertFalse(self.view.crop_size_is_insufficient)

        small_box = CropBox(200, 200, 400, 480)
        self.view.set_content(
            self.image,
            small_box,
            5 / 7,
            target_size=self.target,
        )
        self.assertEqual(self.view.crop_size_text, "200 × 280")
        self.assertTrue(self.view.crop_size_is_insufficient)

    def test_seeded_mixed_interactions_preserve_ratio_for_every_emitted_box(self) -> None:
        generator = random.Random(20260806)
        emitted: list[CropBox] = []
        self.view.cropBoxChanged.connect(emitted.append)
        self.view.interactionFinished.connect(emitted.append)
        corners = ("top_left", "top_right", "bottom_right", "bottom_left")
        keys = (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down)

        for _ in range(50):
            self.view.set_content(
                self.image,
                self.auto_box,
                5 / 7,
                target_size=self.target,
            )
            emitted.clear()
            for corner in corners:
                start = self.view._handle_points()[corner].toPoint()
                end = start + QPoint(
                    generator.randint(-12, 12),
                    generator.randint(-12, 12),
                )
                self.drag(start, end)
            crop_rect = self.view._crop_rect_widget()
            offset = QPoint(generator.randint(-8, 8), generator.randint(-8, 8))
            self.drag(crop_rect.center().toPoint(), crop_rect.center().toPoint() + offset)
            self.wheel(generator.choice((-1, 1)))
            self.wheel(
                generator.choice((-1, 1)),
                Qt.KeyboardModifier.ShiftModifier,
            )
            QTest.keyClick(self.view, generator.choice(keys))
            QTest.keyClick(
                self.view,
                generator.choice(keys),
                Qt.KeyboardModifier.ShiftModifier,
            )
            self.app.processEvents()

            self.assertGreater(len(emitted), 0)
            for box in emitted:
                self.assertLess(abs(box.width / box.height - 5 / 7), 1e-6)
                self.assertGreaterEqual(box.left, 0.0)
                self.assertGreaterEqual(box.top, 0.0)
                self.assertLessEqual(box.right, self.image.width)
                self.assertLessEqual(box.bottom, self.image.height)


if __name__ == "__main__":
    unittest.main()
