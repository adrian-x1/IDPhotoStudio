import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ui.export_dialog import (
    ESTIMATE_DEBOUNCE_MS,
    PHOTO_OBJECT,
    SHEET_OBJECT,
    AdvancedExportDialog,
)


class AdvancedExportDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.photo = Image.new("RGB", (295, 413), "white")
        self.sheet_without_lines = Image.new("RGB", (1205, 1795), "white")
        self.sheet_with_lines = self.sheet_without_lines.copy()
        self.dialog = AdvancedExportDialog(
            photo_image=self.photo,
            photo_size_mm=(25, 35),
            sheet_images={
                False: self.sheet_without_lines,
                True: self.sheet_with_lines,
            },
            sheet_size_mm=(102, 152),
            cut_lines_checked=True,
        )

    def tearDown(self) -> None:
        self.dialog.close()
        self.dialog.deleteLater()
        self.app.processEvents()

    def test_defaults_match_existing_export_pipeline(self) -> None:
        options = self.dialog.options()

        self.assertEqual(options.object_kind, SHEET_OBJECT)
        self.assertEqual(options.format, "JPG")
        self.assertEqual(options.quality, 95)
        self.assertEqual(options.dpi, 300)
        self.assertTrue(options.draw_cut_lines)
        self.assertTrue(self.dialog.quality_slider.isEnabled())
        self.assertTrue(self.dialog.cut_lines_check.isEnabled())
        self.assertIn("600 DPI 只是放大", self.dialog.dpi_note.text())

    def test_format_and_object_control_dependent_options(self) -> None:
        self.dialog.format_combo.setCurrentText("PNG")
        self.dialog.object_combo.setCurrentIndex(
            self.dialog.object_combo.findData(PHOTO_OBJECT)
        )

        self.assertFalse(self.dialog.quality_slider.isEnabled())
        self.assertFalse(self.dialog.cut_lines_check.isEnabled())
        image, size = self.dialog.selected_image_and_size()
        self.assertIs(image, self.photo)
        self.assertEqual(size, (25, 35))

    def test_sheet_cut_line_choice_selects_matching_source_image(self) -> None:
        self.dialog.cut_lines_check.setChecked(False)
        image, size = self.dialog.selected_image_and_size()

        self.assertIs(image, self.sheet_without_lines)
        self.assertEqual(size, (102, 152))

    def test_rapid_parameter_changes_debounce_one_estimate(self) -> None:
        prepared = Image.new("RGB", (100, 100), "white")
        with (
            patch(
                "ui.export_dialog.resample_to_dpi",
                return_value=prepared,
            ) as resample,
            patch(
                "ui.export_dialog.estimate_export_bytes",
                return_value=1536,
            ) as estimate,
        ):
            self.dialog.quality_slider.setValue(91)
            self.dialog.quality_slider.setValue(83)
            self.dialog.dpi_combo.setCurrentIndex(
                self.dialog.dpi_combo.findData(200)
            )
            self.assertTrue(self.dialog._estimate_timer.isActive())
            self.assertEqual(self.dialog.estimate_value_label.text(), "正在估算…")

            QTest.qWait(ESTIMATE_DEBOUNCE_MS + 50)
            self.app.processEvents()

        resample.assert_called_once_with(
            self.sheet_with_lines,
            102,
            152,
            200,
        )
        estimate.assert_called_once_with(
            prepared,
            "JPG",
            dpi=200,
            quality=83,
        )
        self.assertEqual(self.dialog.estimate_value_label.text(), "1.5 KB")

    def test_requires_at_least_one_available_object(self) -> None:
        with self.assertRaisesRegex(ValueError, "at least one image"):
            AdvancedExportDialog(
                photo_image=None,
                photo_size_mm=None,
                sheet_images=None,
                sheet_size_mm=None,
                cut_lines_checked=False,
            )

    def test_photo_only_dialog_uses_photo_and_disables_cut_lines(self) -> None:
        dialog = AdvancedExportDialog(
            photo_image=self.photo,
            photo_size_mm=(25, 35),
            sheet_images=None,
            sheet_size_mm=None,
            cut_lines_checked=True,
        )
        try:
            self.assertEqual(dialog.options().object_kind, PHOTO_OBJECT)
            self.assertFalse(dialog.cut_lines_check.isEnabled())
            image, size = dialog.selected_image_and_size()
            self.assertIs(image, self.photo)
            self.assertEqual(size, (25, 35))
        finally:
            dialog.close()
            dialog.deleteLater()


if __name__ == "__main__":
    unittest.main()
