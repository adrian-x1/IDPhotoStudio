import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QMarginsF, QRectF, QSize, QSizeF
from PySide6.QtGui import QColorSpace, QPageLayout, QPageSize, QPainter
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPrintSupport import QPrintDialog, QPrinter, QPrinterInfo
from PySide6.QtWidgets import QApplication, QDialog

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
        sheet: Image.Image | None = None,
    ) -> PrintOutcome:
        sheet = sheet or Image.new(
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
            patch.object(QPrinterInfo, "availablePrinters", return_value=[QPrinterInfo()]),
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

    def fake_printer(
        self,
        name: str,
        pages: list[QPageSize],
        *,
        default: bool = False,
    ) -> MagicMock:
        device = MagicMock(spec=QPrinterInfo)
        device.isNull.return_value = False
        device.printerName.return_value = name
        device.supportedPageSizes.return_value = pages
        device.supportsCustomPageSizes.return_value = False
        device.isDefault.return_value = default
        return device

    def open_native_dialog(
        self,
        devices: list[MagicMock],
        *,
        preferred: str = "",
        layout: LayoutResult | None = None,
    ) -> tuple[MagicMock, MagicMock]:
        """Run print_sheet up to a cancelled native dialog."""
        layout = layout or solve_layout(55, 84)
        with (
            patch.object(QPrinterInfo, "availablePrinters", return_value=devices),
            patch("ui.printing.QPrinter") as printer_class,
            patch("ui.printing.QPrintDialog") as native_dialog,
        ):
            printer_class.return_value.pageLayout.return_value = QPageLayout(
                QPageSize(QPageSize.PageSizeId.A4), QPageLayout.Orientation.Portrait, QMarginsF()
            )
            printer_class.return_value.pageRect.return_value = QRectF(0, 0, 210, 297)
            native_dialog.return_value.exec.return_value = QDialog.DialogCode.Rejected
            outcome = print_sheet(
                Image.new("RGB", (1795, 1205)), layout, preferred_printer=preferred
            )
        self.assertIs(outcome, PrintOutcome.CANCELLED)
        native_dialog.assert_called_once()
        return printer_class, printer_class.return_value

    def test_opens_one_native_dialog_preset_to_the_photo_printers_4x6_paper(
        self,
    ) -> None:
        a4 = QPageSize(QPageSize.PageSizeId.A4)
        four_by_six = QPageSize(QSizeF(4, 6), QPageSize.Unit.Inch, "Driver Photo")
        office = self.fake_printer("Office", [a4], default=True)
        photo = self.fake_printer("Photo Printer", [a4, four_by_six])

        for platform in ("win32", "darwin"):
            with self.subTest(platform=platform), patch(
                "ui.printing.sys.platform", platform
            ):
                printer_class, printer = self.open_native_dialog([office, photo])
                printer_class.assert_called_once_with(
                    photo, printer_class.PrinterMode.HighResolution
                )
                printer.setPageSize.assert_called_once_with(four_by_six)
                printer.setPageOrientation.assert_called_once_with(
                    QPageLayout.Orientation.Landscape
                )

    def test_preselects_the_last_used_printer_when_still_available(self) -> None:
        a4 = QPageSize(QPageSize.PageSizeId.A4)
        four_by_six = QPageSize(QSizeF(4, 6), QPageSize.Unit.Inch, "Driver Photo")
        office = self.fake_printer("Office", [a4], default=True)
        photo = self.fake_printer("Photo Printer", [four_by_six])

        printer_class, _ = self.open_native_dialog([photo, office], preferred="Office")
        self.assertIs(printer_class.call_args.args[0], office)

        printer_class, _ = self.open_native_dialog([photo, office], preferred="Gone")
        self.assertIs(printer_class.call_args.args[0], photo)

    def test_opens_native_dialog_even_without_4r_paper(self) -> None:
        office = self.fake_printer("Office", [QPageSize(QPageSize.PageSizeId.A4)])
        _, printer = self.open_native_dialog([office])
        printer.setPageSize.assert_not_called()
        printer.setPageOrientation.assert_called_once()

    def test_rejects_a4_after_switching_printers_without_overwriting_dialog_settings(self) -> None:
        a4 = QPageSize(QPageSize.PageSizeId.A4)
        four_by_six = QPageSize(QSizeF(4, 6), QPageSize.Unit.Inch, "Driver Photo")
        photo = self.fake_printer("Photo Printer", [four_by_six], default=True)
        names = ["Photo Printer"]

        def switch_printer() -> QDialog.DialogCode:
            names[0] = "Office"
            return QDialog.DialogCode.Accepted

        with (
            patch.object(QPrinterInfo, "availablePrinters", return_value=[photo]),
            patch("ui.printing.QPrinter") as printer_class,
            patch("ui.printing.QPrintDialog") as native_dialog,
            patch("ui.printing.QPainter") as painter_class,
        ):
            printer = printer_class.return_value
            printer.printerName.side_effect = lambda: names[0]
            printer.pageLayout.return_value = QPageLayout(
                a4, QPageLayout.Orientation.Portrait, QMarginsF()
            )
            printer.resolution.return_value = 300
            printer.printerState.return_value = QPrinter.PrinterState.Idle
            native_dialog.return_value.exec.side_effect = switch_printer
            painter_class.RenderHint = QPainter.RenderHint
            remembered = []
            outcome = print_sheet(
                Image.new("RGB", (1205, 1795)),
                solve_layout(25, 35),
                remember_printer=remembered.append,
            )

        self.assertIs(outcome, PrintOutcome.PAPER_MISMATCH)
        printer.setPageSize.assert_called_once_with(four_by_six)
        painter_class.assert_not_called()
        self.assertEqual(remembered, [])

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
                return_value=[QPrinterInfo()],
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
                return_value=[QPrinterInfo()],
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
                        return_value=[QPrinterInfo()],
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

    def test_rejects_a4_after_the_dialog_without_writing_pdf(self) -> None:
        layout = solve_layout(25, 35)
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "a4.pdf"
            outcome = self.print_to_pdf(
                path, layout, page_size=QPageSize(QPageSize.PageSizeId.A4)
            )
            self.assertIs(outcome, PrintOutcome.PAPER_MISMATCH)
            self.assertFalse(path.exists())

    def test_windows_compares_confirmed_qt_paper_with_device_dimensions(self) -> None:
        cases = (
            ((101.6, 152.4), PrintOutcome.PRINTED),
            ((210, 297), PrintOutcome.PAPER_MISMATCH),
            ((152.4, 101.6), PrintOutcome.PAPER_MISMATCH),
            ((0, 0), PrintOutcome.PAPER_MISMATCH),
        )
        layout = solve_layout(25, 35)
        a4 = QPageSize(QPageSize.PageSizeId.A4)
        four_by_six = QPageSize(QSizeF(4, 6), QPageSize.Unit.Inch, "Driver Photo")
        office = self.fake_printer("Photo Printer", [four_by_six], default=True)
        for device_mm, expected in cases:
            with (
                self.subTest(device_mm=device_mm),
                patch("ui.printing.sys.platform", "win32"),
                patch.object(QPrinterInfo, "availablePrinters", return_value=[office]),
                patch("ui.printing.QPrinter") as printer_class,
                patch("ui.printing.QPrintDialog") as native_dialog,
                patch("ui.printing.QPainter") as painter_class,
                patch("ui.printing._write_windows_print_log") as write_log,
            ):
                printer = printer_class.return_value
                printer_class.OutputFormat = QPrinter.OutputFormat
                printer_class.PrinterState = QPrinter.PrinterState
                printer.printerName.return_value = "Photo Printer"
                printer.outputFormat.return_value = QPrinter.OutputFormat.NativeFormat
                printer.resolution.return_value = 600
                printer.physicalDpiX.return_value = 600
                printer.physicalDpiY.return_value = 600
                printer.width.return_value = mm_to_px(device_mm[0], 600)
                printer.height.return_value = mm_to_px(device_mm[1], 600)
                printer.pageRect.return_value = QRectF(0, 0, 101.6, 152.4)
                printer.pageLayout.side_effect = [
                    QPageLayout(a4, QPageLayout.Orientation.Portrait, QMarginsF()),
                    QPageLayout(four_by_six, QPageLayout.Orientation.Portrait, QMarginsF()),
                ]
                printer.printerState.return_value = QPrinter.PrinterState.Idle
                native_dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
                painter_class.RenderHint = QPainter.RenderHint
                remembered = []
                self.assertIs(
                    print_sheet(Image.new("RGB", (1205, 1795)), layout, remember_printer=remembered.append),
                    expected,
                )
                write_log.assert_called_once()
                report = write_log.call_args.args[0]
                self.assertIn("A4", report)
                self.assertIn("Driver Photo", report)
                self.assertIn("pageRect", report)
                self.assertIn("Windows device", report)
                if expected == PrintOutcome.PRINTED:
                    painter_class.return_value.begin.assert_called_once_with(printer)
                    self.assertEqual(remembered, ["Photo Printer"])
                else:
                    painter_class.assert_not_called()
                    self.assertEqual(remembered, [])

    def test_rejects_paper_smaller_than_4r_without_writing_pdf(self) -> None:
        layout = solve_layout(25, 35)
        three_r = QPageSize(QSizeF(89, 127), QPageSize.Unit.Millimeter, "3R")
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "3r.pdf"
            outcome = self.print_to_pdf(path, layout, page_size=three_r)
            self.assertIs(outcome, PrintOutcome.PAPER_MISMATCH)
            self.assertFalse(path.exists())

    def test_turns_the_sheet_when_the_dialog_flips_the_orientation(self) -> None:
        layout = solve_layout(25, 35)
        sheet = Image.new("RGB", (1205, 1795), (67, 142, 219))
        sheet.paste((220, 30, 30), (0, 0, 1205, 180))  # red strip at the top
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "turned.pdf"
            outcome = self.print_to_pdf(
                path,
                layout,
                orientation=QPageLayout.Orientation.Landscape,
                sheet=sheet,
            )
            self.assertIs(outcome, PrintOutcome.PRINTED)
            self.assert_pdf_page(path, 431, 289)
            buffer = QBuffer()
            buffer.setData(QByteArray(path.read_bytes()))
            self.assertTrue(buffer.open(QIODevice.OpenModeFlag.ReadOnly))
            document = QPdfDocument(self.app)
            try:
                document.load(buffer)
                page = document.render(0, QSize(152, 102))
                # Turned clockwise: the top strip ends up on the right edge.
                self.assertGreater(page.pixelColor(150, 51).red(), 180)
                self.assertGreater(page.pixelColor(2, 51).blue(), 180)
            finally:
                document.close()
                document.deleteLater()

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
