"""Qt printing for completed 4R sheet images.

Flow:

1. Preselect a printer: the last one used, else a printer with a 4R / 4×6
   paper, else the system default.
2. Preset that printer's own 4R paper, the layout orientation and full page.
3. Open the native system print dialog once.
4. Verify the confirmed 4R page, including Windows device dimensions, before
   printing it at actual size in the confirmed orientation.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from enum import Enum, auto
from pathlib import Path
import sys

from PIL import Image
from PIL.ImageQt import ImageQt
from PySide6.QtCore import QMarginsF, QPoint, QPointF, QRect, QSizeF, QStandardPaths
from PySide6.QtGui import QColorSpace, QImage, QPageLayout, QPageSize, QPainter
from PySide6.QtPrintSupport import QPrintDialog, QPrinter, QPrinterInfo
from PySide6.QtWidgets import QDialog, QWidget

from core.export import OUTPUT_DPI
from core.layout import PAPER_4R_MM, LayoutResult
from core.units import mm_to_px, px_to_mm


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


def _custom_4r_page() -> QPageSize:
    return QPageSize(QSizeF(*PAPER_4R_MM), QPageSize.Unit.Millimeter, "4R")


def _4r_error(size: QSizeF) -> float:
    width, height = PAPER_4R_MM
    upright = max(abs(size.width() - width), abs(size.height() - height))
    turned = max(abs(size.width() - height), abs(size.height() - width))
    return min(upright, turned)


def _is_4r(size: QSizeF) -> bool:
    return _4r_error(size) <= PAPER_SIZE_TOLERANCE_MM


def _native_4r_page(device: QPrinterInfo) -> QPageSize | None:
    """Return the driver's own 4R / 4×6 page so Qt passes its paper ID."""

    def error(page: QPageSize) -> float:
        return _4r_error(page.size(QPageSize.Unit.Millimeter))

    nearest = min(device.supportedPageSizes(), key=error, default=None)
    if nearest is not None and error(nearest) <= PAPER_SIZE_TOLERANCE_MM:
        return nearest
    return None


def _supports_custom_4r(device: QPrinterInfo) -> bool:
    if not device.supportsCustomPageSizes():
        return False
    minimum = device.minimumPhysicalPageSize().size(QPageSize.Unit.Millimeter)
    maximum = device.maximumPhysicalPageSize().size(QPageSize.Unit.Millimeter)
    width, height = PAPER_4R_MM
    return (
        minimum.width() <= width <= maximum.width()
        and minimum.height() <= height <= maximum.height()
    )


def _4r_page_for(device: QPrinterInfo) -> QPageSize | None:
    if device.isNull():
        # No driver information (e.g. PDF output): request the nominal size.
        return _custom_4r_page()
    native = _native_4r_page(device)
    if native is not None:
        return native
    if _supports_custom_4r(device):
        return _custom_4r_page()
    return None


def _pick_printer(devices: list[QPrinterInfo], preferred: str) -> QPrinterInfo:
    """Last used printer, else one with native 4R paper, else the default."""

    def rank(device: QPrinterInfo) -> tuple[bool, ...]:
        native = _native_4r_page(device) is not None
        return (
            not preferred or device.printerName() != preferred,
            not native,
            not (native or _supports_custom_4r(device)),
            not device.isDefault(),
        )

    return min(devices, key=rank)


def _apply_4r(
    printer: QPrinter,
    device: QPrinterInfo,
    orientation: QPageLayout.Orientation,
) -> None:
    """Preset the driver's 4R form when available."""
    page = _4r_page_for(device)
    if page is not None:
        printer.setPageSize(page)
    printer.setPageOrientation(orientation)
    printer.setFullPage(True)
    printer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)


def _windows_full_page_mm(printer: QPrinter, dpi: int) -> QSizeF:
    # With FullPage on, Qt's Windows paint-device metrics use the active HDC's
    # PHYSICALWIDTH/PHYSICALHEIGHT, expressed at the logical resolution.
    # pageRect() and widthMM()/heightMM() still come from the Qt page layout.
    if min(dpi, printer.physicalDpiX(), printer.physicalDpiY()) <= 0:
        return QSizeF(0, 0)
    return QSizeF(px_to_mm(printer.width(), dpi), px_to_mm(printer.height(), dpi))


def _qt_page_description(printer: QPrinter, layout: QPageLayout) -> str:
    page = layout.pageSize()
    full = layout.fullRect(QPageLayout.Unit.Millimeter)
    rect = printer.pageRect(QPrinter.Unit.Millimeter)
    return (
        f"printer={printer.printerName()!r}, page={page.name()!r}, paper_id={page.windowsId()}, "
        f"orientation={layout.orientation().name}, full={full.width():.2f} x {full.height():.2f} mm, "
        f"pageRect={rect.getRect()} mm (x, y, width, height)"
    )


def _write_windows_print_log(report: str) -> None:
    """Keep the last confirmed attempt available in the Windows GUI build."""
    local_data = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
    if not local_data:
        return
    log_file = Path(local_data) / "IDPhotoStudio" / "printing.log"
    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        log_file.write_text(f"{datetime.now().astimezone().isoformat(timespec='seconds')}\n{report}\n", encoding="utf-8")
    except OSError:
        # Diagnostics must never prevent validation or printing.
        pass


def print_sheet(
    sheet_image: Image.Image,
    layout: LayoutResult,
    parent: QWidget | None = None,
    *,
    preferred_printer: str = "",
    remember_printer: Callable[[str], None] | None = None,
) -> PrintOutcome:
    """Open the system print dialog preset to 4R and print the sheet at 100 %."""
    devices = QPrinterInfo.availablePrinters()
    if not devices:
        return PrintOutcome.NO_PRINTER

    orientation = (
        QPageLayout.Orientation.Landscape
        if layout.paper_width_mm > layout.paper_height_mm
        else QPageLayout.Orientation.Portrait
    )
    device = _pick_printer(devices, preferred_printer)
    printer = QPrinter(device, QPrinter.PrinterMode.HighResolution)
    _apply_4r(printer, device, orientation)
    on_windows = sys.platform == "win32"
    preset = _qt_page_description(printer, printer.pageLayout()) if on_windows else ""

    dialog = QPrintDialog(printer, parent)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return PrintOutcome.CANCELLED

    printer.setFullPage(True)
    page_layout = printer.pageLayout()
    paper_mm = page_layout.fullRect(QPageLayout.Unit.Millimeter).size()
    dpi = printer.resolution()
    matches = _is_4r(paper_mm)
    if on_windows and printer.outputFormat() == QPrinter.OutputFormat.NativeFormat:
        device_mm = _windows_full_page_mm(printer, dpi)
        matches = matches and _is_4r(device_mm) and max(
            abs(device_mm.width() - paper_mm.width()),
            abs(device_mm.height() - paper_mm.height()),
        ) <= PAPER_SIZE_TOLERANCE_MM
        _write_windows_print_log(
            f"Preset Qt: {preset}\n"
            f"Confirmed Qt: {_qt_page_description(printer, page_layout)}\n"
            f"Windows device: {device_mm.width():.2f} x {device_mm.height():.2f} mm; "
            f"logical DPI={dpi}; physical DPI={printer.physicalDpiX()} x {printer.physicalDpiY()}\n"
            f"4R validation: {'passed' if matches else 'blocked'}"
        )
    if not matches:
        return PrintOutcome.PAPER_MISMATCH

    rotate = (paper_mm.width() > paper_mm.height()) != (
        layout.paper_width_mm > layout.paper_height_mm
    )
    qimage = _prepare_print_image(sheet_image)
    # Draw at the nominal physical size, centred, never scaled to the paper.
    target = QRect(
        0,
        0,
        mm_to_px(layout.paper_width_mm, dpi),
        mm_to_px(layout.paper_height_mm, dpi),
    )
    page_center = page_layout.fullRectPixels(dpi).center()

    painter = QPainter()
    if not painter.begin(printer):
        return PrintOutcome.FAILED
    try:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if rotate:
            painter.translate(QPointF(page_center))
            painter.rotate(90)
            target.moveCenter(QPoint(0, 0))
        else:
            target.moveCenter(page_center)
        painter.drawImage(target, qimage, qimage.rect())
    finally:
        finished = painter.end()

    if not finished or printer.printerState() in (
        QPrinter.PrinterState.Error,
        QPrinter.PrinterState.Aborted,
    ):
        return PrintOutcome.FAILED
    if remember_printer is not None and printer.printerName():
        remember_printer(printer.printerName())
    return PrintOutcome.PRINTED
