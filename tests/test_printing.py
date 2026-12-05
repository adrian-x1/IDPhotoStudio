import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QSize, QSizeF
from PySide6.QtGui import QColorSpace, QPageLayout, QPageSize, QPainter
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPrintSupport import QPrintDialog, QPrinter, QPrinterInfo
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLabel

from core.layout import LayoutResult, solve_layout
from core.units import mm_to_px
from ui import printing as printing_module
from ui.printing import PrintOutcome, print_sheet


class PrintingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        platform = patch("ui.printing.sys", SimpleNamespace(platform="darwin"))
        platform.start()
        self.addCleanup(platform.stop)

    def print_to_pdf(
        self,
        path: Path,
        layout: LayoutResult,
        *,
        page_size: QPageSize | None = None,
        orientation: QPageLayout.Orientation | None = None,
    ) -> PrintOutcome:
        sheet = Image.new(
            "RGB",
            (mm_to_px(layout.paper_width_mm), mm_to_px(layout.paper_height_mm)),
            (67, 142, 219),
        )

        def accept_dialog(dialog: QPrintDialog) -> QDialog.DialogCode:
            printer = dialog.printer()
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            printer.setOutputFileName(str(path))
            if page_size is not None:
                self.assertTrue(printer.setPageSize(page_size))
            if orientation is not None:
                self.assertTrue(printer.setPageOrientation(orientation))
            return QDialog.DialogCode.Accepted

        with (
            patch.object(QPrinterInfo, "availablePrinters", return_value=[object()]),
            patch.object(QPrintDialog, "exec", accept_dialog),
        ):
            return print_sheet(sheet, layout)

    def assert_pdf_page(self, path: Path, width_pt: int, height_pt: int) -> None:
        # Loading from memory avoids keeping a Windows handle to the temp file.
        buffer = QBuffer()
        buffer.setData(QByteArray(path.read_bytes()))
        self.assertTrue(buffer.open(QIODevice.OpenModeFlag.ReadOnly))
        document = QPdfDocument(self.app)
        try:
            document.load(buffer)
            self.assertIs(document.error(), QPdfDocument.Error.None_)
            self.assertEqual(document.pageCount(), 1)
            size = document.pagePointSize(0)
            self.assertAlmostEqual(size.width(), width_pt, delta=0.5)
            self.assertAlmostEqual(size.height(), height_pt, delta=0.5)
            center = document.render(0, QSize(32, 32)).pixelColor(16, 16)
            self.assertGreater(center.blue(), center.red() + 100)
        finally:
            document.close()
            document.deleteLater()

    def test_windows_selects_driver_4x6_paper_before_its_native_dialog(self) -> None:
        sheet = Image.new("RGB", (1795, 1205), "white")
        layout = solve_layout(55, 84)
        a4 = QPageSize(QPageSize.PageSizeId.A4)
        four_by_six = QPageSize(QSizeF(4, 6), QPageSize.Unit.Inch, "Driver Photo")
        office = MagicMock(spec=QPrinterInfo)
        office.supportedPageSizes.return_value = [a4]
        office.supportsCustomPageSizes.return_value = False
        photo = MagicMock(spec=QPrinterInfo)
        photo.supportedPageSizes.return_value = [a4, four_by_six]
        photo.printerName.return_value = "Photo Printer"
        photo.isDefault.return_value = True

        def accept_preset(dialog: QDialog) -> QDialog.DialogCode:
            self.assertEqual(dialog.windowTitle(), "打印 6 寸相纸")
            self.assertIn("152 × 102 mm · 横向", dialog.findChildren(QLabel)[1].text())
            printers = dialog.findChild(QComboBox)
            self.assertEqual(printers.count(), 1)
            self.assertEqual(printers.currentText(), "Photo Printer")
            return QDialog.DialogCode.Accepted

        with (
            patch("ui.printing.sys.platform", "win32"),
            patch.object(QPrinterInfo, "availablePrinters", return_value=[office, photo]),
            patch.object(QDialog, "exec", accept_preset),
            patch("ui.printing.QPrinter") as printer_class,
            patch("ui.printing.QPrintDialog") as native_dialog,
        ):
            def check_native(printer, parent):
                printer.setPageSize.assert_called_once_with(four_by_six)
                printer.setPageOrientation.assert_called_once_with(
                    QPageLayout.Orientation.Landscape
                )
                return MagicMock(exec=MagicMock(return_value=QDialog.DialogCode.Rejected))

            native_dialog.side_effect = check_native
            self.assertIs(print_sheet(sheet, layout), PrintOutcome.CANCELLED)
            printer_class.assert_called_once_with(
                photo, printer_class.PrinterMode.HighResolution
            )
            native_dialog.assert_called_once()

    def test_windows_skips_native_dialog_with_only_incompatible_paper(self) -> None:
        office = MagicMock(spec=QPrinterInfo)
        office.supportedPageSizes.return_value = [QPageSize(QPageSize.PageSizeId.A4)]
        office.supportsCustomPageSizes.return_value = False

        with (
            patch("ui.printing.sys.platform", "win32"),
            patch.object(QPrinterInfo, "availablePrinters", return_value=[office]),
            patch("ui.printing.QPrintDialog") as native_dialog,
        ):
            outcome = print_sheet(Image.new("RGB", (1205, 1795)), solve_layout(25, 35))
        self.assertIs(outcome, PrintOutcome.NO_4R_PRINTER)
        native_dialog.assert_not_called()

    def test_reports_no_printer_without_opening_a_dialog(self) -> None:
        sheet = Image.new("RGB", (1205, 1795), "white")
        layout = solve_layout(25, 35)

        with (
            patch("ui.printing.QPrinterInfo.availablePrinters", return_value=[]),
            patch("ui.printing.QPrinter") as printer,
            patch.object(QPrintDialog, "exec") as dialog_exec,
        ):
            outcome = print_sheet(sheet, layout)

        self.assertIs(outcome, PrintOutcome.NO_PRINTER)
        printer.assert_not_called()
        dialog_exec.assert_not_called()

    def test_prepared_print_image_is_opaque_srgb_300dpi_and_preserves_blue(
        self,
    ) -> None:
        prepare_print_image = getattr(
            printing_module,
            "_prepare_print_image",
            None,
        )
        self.assertIsNotNone(prepare_print_image)
        if prepare_print_image is None:
            return
        source = Image.new("RGBA", (24, 36), (67, 142, 219, 128))

        qimage = prepare_print_image(source)

        expected_srgb = QColorSpace(QColorSpace.NamedColorSpace.SRgb)
        self.assertFalse(qimage.hasAlphaChannel())
        self.assertTrue(qimage.colorSpace().isValid())
        self.assertEqual(qimage.colorSpace(), expected_srgb)
        self.assertEqual(qimage.dotsPerMeterX(), 11811)
        self.assertEqual(qimage.dotsPerMeterY(), 11811)
        self.assertEqual(qimage.pixelColor(0, 0).getRgb()[:3], (67, 142, 219))

    def test_cancelled_dialog_does_not_draw(self) -> None:
        sheet = Image.new("RGB", (1205, 1795), "white")
        layout = solve_layout(25, 35)

        with (
            patch(
                "ui.printing.QPrinterInfo.availablePrinters",
                return_value=[object()],
            ),
            patch.object(
                QPrintDialog,
                "exec",
                return_value=QDialog.DialogCode.Rejected,
            ),
            patch("ui.printing.QPainter") as painter_class,
        ):
            outcome = print_sheet(sheet, layout)

        self.assertIs(outcome, PrintOutcome.CANCELLED)
        painter_class.assert_not_called()

    def test_enables_full_page_before_requesting_zero_margins(self) -> None:
        sheet = Image.new("RGB", (1205, 1795), "white")
        layout = solve_layout(25, 35)

        with (
            patch(
                "ui.printing.QPrinterInfo.availablePrinters",
                return_value=[object()],
            ),
            patch("ui.printing.QPrinter") as printer_class,
            patch("ui.printing.QPrintDialog") as dialog_class,
        ):
            dialog_class.return_value.exec.return_value = QDialog.DialogCode.Rejected
            outcome = print_sheet(sheet, layout)

        self.assertIs(outcome, PrintOutcome.CANCELLED)
        method_names = [call[0] for call in printer_class.return_value.method_calls]
        self.assertLess(
            method_names.index("setFullPage"),
            method_names.index("setPageMargins"),
        )

    def test_prints_full_page_in_the_layout_orientation(self) -> None:
        cases = (
            (solve_layout(25, 35), QPageLayout.Orientation.Portrait),
            (solve_layout(55, 84), QPageLayout.Orientation.Landscape),
        )

        for layout, expected_orientation in cases:
            with self.subTest(orientation=expected_orientation):
                sheet = Image.new(
                    "RGB",
                    (
                        1795 if layout.paper_width_mm > layout.paper_height_mm else 1205,
                        1205 if layout.paper_width_mm > layout.paper_height_mm else 1795,
                    ),
                    "white",
                )
                with (
                    patch(
                        "ui.printing.QPrinterInfo.availablePrinters",
                        return_value=[object()],
                    ),
                    patch.object(
                        QPrintDialog,
                        "exec",
                        return_value=QDialog.DialogCode.Accepted,
                    ),
                    patch("ui.printing.QPainter") as painter_class,
                ):
                    painter_class.RenderHint = QPainter.RenderHint
                    outcome = print_sheet(sheet, layout)

                self.assertIs(outcome, PrintOutcome.PRINTED)
                painter = painter_class.return_value
                painter.begin.assert_called_once()
                printer = painter.begin.call_args.args[0]
                page_layout = printer.pageLayout()
                self.assertTrue(printer.fullPage())
                self.assertIs(page_layout.orientation(), expected_orientation)

                page_size = page_layout.pageSize().size(QPageSize.Unit.Millimeter)
                self.assertAlmostEqual(page_size.width(), 102.0, delta=0.01)
                self.assertAlmostEqual(page_size.height(), 152.0, delta=0.01)

                margins = page_layout.margins(QPageLayout.Unit.Millimeter)
                self.assertEqual(
                    (margins.left(), margins.top(), margins.right(), margins.bottom()),
                    (0.0, 0.0, 0.0, 0.0),
                )

                painter.setRenderHint.assert_called_once_with(
                    QPainter.RenderHint.SmoothPixmapTransform,
                    True,
                )
                painter.drawImage.assert_called_once()
                painter.end.assert_called_once_with()
                target, qimage, source = painter.drawImage.call_args.args
                dpi = printer.resolution()
                self.assertEqual(
                    target.center(), page_layout.fullRectPixels(dpi).center()
                )
                self.assertEqual(
                    (target.width(), target.height()),
                    (
                        mm_to_px(layout.paper_width_mm, dpi),
                        mm_to_px(layout.paper_height_mm, dpi),
                    ),
                )
                self.assertEqual((qimage.width(), qimage.height()), sheet.size)
                self.assertEqual(source, qimage.rect())

    def test_writes_4r_pdf_in_both_orientations(self) -> None:
        cases = (
            (solve_layout(25, 35), (289, 431)),
            (solve_layout(55, 84), (431, 289)),
        )
        with TemporaryDirectory() as temp_dir:
            for layout, page_points in cases:
                with self.subTest(layout=layout):
                    path = Path(temp_dir) / f"{page_points[0]}.pdf"
                    self.assertIs(self.print_to_pdf(path, layout), PrintOutcome.PRINTED)
                    self.assert_pdf_page(path, *page_points)

    def test_accepts_equivalent_paper_sizes_with_different_names(self) -> None:
        cases = (
            (QPageSize(QSizeF(102, 152), QPageSize.Unit.Millimeter, "Photo"), (289, 431)),
            (QPageSize(QSizeF(4, 6), QPageSize.Unit.Inch, "4 × 6"), (288, 432)),
        )
        layout = solve_layout(25, 35)
        with TemporaryDirectory() as temp_dir:
            for page_size, page_points in cases:
                with self.subTest(name=page_size.name()):
                    path = Path(temp_dir) / f"{page_points[0]}.pdf"
                    outcome = self.print_to_pdf(path, layout, page_size=page_size)
                    self.assertIs(outcome, PrintOutcome.PRINTED)
                    self.assert_pdf_page(path, *page_points)

    def test_rejects_a4_selected_in_the_dialog_without_writing_pdf(self) -> None:
        layout = solve_layout(25, 35)
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "a4.pdf"
            outcome = self.print_to_pdf(
                path, layout, page_size=QPageSize(QPageSize.PageSizeId.A4)
            )
            self.assertIs(outcome, PrintOutcome.PAPER_MISMATCH)
            self.assertFalse(path.exists())

    def test_rejects_wrong_orientation_without_writing_pdf(self) -> None:
        layout = solve_layout(25, 35)
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "wrong-orientation.pdf"
            outcome = self.print_to_pdf(
                path, layout, orientation=QPageLayout.Orientation.Landscape
            )
            self.assertIs(outcome, PrintOutcome.PAPER_MISMATCH)
            self.assertFalse(path.exists())

    def test_reports_failure_when_the_pdf_parent_directory_does_not_exist(self) -> None:
        layout = solve_layout(25, 35)
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "missing" / "sheet.pdf"
            self.assertIs(self.print_to_pdf(path, layout), PrintOutcome.FAILED)
            self.assertFalse(path.exists())

    def test_reports_detectable_failures_when_finishing(self) -> None:
        cases = (
            (False, QPrinter.PrinterState.Idle),
            (True, QPrinter.PrinterState.Error),
            (True, QPrinter.PrinterState.Aborted),
        )
        layout = solve_layout(25, 35)
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "sheet.pdf"
            for finished, state in cases:
                with (
                    self.subTest(finished=finished, state=state),
                    patch.object(printing_module, "QPainter") as painter_class,
                    patch.object(QPrinter, "printerState", return_value=state),
                ):
                    painter = painter_class.return_value
                    painter.begin.return_value = True
                    painter.end.return_value = finished
                    outcome = self.print_to_pdf(path, layout)
                    self.assertIs(outcome, PrintOutcome.FAILED)
                    painter.end.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
