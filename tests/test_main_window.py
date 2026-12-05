from ctypes import c_bool, c_double, c_float, c_long, c_ulong, c_void_p
import os
import re
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import call, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Widget sizes are derived from font metrics, so pixel-exact assertions only
# hold where the Chinese UI fonts are installed.  CI runners lack them and
# report sizes that differ by a few pixels, so those checks run locally only.
FONT_SENSITIVE = unittest.skipIf(
    os.environ.get("CI") == "true",
    "pixel-exact widget sizes depend on locally installed Chinese fonts",
)

from PIL import Image
from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, QSettings, QSize, Qt, QUrl
from PySide6.QtGui import (
    QAccessible,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDropEvent,
    QKeySequence,
)
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QGraphicsDropShadowEffect,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QStyle,
    QStyleOptionButton,
    QToolButton,
    QDialog,
)

from core.crop import (
    CropBox,
    FaceGeometry,
    HeadPose,
    Point,
    TargetSize,
    calculate_crop_box,
)
from core.color import to_srgb
from core.detect import FaceDetectionResult
from core.layout import (
    CUSTOM_SIZE_MAX_MM,
    CUSTOM_SIZE_MIN_MM,
    compose_sheet,
    solve_layout,
)
from core.metrics import POSE_WARNING_THRESHOLD_DEGREES
from core.units import px_to_mm
from ui.macos_titlebar import MACOS_HEADER_HEIGHT, MACOS_TRAFFIC_LIGHT_INSET
from ui.macos_titlebar import _msg, _NSPoint, _objc
from ui.main_window import (
    APP_NAME,
    SegmentRadioButton,
    StudioEmblem,
    CUSTOM_SIZE_ENTRY_MAX,
    DEFAULT_SPACING_MM,
    CUSTOM_PIXEL_SPEC_LABEL,
    CUSTOM_SIZE_PLACEHOLDER,
    CUSTOM_SPEC_LABEL,
    IMAGE_FILE_FILTER,
    JPEG_FILE_FILTER,
    PDF_FILE_FILTER,
    PNG_FILE_FILTER,
    SUPPORTED_IMAGE_SUFFIXES,
    MainWindow,
)
from ui.printing import PrintOutcome, no_printer_message
from ui.export_dialog import AdvancedExportDialog, AdvancedExportOptions


class MainWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.temp_dir = TemporaryDirectory()
        self.image_path = Path(self.temp_dir.name) / "portrait.jpg"
        Image.new("RGB", (1000, 1200), (80, 100, 120)).save(self.image_path)
        self.face = FaceGeometry(
            bbox_width=400.0,
            chin=Point(500.0, 700.0),
            forehead=Point(500.0, 300.0),
            eyes_center=Point(500.0, 500.0),
            roll_degrees=0.0,
            face_height=400.0,
            head_pose=HeadPose(0.0, 0.0, 0.0, 0.0),
            midline_x=500.0,
        )
        self.detection = FaceDetectionResult(self.face, 1)
        self.window = MainWindow(hide_on_close=False)
        self.window.show()
        # Cocoa activates shown windows asynchronously. Shortcuts and focus
        # assertions need the same active window a person would interact with.
        self.window.raise_()
        self.window.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(self.window))
        self.app.processEvents()

    def tearDown(self) -> None:
        self.window.close()
        # close() only clears the queue; a worker already running keeps going
        # after the test ends, and Qt pool threads are invisible to Python's
        # threading module, so a leak like that is undiagnosable from here.
        # Draining makes each test pay for its own background work.
        self.window._thread_pool.clear()
        self.assertTrue(
            self.window._thread_pool.waitForDone(30_000),
            "抠图 worker 未在超时内结束，会拖慢并饿死后续测试",
        )
        self.window.deleteLater()
        self.app.processEvents()
        self.temp_dir.cleanup()

    def load_portrait(self) -> bool:
        with patch("ui.main_window.detect_face", return_value=self.detection):
            return self.window.load_image(self.image_path)

    def select_custom_spec(self) -> None:
        self.window.spec_combo.setCurrentText(CUSTOM_SPEC_LABEL)
        self.app.processEvents()

    def select_custom_pixel_spec(self) -> None:
        self.window.spec_combo.setCurrentText(CUSTOM_PIXEL_SPEC_LABEL)
        self.app.processEvents()

    def commit_custom_size(self, spinbox, value: float) -> None:
        spinbox.setValue(value)
        spinbox.editingFinished.emit()
        self.app.processEvents()

    def wait_until(self, condition, timeout_ms: int = 3000) -> None:
        deadline = time.monotonic() + timeout_ms / 1000
        while not condition():
            if time.monotonic() >= deadline:
                self.fail("timed out waiting for UI condition")
            self.app.processEvents()
            QTest.qWait(10)

    def dispose_window(self, window: MainWindow) -> None:
        window._thread_pool.clear()
        self.assertTrue(
            window._thread_pool.waitForDone(30_000),
            "抠图 worker 未在超时内结束，会拖慢并饿死后续测试",
        )
        window.deleteLater()
        QApplication.sendPostedEvents(window, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_close_hides_window_and_ignores_event_when_enabled(self) -> None:
        class RecordingMainWindow(MainWindow):
            close_event_accepted: bool | None = None

            def closeEvent(self, event) -> None:
                super().closeEvent(event)
                self.close_event_accepted = event.isAccepted()

        window = RecordingMainWindow(hide_on_close=True)
        try:
            window.show()
            self.app.processEvents()

            self.assertFalse(window.close())
            self.app.processEvents()

            self.assertFalse(window.isVisible())
            self.assertFalse(window.close_event_accepted)
            self.assertEqual(window.windowTitle(), APP_NAME)
        finally:
            self.dispose_window(window)

    def test_close_releases_background_work_when_hiding_is_disabled(self) -> None:
        window = MainWindow(hide_on_close=False)
        try:
            window.show()
            self.app.processEvents()
            with patch.object(
                window,
                "_release_background_work",
                wraps=window._release_background_work,
            ) as release_background_work:
                self.assertTrue(window.close())
                self.app.processEvents()

            self.assertFalse(window.isVisible())
            release_background_work.assert_called_once_with()
        finally:
            self.dispose_window(window)

    def test_application_active_restores_only_a_hidden_window(self) -> None:
        window = MainWindow(hide_on_close=True)
        try:
            window.show()
            self.app.processEvents()
            window.hide()
            self.app.processEvents()

            with (
                patch.object(window, "raise_") as raise_window,
                patch.object(window, "activateWindow") as activate_window,
            ):
                self.app.applicationStateChanged.emit(
                    Qt.ApplicationState.ApplicationActive
                )
                self.app.processEvents()
                self.assertTrue(window.isVisible())
                raise_window.assert_called_once_with()
                activate_window.assert_called_once_with()

                self.app.applicationStateChanged.emit(
                    Qt.ApplicationState.ApplicationActive
                )
                self.app.processEvents()
                raise_window.assert_called_once_with()
                activate_window.assert_called_once_with()
        finally:
            self.dispose_window(window)

    def test_about_to_quit_releases_background_work(self) -> None:
        window = MainWindow(hide_on_close=True)
        try:
            with patch.object(window._thread_pool, "clear") as clear:
                self.app.aboutToQuit.emit()

            clear.assert_called_once_with()
        finally:
            self.dispose_window(window)

    @staticmethod
    def mime_with_urls(*urls: QUrl) -> QMimeData:
        mime = QMimeData()
        mime.setUrls(list(urls))
        return mime

    @classmethod
    def drag_enter_event(cls, *urls: QUrl) -> QDragEnterEvent:
        mime = cls.mime_with_urls(*urls)
        event = QDragEnterEvent(
            QPoint(12, 12),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        event._test_mime_data = mime
        return event

    @classmethod
    def drop_event(cls, *urls: QUrl) -> QDropEvent:
        mime = cls.mime_with_urls(*urls)
        event = QDropEvent(
            QPointF(12, 12),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        event._test_mime_data = mime
        return event

    def test_default_original_background_loads_all_three_previews(self) -> None:
        self.assertEqual(self.window.spec_combo.currentText(), "一寸")
        self.assertTrue(self.window.original_background_radio.isChecked())
        self.assertEqual(self.window.gap_spin.value(), 1.0)
        self.assertEqual(self.window.margin_spin.value(), 1.0)
        self.assertFalse(self.window.cut_lines_check.isChecked())

        with patch("ui.matting_worker.extract_foreground") as extract_foreground:
            self.assertTrue(self.load_portrait())

        self.assertFalse(self.window.original_preview.pixmap().isNull())
        self.assertFalse(self.window.crop_preview.pixmap().isNull())
        self.assertFalse(self.window.sheet_preview.pixmap().isNull())
        self.assertEqual(self.window.count_label.text(), "共 12 张")
        self.assertEqual(self.window.status_label.text(), "保持原底，未执行抠图")
        extract_foreground.assert_not_called()

    def test_importing_white_and_blue_images_auto_selects_cut_lines(self) -> None:
        with patch("ui.main_window.detect_face", return_value=self.detection):
            Image.new("RGB", (1000, 1200), "white").save(self.image_path)
            self.assertTrue(self.window.load_image(self.image_path))
            self.assertTrue(self.window.cut_lines_check.isChecked())

            Image.new("RGB", (1000, 1200), (67, 142, 219)).save(
                self.image_path
            )
            self.assertTrue(self.window.load_image(self.image_path))
            self.assertFalse(self.window.cut_lines_check.isChecked())

    def test_rotating_white_image_does_not_change_auto_cut_lines(self) -> None:
        Image.new("RGB", (1000, 1200), "white").save(self.image_path)
        with patch("ui.main_window.detect_face", return_value=self.detection):
            self.assertTrue(self.window.load_image(self.image_path))
            for _ in range(4):
                self.window._rotate_photo(1)
                self.assertTrue(self.window.cut_lines_check.isChecked())

    def test_background_changes_recalculate_unlocked_cut_lines(self) -> None:
        Image.new("RGB", (1000, 1200), (67, 142, 219)).save(self.image_path)
        self.assertTrue(self.load_portrait())

        with patch.object(self.window, "_apply_background_selection"):
            self.window.white_background_radio.setChecked(True)
            self.assertTrue(self.window.cut_lines_check.isChecked())

            self.window.blue_background_radio.setChecked(True)
            self.assertFalse(self.window.cut_lines_check.isChecked())

    def test_manual_cut_line_choice_locks_out_background_changes(self) -> None:
        Image.new("RGB", (1000, 1200), "white").save(self.image_path)
        self.assertTrue(self.load_portrait())
        self.window.cut_lines_check.click()
        self.assertFalse(self.window.cut_lines_check.isChecked())
        self.assertTrue(self.window._cut_lines_user_overridden)

        with patch.object(self.window, "_apply_background_selection"):
            self.window.blue_background_radio.setChecked(True)
            self.window.white_background_radio.setChecked(True)

        self.assertFalse(self.window.cut_lines_check.isChecked())

    def test_importing_new_image_unlocks_auto_cut_lines(self) -> None:
        Image.new("RGB", (1000, 1200), (67, 142, 219)).save(self.image_path)
        self.assertTrue(self.load_portrait())
        with patch.object(self.window, "_apply_background_selection"):
            self.window.white_background_radio.setChecked(True)
        self.assertTrue(self.window.cut_lines_check.isChecked())

        self.window.cut_lines_check.click()
        self.assertFalse(self.window.cut_lines_check.isChecked())
        self.assertTrue(self.window._cut_lines_user_overridden)

        Image.new("RGB", (1000, 1200), (67, 142, 219)).save(self.image_path)
        self.assertTrue(self.load_portrait())
        self.assertTrue(self.window.cut_lines_check.isChecked())
        self.assertFalse(self.window._cut_lines_user_overridden)

    def test_cut_lines_default_to_off_without_an_imported_image(self) -> None:
        self.assertIsNone(self.window.source_image)
        self.assertFalse(self.window.cut_lines_check.isChecked())

    def test_original_background_follows_imported_corner_sample(self) -> None:
        Image.new("RGB", (1000, 1200), (67, 142, 219)).save(self.image_path)
        self.assertTrue(self.load_portrait())
        self.assertFalse(self.window.cut_lines_check.isChecked())

        with patch.object(self.window, "_apply_background_selection"):
            self.window.white_background_radio.setChecked(True)
            self.assertTrue(self.window.cut_lines_check.isChecked())
            self.window.original_background_radio.setChecked(True)
            self.assertFalse(self.window.cut_lines_check.isChecked())

        Image.new("RGB", (1000, 1200), "white").save(self.image_path)
        self.assertTrue(self.load_portrait())
        self.assertTrue(self.window.cut_lines_check.isChecked())

    def test_image_suffixes_are_shared_with_the_file_dialog_filter(self) -> None:
        expected = (
            ".jpg",
            ".jpeg",
            ".png",
            ".webp",
            ".bmp",
            ".tif",
            ".tiff",
        )

        self.assertEqual(SUPPORTED_IMAGE_SUFFIXES, expected)
        self.assertEqual(
            IMAGE_FILE_FILTER,
            "照片 (*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff)",
        )

    def test_background_choices_remain_radio_buttons_with_segment_styles(self) -> None:
        self.assertIsInstance(self.window.background_group, QButtonGroup)
        self.assertTrue(self.window.background_group.exclusive())
        radios = (
            self.window.original_background_radio,
            self.window.white_background_radio,
            self.window.blue_background_radio,
            self.window.red_background_radio,
        )
        self.assertEqual(
            [radio.objectName() for radio in radios],
            ["backgroundOriginal", "backgroundWhite", "backgroundBlue", "backgroundRed"],
        )
        self.assertEqual(self.window.original_background_radio.text(), "原底")
        self.assertEqual(
            self.window.original_background_radio.accessibleName(),
            "保持原底",
        )
        for radio in radios:
            with self.subTest(radio=radio.objectName()):
                self.assertIsInstance(radio, QRadioButton)
                self.assertTrue(radio.property("segment"))

    @FONT_SENSITIVE
    def test_rotation_controls_are_accessible_segmented_pairs(self) -> None:
        left_button = getattr(self.window, "rotate_photo_left_button", None)
        right_button = getattr(self.window, "rotate_photo_right_button", None)
        portrait_radio = getattr(self.window, "portrait_crop_radio", None)
        landscape_radio = getattr(self.window, "landscape_crop_radio", None)

        self.assertIsNotNone(left_button)
        self.assertIsNotNone(right_button)
        self.assertIsInstance(self.window.crop_orientation_group, QButtonGroup)
        self.assertTrue(self.window.crop_orientation_group.exclusive())
        # Self-painting radios: they must keep the radio accessible role while
        # still centring their labels.  A checkable QPushButton centres too but
        # reports itself to screen readers as a check box.
        self.assertIsInstance(portrait_radio, SegmentRadioButton)
        self.assertIsInstance(landscape_radio, SegmentRadioButton)
        for radio in (portrait_radio, landscape_radio):
            with self.subTest(radio=radio.accessibleName()):
                interface = QAccessible.queryAccessibleInterface(radio)
                self.assertIsNotNone(interface)
                self.assertEqual(
                    interface.role(),
                    QAccessible.Role.RadioButton,
                )
        self.assertEqual(left_button.text(), "")
        self.assertEqual(right_button.text(), "")
        self.assertFalse(left_button.icon().isNull())
        self.assertFalse(right_button.icon().isNull())
        self.assertEqual(portrait_radio.text(), "竖版")
        self.assertEqual(landscape_radio.text(), "横版")
        self.assertEqual(left_button.accessibleName(), "向左旋转照片 90 度")
        self.assertEqual(right_button.accessibleName(), "向右旋转照片 90 度")
        self.assertEqual(portrait_radio.accessibleName(), "竖版裁剪框")
        self.assertEqual(landscape_radio.accessibleName(), "横版裁剪框")
        self.assertIn("裁剪框方向不变", left_button.toolTip())
        self.assertIn("裁剪框方向不变", right_button.toolTip())
        self.assertIn("照片方向不变", portrait_radio.toolTip())
        self.assertIn("不改变 6 寸相纸排版", landscape_radio.toolTip())
        self.assertTrue(
            self.window.photo_rotation_control.property("segmentedControl")
        )
        self.assertTrue(
            self.window.crop_orientation_control.property("segmentedControl")
        )
        self.assertTrue(
            self.window.photo_rotation_divider.property("segmentDivider")
        )
        self.assertTrue(
            self.window.crop_orientation_divider.property("segmentDivider")
        )
        self.assertEqual(self.window.photo_rotation_control.layout().spacing(), 0)
        self.assertEqual(self.window.crop_orientation_control.layout().spacing(), 0)
        self.assertTrue(portrait_radio.isChecked())
        self.assertFalse(landscape_radio.isChecked())
        for radio in (portrait_radio, landscape_radio):
            with self.subTest(label=radio.text()):
                self.assertGreaterEqual(
                    radio.width(),
                    radio.sizeHint().width(),
                    "横竖版按钮必须完整容纳文字和内边距",
                )
        self.assertGreaterEqual(
            self.window.reset_crop_button.width(),
            self.window.reset_crop_button.sizeHint().width(),
            "重置按钮必须完整容纳文字和内边距",
        )
        for control in (
            left_button,
            right_button,
            portrait_radio,
            landscape_radio,
        ):
            with self.subTest(control=control.accessibleName()):
                self.assertTrue(control.property("segmentItem"))
                self.assertFalse(control.isEnabled())

    def test_clear_photo_button_is_isolated_destructive_quiet_action(self) -> None:
        button = self.window.clear_photo_button

        self.assertIsNot(button.parentWidget(), self.window.canvas_toolbar)
        self.assertGreater(
            button.mapTo(self.window.original_card, QPoint()).x(),
            self.window.canvas_toolbar.mapTo(self.window.original_card, QPoint()).x()
            + self.window.canvas_toolbar.width(),
        )
        self.assertEqual(button.text(), "")
        self.assertEqual(button.property("variant"), "quiet")
        self.assertTrue(button.property("danger"))
        self.assertFalse(button.icon().isNull())
        self.assertEqual(button.width(), button.height())
        self.assertEqual(button.accessibleName(), "清除照片")
        self.assertEqual(button.toolTip(), "清除当前照片，回到初始状态")

    def test_clear_photo_button_tracks_photo_and_clears_derived_state(self) -> None:
        self.assertFalse(self.window.clear_photo_button.isEnabled())
        self.assertTrue(self.load_portrait())
        self.assertTrue(self.window.clear_photo_button.isEnabled())

        with patch("ui.main_window.detect_face", return_value=self.detection):
            self.window.rotate_photo_right_button.click()
        self.window.landscape_crop_radio.click()
        self.app.processEvents()
        self.assertEqual(self.window._photo_rotation_quarters, 1)
        self.assertTrue(self.window.landscape_crop_radio.isChecked())

        self.window.clear_photo_button.click()
        self.app.processEvents()

        self.assertFalse(self.window.clear_photo_button.isEnabled())
        self.assertIsNone(self.window.source_image)
        self.assertIsNone(self.window._original_source_image)
        self.assertTrue(self.window.crop_view.pixmap().isNull())
        self.assertIsNone(self.window.crop_view.crop_box)
        self.assertTrue(self.window.crop_preview.pixmap().isNull())
        self.assertTrue(self.window.sheet_preview.pixmap().isNull())
        self.assertFalse(self.window.cut_lines_check.isChecked())
        self.assertEqual(self.window._photo_rotation_quarters, 0)
        self.assertTrue(self.window.portrait_crop_radio.isChecked())
        self.assertEqual(self.window.status_label.text(), "已清除照片")

    def test_clear_photo_preserves_spec_and_background_preferences(self) -> None:
        self.assertTrue(self.load_portrait())
        self.window.spec_combo.setCurrentText("三寸")
        with patch.object(self.window, "_apply_background_selection"):
            self.window.blue_background_radio.setChecked(True)
        self.app.processEvents()

        self.window.clear_photo_button.click()
        self.app.processEvents()

        self.assertEqual(self.window.spec_combo.currentText(), "三寸")
        self.assertTrue(self.window.blue_background_radio.isChecked())

    def test_clear_and_failed_load_share_the_same_empty_photo_state(self) -> None:
        def empty_photo_state() -> dict[str, object]:
            return {
                "original_source_image": self.window._original_source_image,
                "original_backdrop_is_white": (
                    self.window._original_backdrop_is_white
                ),
                "cut_lines_user_overridden": (
                    self.window._cut_lines_user_overridden
                ),
                "applying_auto_cut_lines": self.window._applying_auto_cut_lines,
                "source_image": self.window.source_image,
                "cut_lines_checked": self.window.cut_lines_check.isChecked(),
                "face_detection": self.window._face_detection,
                "photo_rotation_quarters": self.window._photo_rotation_quarters,
                "crop_orientation_landscape": (
                    self.window._crop_orientation_landscape
                ),
                "portrait_checked": self.window.portrait_crop_radio.isChecked(),
                "face": self.window.face,
                "face_count": self.window.face_count,
                "input_warnings": tuple(self.window._input_warnings),
                "crop_view_empty": self.window.crop_view.pixmap().isNull(),
                "crop_box": self.window.crop_view.crop_box,
                "rotation_enabled": (
                    self.window.rotate_photo_left_button.isEnabled(),
                    self.window.rotate_photo_right_button.isEnabled(),
                ),
                "orientation_enabled": (
                    self.window.portrait_crop_radio.isEnabled(),
                    self.window.landscape_crop_radio.isEnabled(),
                ),
                "reset_enabled": self.window.reset_crop_button.isEnabled(),
                "clear_enabled": self.window.clear_photo_button.isEnabled(),
                "cropped_original": self.window.cropped_original,
                "finished_photo": self.window.finished_photo,
                "sheet_image": self.window.sheet_image,
                "sheet_layout": self.window.sheet_layout,
                "crop_preview_empty": self.window.crop_preview.pixmap().isNull(),
                "sheet_preview_empty": self.window.sheet_preview.pixmap().isNull(),
                "progress_visible": self.window.progress_bar.isVisible(),
            }

        self.assertTrue(self.load_portrait())
        self.window.clear_photo_button.click()
        self.app.processEvents()
        cleared_state = empty_photo_state()

        bad_path = Path(self.temp_dir.name) / "broken-for-equivalence.jpg"
        bad_path.write_text("not an image", encoding="utf-8")
        self.assertFalse(self.window.load_image(bad_path))
        failed_state = empty_photo_state()

        self.assertEqual(failed_state, cleared_state)
        self.assertIn("无法读取照片", self.window.status_label.text())

    def test_clear_then_reimport_restores_automatic_cut_lines(self) -> None:
        white_path = Path(self.temp_dir.name) / "white-portrait.jpg"
        Image.new("RGB", (1000, 1200), (255, 255, 255)).save(white_path)

        with patch("ui.main_window.detect_face", return_value=self.detection):
            self.assertTrue(self.window.load_image(white_path))
        self.assertTrue(self.window.cut_lines_check.isChecked())

        self.window.clear_photo_button.click()
        self.app.processEvents()
        self.assertFalse(self.window.cut_lines_check.isChecked())

        with patch("ui.main_window.detect_face", return_value=self.detection):
            self.assertTrue(self.window.load_image(white_path))
        self.assertTrue(self.window.cut_lines_check.isChecked())
        self.assertIsNotNone(self.window.crop_view.crop_box)
        self.assertFalse(self.window.crop_preview.pixmap().isNull())
        self.assertFalse(self.window.sheet_preview.pixmap().isNull())

    def test_colored_background_segments_show_labeled_swatches(self) -> None:
        colored_radios = (
            (self.window.white_background_radio, "白", "白底", "#FFFFFF"),
            (self.window.blue_background_radio, "蓝", "蓝底", "#438EDB"),
            (self.window.red_background_radio, "红", "红底", "#FF0000"),
        )

        self.assertIsInstance(self.window.original_background_radio, SegmentRadioButton)
        self.assertIsNone(self.window.original_background_radio.swatch_color)
        for radio, label, accessible_name, hex_color in colored_radios:
            with self.subTest(radio=radio.objectName()):
                self.assertIsInstance(radio, SegmentRadioButton)
                self.assertEqual(radio.text(), label)
                self.assertEqual(radio.accessibleName(), accessible_name)
                self.assertIsNotNone(radio.swatch_color)
                self.assertEqual(radio.swatch_color.name().upper(), hex_color)
                interface = QAccessible.queryAccessibleInterface(radio)
                self.assertIsNotNone(interface)
                self.assertEqual(
                    interface.role(),
                    QAccessible.Role.RadioButton,
                )

    def test_drag_enter_only_accepts_supported_local_files(self) -> None:
        valid = self.drag_enter_event(QUrl.fromLocalFile(str(self.image_path)))
        self.window.dragEnterEvent(valid)
        self.assertTrue(valid.isAccepted())

        invalid_urls = (
            QUrl.fromLocalFile(str(Path(self.temp_dir.name))),
            QUrl.fromLocalFile(str(Path(self.temp_dir.name) / "notes.txt")),
            QUrl("https://example.com/portrait.jpg"),
        )
        for url in invalid_urls:
            with self.subTest(url=url.toString()):
                event = self.drag_enter_event(url)
                self.window.dragEnterEvent(event)
                self.assertFalse(event.isAccepted())

    def test_valid_drag_highlight_clears_on_leave(self) -> None:
        shell = getattr(self.window, "app_shell", None)
        self.assertIsNotNone(shell)
        event = self.drag_enter_event(QUrl.fromLocalFile(str(self.image_path)))

        self.window.dragEnterEvent(event)
        self.assertTrue(shell.property("dragActive"))

        self.window.dragLeaveEvent(QDragLeaveEvent())
        self.assertFalse(shell.property("dragActive"))

    def test_drop_loads_only_the_first_local_image(self) -> None:
        second_path = Path(self.temp_dir.name) / "second.png"
        Image.new("RGB", (500, 700), (200, 30, 40)).save(second_path)
        event = self.drop_event(
            QUrl.fromLocalFile(str(self.image_path)),
            QUrl.fromLocalFile(str(second_path)),
        )

        with (
            patch("ui.main_window.detect_face", return_value=self.detection),
            patch.object(
                self.window,
                "load_image",
                wraps=self.window.load_image,
            ) as load_image,
        ):
            self.window.dropEvent(event)

        self.assertTrue(event.isAccepted())
        load_image.assert_called_once_with(self.image_path)
        self.assertEqual(self.window.source_image.size, (1000, 1200))

    def test_drop_ignores_invalid_first_item_and_accepts_uppercase_suffix(self) -> None:
        text_path = Path(self.temp_dir.name) / "notes.txt"
        text_path.write_text("not a photo", encoding="utf-8")
        invalid = self.drop_event(
            QUrl.fromLocalFile(str(text_path)),
            QUrl.fromLocalFile(str(self.image_path)),
        )

        with patch.object(self.window, "load_image") as load_image:
            self.window.dropEvent(invalid)

        self.assertFalse(invalid.isAccepted())
        load_image.assert_not_called()

        uppercase_path = Path(self.temp_dir.name) / "PORTRAIT.JPG"
        Image.new("RGB", (640, 800), (20, 100, 160)).save(uppercase_path)
        valid = self.drop_event(QUrl.fromLocalFile(str(uppercase_path)))
        with patch("ui.main_window.detect_face", return_value=self.detection):
            self.window.dropEvent(valid)

        self.assertTrue(valid.isAccepted())
        self.assertEqual(self.window.source_image.size, (640, 800))

    def test_spec_spacing_margin_and_cut_lines_refresh_layout_immediately(self) -> None:
        self.assertTrue(self.load_portrait())

        self.window.spec_combo.setCurrentText("英语四六级")
        self.app.processEvents()
        self.assertEqual(self.window.count_label.text(), "共 56 张")

        self.window.spec_combo.setCurrentText("一寸")
        self.window.gap_spin.setValue(5.0)
        self.app.processEvents()
        self.assertEqual(self.window.count_label.text(), "共 10 张")

        self.window.gap_spin.setValue(1.0)
        self.window.margin_spin.setValue(5.0)
        self.app.processEvents()
        self.assertEqual(self.window.count_label.text(), "共 10 张")

        previous_pixmap_key = self.window.sheet_preview.pixmap().cacheKey()
        self.window.cut_lines_check.setChecked(True)
        self.app.processEvents()
        self.assertNotEqual(
            self.window.sheet_preview.pixmap().cacheKey(),
            previous_pixmap_key,
        )

    def test_crop_box_resets_to_new_automatic_geometry_on_spec_change(self) -> None:
        self.assertFalse(self.window.reset_crop_button.isEnabled())
        self.assertTrue(self.load_portrait())
        self.assertTrue(self.window.reset_crop_button.isEnabled())
        original_auto = self.window.crop_view.crop_box

        crop_rect = self.window.crop_view._crop_rect_widget()
        start = crop_rect.center().toPoint()
        end = (crop_rect.center() + QPointF(12, 12)).toPoint()
        QTest.mousePress(
            self.window.crop_view,
            Qt.MouseButton.LeftButton,
            pos=start,
        )
        QTest.mouseMove(self.window.crop_view, end)
        QTest.mouseRelease(
            self.window.crop_view,
            Qt.MouseButton.LeftButton,
            pos=end,
        )
        self.app.processEvents()
        self.assertNotEqual(self.window.crop_view.crop_box, original_auto)

        with patch("ui.main_window.detect_face", return_value=self.detection):
            self.window.reset_crop_button.click()
            self.app.processEvents()
        self.assertEqual(self.window.crop_view.crop_box, original_auto)

        self.window.spec_combo.setCurrentText("英语四六级")
        self.app.processEvents()
        expected = calculate_crop_box(
            self.face,
            1000,
            1200,
            TargetSize(12, 16),
        ).box
        self.assertEqual(self.window.crop_view.crop_box, expected)
        self.assertAlmostEqual(
            self.window.crop_view.crop_box.width
            / self.window.crop_view.crop_box.height,
            12 / 16,
        )

    def test_custom_size_progressively_enables_crop_and_preserves_face(self) -> None:
        self.assertTrue(self.load_portrait())
        detected_face = self.window.face

        self.select_custom_spec()

        self.assertTrue(self.window.custom_size_row.isVisible())
        self.assertEqual(self.window.custom_width_spin.minimum(), 0.0)
        self.assertEqual(self.window.custom_width_spin.text(), "")
        self.assertEqual(
            self.window.custom_width_spin.lineEdit().placeholderText(),
            CUSTOM_SIZE_PLACEHOLDER,
        )
        self.assertIsNone(self.window.crop_view.crop_box)
        self.assertIs(self.window.face, detected_face)
        self.assertIsNone(self.window.cropped_original)
        self.assertIsNone(self.window.finished_photo)
        self.assertIsNone(self.window.sheet_image)
        self.assertFalse(self.window.export_button.isEnabled())
        self.assertFalse(self.window.print_button.isEnabled())

        self.commit_custom_size(self.window.custom_width_spin, 35)
        self.assertEqual(self.window._custom_width_mm, 35)
        self.assertIsNone(self.window._custom_height_mm)
        self.assertIsNone(self.window.crop_view.crop_box)
        self.assertIs(self.window.face, detected_face)

        self.commit_custom_size(self.window.custom_height_spin, 50)
        expected = calculate_crop_box(
            self.face,
            self.window.source_image.width,
            self.window.source_image.height,
            TargetSize(35, 50),
        ).box
        self.assertEqual(self.window.crop_view.crop_box, expected)
        self.assertIsNotNone(self.window.finished_photo)
        self.assertIsNotNone(self.window.sheet_image)
        self.assertTrue(self.window.export_button.isEnabled())
        self.assertTrue(self.window.print_button.isEnabled())

    def test_custom_size_commits_only_on_editing_finished_or_focus_loss(self) -> None:
        self.assertTrue(self.load_portrait())
        self.select_custom_spec()
        self.commit_custom_size(self.window.custom_width_spin, 35)
        self.commit_custom_size(self.window.custom_height_spin, 50)
        original_box = self.window.crop_view.crop_box

        self.window.custom_width_spin.setValue(40)
        self.app.processEvents()
        self.assertEqual(self.window._custom_width_mm, 35)
        self.assertEqual(self.window.crop_view.crop_box, original_box)

        self.window.custom_width_spin.editingFinished.emit()
        self.app.processEvents()
        committed_box = self.window.crop_view.crop_box
        self.assertEqual(self.window._custom_width_mm, 40)
        self.assertNotEqual(committed_box, original_box)

        self.window.custom_height_spin.setFocus()
        self.app.processEvents()
        self.window.custom_height_spin.setValue(60)
        self.assertEqual(self.window._custom_height_mm, 50)
        self.assertEqual(self.window.crop_view.crop_box, committed_box)
        self.window.custom_height_spin.clearFocus()
        self.app.processEvents()
        self.assertEqual(self.window._custom_height_mm, 60)
        self.assertNotEqual(self.window.crop_view.crop_box, committed_box)

    def test_invalid_custom_size_keeps_last_committed_crop_until_corrected(self) -> None:
        self.assertTrue(self.load_portrait())
        self.select_custom_spec()
        self.commit_custom_size(self.window.custom_width_spin, 35)
        self.commit_custom_size(self.window.custom_height_spin, 50)
        valid_box = self.window.crop_view.crop_box

        self.commit_custom_size(self.window.custom_width_spin, 5)
        self.assertEqual(self.window._custom_width_mm, 35)
        self.assertEqual(self.window.crop_view.crop_box, valid_box)
        self.assertTrue(self.window.custom_width_spin.property("invalid"))
        self.assertEqual(
            self.window.warning_label.text(),
            "宽度需在 10 - 152 mm 之间",
        )
        self.assertEqual(self.window.warning_label.property("severity"), "error")

        self.commit_custom_size(self.window.custom_width_spin, 150)
        self.assertEqual(self.window._custom_width_mm, 150)
        self.assertFalse(self.window.custom_width_spin.property("invalid"))
        self.assertEqual(self.window._custom_size_error, "")
        self.assertNotEqual(self.window.crop_view.crop_box, valid_box)

        self.commit_custom_size(self.window.custom_height_spin, 0)
        self.assertIsNone(self.window._custom_height_mm)
        self.assertFalse(self.window.custom_height_spin.property("invalid"))
        self.assertIsNone(self.window.crop_view.crop_box)
        self.assertIsNone(self.window.finished_photo)
        self.assertIsNone(self.window.sheet_image)

    def test_custom_size_warning_priority_separates_layout_from_validation(self) -> None:
        self.assertTrue(self.load_portrait())
        self.select_custom_spec()
        self.commit_custom_size(self.window.custom_width_spin, 100)
        self.commit_custom_size(self.window.custom_height_spin, 150)
        valid_box = self.window.crop_view.crop_box

        # Matting has nothing to do with the warning priority under test, and
        # the crop refreshes further down would each kick off a real ISNet run
        # on a red background.  Those outlive the test: on a slow CI box one
        # saturates the CPU for minutes and starves the next test's event loop.
        matting = patch.object(self.window, "_request_matting")
        matting.start()
        self.addCleanup(matting.stop)

        self.window.red_background_radio.setChecked(True)
        self.app.processEvents()
        self.window.margin_spin.setValue(20)
        self.app.processEvents()
        self.assertEqual(self.window.crop_view.crop_box, valid_box)
        self.assertIsNotNone(self.window.finished_photo)
        self.assertIsNone(self.window.sheet_image)
        self.assertEqual(
            self.window.warning_label.text(),
            "当前排版无法容纳此规格，请减小边距",
        )

        self.commit_custom_size(self.window.custom_width_spin, 5)
        self.assertEqual(
            self.window.warning_label.text(),
            "宽度需在 10 - 152 mm 之间",
        )
        self.commit_custom_size(self.window.custom_width_spin, 100)
        self.assertEqual(
            self.window.warning_label.text(),
            "当前排版无法容纳此规格，请减小边距",
        )

        self.window.margin_spin.setValue(1)
        self.app.processEvents()
        self.assertEqual(self.window.warning_label.text(), "")
        self.assertTrue(self.window.warning_label.isHidden())
        self.assertEqual(self.window.warning_label.property("severity"), "")

    def test_custom_size_preserves_values_and_disables_orientation_only_in_mode(
        self,
    ) -> None:
        self.assertTrue(self.load_portrait())
        self.window.landscape_crop_radio.click()
        self.select_custom_spec()
        self.commit_custom_size(self.window.custom_width_spin, 35)
        self.commit_custom_size(self.window.custom_height_spin, 50)

        self.assertFalse(self.window.crop_orientation_control.isEnabled())
        self.assertFalse(self.window.portrait_crop_radio.isEnabled())
        self.assertFalse(self.window.landscape_crop_radio.isEnabled())
        self.assertEqual(
            self.window.crop_orientation_control.toolTip(),
            "自定义尺寸请直接调整宽高",
        )
        self.window.gap_spin.setValue(4)
        self.window.margin_spin.setValue(3)
        self.window.gap_spin.reset_button.click()
        self.window.margin_spin.reset_button.click()
        self.app.processEvents()
        self.assertEqual(self.window._custom_width_mm, 35)
        self.assertEqual(self.window._custom_height_mm, 50)
        self.assertEqual(self.window.custom_width_spin.value(), 35)
        self.assertEqual(self.window.custom_height_spin.value(), 50)

        self.window.spec_combo.setCurrentText("一寸")
        self.app.processEvents()
        self.assertFalse(self.window.custom_size_row.isVisible())
        self.assertTrue(self.window.crop_orientation_control.isEnabled())
        self.assertTrue(self.window.landscape_crop_radio.isEnabled())
        self.assertTrue(self.window.landscape_crop_radio.isChecked())

    def test_custom_size_uses_dimensions_in_all_export_default_names(self) -> None:
        self.assertTrue(self.load_portrait())
        self.select_custom_spec()
        self.commit_custom_size(self.window.custom_width_spin, 35)
        self.commit_custom_size(self.window.custom_height_spin, 50)
        actions = (
            self.window.export_photo_jpeg_action,
            self.window.export_photo_png_action,
            self.window.export_photo_pdf_action,
            self.window.export_sheet_jpeg_action,
            self.window.export_sheet_png_action,
            self.window.export_sheet_pdf_action,
        )

        with patch(
            "ui.main_window.QFileDialog.getSaveFileName",
            return_value=("", ""),
        ) as save_dialog:
            for action in actions:
                action.trigger()

        self.assertEqual(
            [dialog_call.args[2] for dialog_call in save_dialog.call_args_list],
            [
                "35x50mm.jpg",
                "35x50mm.png",
                "35x50mm.pdf",
                "35x50mm_4R.jpg",
                "35x50mm_4R.png",
                "35x50mm_4R.pdf",
            ],
        )

    def test_imported_photo_is_converted_to_srgb(self) -> None:
        with patch("ui.main_window.to_srgb", wraps=to_srgb) as convert:
            self.assertTrue(self.load_portrait())

        convert.assert_called_once()
        self.assertEqual(self.window.source_image.mode, "RGB")
        self.assertNotIn("icc_profile", self.window.source_image.info)

    def test_custom_pixel_size_is_its_own_spec_option(self) -> None:
        combo = self.window.spec_combo
        self.assertEqual(
            [combo.itemText(index) for index in range(combo.count())][-2:],
            ["自定义尺寸", "自定义像素"],
        )

        self.select_custom_pixel_spec()
        self.assertTrue(self.window.custom_pixel_row.isVisible())
        self.assertFalse(self.window.custom_size_row.isVisible())
        self.assertEqual(self.window.custom_pixel_width_spin.decimals(), 0)
        self.assertEqual(self.window.custom_pixel_width_spin.text(), "")

        self.select_custom_spec()
        self.assertTrue(self.window.custom_size_row.isVisible())
        self.assertFalse(self.window.custom_pixel_row.isVisible())

        combo.setCurrentText("一寸")
        self.app.processEvents()
        self.assertFalse(self.window.custom_size_row.isVisible())
        self.assertFalse(self.window.custom_pixel_row.isVisible())

    def test_custom_pixel_size_crops_at_its_ratio_and_exports_exact_pixels(
        self,
    ) -> None:
        self.assertTrue(self.load_portrait())
        self.select_custom_pixel_spec()
        self.type_into(self.window.custom_pixel_width_spin, "480")
        self.assertIsNone(self.window.crop_view.crop_box)
        self.type_into(self.window.custom_pixel_height_spin, "640")

        self.assertEqual(self.window._custom_width_px, 480)
        self.assertEqual(self.window._custom_height_px, 640)
        box = self.window.crop_view.crop_box
        self.assertIsNotNone(box)
        self.assertAlmostEqual(box.width / box.height, 480 / 640)
        self.assertEqual(
            self.window.sheet_layout,
            solve_layout(px_to_mm(480), px_to_mm(640)),
        )
        self.assertFalse(self.window.crop_orientation_control.isEnabled())
        self.assertEqual(
            self.window.crop_orientation_control.toolTip(),
            "自定义像素请直接调整宽高",
        )

        for action, name in (
            (self.window.export_photo_jpeg_action, "photo.jpg"),
            (self.window.export_photo_png_action, "photo.png"),
        ):
            with self.subTest(name=name):
                destination = Path(self.temp_dir.name) / name
                with patch(
                    "ui.main_window.QFileDialog.getSaveFileName",
                    return_value=(str(destination), ""),
                ):
                    action.trigger()
                with Image.open(destination) as exported:
                    self.assertEqual(exported.size, (480, 640))

    def test_out_of_range_custom_pixel_size_is_reported_in_pixels(self) -> None:
        self.assertTrue(self.load_portrait())
        self.select_custom_pixel_spec()
        self.type_into(self.window.custom_pixel_width_spin, "480")
        self.type_into(self.window.custom_pixel_height_spin, "640")
        committed_box = self.window.crop_view.crop_box

        for typed in ("100", "2000"):
            with self.subTest(typed=typed):
                self.type_into(self.window.custom_pixel_width_spin, typed)
                self.assertEqual(self.window._custom_width_px, 480)
                self.assertTrue(
                    self.window.custom_pixel_width_spin.property("invalid")
                )
                self.assertEqual(
                    self.window.warning_label.text(),
                    "宽度需在 118 - 1795 px 之间",
                )
                self.assertEqual(
                    self.window.warning_label.property("severity"), "error"
                )
                self.assertEqual(self.window.crop_view.crop_box, committed_box)

        self.type_into(self.window.custom_pixel_width_spin, "1795")
        self.assertEqual(self.window._custom_width_px, 1795)
        self.assertFalse(
            self.window.custom_pixel_width_spin.property("invalid")
        )
        self.assertEqual(self.window._custom_pixel_size_error, "")

    def test_custom_pixel_and_millimetre_sizes_are_kept_apart(self) -> None:
        self.assertTrue(self.load_portrait())
        self.select_custom_spec()
        self.type_into(self.window.custom_width_spin, "35")
        self.type_into(self.window.custom_height_spin, "50")
        millimetre_box = self.window.crop_view.crop_box

        self.select_custom_pixel_spec()
        self.assertEqual(self.window.custom_pixel_width_spin.text(), "")
        self.assertIsNone(self.window.crop_view.crop_box)
        self.assertEqual(self.window.status_label.text(), "请填写自定义宽高")
        self.type_into(self.window.custom_pixel_width_spin, "100")
        self.assertIn("px", self.window.warning_label.text())

        self.select_custom_spec()
        self.assertEqual(self.window.warning_label.text(), "")
        self.assertEqual(self.window._custom_width_mm, 35)
        self.assertEqual(self.window.crop_view.crop_box, millimetre_box)

        self.select_custom_pixel_spec()
        self.assertIn("px", self.window.warning_label.text())

    def test_advanced_export_keeps_custom_pixels_exact(self) -> None:
        self.assertTrue(self.load_portrait())
        self.select_custom_pixel_spec()
        self.type_into(self.window.custom_pixel_width_spin, "480")
        self.type_into(self.window.custom_pixel_height_spin, "640")
        destination = Path(self.temp_dir.name) / "advanced.jpg"

        with (
            patch(
                "ui.main_window.AdvancedExportDialog",
                wraps=AdvancedExportDialog,
            ) as dialog_class,
            patch.object(
                AdvancedExportDialog,
                "exec",
                return_value=QDialog.DialogCode.Accepted,
            ),
            patch(
                "ui.main_window.QFileDialog.getSaveFileName",
                return_value=(str(destination), ""),
            ),
        ):
            self.window.advanced_export_action.trigger()

        self.assertEqual(
            dialog_class.call_args.kwargs["fixed_pixel_size"], (480, 640)
        )
        with Image.open(destination) as exported:
            self.assertEqual(exported.size, (480, 640))

    def test_advanced_export_writes_a_file_within_the_size_limit(self) -> None:
        # Noise keeps the photo far above the limit at the default quality.
        Image.effect_noise((1000, 1200), 10).convert("RGB").save(
            self.image_path, quality=95
        )
        self.assertTrue(self.load_portrait())
        self.select_custom_pixel_spec()
        self.type_into(self.window.custom_pixel_width_spin, "480")
        self.type_into(self.window.custom_pixel_height_spin, "640")
        destination = Path(self.temp_dir.name) / "limited.jpg"

        class LimitedExportDialog(AdvancedExportDialog):
            def exec(self) -> QDialog.DialogCode:
                self.size_limit_check.setChecked(True)
                self.size_limit_spin.setValue(40)
                self.accept()
                return QDialog.DialogCode(self.result())

        with (
            patch("ui.main_window.AdvancedExportDialog", LimitedExportDialog),
            patch(
                "ui.main_window.QFileDialog.getSaveFileName",
                return_value=(str(destination), ""),
            ),
        ):
            self.window.advanced_export_action.trigger()

        self.assertLessEqual(destination.stat().st_size, 40 * 1000)
        with Image.open(destination) as exported:
            self.assertEqual(exported.size, (480, 640))

    def test_custom_pixel_size_uses_pixels_in_all_export_default_names(
        self,
    ) -> None:
        self.assertTrue(self.load_portrait())
        self.select_custom_pixel_spec()
        self.type_into(self.window.custom_pixel_width_spin, "480")
        self.type_into(self.window.custom_pixel_height_spin, "640")
        actions = (
            self.window.export_photo_jpeg_action,
            self.window.export_photo_pdf_action,
            self.window.export_sheet_png_action,
        )

        with patch(
            "ui.main_window.QFileDialog.getSaveFileName",
            return_value=("", ""),
        ) as save_dialog:
            for action in actions:
                action.trigger()

        self.assertEqual(
            [dialog_call.args[2] for dialog_call in save_dialog.call_args_list],
            ["480x640px.jpg", "480x640px.pdf", "480x640px_4R.png"],
        )

    def click_size_field(self, spinbox) -> None:
        line_edit = spinbox.lineEdit()
        QTest.mouseClick(
            line_edit,
            Qt.MouseButton.LeftButton,
            pos=QPoint(line_edit.width() // 2, line_edit.height() // 2),
        )
        self.app.processEvents()

    def type_into(self, spinbox, text: str) -> None:
        """Arrive from elsewhere, click in, type, press Enter."""
        spinbox.clearFocus()
        self.app.processEvents()
        self.click_size_field(spinbox)
        QTest.keyClicks(spinbox, text)
        QTest.keyClick(spinbox, Qt.Key.Key_Return)
        self.app.processEvents()

    def test_startup_leaves_the_spacing_fields_unfocused(self) -> None:
        self.assertFalse(self.window.gap_spin.hasFocus())
        self.assertFalse(self.window.margin_spin.hasFocus())
        self.assertTrue(self.window.crop_view.hasFocus())

    def test_each_reset_knob_lives_in_its_field_and_resets_only_it(self) -> None:
        self.assertFalse(hasattr(self.window, "reset_spacing_button"))

        for spinbox, tooltip in (
            (self.window.gap_spin, "恢复默认间距"),
            (self.window.margin_spin, "恢复默认边距"),
        ):
            with self.subTest(field=spinbox.accessibleName()):
                knob = spinbox.reset_button
                self.assertIs(knob.parentWidget(), spinbox)
                self.assertFalse(knob.icon().isNull())
                self.assertEqual(knob.toolTip(), tooltip)
                self.assertTrue(knob.isHidden())
                # Centred vertically and clear of the step arrows.
                self.assertLessEqual(
                    abs((knob.y() + knob.height() / 2) - spinbox.height() / 2),
                    1,
                )
                self.assertLess(
                    knob.x() + knob.width(),
                    spinbox.width() - 20,
                )
                self.assertEqual(
                    knob.focusPolicy(),
                    Qt.FocusPolicy.NoFocus,
                )

        self.window.gap_spin.setValue(6.5)
        self.window.margin_spin.setValue(4.0)
        self.assertFalse(self.window.gap_spin.reset_button.isHidden())
        self.assertFalse(self.window.margin_spin.reset_button.isHidden())

        self.window.gap_spin.reset_button.click()
        self.assertEqual(self.window.gap_spin.value(), DEFAULT_SPACING_MM)
        self.assertTrue(self.window.gap_spin.reset_button.isHidden())
        self.assertEqual(self.window.margin_spin.value(), 4.0)

        self.window.margin_spin.reset_button.click()
        self.assertEqual(self.window.margin_spin.value(), DEFAULT_SPACING_MM)
        self.assertTrue(self.window.margin_spin.reset_button.isHidden())

    @FONT_SENSITIVE
    def test_orientation_segments_are_equal_width_with_centred_labels(self) -> None:
        self.assertTrue(self.load_portrait())
        control = self.window.crop_orientation_control
        portrait = self.window.portrait_crop_radio
        landscape = self.window.landscape_crop_radio
        self.app.processEvents()

        self.assertEqual(portrait.width(), landscape.width())

        # Scan the unchecked segment for label pixels: the checked one is a
        # solid accent block, which leaves no background to compare against.
        image = landscape.grab().toImage()
        background = image.pixelColor(1, image.height() // 2).getRgb()[:3]
        columns = [
            x
            for x in range(image.width())
            if any(
                sum(
                    abs(a - b)
                    for a, b in zip(
                        image.pixelColor(x, y).getRgb()[:3], background
                    )
                )
                > 90
                for y in range(image.height())
            )
        ]
        self.assertTrue(columns)
        left_gap = min(columns)
        right_gap = image.width() - 1 - max(columns)
        # grab() returns device pixels; retain the one-logical-pixel tolerance
        # on Retina displays as well as offscreen's 1x backing store.
        self.assertLessEqual(
            abs(left_gap - right_gap) / image.devicePixelRatio(), 1
        )
        del control

    def test_clicking_into_an_empty_custom_size_accepts_typed_digits(self) -> None:
        self.assertTrue(self.load_portrait())
        self.select_custom_spec()

        self.type_into(self.window.custom_width_spin, "99")

        self.assertEqual(self.window.custom_width_spin.value(), 99)
        self.assertEqual(self.window._custom_width_mm, 99)
        self.assertFalse(self.window.custom_width_spin.property("invalid"))
        self.assertEqual(self.window.warning_label.text(), "")

        self.type_into(self.window.custom_height_spin, "50")
        self.assertEqual(self.window._custom_height_mm, 50)
        self.assertIsNotNone(self.window.crop_view.crop_box)

    def test_clicking_into_a_filled_custom_size_replaces_the_old_number(self) -> None:
        self.assertTrue(self.load_portrait())
        self.select_custom_spec()
        self.type_into(self.window.custom_width_spin, "35")

        self.type_into(self.window.custom_width_spin, "60")

        self.assertEqual(self.window.custom_width_spin.value(), 60)
        self.assertEqual(self.window._custom_width_mm, 60)

    def test_clicking_again_inside_a_focused_size_field_edits_one_digit(self) -> None:
        self.assertTrue(self.load_portrait())
        self.select_custom_spec()
        self.type_into(self.window.custom_width_spin, "89")
        self.type_into(self.window.custom_height_spin, "50")

        spinbox = self.window.custom_width_spin
        line_edit = spinbox.lineEdit()
        self.click_size_field(spinbox)
        self.assertTrue(line_edit.hasSelectedText())

        # Already focused: this click is aimed at a digit, so the caret has to
        # land there instead of the field re-selecting everything.
        self.click_size_field(spinbox)
        self.assertFalse(line_edit.hasSelectedText())

        line_edit.setCursorPosition(1)
        QTest.keyClick(spinbox, Qt.Key.Key_Backspace)
        QTest.keyClicks(spinbox, "5")
        QTest.keyClick(spinbox, Qt.Key.Key_Return)
        self.app.processEvents()

        self.assertEqual(spinbox.value(), 59)
        self.assertEqual(self.window._custom_width_mm, 59)

    def test_typed_out_of_range_custom_size_is_reported_not_truncated(self) -> None:
        self.assertTrue(self.load_portrait())
        self.select_custom_spec()
        self.type_into(self.window.custom_width_spin, "35")
        self.type_into(self.window.custom_height_spin, "50")
        committed_box = self.window.crop_view.crop_box

        for typed, expected in (("160", 160), ("200", 200), ("1000", 1000)):
            with self.subTest(typed=typed):
                self.type_into(self.window.custom_width_spin, typed)
                self.assertEqual(self.window.custom_width_spin.value(), expected)
                self.assertEqual(self.window._custom_width_mm, 35)
                self.assertTrue(
                    self.window.custom_width_spin.property("invalid")
                )
                self.assertEqual(
                    self.window.warning_label.text(),
                    "宽度需在 10 - 152 mm 之间",
                )
                self.assertEqual(self.window.crop_view.crop_box, committed_box)

        self.type_into(self.window.custom_width_spin, "35")
        self.assertFalse(self.window.custom_width_spin.property("invalid"))
        self.assertEqual(self.window.warning_label.text(), "")

    def test_entry_range_never_rejects_a_keystroke_below_its_maximum(self) -> None:
        spinbox = self.window.custom_width_spin
        self.assertGreater(spinbox.maximum(), CUSTOM_SIZE_MAX_MM)
        self.assertEqual(spinbox.maximum(), CUSTOM_SIZE_ENTRY_MAX)

        self.select_custom_spec()
        line_edit = spinbox.lineEdit()
        line_edit.selectAll()
        typed = ""
        for character in "200":
            QTest.keyClicks(spinbox, character)
            typed += character
            self.assertEqual(spinbox.lineEdit().text(), typed)

    def test_clearing_a_custom_size_returns_to_the_unfilled_state(self) -> None:
        self.assertTrue(self.load_portrait())
        detected_face = self.window.face
        self.select_custom_spec()
        self.type_into(self.window.custom_width_spin, "35")
        self.type_into(self.window.custom_height_spin, "50")
        self.assertIsNotNone(self.window.crop_view.crop_box)

        spinbox = self.window.custom_width_spin
        spinbox.lineEdit().selectAll()
        QTest.keyClick(spinbox, Qt.Key.Key_Backspace)
        QTest.keyClick(spinbox, Qt.Key.Key_Return)
        self.app.processEvents()

        self.assertEqual(spinbox.text(), "")
        self.assertIsNone(self.window._custom_width_mm)
        self.assertIsNone(self.window.crop_view.crop_box)
        self.assertFalse(spinbox.property("invalid"))
        self.assertIs(self.window.face, detected_face)
        self.assertFalse(self.window.export_button.isEnabled())

        self.type_into(spinbox, "40")
        self.assertEqual(self.window._custom_width_mm, 40)
        self.assertIsNotNone(self.window.crop_view.crop_box)

    def test_custom_size_arrows_stay_inside_the_valid_range(self) -> None:
        self.assertTrue(self.load_portrait())
        self.select_custom_spec()
        spinbox = self.window.custom_width_spin
        spinbox.setFocus()
        self.app.processEvents()

        spinbox.stepUp()
        self.assertEqual(spinbox.value(), CUSTOM_SIZE_MIN_MM)
        spinbox.clearFocus()
        self.app.processEvents()
        self.assertFalse(spinbox.property("invalid"))
        self.assertEqual(self.window.warning_label.text(), "")
        self.assertEqual(self.window._custom_width_mm, CUSTOM_SIZE_MIN_MM)

        spinbox.stepDown()
        self.assertEqual(spinbox.value(), CUSTOM_SIZE_MIN_MM)

        spinbox.setValue(CUSTOM_SIZE_MAX_MM)
        spinbox.stepUp()
        self.assertEqual(spinbox.value(), CUSTOM_SIZE_MAX_MM)

    def test_photo_rotation_buttons_turn_both_directions_without_changing_crop(
        self,
    ) -> None:
        directional_path = Path(self.temp_dir.name) / "directional.png"
        directional = Image.new("RGB", (1000, 1200), (80, 100, 120))
        directional.paste((220, 40, 40), (0, 0, 500, 600))
        directional.paste((40, 180, 80), (500, 0, 1000, 600))
        directional.paste((40, 80, 220), (0, 600, 500, 1200))
        directional.save(directional_path)
        with patch("ui.main_window.detect_face", return_value=self.detection):
            self.assertTrue(self.window.load_image(directional_path))
        original_source = self.window.source_image.copy()
        original_ratio = (
            self.window.crop_view.crop_box.width
            / self.window.crop_view.crop_box.height
        )
        portrait_layout = self.window.sheet_layout
        portrait_sheet_size = self.window.sheet_image.size
        actions_and_sources = (
            (
                self.window.rotate_photo_left_button,
                original_source.transpose(Image.Transpose.ROTATE_90),
                3,
            ),
            (self.window.rotate_photo_right_button, original_source, 0),
            (
                self.window.rotate_photo_right_button,
                original_source.transpose(Image.Transpose.ROTATE_270),
                1,
            ),
            (
                self.window.rotate_photo_right_button,
                original_source.transpose(Image.Transpose.ROTATE_180),
                2,
            ),
            (
                self.window.rotate_photo_right_button,
                original_source.transpose(Image.Transpose.ROTATE_90),
                3,
            ),
            (self.window.rotate_photo_right_button, original_source, 0),
        )

        with patch(
            "ui.main_window.detect_face",
            return_value=self.detection,
        ) as detect:
            for button, expected_source, expected_quarters in actions_and_sources:
                button.click()
                self.app.processEvents()

                box = self.window.crop_view.crop_box
                self.assertEqual(self.window.source_image.size, expected_source.size)
                self.assertEqual(
                    self.window.source_image.tobytes(),
                    expected_source.tobytes(),
                )
                self.assertEqual(
                    (
                        self.window.crop_view.pixmap().width(),
                        self.window.crop_view.pixmap().height(),
                    ),
                    expected_source.size,
                )
                self.assertAlmostEqual(box.width / box.height, original_ratio)
                self.assertEqual(self.window.sheet_layout, portrait_layout)
                self.assertEqual(self.window.sheet_image.size, portrait_sheet_size)
                self.assertEqual(
                    self.window._photo_rotation_quarters,
                    expected_quarters,
                )

        self.assertEqual(detect.call_count, 6)
        self.assertEqual(
            [call.args[0].shape[:2] for call in detect.call_args_list],
            [
                (1000, 1200),
                (1200, 1000),
                (1000, 1200),
                (1200, 1000),
                (1000, 1200),
                (1200, 1000),
            ],
        )

    def test_crop_orientation_radios_switch_ratio_without_rotating_photo(self) -> None:
        self.assertTrue(self.load_portrait())
        source_bytes = self.window.source_image.tobytes()
        portrait_layout = self.window.sheet_layout
        portrait_sheet_size = self.window.sheet_image.size

        with patch("ui.main_window.detect_face") as detect:
            self.window.landscape_crop_radio.click()
            self.app.processEvents()
            self.assertEqual(self.window.source_image.tobytes(), source_bytes)
            self.assertFalse(self.window.portrait_crop_radio.isChecked())
            self.assertTrue(self.window.landscape_crop_radio.isChecked())
            self.assertAlmostEqual(
                self.window.crop_view.crop_box.width
                / self.window.crop_view.crop_box.height,
                35 / 25,
            )
            self.assertGreater(
                self.window.finished_photo.width,
                self.window.finished_photo.height,
            )
            self.window.portrait_crop_radio.click()
            self.app.processEvents()

        detect.assert_not_called()
        self.assertEqual(self.window.source_image.tobytes(), source_bytes)
        self.assertTrue(self.window.portrait_crop_radio.isChecked())
        self.assertFalse(self.window.landscape_crop_radio.isChecked())
        self.assertAlmostEqual(
            self.window.crop_view.crop_box.width
            / self.window.crop_view.crop_box.height,
            25 / 35,
        )
        self.assertEqual(self.window.sheet_layout, portrait_layout)
        self.assertEqual(self.window.sheet_image.size, portrait_sheet_size)

    def test_combined_rotations_keep_independent_state_and_sheet_layout(self) -> None:
        self.assertTrue(self.load_portrait())
        original_source = self.window.source_image.copy()
        original_layout = self.window.sheet_layout
        original_sheet_size = self.window.sheet_image.size

        with patch("ui.main_window.detect_face", return_value=self.detection):
            for _ in range(3):
                self.window.rotate_photo_right_button.click()
        self.window.landscape_crop_radio.click()
        self.app.processEvents()

        self.assertEqual(
            self.window.source_image.tobytes(),
            original_source.transpose(Image.Transpose.ROTATE_90).tobytes(),
        )
        self.assertAlmostEqual(
            self.window.crop_view.crop_box.width
            / self.window.crop_view.crop_box.height,
            35 / 25,
        )
        self.assertEqual(self.window.sheet_layout, original_layout)
        self.assertEqual(self.window.sheet_image.size, original_sheet_size)
        expected_sheet = compose_sheet(
            self.window.finished_photo.transpose(Image.Transpose.ROTATE_270),
            25,
            35,
            original_layout,
            gap=self.window.gap_spin.value(),
            draw_cut_lines=self.window.cut_lines_check.isChecked(),
        )
        self.assertEqual(self.window.sheet_image.tobytes(), expected_sheet.tobytes())

    def test_rotation_persists_across_specs_and_resets_for_a_new_image(self) -> None:
        self.assertTrue(self.load_portrait())
        with patch("ui.main_window.detect_face", return_value=self.detection):
            self.window.rotate_photo_right_button.click()
        self.window.landscape_crop_radio.click()

        self.window.spec_combo.setCurrentText("英语四六级")
        self.app.processEvents()
        self.assertEqual(self.window.source_image.size, (1200, 1000))
        self.assertEqual(self.window._photo_rotation_quarters, 1)
        self.assertTrue(self.window.landscape_crop_radio.isChecked())
        self.assertAlmostEqual(
            self.window.crop_view.crop_box.width
            / self.window.crop_view.crop_box.height,
            16 / 12,
        )

        self.assertTrue(self.load_portrait())
        self.assertEqual(self.window.source_image.size, (1000, 1200))
        self.assertEqual(self.window._photo_rotation_quarters, 0)
        self.assertTrue(self.window.portrait_crop_radio.isChecked())
        self.assertFalse(self.window.landscape_crop_radio.isChecked())
        self.assertAlmostEqual(
            self.window.crop_view.crop_box.width
            / self.window.crop_view.crop_box.height,
            12 / 16,
        )

    def test_missing_face_uses_centered_landscape_manual_crop(self) -> None:
        with patch("ui.main_window.detect_face", return_value=None):
            self.assertFalse(self.window.load_image(self.image_path))
            self.window.rotate_photo_right_button.click()
        self.window.landscape_crop_radio.click()
        self.app.processEvents()

        box = self.window.crop_view.crop_box
        self.assertAlmostEqual(box.width / box.height, 35 / 25)
        self.assertGreaterEqual(box.left, 0)
        self.assertGreaterEqual(box.top, 0)
        self.assertLessEqual(box.right, self.window.source_image.width)
        self.assertLessEqual(box.bottom, self.window.source_image.height)

    def test_reset_restores_original_photo_portrait_ai_crop(self) -> None:
        self.assertTrue(self.load_portrait())
        original_source = self.window.source_image.copy()
        self.window.spec_combo.setCurrentText("三寸")
        self.window.gap_spin.setValue(2.0)
        self.window.margin_spin.setValue(2.0)
        self.window.cut_lines_check.setChecked(False)
        with patch("ui.main_window.detect_face", return_value=self.detection) as detect:
            self.window.rotate_photo_right_button.click()
            self.window.landscape_crop_radio.click()
            automatic_box = self.window.crop_view.crop_box
            self.window.crop_view.cropBoxChanged.emit(
                CropBox(
                    automatic_box.left,
                    automatic_box.top + 10,
                    automatic_box.right,
                    automatic_box.bottom + 10,
                )
            )

            self.window.reset_crop_button.click()
            self.app.processEvents()

        expected_box = calculate_crop_box(
            self.face,
            original_source.width,
            original_source.height,
            TargetSize(55, 84),
        ).box
        self.assertEqual(self.window.source_image.tobytes(), original_source.tobytes())
        self.assertEqual(self.window._photo_rotation_quarters, 0)
        self.assertFalse(self.window._crop_orientation_landscape)
        self.assertTrue(self.window.portrait_crop_radio.isChecked())
        self.assertFalse(self.window.landscape_crop_radio.isChecked())
        self.assertEqual(self.window.crop_view.crop_box, expected_box)
        self.assertEqual(self.window.spec_combo.currentText(), "三寸")
        self.assertEqual(self.window.gap_spin.value(), 2.0)
        self.assertEqual(self.window.margin_spin.value(), 2.0)
        self.assertFalse(self.window.cut_lines_check.isChecked())
        self.assertEqual(detect.call_count, 2)

    def test_reset_discards_stale_matting_result(self) -> None:
        self.assertTrue(self.load_portrait())
        first_started = threading.Event()
        first_release = threading.Event()
        second_started = threading.Event()
        second_release = threading.Event()
        call_sizes: list[tuple[int, int]] = []

        def controlled_extract(image: Image.Image) -> Image.Image:
            call_sizes.append(image.size)
            if len(call_sizes) == 1:
                first_started.set()
                if not first_release.wait(3):
                    raise TimeoutError("test did not release first worker")
            else:
                second_started.set()
                if not second_release.wait(3):
                    raise TimeoutError("test did not release second worker")
            return Image.new("RGBA", image.size, (0, 0, 0, 0))

        with patch(
            "ui.matting_worker.extract_foreground",
            side_effect=controlled_extract,
        ):
            with patch("ui.main_window.detect_face", return_value=self.detection):
                self.window.rotate_photo_right_button.click()
                self.window.landscape_crop_radio.click()
            automatic_box = self.window.crop_view.crop_box
            self.window.crop_view.cropBoxChanged.emit(
                CropBox(
                    automatic_box.left,
                    automatic_box.top + 10,
                    automatic_box.right,
                    automatic_box.bottom + 10,
                )
            )
            self.window.blue_background_radio.setChecked(True)
            self.wait_until(first_started.is_set)

            with patch("ui.main_window.detect_face", return_value=self.detection):
                self.window.reset_crop_button.click()
            self.app.processEvents()
            first_release.set()
            self.wait_until(second_started.is_set)

            self.assertEqual(len(call_sizes), 2)
            self.assertEqual(self.window._photo_rotation_quarters, 0)
            self.assertTrue(self.window.portrait_crop_radio.isChecked())
            self.assertEqual(
                self.window.finished_photo.getpixel((0, 0)),
                self.window.cropped_original.getpixel((0, 0)),
            )

            second_release.set()
            self.wait_until(lambda: not self.window.progress_bar.isVisible())

        self.assertEqual(self.window.finished_photo.getpixel((0, 0)), (67, 142, 219))
        self.assertLess(
            self.window.finished_photo.width,
            self.window.finished_photo.height,
        )

    def test_original_background_crop_changes_refresh_immediately_with_core_warning(self) -> None:
        self.assertTrue(self.load_portrait())
        initial_preview_key = self.window.sheet_preview.pixmap().cacheKey()
        boxes = (
            CropBox(210, 210, 610, 770),
            CropBox(220, 220, 620, 780),
            CropBox(230, 230, 430, 510),
        )

        with patch("ui.matting_worker.extract_foreground") as extract_foreground:
            for box in boxes:
                self.window.crop_view.cropBoxChanged.emit(box)
                self.app.processEvents()

        self.assertEqual(self.window.cropped_original.size, (200, 280))
        self.assertNotEqual(
            self.window.sheet_preview.pixmap().cacheKey(),
            initial_preview_key,
        )
        self.assertIn("裁剪区域像素不足", self.window.status_label.text())
        extract_foreground.assert_not_called()

    def test_fractional_crop_uses_shared_integer_ratio_before_pillow_crop(self) -> None:
        self.assertTrue(self.load_portrait())
        box = CropBox(100.2, 100.2, 750.6, 1010.76)

        self.window._set_cropped_original(box)

        self.assertEqual(self.window.cropped_original.size, (650, 910))
        self.assertLess(abs(650 / 910 - 25 / 35), 1e-3)

    def test_original_drag_uses_fast_sheet_preview_then_restores_full_quality(self) -> None:
        self.assertTrue(self.load_portrait())
        box = CropBox(210, 210, 610, 770)

        with patch("ui.main_window.compose_sheet", wraps=compose_sheet) as compose:
            self.window.crop_view.cropBoxChanged.emit(box)
            self.assertEqual(compose.call_count, 1)
            self.assertEqual(
                compose.call_args.kwargs["resample"],
                Image.Resampling.BOX,
            )

            self.window.crop_view.interactionFinished.emit(box)
            self.assertEqual(compose.call_count, 2)
            self.assertEqual(
                compose.call_args.kwargs["resample"],
                Image.Resampling.LANCZOS,
            )

    def test_spec_changes_update_immediately_with_fast_sheet_previews(self) -> None:
        self.assertTrue(self.load_portrait())
        initial_preview_key = self.window.sheet_preview.pixmap().cacheKey()

        with patch("ui.main_window.compose_sheet", wraps=compose_sheet) as compose:
            self.window.spec_combo.setCurrentText("三寸")
            self.assertEqual(self.window.count_label.text(), "共 2 张")
            self.assertNotEqual(
                self.window.sheet_preview.pixmap().cacheKey(),
                initial_preview_key,
            )
            self.assertEqual(
                compose.call_args.kwargs["resample"],
                Image.Resampling.BOX,
            )

            self.window.spec_combo.setCurrentText("英语四六级")
            self.assertEqual(self.window.count_label.text(), "共 56 张")
            self.assertEqual(
                compose.call_args.kwargs["resample"],
                Image.Resampling.BOX,
            )

    def test_rapid_spec_changes_refine_only_the_final_preview_once(self) -> None:
        self.assertTrue(self.load_portrait())

        with patch("ui.main_window.compose_sheet", wraps=compose_sheet) as compose:
            for spec_name in ("三寸", "二寸", "英语四六级"):
                self.window.spec_combo.setCurrentText(spec_name)

            self.assertEqual(compose.call_count, 3)
            self.assertTrue(
                all(
                    item.kwargs["resample"] == Image.Resampling.BOX
                    for item in compose.call_args_list
                )
            )
            self.wait_until(lambda: compose.call_count >= 4)
            self.assertFalse(self.window._layout_refine_timer.isActive())

        self.assertEqual(compose.call_count, 4)
        self.assertEqual(
            compose.call_args_list[-1].kwargs["resample"],
            Image.Resampling.LANCZOS,
        )
        self.assertEqual(self.window.spec_combo.currentText(), "英语四六级")
        self.assertEqual(self.window.count_label.text(), "共 56 张")

    def test_sheet_export_and_print_force_full_quality_during_fast_preview(self) -> None:
        self.assertTrue(self.load_portrait())
        export_path = str(Path(self.temp_dir.name) / "sheet.jpg")

        with (
            patch("ui.main_window.compose_sheet", wraps=compose_sheet) as compose,
            patch(
                "ui.main_window.QFileDialog.getSaveFileName",
                return_value=(export_path, ""),
            ),
            patch("ui.main_window.export_jpeg") as export_jpeg,
        ):
            self.window.spec_combo.setCurrentText("三寸")
            self.assertEqual(
                compose.call_args.kwargs["resample"],
                Image.Resampling.BOX,
            )
            self.window.export_sheet_jpeg_action.trigger()
            self.assertEqual(
                compose.call_args.kwargs["resample"],
                Image.Resampling.LANCZOS,
            )
            export_jpeg.assert_called_once_with(
                self.window.sheet_image,
                export_path,
            )

            self.window.spec_combo.setCurrentText("英语四六级")
            self.assertEqual(
                compose.call_args.kwargs["resample"],
                Image.Resampling.BOX,
            )
            with patch(
                "ui.main_window.print_sheet",
                return_value=PrintOutcome.CANCELLED,
            ) as print_sheet:
                self.window.print_button.click()
            self.assertEqual(
                compose.call_args.kwargs["resample"],
                Image.Resampling.LANCZOS,
            )
            print_sheet.assert_called_once_with(
                self.window.sheet_image,
                self.window.sheet_layout,
                self.window,
                preferred_printer="",
                remember_printer=self.window._remember_printer,
            )

    def test_colored_background_only_restarts_matting_after_crop_release(self) -> None:
        self.assertTrue(self.load_portrait())

        def transparent_foreground(image: Image.Image) -> Image.Image:
            return Image.new("RGBA", image.size, (0, 0, 0, 0))

        boxes = (
            CropBox(210, 210, 610, 770),
            CropBox(220, 220, 620, 780),
            CropBox(230, 230, 630, 790),
        )
        with patch(
            "ui.matting_worker.extract_foreground",
            side_effect=transparent_foreground,
        ) as extract_foreground:
            self.window.blue_background_radio.setChecked(True)
            self.wait_until(lambda: not self.window.progress_bar.isVisible())
            self.assertEqual(extract_foreground.call_count, 1)

            for box in boxes:
                self.window.crop_view.cropBoxChanged.emit(box)
                self.app.processEvents()
                self.assertEqual(extract_foreground.call_count, 1)
                self.assertEqual(
                    self.window.finished_photo.getpixel((0, 0)),
                    self.window.cropped_original.getpixel((0, 0)),
                )
                self.assertIn("松开", self.window.status_label.text())

            self.window.crop_view.interactionFinished.emit(boxes[-1])
            self.wait_until(lambda: extract_foreground.call_count == 2)
            self.wait_until(lambda: not self.window.progress_bar.isVisible())

        self.assertEqual(
            self.window.finished_photo.getpixel((0, 0)),
            (67, 142, 219),
        )

    def test_loading_photo_shows_pending_warmup_before_detection(self) -> None:
        status = self.window.status_label
        pending_message = "正在准备人脸检测，首次启动需要几秒…"

        def detect_face(_image):
            self.assertEqual(status.text(), pending_message)
            repaint.assert_called_once_with()
            return self.detection

        with (
            patch("ui.main_window.detector_warmup.is_pending", return_value=True),
            patch.object(status, "repaint", wraps=status.repaint) as repaint,
            patch("ui.main_window.detect_face", side_effect=detect_face) as detect,
        ):
            self.assertTrue(self.window.load_image(self.image_path))

        detect.assert_called_once()
        self.assertNotEqual(status.text(), pending_message)

    def test_bad_file_and_missing_face_show_recoverable_status(self) -> None:
        bad_path = Path(self.temp_dir.name) / "broken.jpg"
        bad_path.write_text("not an image", encoding="utf-8")

        self.assertFalse(self.window.load_image(bad_path))
        self.assertIn("无法读取照片", self.window.status_label.text())
        self.assertFalse(self.window.rotate_photo_left_button.isEnabled())
        self.assertFalse(self.window.rotate_photo_right_button.isEnabled())
        self.assertFalse(self.window.portrait_crop_radio.isEnabled())
        self.assertFalse(self.window.landscape_crop_radio.isEnabled())

        with patch("ui.main_window.detect_face", return_value=None):
            self.assertFalse(self.window.load_image(self.image_path))

        self.assertIn("未检测到人脸", self.window.status_label.text())
        self.assertFalse(self.window.original_preview.pixmap().isNull())
        self.assertIsNotNone(self.window.crop_view.crop_box)
        self.assertFalse(self.window.crop_preview.pixmap().isNull())
        self.assertFalse(self.window.sheet_preview.pixmap().isNull())
        self.assertEqual(self.window.count_label.text(), "共 12 张")
        self.assertFalse(self.window.reset_crop_button.isEnabled())
        self.assertTrue(self.window.rotate_photo_left_button.isEnabled())
        self.assertTrue(self.window.rotate_photo_right_button.isEnabled())
        self.assertTrue(self.window.portrait_crop_radio.isEnabled())
        self.assertTrue(self.window.landscape_crop_radio.isEnabled())

    def test_import_detection_error_uses_the_default_spec_without_another_click(self) -> None:
        self.window.spec_combo.setCurrentText("二寸")
        for error in (ImportError("detector DLL unavailable"), RuntimeError("model unavailable")):
            with (
                self.subTest(error=error),
                patch("ui.main_window.detect_face", side_effect=error),
            ):
                self.assertFalse(self.window.load_image(self.image_path))
                self.assertEqual(self.window.spec_combo.currentText(), "二寸")
                self.assertIsNotNone(self.window.crop_view.crop_box)
                self.assertIsNotNone(self.window.finished_photo)
                self.assertIsNotNone(self.window.sheet_image)
                self.assertIn("已生成居中裁剪", self.window.status_label.text())
                self.assertIn(str(error), self.window.status_label.text())

    def test_last_spec_is_restored_before_the_first_photo_is_cropped(self) -> None:
        path = str(Path(self.temp_dir.name) / "preferences.ini")
        first = MainWindow(settings=QSettings(path, QSettings.Format.IniFormat))
        self.addCleanup(first.close)
        first.spec_combo.setCurrentText("二寸")
        first.close()

        reopened = MainWindow(settings=QSettings(path, QSettings.Format.IniFormat))
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.spec_combo.currentText(), "二寸")
        with patch("ui.main_window.detect_face", return_value=self.detection):
            self.assertTrue(reopened.load_image(self.image_path))
        self.assertEqual(reopened.sheet_layout, solve_layout(35, 49))

    def test_print_preselects_the_last_printer_that_printed(self) -> None:
        path = str(Path(self.temp_dir.name) / "preferences.ini")
        first = MainWindow(settings=QSettings(path, QSettings.Format.IniFormat))
        self.addCleanup(first.close)
        with patch("ui.main_window.detect_face", return_value=self.detection):
            self.assertTrue(first.load_image(self.image_path))

        def printed(*args, preferred_printer, remember_printer):
            self.assertEqual(preferred_printer, "")
            remember_printer("Photo Printer")
            return PrintOutcome.PRINTED

        with patch("ui.main_window.print_sheet", side_effect=printed):
            first.print_button.click()
        first.close()

        reopened = MainWindow(settings=QSettings(path, QSettings.Format.IniFormat))
        self.addCleanup(reopened.close)
        with patch("ui.main_window.detect_face", return_value=self.detection):
            self.assertTrue(reopened.load_image(self.image_path))
        with patch(
            "ui.main_window.print_sheet", return_value=PrintOutcome.CANCELLED
        ) as print_sheet:
            reopened.print_button.click()
        self.assertEqual(
            print_sheet.call_args.kwargs["preferred_printer"], "Photo Printer"
        )

    def test_custom_spec_remembers_its_dimensions_when_reopened(self) -> None:
        path = str(Path(self.temp_dir.name) / "preferences.ini")
        first = MainWindow(settings=QSettings(path, QSettings.Format.IniFormat))
        self.addCleanup(first.close)
        first.spec_combo.setCurrentText("二寸")
        first.spec_combo.setCurrentText(CUSTOM_PIXEL_SPEC_LABEL)
        self.commit_custom_size(first.custom_pixel_width_spin, 350)
        self.commit_custom_size(first.custom_pixel_height_spin, 490)
        first.close()

        reopened = MainWindow(settings=QSettings(path, QSettings.Format.IniFormat))
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.spec_combo.currentText(), CUSTOM_PIXEL_SPEC_LABEL)
        self.assertEqual(reopened.custom_pixel_width_spin.value(), 350)
        self.assertEqual(reopened.custom_pixel_height_spin.value(), 490)

    def test_photo_rotation_detection_failure_uses_recoverable_error_state(
        self,
    ) -> None:
        self.assertTrue(self.load_portrait())

        with patch(
            "ui.main_window.detect_face",
            side_effect=RuntimeError("model unavailable"),
        ):
            self.window.rotate_photo_right_button.click()
        self.app.processEvents()

        self.assertEqual(self.window.source_image.size, (1200, 1000))
        self.assertEqual(
            (
                self.window.crop_view.pixmap().width(),
                self.window.crop_view.pixmap().height(),
            ),
            (1200, 1000),
        )
        self.assertIn("人脸检测失败", self.window.status_label.text())
        self.assertIsNone(self.window.crop_view.crop_box)
        self.assertIsNone(self.window.sheet_image)
        self.assertTrue(self.window.rotate_photo_left_button.isEnabled())
        self.assertTrue(self.window.rotate_photo_right_button.isEnabled())
        self.assertTrue(self.window.portrait_crop_radio.isEnabled())
        self.assertTrue(self.window.landscape_crop_radio.isEnabled())
        # Reset is the only way back from a failed rotation, so it must stay live.
        self.assertTrue(self.window.reset_crop_button.isEnabled())

    def test_reset_stays_available_when_rotation_hides_the_face(self) -> None:
        self.assertTrue(self.load_portrait())

        # A photo turned upside down usually defeats face detection, but the
        # user still has to be able to undo the rotation.
        with patch("ui.main_window.detect_face", return_value=None):
            self.window.rotate_photo_right_button.click()
            self.window.rotate_photo_right_button.click()
        self.app.processEvents()

        self.assertEqual(self.window._photo_rotation_quarters, 2)
        self.assertTrue(self.window.reset_crop_button.isEnabled())

        self.window.reset_crop_button.click()
        self.app.processEvents()

        self.assertEqual(self.window._photo_rotation_quarters, 0)
        self.assertEqual(
            self.window.source_image.size, self.window._original_source_image.size
        )

    def test_rotation_buttons_do_not_keep_a_selected_look_after_clicking(self) -> None:
        self.assertTrue(self.load_portrait())

        for button in (
            self.window.rotate_photo_left_button,
            self.window.rotate_photo_right_button,
        ):
            with self.subTest(button=button.accessibleName()):
                # Rotation is a one-shot action; unlike the orientation radios it
                # has no persistent on state, so it must not retain focus styling.
                self.assertFalse(button.isCheckable())
                self.assertEqual(
                    button.focusPolicy(), Qt.FocusPolicy.NoFocus
                )
                button.click()
                self.app.processEvents()
                self.assertFalse(button.hasFocus())

    def test_multiple_faces_show_non_blocking_largest_face_notice(self) -> None:
        detection = FaceDetectionResult(self.face, 2)

        with patch("ui.main_window.detect_face", return_value=detection):
            self.assertTrue(self.window.load_image(self.image_path))

        self.assertIn(
            "检测到多张人脸，已按最大的裁剪",
            self.window.status_label.text(),
        )
        self.assertIsNotNone(self.window.sheet_image)

    def test_roll_notice_uses_confident_pose_matrix(self) -> None:
        geometry = replace(
            self.face,
            roll_degrees=1.0,
            head_pose=HeadPose(
                0.0,
                0.0,
                -(POSE_WARNING_THRESHOLD_DEGREES + 1.25),
                1.0,
            ),
        )
        detection = FaceDetectionResult(geometry, 1)

        with patch("ui.main_window.detect_face", return_value=detection):
            self.assertTrue(self.window.load_image(self.image_path))

        self.assertIn("头部倾斜 6.2 度，建议重拍", self.window.status_label.text())
        self.assertIsNotNone(self.window.sheet_image)

    def test_roll_notice_falls_back_without_pose_matrix(self) -> None:
        geometry = replace(
            self.face,
            roll_degrees=-6.25,
            head_pose=HeadPose(20.0, 20.0, 20.0, 0.0),
        )
        detection = FaceDetectionResult(geometry, 1)

        with patch("ui.main_window.detect_face", return_value=detection):
            self.assertTrue(self.window.load_image(self.image_path))

        status = self.window.status_label.text()
        self.assertIn("头部倾斜 6.2 度，建议重拍", status)
        self.assertNotIn("面部侧转", status)
        self.assertNotIn("头部俯仰", status)

    def test_yaw_notice_requires_a_confident_pose_matrix(self) -> None:
        yaw = POSE_WARNING_THRESHOLD_DEGREES + 1.2
        confident = replace(
            self.face,
            head_pose=HeadPose(yaw, 0.0, 0.0, 1.0),
        )

        with patch(
            "ui.main_window.detect_face",
            return_value=FaceDetectionResult(confident, 1),
        ):
            self.assertTrue(self.window.load_image(self.image_path))
        self.assertIn(
            "面部侧转 6.2 度，建议正视镜头",
            self.window.status_label.text(),
        )

        fallback = replace(
            confident,
            head_pose=HeadPose(yaw, 0.0, 0.0, 0.0),
        )
        with patch(
            "ui.main_window.detect_face",
            return_value=FaceDetectionResult(fallback, 1),
        ):
            self.assertTrue(self.window.load_image(self.image_path))
        self.assertNotIn("面部侧转", self.window.status_label.text())

    def test_pitch_notice_requires_a_confident_pose_matrix(self) -> None:
        pitch = -(POSE_WARNING_THRESHOLD_DEGREES + 2.3)
        confident = replace(
            self.face,
            head_pose=HeadPose(0.0, pitch, 0.0, 1.0),
        )

        with patch(
            "ui.main_window.detect_face",
            return_value=FaceDetectionResult(confident, 1),
        ):
            self.assertTrue(self.window.load_image(self.image_path))
        self.assertIn(
            "头部俯仰 7.3 度，建议平视镜头",
            self.window.status_label.text(),
        )

        fallback = replace(
            confident,
            head_pose=HeadPose(0.0, pitch, 0.0, 0.0),
        )
        with patch(
            "ui.main_window.detect_face",
            return_value=FaceDetectionResult(fallback, 1),
        ):
            self.assertTrue(self.window.load_image(self.image_path))
        self.assertNotIn("头部俯仰", self.window.status_label.text())

    def test_small_face_shows_derived_resolution_notice_without_blocking(self) -> None:
        detection = FaceDetectionResult(
            replace(self.face, face_height=100.0),
            1,
        )

        with patch("ui.main_window.detect_face", return_value=detection):
            self.assertTrue(self.window.load_image(self.image_path))

        self.assertIn(
            "人脸太小，裁剪后像素不足",
            self.window.status_label.text(),
        )
        self.assertIsNotNone(self.window.sheet_image)

    def test_background_worker_keeps_controls_responsive_and_reuses_alpha(self) -> None:
        self.assertTrue(self.load_portrait())
        started = threading.Event()
        release = threading.Event()

        def slow_extract(image: Image.Image) -> Image.Image:
            started.set()
            if not release.wait(3):
                raise TimeoutError("test did not release matting worker")
            return Image.new("RGBA", image.size, (0, 0, 0, 0))

        with patch(
            "ui.matting_worker.extract_foreground",
            side_effect=slow_extract,
        ) as extract_foreground:
            self.window.blue_background_radio.setChecked(True)
            self.wait_until(started.is_set)
            self.wait_until(self.window.progress_bar.isVisible)

            self.window.gap_spin.setValue(5.0)
            self.app.processEvents()
            self.assertEqual(self.window.count_label.text(), "共 10 张")
            self.assertTrue(self.window.progress_bar.isVisible())

            release.set()
            self.wait_until(lambda: not self.window.progress_bar.isVisible())
            self.assertEqual(extract_foreground.call_count, 1)
            self.assertEqual(
                self.window.finished_photo.getpixel((0, 0)),
                (67, 142, 219),
            )

            self.window.red_background_radio.setChecked(True)
            self.app.processEvents()
            self.assertEqual(extract_foreground.call_count, 1)
            self.assertEqual(
                self.window.finished_photo.getpixel((0, 0)),
                (255, 0, 0),
            )
            self.assertEqual(self.window.warning_label.text(), "")
            self.assertTrue(self.window.warning_label.isHidden())
            self.assertFalse(hasattr(self.window, "background_hint_label"))

            self.window.original_background_radio.setChecked(True)
            self.app.processEvents()
            self.assertEqual(extract_foreground.call_count, 1)
            self.assertEqual(
                self.window.finished_photo.getpixel((0, 0)),
                self.window.cropped_original.getpixel((0, 0)),
            )

    def test_repeated_spec_changes_only_process_latest_pending_crop(self) -> None:
        self.assertTrue(self.load_portrait())
        first_started = threading.Event()
        first_release = threading.Event()
        second_started = threading.Event()
        second_release = threading.Event()
        call_sizes: list[tuple[int, int]] = []

        def controlled_extract(image: Image.Image) -> Image.Image:
            call_sizes.append(image.size)
            if len(call_sizes) == 1:
                first_started.set()
                if not first_release.wait(3):
                    raise TimeoutError("test did not release first worker")
            else:
                second_started.set()
                if not second_release.wait(3):
                    raise TimeoutError("test did not release second worker")
            return Image.new("RGBA", image.size, (0, 0, 0, 0))

        with patch(
            "ui.matting_worker.extract_foreground",
            side_effect=controlled_extract,
        ):
            self.window.blue_background_radio.setChecked(True)
            self.wait_until(first_started.is_set)

            self.window.spec_combo.setCurrentText("三寸")
            self.window.spec_combo.setCurrentText("英语四六级")
            self.app.processEvents()
            self.assertEqual(self.window.count_label.text(), "共 56 张")

            first_release.set()
            self.wait_until(second_started.is_set)
            self.assertEqual(len(call_sizes), 2)
            self.assertEqual(
                self.window.finished_photo.getpixel((0, 0)),
                self.window.cropped_original.getpixel((0, 0)),
            )

            second_release.set()
            self.wait_until(lambda: not self.window.progress_bar.isVisible())
            self.assertEqual(len(call_sizes), 2)
            self.assertEqual(self.window.count_label.text(), "共 56 张")
            self.assertEqual(
                self.window.finished_photo.getpixel((0, 0)),
                (67, 142, 219),
            )

    def _assert_rotation_discards_stale_matting_result(
        self,
        button_name: str,
        *,
        expect_landscape: bool,
    ) -> None:
        self.assertTrue(self.load_portrait())
        first_started = threading.Event()
        first_release = threading.Event()
        second_started = threading.Event()
        second_release = threading.Event()
        call_sizes: list[tuple[int, int]] = []

        def controlled_extract(image: Image.Image) -> Image.Image:
            call_sizes.append(image.size)
            if len(call_sizes) == 1:
                first_started.set()
                if not first_release.wait(3):
                    raise TimeoutError("test did not release first worker")
            else:
                second_started.set()
                if not second_release.wait(3):
                    raise TimeoutError("test did not release second worker")
            return Image.new("RGBA", image.size, (0, 0, 0, 0))

        with patch(
            "ui.matting_worker.extract_foreground",
            side_effect=controlled_extract,
        ):
            self.window.blue_background_radio.setChecked(True)
            self.wait_until(first_started.is_set)

            if button_name.startswith("rotate_photo_"):
                with patch(
                    "ui.main_window.detect_face",
                    return_value=self.detection,
                ):
                    getattr(self.window, button_name).click()
            else:
                getattr(self.window, button_name).click()
            self.app.processEvents()
            first_release.set()
            self.wait_until(second_started.is_set)

            self.assertEqual(len(call_sizes), 2)
            self.assertLess(call_sizes[0][0], call_sizes[0][1])
            self.assertEqual(
                self.window.finished_photo.getpixel((0, 0)),
                self.window.cropped_original.getpixel((0, 0)),
            )

            second_release.set()
            self.wait_until(lambda: not self.window.progress_bar.isVisible())

        if expect_landscape:
            self.assertGreater(
                self.window.finished_photo.width,
                self.window.finished_photo.height,
            )
        else:
            self.assertLess(
                self.window.finished_photo.width,
                self.window.finished_photo.height,
            )
        self.assertEqual(self.window.finished_photo.getpixel((0, 0)), (67, 142, 219))

    def test_left_photo_rotation_discards_stale_matting_result(self) -> None:
        self._assert_rotation_discards_stale_matting_result(
            "rotate_photo_left_button",
            expect_landscape=False,
        )

    def test_right_photo_rotation_discards_stale_matting_result(self) -> None:
        self._assert_rotation_discards_stale_matting_result(
            "rotate_photo_right_button",
            expect_landscape=False,
        )

    def test_crop_orientation_change_discards_stale_matting_result(self) -> None:
        self._assert_rotation_discards_stale_matting_result(
            "landscape_crop_radio",
            expect_landscape=True,
        )

    def test_matting_failure_restores_original_background_with_retry_message(self) -> None:
        self.assertTrue(self.load_portrait())

        with patch(
            "ui.matting_worker.extract_foreground",
            side_effect=RuntimeError("model failed"),
        ):
            self.window.blue_background_radio.setChecked(True)
            self.wait_until(self.window.original_background_radio.isChecked)
            self.wait_until(lambda: not self.window.progress_bar.isVisible())

        self.assertIn("抠图失败", self.window.status_label.text())
        self.assertIn("重试", self.window.status_label.text())
        self.assertEqual(
            self.window.finished_photo.getpixel((0, 0)),
            self.window.cropped_original.getpixel((0, 0)),
        )

    def test_reset_knobs_restore_default_spacing_and_refresh_layout(self) -> None:
        self.load_portrait()
        self.window.gap_spin.setValue(6.5)
        self.window.margin_spin.setValue(4.0)
        reduced_count = self.window.count_label.text()

        self.window.gap_spin.reset_button.click()
        self.window.margin_spin.reset_button.click()

        self.assertEqual(self.window.gap_spin.value(), 1.0)
        self.assertEqual(self.window.margin_spin.value(), 1.0)
        self.assertEqual(self.window.count_label.text(), "共 12 张")
        self.assertNotEqual(self.window.count_label.text(), reduced_count)

    def test_clicking_empty_space_drops_spinbox_focus(self) -> None:
        self.load_portrait()
        parameters_panel = getattr(self.window, "parameters_panel", None)
        original_card = getattr(self.window, "original_card", None)
        self.assertIsNotNone(parameters_panel)
        self.assertIsNotNone(original_card)

        self.window.gap_spin.setFocus(Qt.FocusReason.TabFocusReason)
        self.assertTrue(self.window.gap_spin.hasFocus())
        QTest.mouseClick(
            parameters_panel,
            Qt.MouseButton.LeftButton,
            pos=parameters_panel.rect().bottomRight() - QPoint(8, 8),
        )
        self.app.processEvents()
        self.assertFalse(self.window.gap_spin.hasFocus())

        self.window.margin_spin.setFocus(Qt.FocusReason.TabFocusReason)
        self.assertTrue(self.window.margin_spin.hasFocus())
        QTest.mouseClick(
            original_card,
            Qt.MouseButton.LeftButton,
            pos=original_card.rect().topRight() - QPoint(8, -8),
        )
        self.app.processEvents()
        self.assertFalse(self.window.margin_spin.hasFocus())

    def test_clicking_empty_crop_view_opens_image_chooser(self) -> None:
        with patch(
            "ui.main_window.QFileDialog.getOpenFileName",
            return_value=("", ""),
        ) as open_dialog:
            QTest.mouseClick(
                self.window.crop_view,
                Qt.MouseButton.LeftButton,
                pos=self.window.crop_view.rect().center(),
            )

        open_dialog.assert_called_once()

    def test_the_gold_button_follows_the_next_step(self) -> None:
        self.assertEqual(self.window.import_button.property("variant"), "primary")
        self.assertIsNone(self.window.print_button.property("variant"))

        self.assertTrue(self.load_portrait())
        self.assertIsNone(self.window.import_button.property("variant"))
        self.assertEqual(self.window.print_button.property("variant"), "primary")

        # A sheet that no longer fits leaves nothing to print, but the photo is
        # still loaded, so importing is not the next step either.
        self.select_custom_spec()
        self.commit_custom_size(self.window.custom_width_spin, 100)
        self.commit_custom_size(self.window.custom_height_spin, 150)
        self.window.margin_spin.setValue(20)
        self.app.processEvents()
        self.assertIsNotNone(self.window.finished_photo)
        self.assertIsNone(self.window.sheet_image)
        self.assertIsNone(self.window.import_button.property("variant"))
        self.assertIsNone(self.window.print_button.property("variant"))

        self.window.clear_photo_button.click()
        self.app.processEvents()
        self.assertEqual(self.window.import_button.property("variant"), "primary")
        self.assertIsNone(self.window.print_button.property("variant"))

    def test_empty_sheet_count_is_styled_as_a_placeholder(self) -> None:
        self.assertEqual(self.window.count_label.text(), "共 — 张")
        self.assertTrue(self.window.count_label.property("empty"))

        self.assertTrue(self.load_portrait())
        self.assertEqual(self.window.count_label.text(), "共 12 张")
        self.assertFalse(self.window.count_label.property("empty"))

    def test_header_contains_restructured_export_menu_actions(self) -> None:
        header = getattr(self.window, "header_panel", None)
        self.assertIsNotNone(header)
        self.assertEqual(header.layout().spacing(), 8)
        self.assertFalse(hasattr(self.window, "header_separator"))
        for removed_name in (
            "output_actions_container",
            "output_actions_layout",
            "output_actions_separator",
        ):
            self.assertFalse(hasattr(self.window, removed_name))
        emblem = header.findChild(StudioEmblem, "appEmblem")
        self.assertIsNone(header.findChild(QLabel, "appTitle"))
        self.assertIsNone(header.findChild(QLabel, "appSubtitle"))
        self.assertEqual(self.window.windowTitle(), APP_NAME)
        platform = QApplication.platformName()
        if platform != "cocoa":
            self.assertEqual(header.height(), 48)
        if platform in {"cocoa", "windows"}:
            self.assertIsNone(emblem)
        else:
            self.assertIsNotNone(emblem)
            self.assertIs(emblem, self.window.app_emblem)
            self.assertEqual(
                emblem.size(), QSize(StudioEmblem.WIDGET_SIZE, StudioEmblem.WIDGET_SIZE)
            )
            self.assertEqual(emblem.accessibleName(), APP_NAME)
            self.assertEqual(emblem.toolTip(), APP_NAME)
            rendered_emblem = emblem.grab().toImage()
            self.assertFalse(rendered_emblem.isNull())
            self.assertGreater(
                len(
                    {
                        rendered_emblem.pixelColor(x, y).rgba()
                        for x in range(0, rendered_emblem.width(), 4)
                        for y in range(0, rendered_emblem.height(), 4)
                    }
                ),
                4,
            )

        header_widgets = [
            header.layout().itemAt(index).widget()
            for index in range(header.layout().count())
            if header.layout().itemAt(index).widget() is not None
        ]
        self.assertEqual(
            header_widgets,
            ([emblem] if emblem else []) + [
                self.window.undo_button,
                self.window.redo_button,
                self.window.history_separator,
                self.window.import_button,
                self.window.export_button_container,
                self.window.print_button,
            ],
        )
        self.assertEqual(self.window.import_button.text(), "导入")
        self.assertEqual(self.window.export_button.text(), "导出")
        self.assertEqual(self.window.print_button.text(), "打印")
        self.assertEqual(self.window.import_button.property("variant"), "primary")
        self.assertIsNone(self.window.export_button.property("variant"))
        self.assertIsNone(self.window.print_button.property("variant"))
        for button in (
            self.window.import_button,
            self.window.export_button,
            self.window.print_button,
        ):
            self.assertGreaterEqual(button.minimumHeight(), 32)
        self.assertIsInstance(self.window.export_button, QToolButton)
        self.assertEqual(
            self.window.export_button.popupMode(),
            QToolButton.ToolButtonPopupMode.InstantPopup,
        )
        self.assertEqual(
            self.window.export_button.toolButtonStyle(),
            Qt.ToolButtonStyle.ToolButtonTextOnly,
        )
        self.assertIsInstance(self.window.export_button.menu(), QMenu)
        self.assertEqual(self.window.history_separator.height(), 16)

        menu_actions = [
            action
            for action in self.window.export_button.menu().actions()
            if not action.isSeparator()
        ]
        self.assertEqual(
            [action.text() for action in menu_actions],
            [
                "单张证件照",
                "导出 JPEG",
                "导出 PNG",
                "导出 PDF",
                "高级导出…",
                "6 寸相纸",
                "导出 JPEG",
                "导出 PNG",
                "导出 PDF",
            ],
        )
        for section in (menu_actions[0], menu_actions[5]):
            self.assertFalse(section.isEnabled())
            self.assertFalse(section.isSeparator())

        expected_actions = [
            self.window.export_photo_jpeg_action,
            self.window.export_photo_png_action,
            self.window.export_photo_pdf_action,
            self.window.advanced_export_action,
            self.window.export_sheet_jpeg_action,
            self.window.export_sheet_png_action,
            self.window.export_sheet_pdf_action,
        ]
        triggerable_actions = [
            action
            for action in self.window.export_button.menu().actions()
            if action in expected_actions
        ]
        self.assertEqual(triggerable_actions, expected_actions)
        self.assertEqual(
            [action.text() for action in triggerable_actions],
            [
                "导出 JPEG",
                "导出 PNG",
                "导出 PDF",
                "高级导出…",
                "导出 JPEG",
                "导出 PNG",
                "导出 PDF",
            ],
        )

    @FONT_SENSITIVE
    def test_header_action_buttons_use_equal_visual_size(self) -> None:
        buttons = (
            self.window.import_button,
            self.window.export_button,
            self.window.print_button,
        )
        layout_widgets = (
            self.window.import_button,
            self.window.export_button_container,
            self.window.print_button,
        )
        header_layout = self.window.header_panel.layout()

        self.assertEqual(
            [button.size() for button in buttons],
            [buttons[0].size()] * len(buttons),
        )
        self.assertTrue(
            all(
                next(
                    header_layout.itemAt(index)
                    for index in range(header_layout.count())
                    if header_layout.itemAt(index).widget() is button
                ).alignment()
                & Qt.AlignmentFlag.AlignVCenter
                for button in layout_widgets
            )
        )

    def test_cocoa_header_action_buttons_share_the_same_top_edge(self) -> None:
        if QApplication.platformName() != "cocoa":
            self.skipTest("macOS Cocoa layout regression")

        buttons = (
            self.window.import_button,
            self.window.export_button,
            self.window.print_button,
        )
        top_edges = [
            button.mapTo(self.window.header_panel, QPoint()).y()
            for button in buttons
        ]

        self.assertEqual(top_edges, [top_edges[0]] * len(buttons))

    def test_cocoa_unified_titlebar_layout(self) -> None:
        if QApplication.platformName() != "cocoa":
            self.skipTest("macOS Cocoa unified titlebar regression")

        header = self.window.header_panel
        self.assertIsNone(header.findChild(StudioEmblem, "appEmblem"))
        self.assertEqual(header.mapTo(self.window, QPoint()), QPoint())
        self.assertEqual(header.height(), MACOS_HEADER_HEIGHT)
        self.assertEqual(header.layout().contentsMargins().left(), MACOS_TRAFFIC_LIGHT_INSET)
        for button in (self.window.import_button, self.window.export_button):
            top = button.mapTo(header, QPoint()).y()
            self.assertEqual(top + button.height() / 2, header.height() / 2)

        lib = _objc()
        ns_window = _msg(lib, int(self.window.winId()), "window")
        self.assertEqual(_msg(lib, ns_window, "titleVisibility", c_long), 1)
        self.assertEqual(_msg(lib, ns_window, "toolbarStyle", c_long), 3)
        for kind in (0, 1, 2):  # AppKit close, minimize and zoom button types.
            button = _msg(
                lib, ns_window, "standardWindowButton:", c_void_p, (c_ulong,), kind
            )
            self.assertTrue(button)
            self.assertFalse(_msg(lib, button, "isHidden", c_bool))

    def test_cocoa_titlebar_transfers_only_empty_space_presses_to_appkit(self) -> None:
        if QApplication.platformName() != "cocoa":
            self.skipTest("macOS Cocoa titlebar input regression")

        lib = _objc()
        ns_window = _msg(lib, int(self.window.winId()), "window")
        event_class = lib.objc_getClass(b"NSEvent")
        window_number = _msg(lib, ns_window, "windowNumber", c_long)
        content_view = _msg(lib, ns_window, "contentView")
        mouse_down, mouse_up, mouse_dragged = 1, 2, 6  # NSEventType values

        def send_event(kind: int, point: QPoint, clicks: int = 1) -> int:
            location = _msg(
                lib, content_view, "convertPoint:toView:",
                _NSPoint, (_NSPoint, c_void_p), _NSPoint(point.x(), point.y()), None,
            )
            event = _msg(
                lib, event_class,
                "mouseEventWithType:location:modifierFlags:timestamp:windowNumber:"
                "context:eventNumber:clickCount:pressure:",
                c_void_p, (c_ulong, _NSPoint, c_ulong, c_double, c_long,
                           c_void_p, c_long, c_long, c_float),
                kind, location, 0, time.monotonic(), window_number, None, 1, clicks, 1.0,
            )
            _msg(lib, ns_window, "sendEvent:", None, (c_void_p,), event)
            return event

        drag_events = []

        def record_drag(lib, receiver, selector, *args):
            if selector == "performWindowDragWithEvent:":
                drag_events.append(args[-1])
                return None
            return _msg(lib, receiver, selector, *args)

        with (
            patch("ui.macos_titlebar._msg", side_effect=record_drag),
            patch("ui.macos_titlebar._double_click") as double_click,
        ):
            empty = QPoint(200, MACOS_HEADER_HEIGHT - 2)
            press = send_event(mouse_down, empty)
            self.assertEqual(drag_events, [press])
            end = empty + QPoint(50, 20)
            send_event(mouse_dragged, end)
            send_event(mouse_up, end)
            send_event(mouse_down, empty, clicks=2)
            double_click.assert_called_once_with(lib, ns_window)

            button = self.window.import_button
            pressed = QSignalSpy(button.pressed)
            for point in (
                button.mapTo(self.window, button.rect().center()),
                QPoint(45, 26),
                QPoint(200, MACOS_HEADER_HEIGHT + 1),
            ):
                send_event(mouse_down, point)
                send_event(mouse_up, end)
                self.app.processEvents()
            self.assertEqual(pressed.count(), 1)
            self.assertEqual(drag_events, [press])

    def test_header_icons_share_the_centre_line_of_the_labelled_buttons(
        self,
    ) -> None:
        buttons = (
            self.window.undo_button,
            self.window.redo_button,
            self.window.import_button,
            self.window.print_button,
        )
        centres = [
            button.mapTo(self.window.header_panel, QPoint()).y()
            + button.height() / 2
            for button in buttons
        ]

        self.assertEqual(centres, [centres[0]] * len(buttons))

    def test_style_property_waits_for_the_first_polish(self) -> None:
        # Polishing a button before it is laid out drops the macOS layout
        # margins the header is aligned around (导入 sat 2px high).
        button = QPushButton("导入")

        MainWindow._set_style_property(button, "variant", "primary")

        self.assertEqual(button.property("variant"), "primary")
        self.assertFalse(
            button.testAttribute(Qt.WidgetAttribute.WA_WState_Polished)
        )

    def test_output_actions_follow_photo_and_sheet_data_independently(self) -> None:
        photo_actions = (
            self.window.export_photo_jpeg_action,
            self.window.export_photo_png_action,
            self.window.export_photo_pdf_action,
        )
        sheet_actions = (
            self.window.export_sheet_jpeg_action,
            self.window.export_sheet_png_action,
            self.window.export_sheet_pdf_action,
        )
        self.assertTrue(all(not action.isEnabled() for action in photo_actions))
        self.assertTrue(all(not action.isEnabled() for action in sheet_actions))
        self.assertFalse(self.window.export_button.isEnabled())
        self.assertFalse(self.window.advanced_export_action.isEnabled())
        self.assertFalse(self.window.print_button.isEnabled())

        self.assertTrue(self.load_portrait())
        self.assertTrue(all(action.isEnabled() for action in photo_actions))
        self.assertTrue(all(action.isEnabled() for action in sheet_actions))
        self.assertTrue(self.window.export_button.isEnabled())
        self.assertTrue(self.window.advanced_export_action.isEnabled())
        self.assertTrue(self.window.print_button.isEnabled())

        self.window.margin_spin.setMaximum(100)
        self.window.margin_spin.setValue(100)
        self.app.processEvents()
        self.assertIsNotNone(self.window.finished_photo)
        self.assertIsNone(self.window.sheet_image)
        self.assertTrue(all(action.isEnabled() for action in photo_actions))
        self.assertTrue(all(not action.isEnabled() for action in sheet_actions))
        self.assertTrue(self.window.export_button.isEnabled())
        self.assertTrue(self.window.advanced_export_action.isEnabled())
        self.assertFalse(self.window.print_button.isEnabled())

    def test_advanced_export_applies_single_photo_pdf_options(self) -> None:
        self.assertTrue(self.load_portrait())
        source = Image.new("RGB", (295, 413), "white")
        prepared = Image.new("RGB", (197, 276), "white")
        destination = str(Path(self.temp_dir.name) / "一寸.pdf")
        options = AdvancedExportOptions(
            format="PDF",
            quality=20,
            dpi=200,
        )

        with (
            patch("ui.main_window.AdvancedExportDialog") as dialog_class,
            patch(
                "ui.main_window.QFileDialog.getSaveFileName",
                return_value=(destination, ""),
            ) as save_dialog,
            patch(
                "ui.main_window.resample_to_dpi",
                return_value=prepared,
            ) as resample,
            patch("ui.main_window.export_pdf") as export_pdf,
        ):
            dialog = dialog_class.return_value
            dialog.exec.return_value = QDialog.DialogCode.Accepted
            dialog.options.return_value = options
            dialog.selected_image_and_size.return_value = (source, (25, 35))
            self.window.advanced_export_action.trigger()

        dialog_kwargs = dialog_class.call_args.kwargs
        self.assertEqual(dialog_kwargs["photo_size_mm"], (25, 35))
        self.assertIsNone(dialog_kwargs["fixed_pixel_size"])
        self.assertNotIn("sheet_images", dialog_kwargs)
        self.assertNotIn("sheet_size_mm", dialog_kwargs)
        self.assertNotIn("cut_lines_checked", dialog_kwargs)
        self.assertIs(dialog_kwargs["parent"], self.window)
        save_dialog.assert_called_once_with(
            self.window,
            "高级导出单张 PDF",
            "一寸.pdf",
            PDF_FILE_FILTER,
        )
        resample.assert_called_once_with(source, 25, 35, 200)
        export_pdf.assert_called_once_with(
            prepared,
            destination,
            quality=20,
            dpi=200,
        )
        self.assertEqual(
            self.window.status_label.text(),
            f"单张 PDF 已导出：{destination}",
        )

    def test_advanced_export_has_no_sheet_composition_helper(self) -> None:
        self.assertFalse(hasattr(self.window, "_compose_sheet_for_export"))

    def test_cancelled_advanced_export_does_not_choose_or_write_a_file(self) -> None:
        self.assertTrue(self.load_portrait())

        with (
            patch("ui.main_window.AdvancedExportDialog") as dialog_class,
            patch("ui.main_window.QFileDialog.getSaveFileName") as save_dialog,
            patch("ui.main_window.resample_to_dpi") as resample,
            patch("ui.main_window.export_jpeg") as export_jpeg,
        ):
            dialog_class.return_value.exec.return_value = (
                QDialog.DialogCode.Rejected
            )
            self.window.advanced_export_action.trigger()

        save_dialog.assert_not_called()
        resample.assert_not_called()
        export_jpeg.assert_not_called()

    def test_photo_pdf_export_uses_rendered_single_photo(self) -> None:
        self.assertTrue(self.load_portrait())
        destination = str(Path(self.temp_dir.name) / "一寸.pdf")
        rendered_photo = Image.new("RGB", (295, 413), "white")
        target = self.window._current_target_size()

        with (
            patch(
                "ui.main_window.QFileDialog.getSaveFileName",
                return_value=(destination, ""),
            ) as save_dialog,
            patch(
                "ui.main_window.render_photo",
                return_value=rendered_photo,
            ) as render_photo,
            patch("ui.main_window.export_pdf") as export_pdf,
        ):
            self.window.export_photo_pdf_action.trigger()

        save_dialog.assert_called_once_with(
            self.window,
            "导出单张 PDF",
            "一寸.pdf",
            PDF_FILE_FILTER,
        )
        render_photo.assert_called_once_with(
            self.window.finished_photo,
            target.width_mm,
            target.height_mm,
        )
        export_pdf.assert_called_once_with(rendered_photo, destination)
        self.assertEqual(
            self.window.status_label.text(),
            f"单张 PDF 已导出：{destination}",
        )

    def test_export_actions_use_expected_names_filters_and_image_sources(self) -> None:
        self.assertTrue(self.load_portrait())
        paths = [
            str(Path(self.temp_dir.name) / name)
            for name in (
                "一寸.jpg",
                "一寸.png",
                "一寸.pdf",
                "一寸_4R.jpg",
                "一寸_4R.png",
                "一寸_4R.pdf",
            )
        ]
        rendered_photo = Image.new("RGB", (295, 413), "white")
        target = self.window._current_target_size()
        actions = (
            self.window.export_photo_jpeg_action,
            self.window.export_photo_png_action,
            self.window.export_photo_pdf_action,
            self.window.export_sheet_jpeg_action,
            self.window.export_sheet_png_action,
            self.window.export_sheet_pdf_action,
        )

        with (
            patch(
                "ui.main_window.QFileDialog.getSaveFileName",
                side_effect=[(path, "") for path in paths],
            ) as save_dialog,
            patch(
                "ui.main_window.render_photo",
                return_value=rendered_photo,
            ) as render_photo,
            patch("ui.main_window.export_jpeg") as export_jpeg,
            patch("ui.main_window.export_png") as export_png,
            patch("ui.main_window.export_pdf") as export_pdf,
        ):
            for action in actions:
                action.trigger()

        self.assertEqual(
            [dialog_call.args[2] for dialog_call in save_dialog.call_args_list],
            [
                "一寸.jpg",
                "一寸.png",
                "一寸.pdf",
                "一寸_4R.jpg",
                "一寸_4R.png",
                "一寸_4R.pdf",
            ],
        )
        self.assertEqual(
            [dialog_call.args[3] for dialog_call in save_dialog.call_args_list],
            [
                JPEG_FILE_FILTER,
                PNG_FILE_FILTER,
                PDF_FILE_FILTER,
                JPEG_FILE_FILTER,
                PNG_FILE_FILTER,
                PDF_FILE_FILTER,
            ],
        )
        expected_render_call = call(
            self.window.finished_photo,
            target.width_mm,
            target.height_mm,
        )
        self.assertEqual(
            render_photo.call_args_list,
            [expected_render_call, expected_render_call, expected_render_call],
        )
        self.assertEqual(
            export_jpeg.call_args_list,
            [call(rendered_photo, paths[0]), call(self.window.sheet_image, paths[3])],
        )
        self.assertEqual(
            export_png.call_args_list,
            [call(rendered_photo, paths[1]), call(self.window.sheet_image, paths[4])],
        )
        self.assertEqual(
            export_pdf.call_args_list,
            [call(rendered_photo, paths[2]), call(self.window.sheet_image, paths[5])],
        )
        self.assertEqual(self.window.status_label.text(), f"相纸 PDF 已导出：{paths[5]}")

    def test_cancelled_export_actions_do_not_render_or_write(self) -> None:
        self.assertTrue(self.load_portrait())
        actions = (
            self.window.export_photo_jpeg_action,
            self.window.export_photo_png_action,
            self.window.export_photo_pdf_action,
            self.window.export_sheet_jpeg_action,
            self.window.export_sheet_png_action,
            self.window.export_sheet_pdf_action,
        )

        with (
            patch(
                "ui.main_window.QFileDialog.getSaveFileName",
                return_value=("", ""),
            ),
            patch("ui.main_window.render_photo") as render_photo,
            patch("ui.main_window.export_jpeg") as export_jpeg,
            patch("ui.main_window.export_png") as export_png,
            patch("ui.main_window.export_pdf") as export_pdf,
        ):
            for action in actions:
                action.trigger()

        render_photo.assert_not_called()
        export_jpeg.assert_not_called()
        export_png.assert_not_called()
        export_pdf.assert_not_called()

    def test_export_io_failures_are_reported_in_the_status_bar(self) -> None:
        self.assertTrue(self.load_portrait())
        cases = (
            (self.window.export_photo_jpeg_action, "export_jpeg", PermissionError("photo jpg")),
            (self.window.export_photo_png_action, "export_png", IOError("photo png")),
            (self.window.export_photo_pdf_action, "export_pdf", IOError("photo pdf")),
            (self.window.export_sheet_jpeg_action, "export_jpeg", IOError("sheet jpg")),
            (self.window.export_sheet_png_action, "export_png", PermissionError("sheet png")),
            (self.window.export_sheet_pdf_action, "export_pdf", IOError("sheet pdf")),
        )

        for action, function_name, error in cases:
            with self.subTest(function=function_name):
                with (
                    patch(
                        "ui.main_window.QFileDialog.getSaveFileName",
                        return_value=(str(Path(self.temp_dir.name) / "output"), ""),
                    ),
                    patch(f"ui.main_window.{function_name}", side_effect=error),
                ):
                    action.trigger()
                self.assertIn("导出", self.window.status_label.text())
                self.assertIn(str(error), self.window.status_label.text())

    def test_print_outcomes_update_status_and_show_relevant_warnings(self) -> None:
        self.assertTrue(self.load_portrait())

        platform_phrases = {
            "darwin": ("系统设置", "添加打印机", "导出 PDF"),
            "win32": ("打印机和扫描仪", "添加打印机", "Print Spooler", "导出 PDF"),
        }
        for platform, phrases in platform_phrases.items():
            previous_dialogs = self.window.findChildren(QMessageBox)
            with (
                self.subTest(platform=platform),
                patch("ui.printing.sys.platform", platform),
                patch(
                    "ui.main_window.print_sheet",
                    return_value=PrintOutcome.NO_PRINTER,
                ),
                patch("ui.main_window.QMessageBox.setWindowTitle") as set_window_title,
                patch("ui.main_window.QMessageBox.exec") as dialog_exec,
            ):
                QTest.mouseClick(self.window.print_button, Qt.MouseButton.LeftButton)
                self.assertEqual(self.window.status_label.text(), "没有可用打印机")
                dialogs = self.window.findChildren(QMessageBox)
                self.assertEqual(len(dialogs), len(previous_dialogs) + 1)
                dialog = dialogs[-1]
                self.assertEqual(dialog.icon(), QMessageBox.Icon.Information)
                self.assertEqual(dialog.text(), "没有找到打印机")
                self.assertEqual(dialog.informativeText(), no_printer_message())
                for phrase in phrases:
                    self.assertIn(phrase, dialog.informativeText())
                self.assertTrue(dialog.informativeText().endswith("。"))
                # Qt ignores QMessageBox window titles on macOS, including
                # offscreen; check the title requested for Windows instead.
                set_window_title.assert_called_once_with("没有找到打印机")
                dialog_exec.assert_called_once_with()

        previous_dialogs = self.window.findChildren(QMessageBox)
        with (
            patch(
                "ui.main_window.print_sheet",
                return_value=PrintOutcome.CANCELLED,
            ),
            patch("ui.main_window.QMessageBox.exec") as dialog_exec,
        ):
            QTest.mouseClick(self.window.print_button, Qt.MouseButton.LeftButton)
        dialog_exec.assert_not_called()
        self.assertEqual(self.window.findChildren(QMessageBox), previous_dialogs)
        self.assertEqual(self.window.status_label.text(), "已取消打印")

        cases = (
            (
                PrintOutcome.PAPER_MISMATCH,
                "纸型不符，未打印",
                "无法确认当前打印任务使用 6 寸相纸。"
                "请在所选打印机的「首选项」中将纸张大小设为 4R／4×6 英寸后重试。",
            ),
            (
                PrintOutcome.FAILED,
                "打印失败",
                "请检查打印机状态。如果要保存为 PDF，请确认输出路径可写。",
            ),
        )
        for outcome, status, guidance in cases:
            with (
                self.subTest(outcome=outcome),
                patch("ui.main_window.print_sheet", return_value=outcome),
                patch("ui.main_window.QMessageBox.warning") as warning,
            ):
                QTest.mouseClick(self.window.print_button, Qt.MouseButton.LeftButton)
                self.assertEqual(self.window.status_label.text(), status)
                warning.assert_called_once_with(self.window, status, guidance)

        with (
            patch(
                "ui.main_window.print_sheet",
                return_value=PrintOutcome.PRINTED,
            ),
            patch("ui.main_window.QMessageBox.exec") as dialog_exec,
        ):
            QTest.mouseClick(self.window.print_button, Qt.MouseButton.LeftButton)
        dialog_exec.assert_not_called()
        self.assertEqual(self.window.findChildren(QMessageBox), previous_dialogs)
        self.assertEqual(self.window.status_label.text(), "打印任务已提交给打印系统")

    def test_darkroom_workspace_uses_two_column_canvas_and_unified_inspector(self) -> None:
        inspector = getattr(self.window, "inspector_panel", None)
        status_bar = getattr(self.window, "status_bar", None)
        self.assertIsNotNone(inspector)
        self.assertIs(self.window.parameters_panel, inspector)
        self.assertIs(self.window.right_column, inspector)
        self.assertIsNotNone(status_bar)
        self.assertEqual(self.window.minimumWidth(), 1020)
        self.assertEqual(self.window.minimumHeight(), 660)

        self.window.resize(1200, 760)
        self.app.processEvents()

        self.assertEqual(self.window.preview_splitter.count(), 2)
        self.assertLess(self.window.original_card.x(), inspector.x())
        self.assertGreater(self.window.original_card.width(), inspector.width() * 2)
        self.assertGreaterEqual(inspector.width(), 316)
        self.assertLessEqual(inspector.width(), 440)
        self.assertEqual(status_bar.height(), 28)
        self.assertIs(self.window.status_label.parentWidget(), status_bar)
        self.assertIs(self.window.progress_bar.parentWidget(), status_bar)

        # Preview well sits above spec/background, which sit above side-by-side
        # spacing inputs and cut-lines toggle inside the unified inspector.
        ordered_rows = (
            self.window.preview_well,
            self.window.spec_combo,
            self.window.background_selector,
            self.window.gap_spin,
            self.window.cut_lines_check,
        )
        y_positions = []
        for control in ordered_rows:
            with self.subTest(control=control.objectName() or control.accessibleName()):
                top_left = control.mapTo(inspector, QPoint(0, 0))
                bottom_right = control.mapTo(
                    inspector,
                    control.rect().bottomRight(),
                )
                self.assertTrue(inspector.rect().contains(top_left))
                self.assertTrue(inspector.rect().contains(bottom_right))
                y_positions.append(top_left.y())
        self.assertEqual(y_positions, sorted(y_positions))

        # Gap and margin live side-by-side on the same horizontal row.
        self.assertEqual(
            self.window.gap_spin.mapTo(inspector, QPoint()).y(),
            self.window.margin_spin.mapTo(inspector, QPoint()).y(),
        )
        self.assertLess(
            self.window.gap_spin.mapTo(inspector, QPoint()).x(),
            self.window.margin_spin.mapTo(inspector, QPoint()).x(),
        )

        radio_widths = [
            radio.width()
            for radio in (
                self.window.original_background_radio,
                self.window.white_background_radio,
                self.window.blue_background_radio,
                self.window.red_background_radio,
            )
        ]
        self.assertLessEqual(max(radio_widths) - min(radio_widths), 1)

    def test_single_photo_preview_is_leftmost_and_selected_by_default(self) -> None:
        single_tab = self.window.single_tab_radio
        sheet_tab = self.window.sheet_tab_radio
        stack = self.window.preview_stack
        self.assertLess(single_tab.x(), sheet_tab.x())
        self.assertTrue(single_tab.isChecked())
        self.assertIs(stack.currentWidget(), self.window.crop_preview)

        self.assertTrue(self.load_portrait())
        self.assertIs(stack.currentWidget(), self.window.crop_preview)
        self.assertFalse(self.window.crop_preview.pixmap().isNull())
        self.assertIn("25 × 35 mm", self.window.preview_meta_label.text())

        QTest.mouseClick(sheet_tab, Qt.MouseButton.LeftButton)
        self.assertIs(stack.currentWidget(), self.window.sheet_preview)
        self.assertIn("102 × 152 mm", self.window.preview_meta_label.text())

        QTest.mouseClick(single_tab, Qt.MouseButton.LeftButton)
        self.assertIs(stack.currentWidget(), self.window.crop_preview)
        self.assertIn("25 × 35 mm", self.window.preview_meta_label.text())

    def test_sheet_count_is_integrated_inline_with_sheet_preview(self) -> None:
        self.assertTrue(self.load_portrait())
        self.window.sheet_tab_radio.click()

        self.assertEqual(self.window.count_label.text(), "共 12 张")
        self.assertFalse(self.window.count_label.isHidden())
        self.assertFalse(hasattr(self.window, "count_number_label"))
        self.assertEqual(
            self.window.spec_combo.itemData(0, Qt.ItemDataRole.UserRole),
            "25 × 35 mm",
        )
        self.assertIn("3列×4行", self.window.preview_meta_label.text())
        self.assertEqual(self.window.sheet_preview.objectName(), "paperPreview")
        # Paper shadow is painted directly at native Retina DPR rather than
        # through QGraphicsDropShadowEffect (which downsamples to 1x on Qt).
        self.assertTrue(self.window.sheet_preview.has_drop_shadow)
        self.assertIsNone(self.window.sheet_preview.graphicsEffect())
        self.assertEqual(
            self.window.sheet_preview.pixmap().devicePixelRatio(),
            max(self.window.sheet_preview.devicePixelRatioF(), 1.0),
        )

    def drag_crop_box(self, offset: QPointF) -> CropBox:
        crop_rect = self.window.crop_view._crop_rect_widget()
        start = crop_rect.center().toPoint()
        end = (crop_rect.center() + offset).toPoint()
        QTest.mousePress(
            self.window.crop_view, Qt.MouseButton.LeftButton, pos=start
        )
        QTest.mouseMove(self.window.crop_view, end)
        QTest.mouseRelease(
            self.window.crop_view, Qt.MouseButton.LeftButton, pos=end
        )
        self.app.processEvents()
        return self.window.crop_view.crop_box

    def press_undo(self, widget=None) -> None:
        QTest.keyClick(
            widget or self.window.crop_view,
            Qt.Key.Key_Z,
            Qt.KeyboardModifier.ControlModifier,
        )
        self.app.processEvents()

    def press_redo(self) -> None:
        QTest.keyClick(
            self.window.crop_view,
            Qt.Key.Key_Z,
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.ShiftModifier,
        )
        self.app.processEvents()

    def test_crop_drag_undoes_and_redoes_from_the_keyboard(self) -> None:
        self.assertTrue(self.load_portrait())
        automatic = self.window.crop_view.crop_box
        dragged = self.drag_crop_box(QPointF(12, 12))
        self.assertNotEqual(dragged, automatic)

        self.press_undo()
        self.assertEqual(self.window.crop_view.crop_box, automatic)
        self.assertEqual(
            self.window.cropped_original.size,
            self.window.crop_view.crop_pixel_size,
        )

        self.press_redo()
        self.assertEqual(self.window.crop_view.crop_box, dragged)
        # The AI box stays the reset target after a restored manual box.
        self.assertEqual(self.window.crop_view._automatic_box, automatic)

    def test_history_buttons_follow_the_stack_and_name_the_step(self) -> None:
        self.assertFalse(self.window.undo_button.isEnabled())
        self.assertFalse(self.window.redo_button.isEnabled())
        self.assertTrue(self.load_portrait())
        automatic = self.window.crop_view.crop_box
        self.drag_crop_box(QPointF(12, 12))

        self.assertTrue(self.window.undo_button.isEnabled())
        self.assertIn("撤销 裁剪框", self.window.undo_button.toolTip())
        QTest.mouseClick(self.window.undo_button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

        self.assertEqual(self.window.crop_view.crop_box, automatic)
        self.assertFalse(self.window.undo_button.isEnabled())
        self.assertTrue(self.window.redo_button.isEnabled())
        self.assertIn("重做 裁剪框", self.window.redo_button.toolTip())
        self.assertTrue(self.window.crop_view.hasFocus())

    def test_undoing_a_rotation_reuses_the_recorded_detection(self) -> None:
        self.assertTrue(self.load_portrait())
        automatic = self.window.crop_view.crop_box
        with patch("ui.main_window.detect_face", return_value=None):
            QTest.mouseClick(
                self.window.rotate_photo_right_button,
                Qt.MouseButton.LeftButton,
            )
        self.assertEqual(self.window._photo_rotation_quarters, 1)

        with patch("ui.main_window.detect_face") as detect:
            self.press_undo()
        detect.assert_not_called()

        self.assertEqual(self.window._photo_rotation_quarters, 0)
        self.assertEqual(self.window.source_image.size, (1000, 1200))
        self.assertEqual(self.window.crop_view.crop_box, automatic)
        self.assertEqual(self.window.face, self.face)

    def test_undoing_a_spec_change_brings_back_the_manual_crop(self) -> None:
        self.assertTrue(self.load_portrait())
        spec = self.window.spec_combo.currentText()
        dragged = self.drag_crop_box(QPointF(12, 12))

        self.window.spec_combo.setCurrentText("三寸")
        self.app.processEvents()
        self.assertNotEqual(self.window.crop_view.crop_box, dragged)

        self.press_undo()
        self.assertEqual(self.window.spec_combo.currentText(), spec)
        self.assertEqual(self.window.crop_view.crop_box, dragged)

    def test_undoing_a_background_change_reuses_the_matting(self) -> None:
        self.assertTrue(self.load_portrait())
        self.assertFalse(self.window.cut_lines_check.isChecked())

        def transparent_foreground(image: Image.Image) -> Image.Image:
            return Image.new("RGBA", image.size, (0, 0, 0, 0))

        with patch(
            "ui.matting_worker.extract_foreground",
            side_effect=transparent_foreground,
        ) as extract_foreground:
            QTest.mouseClick(
                self.window.white_background_radio, Qt.MouseButton.LeftButton
            )
            self.wait_until(lambda: not self.window.progress_bar.isVisible())
            # White switches cut lines on by itself; both undo as one step.
            self.assertTrue(self.window.cut_lines_check.isChecked())
            QTest.mouseClick(
                self.window.blue_background_radio, Qt.MouseButton.LeftButton
            )
            self.app.processEvents()

            self.press_undo()
            self.assertTrue(self.window.white_background_radio.isChecked())
            self.assertTrue(self.window.cut_lines_check.isChecked())
            self.assertEqual(
                self.window.finished_photo.getpixel((0, 0)), (255, 255, 255)
            )
            self.wait_until(
                lambda: self.window.background_selector.thumb_position == 1.0
            )

            self.press_undo()
            self.assertTrue(self.window.original_background_radio.isChecked())
            self.assertFalse(self.window.cut_lines_check.isChecked())
            self.assertIs(
                self.window.finished_photo, self.window.cropped_original
            )
            self.assertEqual(extract_foreground.call_count, 1)

    def test_a_burst_of_arrow_key_nudges_undoes_as_one_step(self) -> None:
        self.assertTrue(self.load_portrait())
        automatic = self.window.crop_view.crop_box
        self.window.crop_view.setFocus()
        for _ in range(3):
            QTest.keyClick(self.window.crop_view, Qt.Key.Key_Right)
        self.app.processEvents()
        self.assertEqual(
            self.window.crop_view.crop_box.left, automatic.left + 3
        )

        self.assertEqual(self.window.undo_stack.count(), 1)
        self.press_undo()
        self.assertEqual(self.window.crop_view.crop_box, automatic)

    def test_spin_box_steps_undo_as_one_step(self) -> None:
        self.assertTrue(self.load_portrait())
        self.window.gap_spin.setFocus()
        for _ in range(3):
            QTest.keyClick(self.window.gap_spin, Qt.Key.Key_Up)
        self.assertEqual(self.window.gap_spin.value(), 2.5)
        self.assertEqual(self.window.undo_stack.count(), 1)

        self.window.crop_view.setFocus()
        self.press_undo()
        self.assertEqual(self.window.gap_spin.value(), DEFAULT_SPACING_MM)
        self.assertEqual(self.window.count_label.text(), "共 12 张")

    def test_undo_keys_inside_a_text_field_stay_with_the_field(self) -> None:
        self.assertTrue(self.load_portrait())
        dragged = self.drag_crop_box(QPointF(12, 12))
        self.select_custom_spec()
        self.click_size_field(self.window.custom_width_spin)
        QTest.keyClicks(self.window.custom_width_spin, "30")
        index = self.window.undo_stack.index()

        self.press_undo(self.window.custom_width_spin)

        self.assertEqual(self.window.undo_stack.index(), index)
        self.assertEqual(self.window.spec_combo.currentText(), CUSTOM_SPEC_LABEL)
        self.assertNotEqual(self.window.crop_view.crop_box, dragged)

    def test_rejected_custom_sizes_are_not_recorded(self) -> None:
        self.assertTrue(self.load_portrait())
        self.select_custom_spec()
        self.assertEqual(self.window.undo_stack.count(), 1)

        self.type_into(self.window.custom_width_spin, "5")
        self.assertTrue(self.window._custom_size_error)
        self.assertEqual(self.window.undo_stack.count(), 1)

        self.type_into(self.window.custom_width_spin, "30")
        self.type_into(self.window.custom_height_spin, "40")
        self.assertEqual(self.window.undo_stack.count(), 3)
        self.window.crop_view.setFocus()
        self.press_undo()
        self.assertEqual(self.window._custom_height_mm, None)
        self.assertEqual(self.window.custom_height_spin.text(), "")
        self.assertIsNone(self.window.crop_view.crop_box)

    def test_clearing_the_photo_can_be_undone(self) -> None:
        self.assertTrue(self.load_portrait())
        dragged = self.drag_crop_box(QPointF(12, 12))
        QTest.mouseClick(
            self.window.clear_photo_button, Qt.MouseButton.LeftButton
        )
        self.assertTrue(self.window.crop_view.pixmap().isNull())

        self.press_undo()
        self.assertEqual(self.window.crop_view.crop_box, dragged)
        self.assertIsNotNone(self.window.sheet_image)
        self.assertTrue(self.window.clear_photo_button.isEnabled())
        self.assertTrue(self.window.rotate_photo_right_button.isEnabled())

        self.press_redo()
        self.assertTrue(self.window.crop_view.pixmap().isNull())
        self.assertIsNone(self.window.sheet_image)
        self.assertFalse(self.window.clear_photo_button.isEnabled())

    def test_importing_a_photo_starts_a_fresh_history(self) -> None:
        self.window.spec_combo.setCurrentText("三寸")
        self.assertTrue(self.window.undo_button.isEnabled())

        self.assertTrue(self.load_portrait())

        self.assertFalse(self.window.undo_stack.canUndo())
        self.assertFalse(self.window.undo_button.isEnabled())
        self.drag_crop_box(QPointF(12, 12))
        self.press_undo()
        self.assertFalse(self.window.undo_stack.canUndo())
        self.assertEqual(self.window.spec_combo.currentText(), "三寸")

    def test_falling_back_after_a_matting_failure_is_not_a_step(self) -> None:
        self.assertTrue(self.load_portrait())
        with patch(
            "ui.matting_worker.extract_foreground",
            side_effect=RuntimeError("model failed"),
        ):
            QTest.mouseClick(
                self.window.blue_background_radio, Qt.MouseButton.LeftButton
            )
            self.wait_until(self.window.original_background_radio.isChecked)
            self.wait_until(lambda: not self.window.progress_bar.isVisible())

        self.assertEqual(self.window.undo_stack.count(), 1)
        self.assertEqual(self.window.undo_stack.undoText(), "底色")
        self.drag_crop_box(QPointF(12, 12))
        self.press_undo()
        self.assertTrue(self.window.original_background_radio.isChecked())

    def press_shortcut(self, key: Qt.Key, *, shift: bool = False) -> None:
        modifiers = Qt.KeyboardModifier.ControlModifier
        if shift:
            modifiers |= Qt.KeyboardModifier.ShiftModifier
        QTest.keyClick(self.window.crop_view, key, modifiers)
        self.app.processEvents()

    def test_open_shortcut_imports_a_photo(self) -> None:
        with patch(
            "ui.main_window.QFileDialog.getOpenFileName",
            return_value=(str(self.image_path), ""),
        ) as open_dialog, patch(
            "ui.main_window.detect_face", return_value=self.detection
        ):
            self.press_shortcut(Qt.Key.Key_O)

        open_dialog.assert_called_once()
        self.assertIsNotNone(self.window.sheet_image)

    def test_print_shortcut_waits_for_a_sheet(self) -> None:
        with patch(
            "ui.main_window.print_sheet", return_value=PrintOutcome.PRINTED
        ) as print_sheet:
            self.press_shortcut(Qt.Key.Key_P)
            print_sheet.assert_not_called()

            self.assertTrue(self.load_portrait())
            self.press_shortcut(Qt.Key.Key_P)

        print_sheet.assert_called_once()
        self.assertEqual(self.window.status_label.text(), "打印任务已提交给打印系统")

    def test_rotation_shortcuts_follow_preview(self) -> None:
        self.press_shortcut(Qt.Key.Key_R)
        self.assertEqual(self.window._photo_rotation_quarters, 0)

        self.assertTrue(self.load_portrait())
        with patch("ui.main_window.detect_face", return_value=None):
            self.press_shortcut(Qt.Key.Key_R)
            self.assertEqual(self.window._photo_rotation_quarters, 1)
            self.press_shortcut(Qt.Key.Key_L)
            self.press_shortcut(Qt.Key.Key_L)
        self.assertEqual(self.window._photo_rotation_quarters, 3)

    def test_export_shortcuts_open_the_menu_and_advanced_export(self) -> None:
        with patch.object(self.window.export_button, "showMenu") as show_menu:
            self.press_shortcut(Qt.Key.Key_E)
            show_menu.assert_not_called()

            self.assertTrue(self.load_portrait())
            self.press_shortcut(Qt.Key.Key_E)
        show_menu.assert_called_once()

        with patch("ui.main_window.AdvancedExportDialog") as dialog_class:
            dialog_class.return_value.exec.return_value = (
                QDialog.DialogCode.Rejected
            )
            self.press_shortcut(Qt.Key.Key_E, shift=True)
        dialog_class.assert_called_once()

    def test_buttons_name_their_shortcuts(self) -> None:
        for widget, action in (
            (self.window.import_button, self.window.import_action),
            (self.window.export_button, self.window.export_menu_action),
            (self.window.print_button, self.window.print_action),
            (self.window.rotate_photo_left_button, self.window.rotate_left_action),
            (
                self.window.rotate_photo_right_button,
                self.window.rotate_right_action,
            ),
            (self.window.undo_button, self.window.undo_action),
        ):
            with self.subTest(action=action.text()):
                hint = action.shortcut().toString(
                    QKeySequence.SequenceFormat.NativeText
                )
                self.assertTrue(hint)
                self.assertTrue(widget.toolTip().endswith(f"（{hint}）"))

    def test_mac_menu_bar_lists_the_shortcut_actions(self) -> None:
        # The menu bar is only built under Cocoa; build it here to check it.
        self.window._build_menu_bar()
        menus = {
            action.text(): action.menu()
            for action in self.window.menuBar().actions()
        }

        self.assertEqual(list(menus), ["文件", "编辑", "照片"])
        file_actions = menus["文件"].actions()
        self.assertIs(file_actions[0], self.window.import_action)
        self.assertIs(file_actions[-1], self.window.print_action)
        self.assertIn(
            self.window.advanced_export_action,
            file_actions[1].menu().actions(),
        )
        self.assertEqual(
            menus["编辑"].actions(),
            [self.window.undo_action, self.window.redo_action],
        )
        self.assertEqual(
            menus["照片"].actions(),
            [self.window.rotate_left_action, self.window.rotate_right_action],
        )



if __name__ == "__main__":
    unittest.main()
