import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QButtonGroup, QHBoxLayout, QRadioButton

from ui.liquid_glass import (
    LANDING_SQUASH,
    LIFT_DURATION_MS,
    LIGHT_ANGLE_DEG,
    SLIDE_DURATION_MS,
    TRAVEL_STRETCH,
    LiquidGlassSegmentedControl,
    _rim_intensity,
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

    def settle(self) -> None:
        QTest.qWait(SLIDE_DURATION_MS + 120)

    def test_thumb_rests_under_the_checked_segment(self) -> None:
        self.assertEqual(self.control.thumb_position, 0.0)
        self.assertAlmostEqual(self.control.coverage(self.buttons[0]), 1.0)
        self.assertEqual(self.control.coverage(self.buttons[1]), 0.0)

    def test_checking_a_segment_slides_the_thumb_there(self) -> None:
        self.buttons[2].click()
        QTest.qWait(SLIDE_DURATION_MS // 3)
        self.assertGreater(self.control.thumb_position, 0.0)
        self.assertLess(self.control.thumb_position, 2.0)

        self.settle()
        self.assertEqual(self.control.thumb_position, 2.0)
        self.assertAlmostEqual(self.control.coverage(self.buttons[2]), 1.0)

    def test_thumb_is_flat_at_rest_and_glass_only_while_interacting(self) -> None:
        self.assertEqual(self.control.glassiness, 0.0)

        self.buttons[2].click()
        QTest.qWait(SLIDE_DURATION_MS // 2)
        self.assertGreater(self.control.glassiness, 0.5)
        self.settle()
        self.assertEqual(self.control.glassiness, 0.0)

        center = self.buttons[2].rect().center()
        QTest.mousePress(self.buttons[2], Qt.MouseButton.LeftButton, pos=center)
        QTest.qWait(LIFT_DURATION_MS + 80)
        self.assertAlmostEqual(self.control.glassiness, 1.0)
        QTest.mouseRelease(self.buttons[2], Qt.MouseButton.LeftButton, pos=center)
        QTest.qWait(LIFT_DURATION_MS + 80)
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
