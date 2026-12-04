"""Qt printing for completed 4R sheet images."""

from __future__ import annotations

from enum import Enum, auto
import sys

from PIL import Image
from PIL.ImageQt import ImageQt
from PySide6.QtCore import QMarginsF, QRect, QSizeF
from PySide6.QtGui import QColorSpace, QImage, QPageLayout, QPageSize, QPainter
from PySide6.QtPrintSupport import QPrintDialog, QPrinter, QPrinterInfo
from PySide6.QtWidgets import QDialog, QWidget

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


def print_sheet(
    sheet_image: Image.Image,
    layout: LayoutResult,
    parent: QWidget | None = None,
) -> PrintOutcome:
    """Open the system print dialog and print one full-page 4R sheet."""
    if not QPrinterInfo.availablePrinters():
        return PrintOutcome.NO_PRINTER

    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setPageSize(
        QPageSize(
            QSizeF(*PAPER_4R_MM),
            QPageSize.Unit.Millimeter,
            "4R",
        )
    )
    orientation = (
        QPageLayout.Orientation.Landscape
        if layout.paper_width_mm > layout.paper_height_mm
        else QPageLayout.Orientation.Portrait
    )
    printer.setPageOrientation(orientation)
    printer.setFullPage(True)
    printer.setPageMargins(
        QMarginsF(0, 0, 0, 0),
        QPageLayout.Unit.Millimeter,
    )

    dialog = QPrintDialog(printer, parent)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return PrintOutcome.CANCELLED

    page_layout = printer.pageLayout()
    paper_rect = page_layout.fullRect(QPageLayout.Unit.Millimeter)
    width_error_mm = abs(paper_rect.width() - layout.paper_width_mm)
    height_error_mm = abs(paper_rect.height() - layout.paper_height_mm)
    if max(width_error_mm, height_error_mm) > PAPER_SIZE_TOLERANCE_MM:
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
