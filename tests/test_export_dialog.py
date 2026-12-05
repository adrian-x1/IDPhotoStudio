import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QDialog

from core.export import estimate_export_bytes, resample_to_dpi
from core.units import px_to_mm
from ui.export_dialog import BYTES_PER_LIMIT_KB, AdvancedExportDialog


class AdvancedExportDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.photo = Image.new("RGB", (295, 413), "white")
        self.dialog = AdvancedExportDialog(
            photo_image=self.photo,
            photo_size_mm=(25, 35),
        )

    def tearDown(self) -> None:
        self.dialog.close()
        self.dialog.deleteLater()
        self.app.processEvents()

    def test_defaults_match_existing_export_pipeline(self) -> None:
        options = self.dialog.options()

        self.assertEqual(options.format, "JPG")
        self.assertEqual(options.quality, 95)
        self.assertEqual(options.dpi, 300)
        self.assertTrue(self.dialog.dpi_combo.isEnabled())
        self.assertFalse(self.dialog.size_limit_check.isChecked())
        self.assertIsNone(options.max_kilobytes)
        self.assertEqual(self.dialog.quality_stack.currentIndex(), 0)
        self.assertIn("600 DPI 只是放大", self.dialog.dpi_note.text())

    def test_quality_page_follows_format_without_changing_height(self) -> None:
        sequence = ("JPG", "PNG", "PDF", "PNG", "JPG")
        heights = []
        for fmt in sequence:
            with self.subTest(format=fmt):
                self.dialog.format_combo.setCurrentText(fmt)
                expected_page = 1 if fmt == "PNG" else 0
                self.assertEqual(
                    self.dialog.quality_stack.currentIndex(),
                    expected_page,
                )
                if fmt == "PNG":
                    self.assertIn("无损", self.dialog.png_quality_note.text())
                heights.append(self.dialog.sizeHint().height())

        self.assertEqual(len(set(heights)), 1)

    def test_png_options_keep_current_quality_value(self) -> None:
        self.dialog.quality_slider.setValue(83)
        self.dialog.format_combo.setCurrentText("PNG")

        self.assertEqual(self.dialog.options().quality, 83)

    def test_quality_row_uses_format_neutral_label(self) -> None:
        self.assertEqual(self.dialog.quality_label.text(), "图像质量")
        self.assertEqual(self.dialog.quality_slider.accessibleName(), "图像质量")

    def test_dialog_exposes_no_sheet_or_cut_line_controls(self) -> None:
        self.assertFalse(hasattr(self.dialog, "object_combo"))
        self.assertFalse(hasattr(self.dialog, "cut_lines_check"))

        image, size = self.dialog.selected_image_and_size()
        self.assertIs(image, self.photo)
        self.assertEqual(size, (25, 35))

    def test_fixed_pixel_size_locks_dpi_at_native_300(self) -> None:
        dialog = AdvancedExportDialog(
            photo_image=Image.new("RGB", (480, 640), "white"),
            photo_size_mm=(px_to_mm(480), px_to_mm(640)),
            fixed_pixel_size=(480, 640),
        )
        self.addCleanup(dialog.deleteLater)

        self.assertFalse(dialog.dpi_combo.isEnabled())
        self.assertEqual(dialog.options().dpi, 300)
        self.assertIn("480×640 px", dialog.dpi_note.text())
        image, (width_mm, height_mm) = dialog.selected_image_and_size()
        prepared = resample_to_dpi(
            image, width_mm, height_mm, dialog.options().dpi
        )
        self.assertEqual(prepared.size, (480, 640))

    def noisy_dialog(self) -> AdvancedExportDialog:
        # Noise compresses to roughly 9 KB at quality 10 and 155 KB at 95.
        dialog = AdvancedExportDialog(
            photo_image=Image.effect_noise((480, 640), 10).convert("RGB"),
            photo_size_mm=(px_to_mm(480), px_to_mm(640)),
            fixed_pixel_size=(480, 640),
        )
        self.addCleanup(dialog.deleteLater)
        return dialog

    def wait_for_estimate(self, dialog: AdvancedExportDialog) -> None:
        timeout = QSignalSpy(dialog._estimate_timer.timeout)
        self.assertTrue(timeout.wait(5000), "The export estimate timer did not fire")

    def test_size_limit_picks_the_quality_and_takes_over_the_slider(
        self,
    ) -> None:
        dialog = self.noisy_dialog()
        dialog.size_limit_check.setChecked(True)
        dialog.size_limit_spin.setValue(50)
        self.assertFalse(dialog.quality_slider.isEnabled())
        self.assertEqual(dialog.quality_value_label.text(), "自动")

        self.wait_for_estimate(dialog)
        options = dialog.options()

        self.assertEqual(options.max_kilobytes, 50)
        self.assertNotEqual(options.quality, dialog.quality_slider.value())
        self.assertEqual(dialog.quality_value_label.text(), str(options.quality))
        image, (width_mm, height_mm) = dialog.selected_image_and_size()
        prepared = resample_to_dpi(image, width_mm, height_mm, options.dpi)
        written = estimate_export_bytes(
            prepared, "JPG", quality=options.quality, dpi=options.dpi
        )
        self.assertLessEqual(written, 50 * BYTES_PER_LIMIT_KB)
        self.assertTrue(dialog.save_button.isEnabled())

        dialog.size_limit_check.setChecked(False)
        self.assertTrue(dialog.quality_slider.isEnabled())
        self.assertEqual(dialog.options().quality, 95)
        self.assertIsNone(dialog.options().max_kilobytes)

    def test_unreachable_size_limit_blocks_export(self) -> None:
        dialog = self.noisy_dialog()
        dialog.size_limit_check.setChecked(True)
        dialog.size_limit_spin.setValue(5)
        self.wait_for_estimate(dialog)

        self.assertEqual(dialog.estimate_value_label.text(), "最低质量也超出上限")
        self.assertFalse(dialog.save_button.isEnabled())
        dialog.accept()
        self.assertNotEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_export_inside_the_debounce_window_uses_a_fresh_fit(self) -> None:
        dialog = self.noisy_dialog()
        dialog.size_limit_check.setChecked(True)
        dialog.size_limit_spin.setValue(30)
        self.assertTrue(dialog._estimate_timer.isActive())

        dialog.accept()

        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        options = dialog.options()
        image, (width_mm, height_mm) = dialog.selected_image_and_size()
        prepared = resample_to_dpi(image, width_mm, height_mm, options.dpi)
        self.assertLessEqual(
            estimate_export_bytes(
                prepared, "JPG", quality=options.quality, dpi=options.dpi
            ),
            30 * BYTES_PER_LIMIT_KB,
        )

    def test_png_ignores_the_size_limit(self) -> None:
        dialog = self.noisy_dialog()
        dialog.size_limit_check.setChecked(True)
        dialog.format_combo.setCurrentText("PNG")

        self.assertIsNone(dialog.options().max_kilobytes)
        self.assertEqual(dialog.quality_stack.currentIndex(), 1)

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
            self.dialog.format_combo.setCurrentText("PDF")
            self.dialog.quality_slider.setValue(91)
            self.dialog.quality_slider.setValue(83)
            self.dialog.dpi_combo.setCurrentIndex(
                self.dialog.dpi_combo.findData(200)
            )
            self.assertTrue(self.dialog._estimate_timer.isActive())
            self.assertEqual(self.dialog.estimate_value_label.text(), "正在估算…")

            self.wait_for_estimate(self.dialog)

        resample.assert_called_once_with(
            self.photo,
            25,
            35,
            200,
        )
        estimate.assert_called_once_with(
            prepared,
            "PDF",
            dpi=200,
            quality=83,
        )
        self.assertEqual(self.dialog.estimate_value_label.text(), "1.5 KB")


if __name__ == "__main__":
    unittest.main()
