import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QButtonGroup, QHBoxLayout, QRadioButton

import numpy as np

from ui.liquid_glass import (
    LANDING_SQUASH,
    LIGHT_ANGLE_DEG,
    TRAVEL_STRETCH,
    LiquidGlassSegmentedControl,
    _rim_intensity,
    lens_maps,
    _travel_stretch,
)


class LiquidGlassSegmentedControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.control = LiquidGlassSegmentedControl()
        layout = QHBoxLayout(self.control)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(0)
        self.group = QButtonGroup(self.control)
        self.buttons = [QRadioButton(text) for text in ("竖版", "横版", "方形")]
        for button in self.buttons:
            # Test the explicit 60x30 widget geometry, without QMacStyle's
            # invisible native-radio layout margins compressing the fixture.
            button.setAttribute(Qt.WidgetAttribute.WA_LayoutUsesWidgetRect)
            button.setFixedSize(60, 30)
            self.group.addButton(button)
            layout.addWidget(button)
        self.buttons[0].setChecked(True)
        self.control.set_buttons(self.buttons)
        self.control.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        self.control.close()
        self.control.deleteLater()
        self.app.processEvents()

    def wait_until(self, condition) -> None:
        deadline = time.monotonic() + 5
        while not condition():
            if time.monotonic() >= deadline:
                self.fail("Timed out waiting for the glass animation state")
            QTest.qWait(10)

    def settle(self) -> None:
        self.wait_until(lambda: not self.control._physics_timer.isActive())

    def test_thumb_rests_under_the_checked_segment(self) -> None:
        self.assertEqual(self.control.thumb_position, 0.0)
        self.assertAlmostEqual(self.control.coverage(self.buttons[0]), 1.0)
        self.assertEqual(self.control.coverage(self.buttons[1]), 0.0)

    def test_checking_a_segment_slides_the_thumb_there(self) -> None:
        self.buttons[2].click()
        self.wait_until(lambda: self.control.thumb_position > 0.0)
        self.assertGreater(self.control.thumb_position, 0.0)
        self.assertLess(self.control.thumb_position, 2.0)

        self.settle()
        self.assertEqual(self.control.thumb_position, 2.0)
        self.assertAlmostEqual(self.control.coverage(self.buttons[2]), 1.0)

    def test_thumb_is_flat_at_rest_and_glass_only_while_interacting(self) -> None:
        self.assertEqual(self.control.glassiness, 0.0)

        self.buttons[2].click()
        self.wait_until(lambda: self.control.thumb_position > 0.0)
        self.assertGreater(self.control.glassiness, 0.5)
        self.settle()
        self.assertEqual(self.control.glassiness, 0.0)

        center = self.buttons[2].rect().center()
        QTest.mousePress(self.buttons[2], Qt.MouseButton.LeftButton, pos=center)
        self.wait_until(lambda: self.control.glassiness == 1.0)
        self.assertAlmostEqual(self.control.glassiness, 1.0)
        QTest.mouseRelease(self.buttons[2], Qt.MouseButton.LeftButton, pos=center)
        self.settle()
        self.assertAlmostEqual(self.control.glassiness, 0.0)

    def test_rim_light_peaks_on_edges_facing_toward_and_away_from_light(
        self,
    ) -> None:
        toward = _rim_intensity(LIGHT_ANGLE_DEG)
        away = _rim_intensity(LIGHT_ANGLE_DEG + 180)
        across = _rim_intensity(LIGHT_ANGLE_DEG + 90)
        top_edge = _rim_intensity(90)

        self.assertAlmostEqual(toward, 1.0)
        self.assertAlmostEqual(away, 1.0)
        self.assertAlmostEqual(across, 0.0)
        self.assertLess(top_edge, 0.5)

    def test_the_glass_overlay_never_takes_the_mouse(self) -> None:
        for button in self.buttons:
            with self.subTest(button=button.text()):
                center = button.geometry().center()
                self.assertIs(self.control.childAt(center), button)

    def test_held_glass_redraws_the_labels_through_the_lens(self) -> None:
        center = self.buttons[0].rect().center()
        QTest.mousePress(self.buttons[0], Qt.MouseButton.LeftButton, pos=center)
        self.wait_until(lambda: self.control.glassiness == 1.0)

        lens = self.control._lens
        image = lens._lensed_content(self.control.thumb_rect(), 1.0)
        ratio = lens.devicePixelRatioF()
        self.assertEqual(
            image.width(), round(self.control.thumb_rect().width() * ratio)
        )
        self.assertFalse(self.control.grab().isNull())
        QTest.mouseRelease(self.buttons[0], Qt.MouseButton.LeftButton, pos=center)

    def drag(self, start_button, end_x: int) -> None:
        start = start_button.rect().center()
        QTest.mousePress(start_button, Qt.MouseButton.LeftButton, pos=start)
        end = start_button.mapFrom(
            self.control, QPoint(end_x, self.control.height() // 2)
        )
        QTest.mouseMove(start_button, end)
        self.app.processEvents()
        QTest.mouseRelease(start_button, Qt.MouseButton.LeftButton, pos=end)
        self.app.processEvents()

    def test_dragging_the_thumb_selects_the_segment_it_is_dropped_on(self) -> None:
        third_center = self.buttons[2].geometry().center().x()
        self.drag(self.buttons[0], third_center - 4)

        self.assertTrue(self.buttons[2].isChecked())
        self.assertFalse(self.buttons[0].isDown())
        self.settle()
        self.assertEqual(self.control.thumb_position, 2.0)

    def test_a_short_drag_snaps_back_without_changing_the_selection(self) -> None:
        first_center = self.buttons[0].geometry().center().x()
        self.drag(self.buttons[0], first_center + 20)

        self.assertTrue(self.buttons[0].isChecked())
        self.settle()
        self.assertEqual(self.control.thumb_position, 0.0)

    def test_disabled_control_ignores_drags(self) -> None:
        self.control.setEnabled(False)
        self.drag(self.buttons[0], self.buttons[2].geometry().center().x())

        self.assertTrue(self.buttons[0].isChecked())
        self.assertEqual(self.control.thumb_position, 0.0)

    def test_segments_take_focus_from_the_keyboard_only(self) -> None:
        for button in self.buttons:
            with self.subTest(button=button.text()):
                self.assertFalse(button.focusPolicy() & Qt.FocusPolicy.ClickFocus)
        # Qt keeps only the checked radio of an exclusive group in the tab
        # chain; arrow keys move between the rest, as native groups do.
        self.assertTrue(self.buttons[0].focusPolicy() & Qt.FocusPolicy.TabFocus)

    def test_travel_stretches_mid_flight_and_squashes_on_landing(self) -> None:
        self.assertEqual(_travel_stretch(0.0), 0.0)
        self.assertAlmostEqual(_travel_stretch(0.35), TRAVEL_STRETCH)
        self.assertAlmostEqual(_travel_stretch(0.85), -LANDING_SQUASH)
        self.assertAlmostEqual(_travel_stretch(1.0), 0.0)


if __name__ == "__main__":
    unittest.main()


class LensMapTests(unittest.TestCase):
    def test_unit_zoom_leaves_every_pixel_in_place(self) -> None:
        map_x, map_y = lens_maps(60, 30, 1.0, 9.0)
        xs, ys = np.meshgrid(np.arange(60), np.arange(30))
        np.testing.assert_allclose(map_x, xs, atol=1e-4)
        np.testing.assert_allclose(map_y, ys, atol=1e-4)

    def test_interior_is_magnified_and_the_rim_stays_put(self) -> None:
        map_x, map_y = lens_maps(60, 30, 1.25, 9.0)

        # 10 px right of centre in the interior samples from 10 / 1.25 px.
        self.assertAlmostEqual(float(map_x[15, 40]) + 0.5 - 30.0, 10.5 / 1.25, 4)
        # The outermost pixels sample (almost) themselves, so the lensed image
        # meets what surrounds the glass without a seam.  Their centres sit
        # half a pixel inside the rim, hence a sliver of zoom, not zero.
        self.assertAlmostEqual(float(map_x[15, 0]), 0.0, delta=0.1)
        self.assertAlmostEqual(float(map_y[0, 30]), 0.0, delta=0.1)
