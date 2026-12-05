"""Qt printing for completed 4R sheet images."""

from __future__ import annotations

from enum import Enum, auto
import sys

from PIL import Image
from PIL.ImageQt import ImageQt
from PySide6.QtCore import QMarginsF, QRect, QSizeF
from PySide6.QtGui import QColorSpace, QImage, QPageLayout, QPageSize, QPainter
from PySide6.QtPrintSupport import QPrintDialog, QPrinter, QPrinterInfo
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QWidget,
)

from core.export import OUTPUT_DPI
from core.layout import PAPER_4R_MM, LayoutResult
from core.units import mm_to_px


DOTS_PER_METRE_300_DPI = round(OUTPUT_DPI / 0.0254)
# Allow 4 × 6 inch paper (101.6 × 152.4 mm) and driver rounding.
PAPER_SIZE_TOLERANCE_MM = 0.5


class PrintOutcome(Enum):
    PRINTED = auto()  # Submitted to the print system.
    CANCELLED = auto()
    NO_PRINTER = auto()
    NO_4R_PRINTER = auto()
    PAPER_MISMATCH = auto()
    FAILED = auto()


def no_printer_message() -> str:
    """Explain how to add a printer or print an exported sheet instead."""
    if sys.platform == "darwin":
        return (
            "请到「系统设置 › 打印机与扫描仪」添加打印机。"
            "也可以先用「导出 › 6 寸相纸 › 导出 PDF」保存，再到其他设备打印。"
        )
    return (
        "请打开 Windows「设置」，搜索「打印机和扫描仪」并添加打印机。"
        "如果已经添加仍然看不到，可能是「Print Spooler（打印后台处理程序）」服务没有运行。"
        "也可以先用「导出 › 6 寸相纸 › 导出 PDF」保存，再打印 PDF。"
    )


def _prepare_print_image(sheet_image: Image.Image) -> QImage:
    """Convert a completed sheet to an opaque, tagged 300-DPI sRGB image."""
    qimage = ImageQt(sheet_image.convert("RGB")).copy()
    qimage.setColorSpace(QColorSpace(QColorSpace.NamedColorSpace.SRgb))
    qimage.setDotsPerMeterX(DOTS_PER_METRE_300_DPI)
    qimage.setDotsPerMeterY(DOTS_PER_METRE_300_DPI)
    return qimage


def _paper_size_error(size: QSizeF, width_mm: float, height_mm: float) -> float:
    return max(abs(size.width() - width_mm), abs(size.height() - height_mm))


def _supported_4r_page(device: QPrinterInfo, preset: QPageSize) -> QPageSize | None:
    def error(page: QPageSize) -> float:
        return _paper_size_error(page.size(QPageSize.Unit.Millimeter), *PAPER_4R_MM)

    # Keep the driver's own page object so Qt can pass its paper ID to Windows.
    nearest = min(device.supportedPageSizes(), key=error, default=None)
    if nearest is not None and error(nearest) <= PAPER_SIZE_TOLERANCE_MM:
        return nearest
    if device.supportsCustomPageSizes():
        minimum = device.minimumPhysicalPageSize().size(QPageSize.Unit.Millimeter)
        maximum = device.maximumPhysicalPageSize().size(QPageSize.Unit.Millimeter)
        width, height = PAPER_4R_MM
        if (
            minimum.width() <= width <= maximum.width()
            and minimum.height() <= height <= maximum.height()
        ):
            return preset
    return None


def _choose_4r_printer(
    options: list[tuple[QPrinterInfo, QPageSize]],
    layout: LayoutResult,
    parent: QWidget | None,
) -> tuple[QPrinterInfo, QPageSize] | None:
    dialog = QDialog(parent)
    dialog.setWindowTitle("打印 6 寸相纸")
    form = QFormLayout(dialog)
    width, height = layout.paper_width_mm, layout.paper_height_mm
    direction = "横向" if width > height else "纵向"
    form.addRow("纸张", QLabel(f"6 寸（4R） · {width:g} × {height:g} mm · {direction}"))
    printers = QComboBox(dialog)
    printers.setAccessibleName("打印机")
    for index, (device, _) in enumerate(options):
        printers.addItem(device.printerName())
        if device.isDefault():
            printers.setCurrentIndex(index)
    form.addRow("打印机", printers)
    buttons = QDialogButtonBox(dialog)
    confirm = buttons.addButton("打开系统打印", QDialogButtonBox.ButtonRole.AcceptRole)
    confirm.setDefault(True)
    buttons.addButton("取消", QDialogButtonBox.ButtonRole.RejectRole)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    result = dialog.exec()
    selected = (
        options[printers.currentIndex()] if result == QDialog.DialogCode.Accepted else None
    )
    dialog.deleteLater()
    return selected


def print_sheet(
    sheet_image: Image.Image,
    layout: LayoutResult,
    parent: QWidget | None = None,
) -> PrintOutcome:
    """Open the system print dialog and print one full-page 4R sheet."""
    devices = QPrinterInfo.availablePrinters()
    if not devices:
        return PrintOutcome.NO_PRINTER

    page_size = QPageSize(QSizeF(*PAPER_4R_MM), QPageSize.Unit.Millimeter, "4R")
    if sys.platform == "win32":
        options = []
        for device in devices:
            supported = _supported_4r_page(device, page_size)
            if supported is not None:
                options.append((device, supported))
        if not options:
            return PrintOutcome.NO_4R_PRINTER
        selection = _choose_4r_printer(options, layout, parent)
        if selection is None:
            return PrintOutcome.CANCELLED
        device, page_size = selection
        printer = QPrinter(device, QPrinter.PrinterMode.HighResolution)
    else:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)

    orientation = (
        QPageLayout.Orientation.Landscape
        if layout.paper_width_mm > layout.paper_height_mm
        else QPageLayout.Orientation.Portrait
    )
    if not printer.setPageSize(page_size) or not printer.setPageOrientation(orientation):
        return PrintOutcome.PAPER_MISMATCH
    printer.setFullPage(True)
    printer.setPageMargins(
        QMarginsF(0, 0, 0, 0),
        QPageLayout.Unit.Millimeter,
    )

    dialog = QPrintDialog(printer, parent)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return PrintOutcome.CANCELLED

    page_layout = printer.pageLayout()
    paper_size = page_layout.fullRect(QPageLayout.Unit.Millimeter).size()
    if (
        _paper_size_error(paper_size, layout.paper_width_mm, layout.paper_height_mm)
        > PAPER_SIZE_TOLERANCE_MM
    ):
        return PrintOutcome.PAPER_MISMATCH

    printer.setFullPage(True)
    qimage = _prepare_print_image(sheet_image)
    dpi = printer.resolution()
    # Keep the layout at its nominal size on compatible sheets.
    target = QRect(
        0,
        0,
        mm_to_px(layout.paper_width_mm, dpi),
        mm_to_px(layout.paper_height_mm, dpi),
    )
    target.moveCenter(page_layout.fullRectPixels(dpi).center())

    painter = QPainter()
    if not painter.begin(printer):
        return PrintOutcome.FAILED
    try:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawImage(target, qimage, qimage.rect())
    finally:
        finished = painter.end()

    if not finished or printer.printerState() in (
        QPrinter.PrinterState.Error,
        QPrinter.PrinterState.Aborted,
    ):
        return PrintOutcome.FAILED
    return PrintOutcome.PRINTED
