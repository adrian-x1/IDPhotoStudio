"""Single-window unified two-column darkroom studio interface."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image, ImageOps
from PySide6.QtCore import (
    QByteArray,
    QEvent,
    QMimeData,
    QPointF,
    QRectF,
    QSettings,
    QSize,
    QThreadPool,
    QTimer,
    Qt,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QCloseEvent,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDropEvent,
    QFocusEvent,
    QFontMetrics,
    QImage,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QRadialGradient,
    QResizeEvent,
    QShowEvent,
    QUndoStack,
    QValidator,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListView,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSplitter,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core import background
from core.color import to_srgb
from core.crop import (
    CropBox,
    FaceGeometry,
    TargetSize,
    calculate_crop_box,
    integer_crop_bounds,
    is_insufficient_resolution,
    minimum_face_height_for_300dpi,
)
from core.export import (
    export_jpeg,
    export_pdf,
    export_png,
    render_photo,
    resample_to_dpi,
)
from core.layout import (
    CUT_LINE_COLOR,
    CUT_LINE_WIDTH_MM,
    CUSTOM_SIZE_MAX_MM,
    CUSTOM_SIZE_MAX_PX,
    CUSTOM_SIZE_MIN_MM,
    CUSTOM_SIZE_MIN_PX,
    LayoutResult,
    LayoutTooLargeError,
    compose_sheet,
    solve_layout,
)
from core.matting import BACKGROUND_COLORS, composite_background
from core.metrics import pose_warnings
from core.units import mm_to_px, px_to_mm
from ui import detector_warmup
from ui.crop_view import CropView, _pil_to_qpixmap
from ui.edit_history import EditCommand, EditState
from ui.export_dialog import AdvancedExportDialog
from ui.liquid_glass import LiquidGlassSegmentedControl
from ui.macos_titlebar import (
    MACOS_HEADER_HEIGHT,
    MACOS_TRAFFIC_LIGHT_INSET,
    handle_titlebar_press,
    prepare_unified_titlebar,
    style_unified_titlebar,
)
from ui.matting_worker import MattingWorker
from ui.printing import PrintOutcome, no_printer_message, print_sheet
from ui.theme import (
    COLORS,
    apply_theme,
    control_icon,
    has_control_focus_outline,
)

if TYPE_CHECKING:
    from core.detect import FaceDetectionResult


ORIGINAL_BACKGROUND = "保持原底"
APP_NAME = "ID Photo Studio"
CUSTOM_SPEC_LABEL = "自定义尺寸"
CUSTOM_PIXEL_SPEC_LABEL = "自定义像素"
SPEC_PREFERENCE_KEY = "photo/lastSpec"
PRINTER_PREFERENCE_KEY = "print/lastPrinter"
CUSTOM_SIZE_LIMITS = {
    "mm": (CUSTOM_SIZE_MIN_MM, CUSTOM_SIZE_MAX_MM),
    "px": (CUSTOM_SIZE_MIN_PX, CUSTOM_SIZE_MAX_PX),
}
CUSTOM_SIZE_PLACEHOLDER = "--"
# Wide enough that the widget never rejects a keystroke on its own; the real
# bounds live in core.layout and are enforced when the value is committed.
CUSTOM_SIZE_ENTRY_MAX = 9999.0
EMPTY_COUNT_TEXT = "共 — 张"
DEFAULT_SPACING_MM = 1.0
# Each step references the photo it applies to, but importing clears the
# history, so this bounds bookkeeping rather than memory.
UNDO_LIMIT = 50
SUPPORTED_IMAGE_SUFFIXES = (
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
)
IMAGE_FILE_FILTER = "照片 (" + " ".join(
    f"*{suffix}" for suffix in SUPPORTED_IMAGE_SUFFIXES
) + ")"
JPEG_FILE_FILTER = "JPEG 图像 (*.jpg *.jpeg)"
PNG_FILE_FILTER = "PNG 图像 (*.png)"
PDF_FILE_FILTER = "PDF 文档 (*.pdf)"


def detect_face(rgb_image: np.ndarray) -> FaceDetectionResult | None:
    from core.detect import detect_face as _detect_face

    return _detect_face(rgb_image)


def _rotate_image_clockwise(
    image: Image.Image,
    quarter_turns: int,
) -> Image.Image:
    turns = quarter_turns % 4
    if turns == 1:
        return image.transpose(Image.Transpose.ROTATE_270)
    if turns == 2:
        return image.transpose(Image.Transpose.ROTATE_180)
    if turns == 3:
        return image.transpose(Image.Transpose.ROTATE_90)
    return image


def _resource_root() -> Path:
    bundle_root = getattr(sys, "_MEIPASS", None)
    if bundle_root is not None:
        return Path(bundle_root)
    return Path(__file__).resolve().parents[1]


def _load_specs() -> dict[str, dict[str, int]]:
    path = _resource_root() / "specs.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _first_supported_local_image(mime_data: QMimeData) -> Path | None:
    if not mime_data.hasUrls():
        return None
    urls = mime_data.urls()
    if not urls or not urls[0].isLocalFile():
        return None
    path = Path(urls[0].toLocalFile())
    if not path.is_file() or path.suffix.lower() not in SUPPORTED_IMAGE_SUFFIXES:
        return None
    return path


class ImagePreview(QLabel):
    """Native-Retina image preview with zero-allocation 120Hz live QPainter mode.

    At rest, downscales the authoritative PIL image directly into physical
    Retina pixels using Pillow LANCZOS and paints any paper shadow natively
    (avoiding Qt's 1x QGraphicsDropShadowEffect rasterisation).  During active
    crop drags or trackpad/wheel zooms, paints directly from the cached source
    QPixmap via QPainter (<0.25ms/frame) so the right-hand preview moves in
    120Hz lock-step with the crop box.
    """

    def __init__(
        self,
        empty_text: str,
        accessible_name: str,
        *,
        drop_shadow: bool = False,
    ) -> None:
        super().__init__(empty_text)
        self._empty_text = empty_text
        self._drop_shadow = drop_shadow
        self._source_image: Image.Image | None = None
        self._rendered_pixmap: QPixmap | None = None
        self._rendered_key: tuple[int, int, int, float, bool] | None = None
        self._source_version = 0
        self._live_crop_state: tuple[QPixmap, QRectF] | None = None
        self._live_sheet_state: tuple[
            QPixmap, QRectF, LayoutResult, float, float, float, bool, bool
        ] | None = None
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(100, 80)
        self.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Ignored,
        )
        self.setObjectName("previewCanvas")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAccessibleName(accessible_name)
        self.setWordWrap(True)
        self.setText(empty_text)

    @property
    def has_drop_shadow(self) -> bool:
        return self._drop_shadow

    def pixmap(self) -> QPixmap:  # type: ignore[override]
        return self._rendered_pixmap or QPixmap()

    def set_image(self, image: Image.Image, *, fast: bool = False) -> None:
        self._live_crop_state = None
        self._live_sheet_state = None
        self._source_image = image
        self._source_version += 1
        self._rendered_key = None
        self.setText("")
        self._fit_pixmap(fast=fast)

    def set_live_crop(self, source_pixmap: QPixmap, crop_rect: QRectF) -> None:
        """Render a single-photo crop directly via QPainter at 120Hz."""
        if source_pixmap.isNull() or crop_rect.width() <= 0 or crop_rect.height() <= 0:
            return
        self._live_sheet_state = None
        self._live_crop_state = (source_pixmap, crop_rect)
        self.setText("")
        self.update()

    def set_live_sheet(
        self,
        source_pixmap: QPixmap,
        crop_rect: QRectF,
        *,
        layout: LayoutResult,
        photo_w_mm: float,
        photo_h_mm: float,
        gap_mm: float,
        landscape_crop: bool,
        draw_cut_lines: bool,
    ) -> None:
        """Render the 4R multi-up sheet directly via QPainter at 120Hz."""
        if source_pixmap.isNull() or crop_rect.width() <= 0 or crop_rect.height() <= 0:
            return
        self._live_crop_state = None
        self._live_sheet_state = (
            source_pixmap,
            crop_rect,
            layout,
            photo_w_mm,
            photo_h_mm,
            gap_mm,
            landscape_crop,
            draw_cut_lines,
        )
        self.setText("")
        self.update()

    def clear_image(self, message: str | None = None) -> None:
        self._live_crop_state = None
        self._live_sheet_state = None
        self._source_image = None
        self._rendered_pixmap = None
        self._rendered_key = None
        self.setText(message or self._empty_text)
        self.update()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._live_crop_state is None and self._live_sheet_state is None:
            self._fit_pixmap()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._live_crop_state is None and self._live_sheet_state is None:
            self._fit_pixmap()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.DevicePixelRatioChange:
            self._rendered_key = None
            if self._live_crop_state is None and self._live_sheet_state is None:
                self._fit_pixmap()

    def _fit_pixmap(self, *, fast: bool = False) -> None:
        if self._source_image is None:
            return
        available = self.contentsRect().size()
        if available.width() <= 0 or available.height() <= 0:
            available = self.minimumSize()
        if available.width() <= 0 or available.height() <= 0:
            return

        dpr = max(self.devicePixelRatioF(), 1.0)
        src_w, src_h = self._source_image.size
        if src_w <= 0 or src_h <= 0:
            return
        scale = min(
            available.width() * dpr / src_w,
            available.height() * dpr / src_h,
        )
        target_w = max(round(src_w * scale), 1)
        target_h = max(round(src_h * scale), 1)

        key = (self._source_version, target_w, target_h, round(dpr, 3), fast)
        if self._rendered_key == key and self._rendered_pixmap is not None:
            return

        resample = (
            Image.Resampling.BILINEAR if fast else Image.Resampling.LANCZOS
        )
        if (target_w, target_h) == (src_w, src_h):
            rendered = self._source_image
        else:
            rendered = self._source_image.resize((target_w, target_h), resample)
        pixmap = _pil_to_qpixmap(rendered)
        pixmap.setDevicePixelRatio(dpr)
        self._rendered_pixmap = pixmap
        self._rendered_key = key
        self.update()

    @staticmethod
    def _paint_paper_shadow(painter: QPainter, rect: QRectF) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        for spread, y_off, alpha in (
            (7.0, 4.0, 20),
            (4.0, 2.5, 34),
            (1.8, 1.5, 48),
        ):
            shadow_rect = rect.adjusted(
                -spread, -spread * 0.4 + y_off, spread, spread + y_off
            )
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(shadow_rect, 4.0, 4.0)
        painter.restore()

    def _paint_live_crop(self, painter: QPainter) -> None:
        assert self._live_crop_state is not None
        source_pixmap, crop_rect = self._live_crop_state
        bounds = QRectF(self.contentsRect())
        if bounds.width() <= 0 or bounds.height() <= 0:
            return
        scale = min(
            bounds.width() / crop_rect.width(),
            bounds.height() / crop_rect.height(),
        )
        draw_w = crop_rect.width() * scale
        draw_h = crop_rect.height() * scale
        dest = QRectF(
            bounds.left() + (bounds.width() - draw_w) / 2.0,
            bounds.top() + (bounds.height() - draw_h) / 2.0,
            draw_w,
            draw_h,
        )
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawPixmap(dest, source_pixmap, crop_rect)

    def _paint_live_sheet(self, painter: QPainter) -> None:
        assert self._live_sheet_state is not None
        (
            source_pixmap,
            crop_rect,
            layout,
            photo_w_mm,
            photo_h_mm,
            gap_mm,
            landscape_crop,
            draw_cut_lines,
        ) = self._live_sheet_state
        bounds = QRectF(self.contentsRect())
        if bounds.width() <= 0 or bounds.height() <= 0:
            return

        px_per_mm = min(
            bounds.width() / layout.paper_width_mm,
            bounds.height() / layout.paper_height_mm,
        )
        paper_w = layout.paper_width_mm * px_per_mm
        paper_h = layout.paper_height_mm * px_per_mm
        paper_rect = QRectF(
            bounds.left() + (bounds.width() - paper_w) / 2.0,
            bounds.top() + (bounds.height() - paper_h) / 2.0,
            paper_w,
            paper_h,
        )

        if self._drop_shadow:
            self._paint_paper_shadow(painter, paper_rect)
        painter.fillRect(paper_rect, QColor(255, 255, 255))

        cell_w_mm = photo_h_mm if layout.photo_rotated else photo_w_mm
        cell_h_mm = photo_w_mm if layout.photo_rotated else photo_h_mm
        cell_w = cell_w_mm * px_per_mm
        cell_h = cell_h_mm * px_per_mm
        gap_px = gap_mm * px_per_mm
        grid_w = layout.columns * cell_w + (layout.columns - 1) * gap_px
        grid_h = layout.rows * cell_h + (layout.rows - 1) * gap_px
        origin_x = paper_rect.left() + (paper_w - grid_w) / 2.0
        origin_y = paper_rect.top() + (paper_h - grid_h) / 2.0

        rotation_deg = (90 if landscape_crop else 0) + (
            90 if layout.photo_rotated else 0
        )
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        for row in range(layout.rows):
            y = origin_y + row * (cell_h + gap_px)
            for col in range(layout.columns):
                x = origin_x + col * (cell_w + gap_px)
                cell_rect = QRectF(x, y, cell_w, cell_h)
                if rotation_deg == 0:
                    painter.drawPixmap(cell_rect, source_pixmap, crop_rect)
                else:
                    painter.save()
                    painter.translate(cell_rect.center())
                    painter.rotate(rotation_deg)
                    if rotation_deg % 180 == 90:
                        local = QRectF(
                            -cell_h / 2.0, -cell_w / 2.0, cell_h, cell_w
                        )
                    else:
                        local = QRectF(
                            -cell_w / 2.0, -cell_h / 2.0, cell_w, cell_h
                        )
                    painter.drawPixmap(local, source_pixmap, crop_rect)
                    painter.restore()

        if draw_cut_lines:
            cut_w = max(CUT_LINE_WIDTH_MM * px_per_mm, 0.6)
            painter.setPen(QPen(QColor(*CUT_LINE_COLOR), cut_w))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for row in range(layout.rows):
                y = origin_y + row * (cell_h + gap_px)
                for col in range(layout.columns):
                    x = origin_x + col * (cell_w + gap_px)
                    painter.drawRect(QRectF(x, y, cell_w, cell_h))

    def paintEvent(self, event: QPaintEvent) -> None:
        if self._live_sheet_state is not None:
            del event
            painter = QPainter(self)
            self._paint_live_sheet(painter)
            return
        if self._live_crop_state is not None:
            del event
            painter = QPainter(self)
            self._paint_live_crop(painter)
            return
        if self._rendered_pixmap is None or self._rendered_pixmap.isNull():
            super().paintEvent(event)
            return
        del event
        painter = QPainter(self)
        dpr = max(self._rendered_pixmap.devicePixelRatio(), 1.0)
        draw_w = self._rendered_pixmap.width() / dpr
        draw_h = self._rendered_pixmap.height() / dpr
        bounds = QRectF(self.contentsRect())
        image_rect = QRectF(
            bounds.left() + (bounds.width() - draw_w) / 2.0,
            bounds.top() + (bounds.height() - draw_h) / 2.0,
            draw_w,
            draw_h,
        )
        if self._drop_shadow:
            self._paint_paper_shadow(painter, image_rect)
        painter.drawPixmap(
            image_rect,
            self._rendered_pixmap,
            QRectF(self._rendered_pixmap.rect()),
        )


class StudioEmblem(QWidget):
    """Compact obsidian-and-gold 2x2 ID-photo grid mark for the top-left header."""

    WIDGET_SIZE = 32

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._hovered = False
        self.setObjectName("appEmblem")
        self.setAccessibleName(APP_NAME)
        self.setToolTip(APP_NAME)
        self.setFixedSize(self.WIDGET_SIZE, self.WIDGET_SIZE)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def enterEvent(self, event: QEvent) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        body_rect = QRectF(1.0, 1.0, 30.0, 30.0)
        radius = 8.5

        # Soft grounded shadow directly below the squircle body.
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 125))
        painter.drawRoundedRect(
            body_rect.translated(0.0, 0.9).adjusted(0.6, 0.2, -0.6, 0.0),
            radius,
            radius,
        )

        # Obsidian-titanium sculpted glass base.
        body_path = QPainterPath()
        body_path.addRoundedRect(body_rect, radius, radius)

        body_grad = QLinearGradient(body_rect.topLeft(), body_rect.bottomRight())
        body_grad.setColorAt(0.0, QColor("#2A2F3E" if self._hovered else "#252936"))
        body_grad.setColorAt(0.52, QColor("#1A1D27" if self._hovered else "#171A23"))
        body_grad.setColorAt(1.0, QColor("#11131B"))
        painter.fillPath(body_path, body_grad)

        # Subtle warm-gold ambient glow radiating behind the hero tile.
        painter.save()
        painter.setClipPath(body_path)
        glow_center = QPointF(body_rect.left() + 9.5, body_rect.top() + 9.5)
        glow = QRadialGradient(glow_center, 17.5)
        glow.setColorAt(0.0, QColor(246, 206, 118, 56 if self._hovered else 38))
        glow.setColorAt(0.55, QColor(232, 184, 86, 18 if self._hovered else 10))
        glow.setColorAt(1.0, QColor(232, 184, 86, 0))
        painter.fillRect(body_rect, glow)

        # Faint top sheen across the upper bezel to suggest curved glass.
        sheen = QLinearGradient(
            body_rect.left(),
            body_rect.top(),
            body_rect.left(),
            body_rect.top() + 11.0,
        )
        sheen.setColorAt(0.0, QColor(255, 255, 255, 24 if self._hovered else 16))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(
            QRectF(body_rect.left(), body_rect.top(), body_rect.width(), 11.0),
            sheen,
        )
        painter.restore()

        # Inner recessed dark hairline + outer directional metallic specular rim.
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(0, 0, 0, 120), 0.75))
        painter.drawRoundedRect(
            body_rect.adjusted(1.0, 1.0, -1.0, -1.0),
            radius - 1.0,
            radius - 1.0,
        )
        rim_grad = QLinearGradient(body_rect.topLeft(), body_rect.bottomRight())
        rim_grad.setColorAt(0.0, QColor(255, 255, 255, 130 if self._hovered else 92))
        rim_grad.setColorAt(0.42, QColor(255, 255, 255, 32 if self._hovered else 22))
        rim_grad.setColorAt(1.0, QColor(232, 184, 86, 108 if self._hovered else 68))
        painter.setPen(QPen(rim_grad, 1.0))
        painter.drawRoundedRect(
            body_rect.adjusted(0.5, 0.5, -0.5, -0.5),
            radius - 0.5,
            radius - 0.5,
        )

        # 2x2 ID-photo portrait tiles (portrait proportion 6.8 x 8.4).
        tile_w = 6.8
        tile_h = 8.4
        gap_x = 2.4
        gap_y = 2.2
        start_x = body_rect.center().x() - (tile_w * 2.0 + gap_x) / 2.0
        start_y = body_rect.center().y() - (tile_h * 2.0 + gap_y) / 2.0
        tile_radius = 2.0

        tile_specs = (
            # Top-left hero tile: brushed champagne gold.
            (
                0,
                0,
                (
                    (0.0, QColor("#FEE6A5")),
                    (0.52, QColor("#E8B856")),
                    (1.0, QColor("#C18621")),
                ),
                QColor(255, 252, 232, 175),
            ),
            # Top-right tile: smoked frosted titanium glass.
            (
                1,
                0,
                (
                    (0.0, QColor(145, 152, 168, 220)),
                    (1.0, QColor(90, 96, 112, 205)),
                ),
                QColor(255, 255, 255, 68),
            ),
            # Bottom-left tile: smoked frosted titanium glass.
            (
                0,
                1,
                (
                    (0.0, QColor(145, 152, 168, 220)),
                    (1.0, QColor(90, 96, 112, 205)),
                ),
                QColor(255, 255, 255, 68),
            ),
            # Bottom-right tile: brushed alabaster silver-ivory.
            (
                1,
                1,
                (
                    (0.0, QColor("#EEF2F9")),
                    (0.55, QColor("#C4CCD9")),
                    (1.0, QColor("#949DB0")),
                ),
                QColor(255, 255, 255, 155),
            ),
        )

        for col, row, stops, catchlight in tile_specs:
            tile_rect = QRectF(
                start_x + col * (tile_w + gap_x),
                start_y + row * (tile_h + gap_y),
                tile_w,
                tile_h,
            )
            # Micro contact shadow underneath each inlaid tile.
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 105))
            painter.drawRoundedRect(
                tile_rect.translated(0.0, 0.55),
                tile_radius,
                tile_radius,
            )

            tile_path = QPainterPath()
            tile_path.addRoundedRect(tile_rect, tile_radius, tile_radius)
            grad = QLinearGradient(tile_rect.topLeft(), tile_rect.bottomLeft())
            for pos, color in stops:
                grad.setColorAt(pos, color)
            painter.fillPath(tile_path, grad)

            # Crisp top specular edge catchlight clipped inside the tile.
            painter.save()
            painter.setClipPath(tile_path)
            painter.setPen(QPen(catchlight, 0.75))
            painter.drawLine(
                QPointF(tile_rect.left() + 0.8, tile_rect.top() + 0.4),
                QPointF(tile_rect.right() - 0.8, tile_rect.top() + 0.4),
            )
            painter.restore()


class GoldCountLabel(QLabel):
    """Borderless champagne-gold count display keeping plain ``共 N 张`` text."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.setObjectName("countBadge")
        self.setAccessibleName("排版张数")
        self.setProperty("empty", True)

    def _parts(self) -> tuple[str, str, str]:
        text = self.text()
        if text.startswith("共 ") and text.endswith(" 张"):
            return "共 ", text[2:-2], " 张"
        return "", text, ""

    def sizeHint(self) -> QSize:
        prefix, number, suffix = self._parts()
        meta_font = QFont(self.font())
        meta_font.setPixelSize(12)
        meta_font.setWeight(QFont.Weight.Medium)
        num_font = QFont(self.font())
        num_font.setPixelSize(20 if number != "—" else 14)
        num_font.setWeight(
            QFont.Weight.Bold if number != "—" else QFont.Weight.Medium
        )
        meta_m = QFontMetrics(meta_font)
        num_m = QFontMetrics(num_font)
        width = (
            meta_m.horizontalAdvance(prefix)
            + num_m.horizontalAdvance(number)
            + meta_m.horizontalAdvance(suffix)
            + 4
        )
        height = max(num_m.height(), 24)
        return QSize(width, height)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        prefix, number, suffix = self._parts()
        empty = bool(self.property("empty")) or number == "—"

        meta_font = QFont(self.font())
        meta_font.setPixelSize(12)
        meta_font.setWeight(QFont.Weight.Medium)
        num_font = QFont(self.font())
        num_font.setPixelSize(20 if not empty else 14)
        num_font.setWeight(
            QFont.Weight.Bold if not empty else QFont.Weight.Medium
        )
        meta_m = QFontMetrics(meta_font)
        num_m = QFontMetrics(num_font)

        prefix_w = meta_m.horizontalAdvance(prefix)
        num_w = num_m.horizontalAdvance(number)
        suffix_w = meta_m.horizontalAdvance(suffix)
        total_w = prefix_w + num_w + suffix_w

        x = max(self.width() - total_w - 2.0, 0.0)
        baseline = (self.height() + num_m.ascent() - num_m.descent()) / 2.0

        meta_color = QColor(
            COLORS["subtle_text"] if empty else COLORS["muted_text"]
        )
        num_color = QColor(COLORS["subtle_text"] if empty else COLORS["gold"])

        if prefix:
            painter.setFont(meta_font)
            painter.setPen(meta_color)
            painter.drawText(QPointF(x, baseline), prefix)
            x += prefix_w
        painter.setFont(num_font)
        painter.setPen(num_color)
        painter.drawText(QPointF(x, baseline), number)
        x += num_w
        if suffix:
            painter.setFont(meta_font)
            painter.setPen(meta_color)
            painter.drawText(QPointF(x, baseline), suffix)


class SpecItemDelegate(QStyledItemDelegate):
    """Custom dropdown row painter showing spec name, dimensions, and checkmark."""

    META_ROLE = Qt.ItemDataRole.UserRole
    SEPARATOR_ROLE = Qt.ItemDataRole.UserRole + 1
    ROW_HEIGHT = 34
    SEPARATOR_EXTRA = 9

    def __init__(self, combo: QComboBox) -> None:
        super().__init__(combo)
        self._combo = combo

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        size = super().sizeHint(option, index)
        height = self.ROW_HEIGHT + (
            self.SEPARATOR_EXTRA if index.data(self.SEPARATOR_ROLE) else 0
        )
        return QSize(max(size.width(), 220), height)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(option.rect)
        if index.data(self.SEPARATOR_ROLE):
            line_y = rect.top() + 4.5
            painter.setPen(QPen(QColor("#2A2F3D"), 1.0))
            painter.drawLine(
                QPointF(rect.left() + 8.0, line_y),
                QPointF(rect.right() - 8.0, line_y),
            )
            rect.setTop(rect.top() + self.SEPARATOR_EXTRA)

        row_rect = rect.adjusted(2.0, 1.0, -2.0, -1.0)
        is_hovered = bool(option.state & QStyle.StateFlag.State_Selected) or bool(
            option.state & QStyle.StateFlag.State_MouseOver
        )
        is_current = index.row() == self._combo.currentIndex()

        if is_hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#2A2F3E"))
            painter.drawRoundedRect(row_rect, 6.0, 6.0)

        # Crisp vector checkmark in warm gold for the currently active spec.
        check_zone = 22.0
        if is_current:
            cx = row_rect.left() + 9.0
            cy = row_rect.center().y()
            check_path = QPainterPath()
            check_path.moveTo(cx, cy + 0.5)
            check_path.lineTo(cx + 3.0, cy + 3.5)
            check_path.lineTo(cx + 8.5, cy - 3.0)
            check_pen = QPen(QColor(COLORS["gold"]), 1.7)
            check_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            check_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(check_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(check_path)

        meta_text = str(index.data(self.META_ROLE) or "")
        meta_font = QFont(option.font)
        meta_font.setPixelSize(11)
        meta_font.setWeight(QFont.Weight.Normal)
        meta_width = (
            QFontMetrics(meta_font).horizontalAdvance(meta_text) + 12.0
            if meta_text
            else 0.0
        )

        label_font = QFont(option.font)
        label_font.setPixelSize(13)
        label_font.setWeight(
            QFont.Weight.DemiBold if is_current else QFont.Weight.Normal
        )
        painter.setFont(label_font)
        painter.setPen(
            QColor(COLORS["text"] if (is_current or is_hovered) else "#D8DCE4")
        )
        label_rect = QRectF(
            row_rect.left() + check_zone + 4.0,
            row_rect.top(),
            max(row_rect.width() - check_zone - meta_width - 12.0, 40.0),
            row_rect.height(),
        )
        painter.drawText(
            label_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            str(index.data(Qt.ItemDataRole.DisplayRole) or ""),
        )

        if meta_text:
            painter.setFont(meta_font)
            painter.setPen(
                QColor("#AEB5C4" if is_hovered else COLORS["muted_text"])
            )
            meta_rect = QRectF(
                row_rect.right() - meta_width - 4.0,
                row_rect.top(),
                meta_width,
                row_rect.height(),
            )
            painter.drawText(
                meta_rect,
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                meta_text,
            )
        painter.restore()


class SpecComboBox(QComboBox):
    """Darkroom spec selector with a crisp floating rounded dropdown."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        list_view = QListView(self)
        list_view.setMouseTracking(True)
        list_view.setUniformItemSizes(False)
        list_view.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        list_view.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.setView(list_view)
        self.setItemDelegate(SpecItemDelegate(self))
        self.setMaxVisibleItems(14)

    def add_spec_item(
        self,
        label: str,
        meta: str,
        *,
        separator_above: bool = False,
    ) -> None:
        index = self.count()
        self.addItem(label)
        self.setItemData(index, meta, SpecItemDelegate.META_ROLE)
        if separator_above:
            self.setItemData(index, True, SpecItemDelegate.SEPARATOR_ROLE)

    def showPopup(self) -> None:
        popup = self.view().window()
        if popup is not None and popup is not self.window():
            popup.setWindowFlags(
                Qt.WindowType.Popup
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.NoDropShadowWindowHint
            )
            popup.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.view().setMinimumWidth(max(self.width(), 248))
        super().showPopup()
        if popup is not None and popup is not self.window():
            trigger_bottom = self.mapToGlobal(self.rect().bottomLeft()).y()
            if popup.y() >= trigger_bottom - 2:
                popup.move(popup.x(), trigger_bottom + 4)


class SegmentRadioButton(QRadioButton):
    """A segmented-control item that keeps radio semantics and paints itself.

    Neither stock widget can do both jobs.  A plain QRadioButton cannot centre
    its label -- Qt reserves indicator spacing even at zero indicator width and
    QSS has no text-align for it -- while a checkable QPushButton centres fine
    but reports itself to screen readers as a check box, losing the one-of-N
    meaning.  Painting the whole control keeps the radio role and the centred
    label (plus an optional color swatch dot), and leaves QMacStyle no
    sub-control to draw over, preventing native indicators in the frozen app.
    """

    RADIUS = 6.0
    PADDING_PX = 8
    MIN_HEIGHT_PX = 28
    SWATCH_DIAMETER_PX = 10.0
    SWATCH_GAP_PX = 5.0

    def __init__(
        self,
        text: str,
        *,
        swatch_color: str | None = None,
    ) -> None:
        super().__init__(text)
        self._swatch_color = QColor(swatch_color) if swatch_color else None
        self.setProperty("segmentItem", True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    @property
    def swatch_color(self) -> QColor | None:
        return self._swatch_color

    def sizeHint(self) -> QSize:
        """Measure the optional color swatch and label alone."""
        metrics = QFontMetrics(self.font())
        content_width = metrics.horizontalAdvance(self.text())
        if self._swatch_color is not None:
            content_width += round(self.SWATCH_DIAMETER_PX)
            if self.text():
                content_width += round(self.SWATCH_GAP_PX)
        return QSize(
            content_width + 2 * self.PADDING_PX,
            max(metrics.height() + 8, self.MIN_HEIGHT_PX),
        )

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def _paint_content(self, painter: QPainter, text_color: QColor) -> None:
        metrics = QFontMetrics(painter.font())
        label = self.text()
        text_width = metrics.horizontalAdvance(label) if label else 0
        if self._swatch_color is None:
            painter.setPen(text_color)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, label)
            return

        diameter = self.SWATCH_DIAMETER_PX
        gap = self.SWATCH_GAP_PX if label else 0.0
        total_width = diameter + gap + text_width
        start_x = (self.width() - total_width) / 2.0
        center_y = self.height() / 2.0

        swatch_rect = QRectF(
            start_x,
            center_y - diameter / 2.0,
            diameter,
            diameter,
        )
        painter.save()
        if not self.isEnabled():
            painter.setOpacity(0.45)
        painter.setBrush(self._swatch_color)
        ring_color = (
            QColor(170, 176, 190, 130)
            if self._swatch_color.lightness() > 220
            else QColor(255, 255, 255, 90)
        )
        painter.setPen(QPen(ring_color, 1.0))
        painter.drawEllipse(swatch_rect)
        painter.restore()

        if label:
            text_rect = QRectF(
                start_x + diameter + gap,
                0.0,
                text_width + 2.0,
                float(self.height()),
            )
            painter.setPen(text_color)
            painter.drawText(
                text_rect,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                label,
            )

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        glass = self.parentWidget()
        if isinstance(glass, LiquidGlassSegmentedControl):
            self._paint_on_glass(painter, glass)
            return
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)

        if not self.isEnabled():
            text_color = QColor(COLORS["disabled_text"])
        elif self.isChecked():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS["thumb"]))
            painter.drawRoundedRect(box, self.RADIUS, self.RADIUS)
            text_color = QColor(COLORS["text"])
        elif self.underMouse():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS["control_hover"]))
            painter.drawRoundedRect(box, self.RADIUS, self.RADIUS)
            text_color = QColor(COLORS["text"])
        else:
            text_color = QColor(COLORS["muted_text"])

        if has_control_focus_outline(self) and self.isEnabled():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QColor(COLORS["focus"]))
            painter.drawRoundedRect(box, self.RADIUS, self.RADIUS)

        font = self.font()
        font.setWeight(
            QFont.Weight.DemiBold if self.isChecked() else QFont.Weight.Medium
        )
        painter.setFont(font)
        self._paint_content(painter, text_color)

    def _paint_on_glass(
        self,
        painter: QPainter,
        glass: LiquidGlassSegmentedControl,
    ) -> None:
        """Paint the label/swatch only; the glass thumb shows the selection."""
        coverage = glass.coverage(self)
        if not self.isEnabled():
            text_color = QColor(COLORS["disabled_text"])
        else:
            light = max(coverage, 0.5 if self.underMouse() else 0.0)
            muted = QColor(COLORS["muted_text"])
            bright = QColor(COLORS["text"])
            text_color = QColor.fromRgbF(
                muted.redF() + (bright.redF() - muted.redF()) * light,
                muted.greenF() + (bright.greenF() - muted.greenF()) * light,
                muted.blueF() + (bright.blueF() - muted.blueF()) * light,
            )

        if has_control_focus_outline(self) and self.isEnabled():
            ring = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QColor(COLORS["focus"]))
            painter.drawRoundedRect(ring, ring.height() / 2, ring.height() / 2)

        font = self.font()
        font.setWeight(
            QFont.Weight.DemiBold if coverage > 0.5 else QFont.Weight.Medium
        )
        painter.setFont(font)
        self._paint_content(painter, text_color)


class SpacingSpinBox(QDoubleSpinBox):
    """Millimetre field carrying a reset knob left of its step arrows.

    ``QLineEdit.addAction`` was the obvious way to embed the knob, but Qt lays
    those side widgets out against a stale line-edit height inside a spin box:
    the button came out 8px low and overflowing the bottom edge.  Owning the
    button and placing it in ``resizeEvent`` keeps it centred at any size.
    """

    ARROW_ZONE_PX = 24
    KNOB_PX = 24
    KNOB_ICON_PX = 16

    def __init__(self, accessible_name: str, reset_tooltip: str) -> None:
        super().__init__()
        self.setRange(0.0, 20.0)
        self.setDecimals(1)
        self.setSingleStep(0.5)
        self.setValue(DEFAULT_SPACING_MM)
        self.setAccessibleName(accessible_name)
        self.setProperty("withResetKnob", True)

        self.reset_button = QToolButton(self)
        self.reset_button.setProperty("resetKnob", True)
        self.reset_button.setIcon(control_icon("reset_spin"))
        self.reset_button.setIconSize(QSize(self.KNOB_ICON_PX, self.KNOB_ICON_PX))
        self.reset_button.setToolTip(reset_tooltip)
        self.reset_button.setAccessibleName(reset_tooltip)
        self.reset_button.setFixedSize(self.KNOB_PX, self.KNOB_PX)
        # Taking focus would leave the field ringed as if it were being edited.
        self.reset_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.reset_button.setCursor(Qt.CursorShape.ArrowCursor)
        self.valueChanged.connect(self._refresh_reset_button_visibility)
        self._refresh_reset_button_visibility(self.value())

    def reset_to_default(self) -> None:
        self.setValue(DEFAULT_SPACING_MM)

    def _refresh_reset_button_visibility(self, value: float) -> None:
        self.reset_button.setVisible(value != DEFAULT_SPACING_MM)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.reset_button.move(
            self.width() - self.ARROW_ZONE_PX - self.KNOB_PX,
            (self.height() - self.KNOB_PX) // 2,
        )


class CustomSizeSpinBox(QDoubleSpinBox):
    """Millimetre or pixel entry whose empty text means "not filled in yet".

    A plain ``QDoubleSpinBox`` policed the custom bounds through its own range,
    which made the widget swallow keystrokes instead of reporting a mistake:
    typing 200 into a 0-152 box left 20 behind and committed it as valid.  The
    range here stays wide open so ``_commit_custom_dimension`` is the only place
    that decides what is acceptable, and blank text round-trips to 0 so the
    field can be cleared back to the unfilled state.
    """

    def __init__(self, accessible_name: str, unit: str = "mm") -> None:
        super().__init__()
        self._minimum, self._maximum = CUSTOM_SIZE_LIMITS[unit]
        self.setRange(0.0, CUSTOM_SIZE_ENTRY_MAX)
        self.setDecimals(1 if unit == "mm" else 0)
        self.setSingleStep(1.0)
        self.setKeyboardTracking(False)
        self.setAccessibleName(accessible_name)
        self.setProperty("invalid", False)
        self._select_all_pending = False
        self.lineEdit().setPlaceholderText(CUSTOM_SIZE_PLACEHOLDER)
        self.lineEdit().installEventFilter(self)
        self.lineEdit().setText("")

    def validate(self, text: str, position: int) -> object:
        if not text.strip():
            return (QValidator.State.Acceptable, text, position)
        return super().validate(text, position)

    def valueFromText(self, text: str) -> float:
        if not text.strip():
            return 0.0
        return super().valueFromText(text)

    def textFromValue(self, value: float) -> str:
        if value == 0.0:
            return ""
        return super().textFromValue(value)

    def stepBy(self, steps: int) -> None:
        """Keep the arrows inside the valid band so they never produce an error."""
        if self.value() == 0.0:
            if steps > 0:
                self.setValue(self._minimum)
            return
        super().stepBy(steps)
        self.setValue(min(max(self.value(), self._minimum), self._maximum))

    def focusInEvent(self, event: QFocusEvent) -> None:
        super().focusInEvent(event)
        # Qt only selects all on tab focus, so arriving by click would drop the
        # caret mid-text and the next keystroke would extend the old number
        # instead of replacing it.  Offer the whole number on that first click
        # only: clicking again inside a field that already has focus means the
        # user is aiming at one digit, so the caret must land where they aimed.
        self._select_all_pending = True

    def eventFilter(self, watched: QWidget, event: QEvent) -> bool:
        if (
            self._select_all_pending
            and watched is self.lineEdit()
            and event.type() == QEvent.Type.MouseButtonRelease
        ):
            self._select_all_pending = False
            # A drag that lands here already carries the user's own selection.
            if not self.lineEdit().hasSelectedText():
                self.selectAll()
        return super().eventFilter(watched, event)


class MainWindow(QMainWindow):
    """Coordinate import, automatic crop, and live 4R sheet preview."""

    def mousePressEvent(self, event) -> None:
        """Clicking empty space drops spinbox focus so its edit ring clears."""
        self._clear_parameter_focus()
        super().mousePressEvent(event)

    def _clear_parameter_focus(self) -> None:
        focused = QApplication.focusWidget()
        if isinstance(focused, QDoubleSpinBox):
            focused.clearFocus()

    def __init__(
        self, *, hide_on_close: bool | None = None, settings: QSettings | None = None
    ) -> None:
        super().__init__()
        if hide_on_close is None:
            hide_on_close = sys.platform == "darwin"
        self.hide_on_close = hide_on_close
        self._settings = settings
        self.specs = _load_specs()
        assert CUSTOM_SPEC_LABEL not in self.specs
        assert CUSTOM_PIXEL_SPEC_LABEL not in self.specs
        self._original_source_image: Image.Image | None = None
        self._original_backdrop_is_white: bool = False
        self._cut_lines_user_overridden: bool = False
        self._applying_auto_cut_lines: bool = False
        self.source_image: Image.Image | None = None
        self.face: FaceGeometry | None = None
        self._face_detection: FaceDetectionResult | None = None
        self.face_count = 0
        self._photo_rotation_quarters = 0
        self._crop_orientation_landscape = False
        self.cropped_original: Image.Image | None = None
        self.finished_photo: Image.Image | None = None
        self.sheet_image: Image.Image | None = None
        self.sheet_layout: LayoutResult | None = None
        self._crop_warning = ""
        self._crop_space_warning = ""
        self._crop_mode_note = ""
        self._input_warnings: list[str] = []
        self._custom_width_mm: float | None = None
        self._custom_height_mm: float | None = None
        self._custom_width_error = ""
        self._custom_height_error = ""
        self._custom_size_error = ""
        self._custom_width_px: int | None = None
        self._custom_height_px: int | None = None
        self._custom_pixel_width_error = ""
        self._custom_pixel_height_error = ""
        self._custom_pixel_size_error = ""
        self._layout_error = ""
        self._background_note = ""
        self._crop_revision = 0
        self._foreground_cache: tuple[int, Image.Image] | None = None
        self._active_worker: MattingWorker | None = None
        self._active_matting_revision: int | None = None
        self._pending_matting: tuple[int, Image.Image] | None = None
        self._thread_pool = QThreadPool(self)
        self._thread_pool.setMaxThreadCount(1)
        self._sheet_preview_is_fast = False
        self._layout_refine_timer = QTimer(self)
        self._layout_refine_timer.setSingleShot(True)
        self._layout_refine_timer.setInterval(250)
        self._layout_refine_timer.timeout.connect(self._refine_layout_preview)
        # Defers 300-DPI Pillow LANCZOS / ONNX matting until a burst of mouse
        # wheel notches pauses; live QPainter previews update at 120Hz.
        self._wheel_commit_timer = QTimer(self)
        self._wheel_commit_timer.setSingleShot(True)
        self._wheel_commit_timer.setInterval(160)
        self._wheel_commit_timer.timeout.connect(self._flush_pending_wheel_commit)
        self._pending_wheel_box: CropBox | None = None
        self._live_source_cache: tuple[int, QPixmap, float, float] | None = None
        self.undo_stack = QUndoStack(self)
        self.undo_stack.setUndoLimit(UNDO_LIMIT)
        # Set while a recorded state is being put back, so the handlers the
        # restored widgets trigger neither redo their work nor record a step.
        self._restoring_history = False
        # Set while the program changes something on its own, which is not a
        # step the user should have to undo.
        self._suspend_history = False

        application = QApplication.instance()
        if isinstance(application, QApplication):
            apply_theme(application)
            application.aboutToQuit.connect(self._release_background_work)
            if self.hide_on_close:
                application.applicationStateChanged.connect(
                    self._restore_hidden_window
                )
        self._titlebar_ready = False
        self._unified_titlebar = prepare_unified_titlebar(self)
        self.setWindowTitle(APP_NAME)
        self.setAcceptDrops(True)
        self.setMinimumSize(1020, 660)
        self.resize(1200, 760)
        self._build_ui()
        self._restore_spec_preference()
        self._connect_signals()
        self._refresh_spec_meta()
        self._refresh_preview_meta()
        self._recorded_state = self._capture_state()
        # macOS keeps buttons and combo boxes out of the tab chain, so Qt would
        # hand the opening focus to the first text field -- the gap spin box --
        # and ring it in accent yellow as if it were asking to be changed.
        self.crop_view.setFocus()

    def _build_actions(self) -> None:
        """Create the window's keyboard shortcuts.

        Each one is an action added to the window, so it works wherever focus
        is; on macOS the same actions also fill the menu bar.  Keys follow the
        platform where it has a standard one, and Preview's ⌘L / ⌘R for
        rotation.
        """
        self.undo_action = QAction("撤销", self)
        self.undo_action.setShortcuts(QKeySequence.StandardKey.Undo)
        self.redo_action = QAction("重做", self)
        self.redo_action.setShortcuts(QKeySequence.StandardKey.Redo)
        self.import_action = QAction("导入照片…", self)
        self.import_action.setShortcuts(QKeySequence.StandardKey.Open)
        self.export_menu_action = QAction("导出", self)
        self.export_menu_action.setShortcut(QKeySequence("Ctrl+E"))
        self.print_action = QAction("打印…", self)
        self.print_action.setShortcuts(QKeySequence.StandardKey.Print)
        self.rotate_left_action = QAction("向左旋转", self)
        self.rotate_left_action.setShortcut(QKeySequence("Ctrl+L"))
        self.rotate_right_action = QAction("向右旋转", self)
        self.rotate_right_action.setShortcut(QKeySequence("Ctrl+R"))
        for action in (
            self.undo_action,
            self.redo_action,
            self.export_menu_action,
            self.print_action,
            self.rotate_left_action,
            self.rotate_right_action,
        ):
            action.setEnabled(False)
        for action in (
            self.undo_action,
            self.redo_action,
            self.import_action,
            self.export_menu_action,
            self.print_action,
            self.rotate_left_action,
            self.rotate_right_action,
        ):
            self.addAction(action)

    def _build_menu_bar(self) -> None:
        """Fill the macOS menu bar, where Mac users look for shortcuts.

        Menus are made with the window as parent and kept on it: PySide frees
        the ones ``addMenu(title)`` returns once the last reference goes.
        """
        self.file_menu = QMenu("文件", self)
        self.file_menu.addAction(self.import_action)
        self.file_export_menu = QMenu("导出", self)
        self.file_export_menu.addActions(self.export_menu.actions())
        self.file_menu.addMenu(self.file_export_menu)
        self.file_menu.addSeparator()
        self.file_menu.addAction(self.print_action)
        self.edit_menu = QMenu("编辑", self)
        self.edit_menu.addAction(self.undo_action)
        self.edit_menu.addAction(self.redo_action)
        self.photo_menu = QMenu("照片", self)
        self.photo_menu.addAction(self.rotate_left_action)
        self.photo_menu.addAction(self.rotate_right_action)
        for menu in (self.file_menu, self.edit_menu, self.photo_menu):
            self.menuBar().addMenu(menu)

    @staticmethod
    def _shortcut_hint(action: QAction) -> str:
        return action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)

    def _build_ui(self) -> None:
        self._build_actions()
        self.app_shell = QWidget(self)
        self.app_shell.setObjectName("appShell")
        self.app_shell.setProperty("dragActive", False)
        if self._unified_titlebar:
            self.app_shell.setAttribute(
                Qt.WidgetAttribute.WA_ContentsMarginsRespectsSafeArea, False
            )
        root = QVBoxLayout(self.app_shell)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # -- Unified Top Bar -------------------------------------------------
        self.header_panel = QFrame()
        self.header_panel.setObjectName("headerPanel")
        header_layout = QHBoxLayout(self.header_panel)
        header_layout.setSpacing(8)
        if self._unified_titlebar:
            self.header_panel.setFixedHeight(MACOS_HEADER_HEIGHT)
            # Balance the one-pixel lower border around the native controls.
            header_layout.setContentsMargins(MACOS_TRAFFIC_LIGHT_INSET, 1, 16, 0)
        else:
            self.header_panel.setFixedHeight(48)
            header_layout.setContentsMargins(16, 0, 16, 0)
            if QApplication.platformName() != "windows":
                self.app_emblem = StudioEmblem()
                header_layout.addWidget(self.app_emblem, 0, Qt.AlignmentFlag.AlignVCenter)
        header_layout.addStretch(1)

        self.undo_button = self._history_button("undo", "撤销")
        self.redo_button = self._history_button("redo", "重做")
        for button in (self.undo_button, self.redo_button):
            header_layout.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)

        self.history_separator = self._toolbar_divider()
        header_layout.addWidget(
            self.history_separator, 0, Qt.AlignmentFlag.AlignVCenter
        )

        self.import_button = QPushButton("导入")
        self.import_button.setMinimumHeight(32)
        self.import_button.setMinimumWidth(72)
        self.import_button.setAccessibleName("导入照片")
        self.import_button.setToolTip(
            f"导入照片（{self._shortcut_hint(self.import_action)}）"
        )
        header_layout.addWidget(
            self.import_button, 0, Qt.AlignmentFlag.AlignVCenter
        )

        self.export_button = QToolButton()
        self.export_button.setText("导出")
        self.export_button.setAccessibleName("导出")
        self.export_button.setPopupMode(
            QToolButton.ToolButtonPopupMode.InstantPopup
        )
        self.export_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextOnly
        )
        self.export_button.setFixedHeight(34)
        self.export_button.setMinimumWidth(72)
        self.export_button.setToolTip(
            f"导出（{self._shortcut_hint(self.export_menu_action)}）"
        )
        self.export_menu = QMenu(self.export_button)
        photo_section = QAction("单张证件照", self.export_menu)
        photo_section.setEnabled(False)
        photo_section.setSeparator(False)
        self.export_menu.addAction(photo_section)
        self.export_photo_jpeg_action = self.export_menu.addAction("导出 JPEG")
        self.export_photo_png_action = self.export_menu.addAction("导出 PNG")
        self.export_photo_pdf_action = self.export_menu.addAction("导出 PDF")
        self.advanced_export_action = self.export_menu.addAction("高级导出…")
        self.advanced_export_action.setShortcut(QKeySequence("Ctrl+Shift+E"))
        # A shortcut only fires for an action on a visible widget, and the
        # menu is hidden until it pops up.
        self.addAction(self.advanced_export_action)
        self.export_menu.addSeparator()
        sheet_section = QAction("6 寸相纸", self.export_menu)
        sheet_section.setEnabled(False)
        sheet_section.setSeparator(False)
        self.export_menu.addAction(sheet_section)
        self.export_sheet_jpeg_action = self.export_menu.addAction("导出 JPEG")
        self.export_sheet_png_action = self.export_menu.addAction("导出 PNG")
        self.export_sheet_pdf_action = self.export_menu.addAction("导出 PDF")
        self.export_button.setMenu(self.export_menu)

        self.export_button_container: QWidget = self.export_button
        header_layout.addWidget(
            self.export_button_container, 0, Qt.AlignmentFlag.AlignVCenter
        )

        self.print_button = QPushButton("打印")
        self.print_button.setAccessibleName("打印")
        self.print_button.setMinimumHeight(32)
        self.print_button.setMinimumWidth(72)
        self.print_button.setToolTip(
            f"打印（{self._shortcut_hint(self.print_action)}）"
        )
        header_layout.addWidget(
            self.print_button, 0, Qt.AlignmentFlag.AlignVCenter
        )

        for button in (
            self.undo_button,
            self.redo_button,
            self.import_button,
            self.export_button,
            self.print_button,
        ):
            # Ignore QMacStyle's hidden native push-button margins so every
            # header button shares the exact same top edge and centre line.
            button.setAttribute(Qt.WidgetAttribute.WA_LayoutUsesWidgetRect)

        self._refresh_output_actions_enabled()
        root.addWidget(self.header_panel)
        if QApplication.platformName() == "cocoa":
            self._build_menu_bar()

        # -- Left Column: Seamless Darkroom Crop Canvas ----------------------
        self.crop_view = CropView()
        self.original_preview = self.crop_view

        self.clear_photo_button = QPushButton("")
        self.clear_photo_button.setProperty("variant", "quiet")
        self.clear_photo_button.setProperty("iconOnly", True)
        self.clear_photo_button.setProperty("danger", True)
        self.clear_photo_button.setIcon(control_icon("trash"))
        self.clear_photo_button.setIconSize(QSize(15, 15))
        self.clear_photo_button.setAccessibleName("清除照片")
        self.clear_photo_button.setToolTip("清除当前照片，回到初始状态")
        self.clear_photo_button.setFixedSize(32, 32)
        self.clear_photo_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.clear_photo_button.setEnabled(False)

        self.reset_crop_button = QPushButton("重置")
        self.reset_crop_button.setProperty("variant", "quiet")
        self.reset_crop_button.setAccessibleName(
            "重置照片角度、裁剪方向和 AI 裁剪框"
        )
        self.reset_crop_button.setToolTip("恢复原始照片和 AI 初始裁剪位置")
        self.reset_crop_button.setMinimumWidth(48)
        self.reset_crop_button.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        self.reset_crop_button.setEnabled(False)

        self.photo_rotation_control = QFrame()
        self.photo_rotation_control.setProperty("segmentedControl", True)
        self.photo_rotation_control.setAccessibleName("照片旋转")
        self.photo_rotation_control.setFixedWidth(68)
        photo_rotation_layout = QHBoxLayout(self.photo_rotation_control)
        photo_rotation_layout.setContentsMargins(1, 1, 1, 1)
        photo_rotation_layout.setSpacing(0)

        self.rotate_photo_left_button = QPushButton("")
        self.rotate_photo_left_button.setProperty("segmentItem", True)
        self.rotate_photo_left_button.setIcon(control_icon("rotate_left"))
        self.rotate_photo_left_button.setIconSize(QSize(15, 15))
        self.rotate_photo_left_button.setAccessibleName("向左旋转照片 90 度")
        self.rotate_photo_left_button.setToolTip(
            "照片向左旋转 90°；裁剪框方向不变，可连续点击"
            f"（{self._shortcut_hint(self.rotate_left_action)}）"
        )
        # Rotation applies immediately and has no on state.  Keeping focus would
        # leave the segment styled like the selected orientation radio next to it.
        self.rotate_photo_left_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.rotate_photo_left_button.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Fixed,
        )
        self.rotate_photo_left_button.setEnabled(False)

        self.photo_rotation_divider = QFrame()
        self.photo_rotation_divider.setProperty("segmentDivider", True)
        self.photo_rotation_divider.setFrameShape(QFrame.Shape.VLine)
        self.photo_rotation_divider.setFixedWidth(1)

        self.rotate_photo_right_button = QPushButton("")
        self.rotate_photo_right_button.setProperty("segmentItem", True)
        self.rotate_photo_right_button.setIcon(control_icon("rotate_right"))
        self.rotate_photo_right_button.setIconSize(QSize(15, 15))
        self.rotate_photo_right_button.setAccessibleName("向右旋转照片 90 度")
        self.rotate_photo_right_button.setToolTip(
            "照片向右旋转 90°；裁剪框方向不变，可连续点击"
            f"（{self._shortcut_hint(self.rotate_right_action)}）"
        )
        self.rotate_photo_right_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.rotate_photo_right_button.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Fixed,
        )
        self.rotate_photo_right_button.setEnabled(False)
        photo_rotation_layout.addWidget(self.rotate_photo_left_button)
        photo_rotation_layout.addWidget(self.photo_rotation_divider)
        photo_rotation_layout.addWidget(self.rotate_photo_right_button)

        self.crop_orientation_control = LiquidGlassSegmentedControl()
        self.crop_orientation_control.setProperty("segmentedControl", True)
        self.crop_orientation_control.setAccessibleName("裁剪框方向")
        # 117 rather than 116 so the two segments split the inner width evenly
        # (117 - 4 margins - 1 divider = 112, i.e. 56 each).
        self.crop_orientation_control.setFixedWidth(117)
        self.crop_orientation_control.setFixedHeight(32)
        self.crop_orientation_control.setEnabled(False)
        crop_orientation_layout = QHBoxLayout(self.crop_orientation_control)
        crop_orientation_layout.setContentsMargins(2, 2, 2, 2)
        crop_orientation_layout.setSpacing(0)

        self.crop_orientation_group = QButtonGroup(self)
        self.portrait_crop_radio = SegmentRadioButton("竖版")
        self.portrait_crop_radio.setAccessibleName("竖版裁剪框")
        self.portrait_crop_radio.setToolTip(
            "使用竖版裁剪框；照片方向不变，不改变 6 寸相纸排版"
        )
        self.portrait_crop_radio.setEnabled(False)

        self.crop_orientation_divider = QFrame()
        self.crop_orientation_divider.setProperty("segmentDivider", True)
        self.crop_orientation_divider.setFrameShape(QFrame.Shape.VLine)
        self.crop_orientation_divider.setFixedWidth(1)

        self.landscape_crop_radio = SegmentRadioButton("横版")
        self.landscape_crop_radio.setAccessibleName("横版裁剪框")
        self.landscape_crop_radio.setToolTip(
            "使用横版裁剪框；照片方向不变，不改变 6 寸相纸排版"
        )
        self.landscape_crop_radio.setEnabled(False)
        for radio in (self.portrait_crop_radio, self.landscape_crop_radio):
            self.crop_orientation_group.addButton(radio)
        self.portrait_crop_radio.setChecked(True)
        crop_orientation_layout.addWidget(self.portrait_crop_radio)
        crop_orientation_layout.addWidget(self.crop_orientation_divider)
        crop_orientation_layout.addWidget(self.landscape_crop_radio)
        self.crop_orientation_control.set_buttons(
            (self.portrait_crop_radio, self.landscape_crop_radio)
        )

        # Floating bottom bar: adjustments sit together in a centred dark
        # capsule while the destructive clear-photo button sits isolated on the
        # far right so it is never triggered by mistake while rotating.
        self.canvas_toolbar = QFrame()
        self.canvas_toolbar.setObjectName("canvasToolbar")
        self.canvas_toolbar.setFixedHeight(42)
        canvas_toolbar_layout = QHBoxLayout(self.canvas_toolbar)
        canvas_toolbar_layout.setContentsMargins(6, 4, 6, 4)
        canvas_toolbar_layout.setSpacing(6)
        canvas_toolbar_layout.addWidget(self.photo_rotation_control)
        canvas_toolbar_layout.addWidget(self._toolbar_divider())
        canvas_toolbar_layout.addWidget(self.crop_orientation_control)
        canvas_toolbar_layout.addWidget(self._toolbar_divider())
        canvas_toolbar_layout.addWidget(self.reset_crop_button)

        self.canvas_hint_label = QLabel("拖动调整 · 滚轮缩放 · 方向键微调")
        self.canvas_hint_label.setObjectName("canvasHint")
        self.canvas_hint_label.setVisible(False)

        canvas_footer = QWidget()
        canvas_footer_layout = QGridLayout(canvas_footer)
        canvas_footer_layout.setContentsMargins(4, 0, 4, 0)
        canvas_footer_layout.setHorizontalSpacing(12)
        canvas_footer_layout.setColumnStretch(0, 1)
        canvas_footer_layout.setColumnStretch(1, 0)
        canvas_footer_layout.setColumnStretch(2, 1)
        canvas_footer_layout.addWidget(
            self.canvas_hint_label,
            0,
            0,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )
        canvas_footer_layout.addWidget(
            self.canvas_toolbar,
            0,
            1,
            Qt.AlignmentFlag.AlignCenter,
        )
        canvas_footer_layout.addWidget(
            self.clear_photo_button,
            0,
            2,
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        )

        self.original_card = QFrame()
        self.original_card.setObjectName("canvasWorkspace")
        canvas_layout = QVBoxLayout(self.original_card)
        canvas_layout.setContentsMargins(16, 14, 16, 14)
        canvas_layout.setSpacing(10)
        canvas_layout.addWidget(self.crop_view, 1)
        canvas_layout.addWidget(canvas_footer)

        # -- Right Column: Unified Inspector (Preview + Parameters) ----------
        self.inspector_panel = QFrame()
        self.inspector_panel.setObjectName("inspectorPanel")
        self.inspector_panel.setMinimumWidth(316)
        self.inspector_panel.setMaximumWidth(440)
        self.parameters_panel = self.inspector_panel
        self.right_column = self.inspector_panel

        inspector_layout = QVBoxLayout(self.inspector_panel)
        inspector_layout.setContentsMargins(16, 14, 16, 14)
        inspector_layout.setSpacing(10)

        # 1) Live Output Preview (single photo / 6-inch 4R sheet)
        self.preview_mode_control = LiquidGlassSegmentedControl()
        self.preview_mode_control.setObjectName("previewModeSelector")
        self.preview_mode_control.setProperty("segmentedControl", True)
        self.preview_mode_control.setAccessibleName("预览视图切换")
        self.preview_mode_control.setFixedWidth(164)
        self.preview_mode_control.setFixedHeight(32)
        preview_mode_layout = QHBoxLayout(self.preview_mode_control)
        preview_mode_layout.setContentsMargins(2, 2, 2, 2)
        preview_mode_layout.setSpacing(0)

        self.preview_mode_group = QButtonGroup(self)
        self.single_tab_radio = SegmentRadioButton("成品单张")
        self.single_tab_radio.setAccessibleName("预览成品单张证件照")
        self.sheet_tab_radio = SegmentRadioButton("6 寸相纸")
        self.sheet_tab_radio.setAccessibleName("预览 6 寸相纸排版")
        preview_buttons = (self.single_tab_radio, self.sheet_tab_radio)
        for radio in preview_buttons:
            self.preview_mode_group.addButton(radio)
            preview_mode_layout.addWidget(radio, 1)
        self.single_tab_radio.setChecked(True)
        self.preview_mode_control.set_buttons(preview_buttons)

        self.count_label = GoldCountLabel(EMPTY_COUNT_TEXT)

        preview_header = QHBoxLayout()
        preview_header.setContentsMargins(0, 0, 0, 0)
        preview_header.setSpacing(8)
        preview_header.addWidget(self.preview_mode_control)
        preview_header.addStretch(1)
        preview_header.addWidget(
            self.count_label, 0, Qt.AlignmentFlag.AlignVCenter
        )
        inspector_layout.addLayout(preview_header)

        self.crop_preview = ImagePreview("等待裁剪结果", "裁剪和换底预览")
        self.sheet_preview = ImagePreview(
            "等待生成 6 寸相纸",
            "相纸排版预览",
            drop_shadow=True,
        )
        self.sheet_preview.setObjectName("paperPreview")

        self.preview_well = QFrame()
        self.preview_well.setObjectName("previewWell")
        self.preview_well.setMinimumHeight(110)
        self.preview_stack = QStackedWidget()
        self.preview_stack.addWidget(self.crop_preview)
        self.preview_stack.addWidget(self.sheet_preview)
        preview_well_layout = QVBoxLayout(self.preview_well)
        preview_well_layout.setContentsMargins(10, 10, 10, 10)
        preview_well_layout.setSpacing(0)
        preview_well_layout.addWidget(self.preview_stack, 1)
        inspector_layout.addWidget(self.preview_well, 1)

        self.preview_meta_label = QLabel()
        self.preview_meta_label.setObjectName("previewMeta")
        self.preview_meta_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        inspector_layout.addWidget(self.preview_meta_label)

        inspector_layout.addWidget(self._panel_divider())

        # 2) Spec & Background Controls
        spec_header = QHBoxLayout()
        spec_header.setContentsMargins(0, 0, 0, 0)
        spec_header.setSpacing(6)
        spec_header.addWidget(self._field_label("规格"))
        spec_header.addStretch(1)
        self.spec_dim_label = QLabel("")
        self.spec_dim_label.setObjectName("fieldMeta")
        spec_header.addWidget(self.spec_dim_label)
        inspector_layout.addLayout(spec_header)

        self.spec_combo = SpecComboBox()
        for name, spec in self.specs.items():
            self.spec_combo.add_spec_item(
                name,
                f"{spec['width_mm']} × {spec['height_mm']} mm",
            )
        self.spec_combo.add_spec_item(
            CUSTOM_SPEC_LABEL,
            "mm",
            separator_above=True,
        )
        self.spec_combo.add_spec_item(CUSTOM_PIXEL_SPEC_LABEL, "px")
        self.spec_combo.setAccessibleName("证件照规格")
        inspector_layout.addWidget(self.spec_combo)

        (
            self.custom_size_row,
            self.custom_width_spin,
            self.custom_height_spin,
        ) = self._custom_size_fields(
            "自定义证件照尺寸", "自定义宽度", "自定义高度", "mm"
        )
        inspector_layout.addWidget(self.custom_size_row)
        (
            self.custom_pixel_row,
            self.custom_pixel_width_spin,
            self.custom_pixel_height_spin,
        ) = self._custom_size_fields(
            "自定义证件照像素", "自定义像素宽度", "自定义像素高度", "px"
        )
        inspector_layout.addWidget(self.custom_pixel_row)

        inspector_layout.addWidget(self._field_label("底色"))

        self.background_group = QButtonGroup(self)
        self.original_background_radio = SegmentRadioButton("原底")
        self.original_background_radio.setAccessibleName(ORIGINAL_BACKGROUND)
        self.white_background_radio = SegmentRadioButton(
            "白", swatch_color="#FFFFFF"
        )
        self.white_background_radio.setAccessibleName("白底")
        self.blue_background_radio = SegmentRadioButton(
            "蓝", swatch_color="#438EDB"
        )
        self.blue_background_radio.setAccessibleName("蓝底")
        self.red_background_radio = SegmentRadioButton(
            "红", swatch_color="#FF0000"
        )
        self.red_background_radio.setAccessibleName("红底")
        background_radios = (
            (self.original_background_radio, "backgroundOriginal"),
            (self.white_background_radio, "backgroundWhite"),
            (self.blue_background_radio, "backgroundBlue"),
            (self.red_background_radio, "backgroundRed"),
        )
        for radio, object_name in background_radios:
            radio.setObjectName(object_name)
            radio.setProperty("segment", True)
            self.background_group.addButton(radio)
        self.original_background_radio.setChecked(True)

        self.background_selector = LiquidGlassSegmentedControl()
        self.background_selector.setObjectName("backgroundSelector")
        self.background_selector.setProperty("segmentedControl", True)
        self.background_selector.setFixedHeight(34)
        background_layout = QHBoxLayout(self.background_selector)
        background_layout.setContentsMargins(2, 2, 2, 2)
        background_layout.setSpacing(0)
        for radio, _ in background_radios:
            background_layout.addWidget(radio, 1)
        self.background_selector.set_buttons(
            [radio for radio, _ in background_radios]
        )
        inspector_layout.addWidget(self.background_selector)

        # Above: what the photo is.  Below: how it is laid out on the 4R sheet.
        self.parameter_group_divider = self._panel_divider()
        inspector_layout.addWidget(self.parameter_group_divider)

        # 3) Compact 2-column Sheet Layout Controls
        spacing_grid = QHBoxLayout()
        spacing_grid.setContentsMargins(0, 0, 0, 0)
        spacing_grid.setSpacing(10)

        gap_col = QVBoxLayout()
        gap_col.setContentsMargins(0, 0, 0, 0)
        gap_col.setSpacing(4)
        gap_col.addWidget(self._field_label("间距 (mm)"))
        self.gap_spin = SpacingSpinBox("照片间距", "恢复默认间距")
        gap_col.addWidget(self.gap_spin)

        margin_col = QVBoxLayout()
        margin_col.setContentsMargins(0, 0, 0, 0)
        margin_col.setSpacing(4)
        margin_col.addWidget(self._field_label("边距 (mm)"))
        self.margin_spin = SpacingSpinBox("相纸边距", "恢复默认边距")
        margin_col.addWidget(self.margin_spin)

        spacing_grid.addLayout(gap_col, 1)
        spacing_grid.addLayout(margin_col, 1)
        inspector_layout.addLayout(spacing_grid)

        self.cut_lines_check = QCheckBox("显示裁剪线")
        self.cut_lines_check.setChecked(False)
        self.cut_lines_check.setAccessibleName("显示裁剪线")
        inspector_layout.addWidget(self.cut_lines_check)

        self.warning_label = QLabel("")
        self.warning_label.setObjectName("warningLabel")
        self.warning_label.setWordWrap(True)
        self.warning_label.setVisible(False)
        self.warning_label.setAccessibleName("换底提示")
        self.warning_label.setProperty("severity", "")
        inspector_layout.addWidget(self.warning_label)

        # -- Two-Column Splitter ---------------------------------------------
        self.preview_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.preview_splitter.setChildrenCollapsible(False)
        self.preview_splitter.setHandleWidth(4)
        self.preview_splitter.addWidget(self.original_card)
        self.preview_splitter.addWidget(self.inspector_panel)
        self.preview_splitter.setStretchFactor(0, 1)
        self.preview_splitter.setStretchFactor(1, 0)
        self.preview_splitter.setSizes([852, 344])
        root.addWidget(self.preview_splitter, 1)

        # -- Slim Status Bar -------------------------------------------------
        self.status_bar = QFrame()
        self.status_bar.setObjectName("statusBar")
        self.status_bar.setFixedHeight(28)
        status_layout = QHBoxLayout(self.status_bar)
        status_layout.setContentsMargins(16, 0, 16, 0)
        status_layout.setSpacing(12)

        self.status_label = QLabel("请先导入一张照片")
        self.status_label.setObjectName("statusLabel")
        self.status_label.setWordWrap(False)
        self.status_label.setAccessibleName("处理状态")
        self.status_label.setProperty("hasWarning", False)
        status_layout.addWidget(self.status_label, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedWidth(140)
        self.progress_bar.setAccessibleName("抠图进度")
        self.progress_bar.setVisible(False)
        status_layout.addWidget(self.progress_bar)
        root.addWidget(self.status_bar)

        self.setCentralWidget(self.app_shell)

    @staticmethod
    def _panel_divider() -> QFrame:
        divider = QFrame()
        divider.setObjectName("panelDivider")
        return divider

    @staticmethod
    def _toolbar_divider() -> QFrame:
        divider = QFrame()
        divider.setObjectName("toolbarDivider")
        divider.setFrameShape(QFrame.Shape.VLine)
        return divider

    @staticmethod
    def _field_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("fieldLabel")
        return label

    def _custom_size_fields(
        self,
        accessible_name: str,
        width_name: str,
        height_name: str,
        unit: str,
    ) -> tuple[QWidget, CustomSizeSpinBox, CustomSizeSpinBox]:
        """Build a compact horizontal width × height entry row in ``unit``."""
        row = QWidget()
        row.setAccessibleName(accessible_name)
        grid = QGridLayout(row)
        grid.setContentsMargins(0, 2, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 0)
        grid.setColumnStretch(2, 1)

        width_spin = CustomSizeSpinBox(width_name, unit)
        height_spin = CustomSizeSpinBox(height_name, unit)
        separator = QLabel("×")
        separator.setObjectName("fieldLabel")
        separator.setAccessibleName("宽高分隔符")
        separator.setAlignment(Qt.AlignmentFlag.AlignCenter)

        grid.addWidget(self._field_label(f"宽 ({unit})"), 0, 0)
        grid.addWidget(self._field_label(f"高 ({unit})"), 0, 2)
        grid.addWidget(width_spin, 1, 0)
        grid.addWidget(separator, 1, 1, Qt.AlignmentFlag.AlignCenter)
        grid.addWidget(height_spin, 1, 2)

        row.setVisible(False)
        return row, width_spin, height_spin

    @staticmethod
    def _history_button(icon: str, accessible_name: str) -> QPushButton:
        button = QPushButton("")
        button.setProperty("variant", "quiet")
        button.setProperty("iconOnly", True)
        button.setIcon(control_icon(icon))
        button.setIconSize(QSize(15, 15))
        button.setAccessibleName(accessible_name)
        button.setFixedSize(32, 32)
        # Taking focus would pull it off the crop view, whose arrow keys are
        # the usual thing to undo.
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setEnabled(False)
        return button

    def _reset_gap(self) -> None:
        """Restore photo spacing alone; valueChanged refreshes the layout."""
        self.gap_spin.reset_to_default()
        self._clear_parameter_focus()

    def _reset_margin(self) -> None:
        """Restore paper margin alone; valueChanged refreshes the layout."""
        self.margin_spin.reset_to_default()
        self._clear_parameter_focus()

    def _clear_photo(self) -> None:
        if self._original_source_image is None:
            return
        self._invalidate_crop_revision()
        self._reset_to_empty_state("已清除照片")
        self._record_edit("清除照片")

    def _connect_signals(self) -> None:
        self.import_button.clicked.connect(self._choose_image)
        self.crop_view.emptyStateActivated.connect(self._choose_image)
        self.export_photo_jpeg_action.triggered.connect(
            self._choose_photo_jpeg_destination
        )
        self.export_photo_png_action.triggered.connect(
            self._choose_photo_png_destination
        )
        self.export_photo_pdf_action.triggered.connect(
            self._choose_photo_pdf_destination
        )
        self.export_sheet_jpeg_action.triggered.connect(
            self._choose_sheet_jpeg_destination
        )
        self.export_sheet_png_action.triggered.connect(
            self._choose_sheet_png_destination
        )
        self.export_sheet_pdf_action.triggered.connect(
            self._choose_sheet_pdf_destination
        )
        self.advanced_export_action.triggered.connect(
            self._choose_advanced_export_destination
        )
        self.print_button.clicked.connect(self._print_current_sheet)
        self.clear_photo_button.clicked.connect(self._clear_photo)
        self.reset_crop_button.clicked.connect(self._reset_to_ai_initial)
        self.gap_spin.reset_button.clicked.connect(self._reset_gap)
        self.margin_spin.reset_button.clicked.connect(self._reset_margin)
        self.rotate_photo_left_button.clicked.connect(self._rotate_photo_left)
        self.rotate_photo_right_button.clicked.connect(self._rotate_photo_right)
        self.portrait_crop_radio.toggled.connect(
            self._on_crop_orientation_toggled
        )
        self.landscape_crop_radio.toggled.connect(
            self._on_crop_orientation_toggled
        )
        self.sheet_tab_radio.toggled.connect(self._on_preview_tab_toggled)
        self.single_tab_radio.toggled.connect(self._on_preview_tab_toggled)
        self.preview_stack.currentChanged.connect(self._on_preview_page_changed)
        self.crop_view.cropBoxChanged.connect(self._on_crop_box_changed)
        self.crop_view.interactionFinished.connect(
            self._on_crop_interaction_finished
        )
        self.spec_combo.currentTextChanged.connect(self._on_spec_changed)
        self.custom_width_spin.editingFinished.connect(
            self._on_custom_width_committed
        )
        self.custom_height_spin.editingFinished.connect(
            self._on_custom_height_committed
        )
        self.custom_pixel_width_spin.editingFinished.connect(
            self._on_custom_pixel_width_committed
        )
        self.custom_pixel_height_spin.editingFinished.connect(
            self._on_custom_pixel_height_committed
        )
        self.gap_spin.valueChanged.connect(self._on_gap_changed)
        self.margin_spin.valueChanged.connect(self._on_margin_changed)
        self.cut_lines_check.toggled.connect(self._on_cut_lines_toggled)
        for radio in (
            self.original_background_radio,
            self.white_background_radio,
            self.blue_background_radio,
            self.red_background_radio,
        ):
            radio.toggled.connect(self._on_background_toggled)
        self.import_action.triggered.connect(self._choose_image)
        self.export_menu_action.triggered.connect(self._show_export_menu)
        self.print_action.triggered.connect(self._print_current_sheet)
        self.rotate_left_action.triggered.connect(self._rotate_photo_left)
        self.rotate_right_action.triggered.connect(self._rotate_photo_right)
        self.undo_action.triggered.connect(self._undo)
        self.redo_action.triggered.connect(self._redo)
        self.undo_button.clicked.connect(self.undo_action.trigger)
        self.redo_button.clicked.connect(self.redo_action.trigger)
        for signal in (
            self.undo_stack.canUndoChanged,
            self.undo_stack.canRedoChanged,
            self.undo_stack.undoTextChanged,
            self.undo_stack.redoTextChanged,
        ):
            signal.connect(self._refresh_history_controls)
        self._refresh_history_controls()

    def _show_export_menu(self) -> None:
        if self.export_button.isEnabled():
            self.export_button.showMenu()

    def _choose_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "导入照片",
            "",
            IMAGE_FILE_FILTER,
        )
        if path:
            self.load_image(path)

    def _choose_photo_jpeg_destination(self) -> None:
        if self.finished_photo is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出单张 JPEG",
            f"{self._export_basename()}.jpg",
            JPEG_FILE_FILTER,
        )
        if not path:
            return
        target = self._current_target_size()
        assert target is not None
        photo = render_photo(
            self.finished_photo,
            target.width_mm,
            target.height_mm,
        )
        try:
            export_jpeg(photo, path)
        except (IOError, PermissionError) as error:
            self.status_label.setText(f"导出单张 JPEG 失败：{error}")
            return
        self.status_label.setText(f"单张 JPEG 已导出：{path}")

    def _choose_photo_png_destination(self) -> None:
        if self.finished_photo is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出单张 PNG",
            f"{self._export_basename()}.png",
            PNG_FILE_FILTER,
        )
        if not path:
            return
        target = self._current_target_size()
        assert target is not None
        photo = render_photo(
            self.finished_photo,
            target.width_mm,
            target.height_mm,
        )
        try:
            export_png(photo, path)
        except (IOError, PermissionError) as error:
            self.status_label.setText(f"导出单张 PNG 失败：{error}")
            return
        self.status_label.setText(f"单张 PNG 已导出：{path}")

    def _choose_photo_pdf_destination(self) -> None:
        if self.finished_photo is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出单张 PDF",
            f"{self._export_basename()}.pdf",
            PDF_FILE_FILTER,
        )
        if not path:
            return
        target = self._current_target_size()
        assert target is not None
        photo = render_photo(
            self.finished_photo,
            target.width_mm,
            target.height_mm,
        )
        try:
            export_pdf(photo, path)
        except (IOError, PermissionError) as error:
            self.status_label.setText(f"导出单张 PDF 失败：{error}")
            return
        self.status_label.setText(f"单张 PDF 已导出：{path}")

    def _choose_sheet_jpeg_destination(self) -> None:
        if self.sheet_image is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出相纸 JPEG",
            f"{self._export_basename()}_4R.jpg",
            JPEG_FILE_FILTER,
        )
        if not path:
            return
        self._ensure_full_quality_layout()
        try:
            export_jpeg(self.sheet_image, path)
        except (IOError, PermissionError) as error:
            self.status_label.setText(f"导出相纸 JPEG 失败：{error}")
            return
        self.status_label.setText(f"相纸 JPEG 已导出：{path}")

    def _choose_sheet_png_destination(self) -> None:
        if self.sheet_image is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出相纸 PNG",
            f"{self._export_basename()}_4R.png",
            PNG_FILE_FILTER,
        )
        if not path:
            return
        self._ensure_full_quality_layout()
        try:
            export_png(self.sheet_image, path)
        except (IOError, PermissionError) as error:
            self.status_label.setText(f"导出相纸 PNG 失败：{error}")
            return
        self.status_label.setText(f"相纸 PNG 已导出：{path}")

    def _choose_sheet_pdf_destination(self) -> None:
        if self.sheet_image is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出相纸 PDF",
            f"{self._export_basename()}_4R.pdf",
            PDF_FILE_FILTER,
        )
        if not path:
            return
        self._ensure_full_quality_layout()
        try:
            export_pdf(self.sheet_image, path)
        except (IOError, PermissionError) as error:
            self.status_label.setText(f"导出相纸 PDF 失败：{error}")
            return
        self.status_label.setText(f"相纸 PDF 已导出：{path}")

    def _choose_advanced_export_destination(self) -> None:
        if self.finished_photo is None:
            return

        target = self._current_target_size()
        if target is None:
            return
        photo_image = render_photo(
            self.finished_photo,
            target.width_mm,
            target.height_mm,
        )

        fixed_pixel_size = (
            (self._custom_width_px, self._custom_height_px)
            if self._is_custom_pixel_spec()
            else None
        )
        dialog = AdvancedExportDialog(
            photo_image=photo_image,
            photo_size_mm=(target.width_mm, target.height_mm),
            fixed_pixel_size=fixed_pixel_size,
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        options = dialog.options()
        source, (width_mm, height_mm) = dialog.selected_image_and_size()
        extension, file_filter = {
            "JPG": ("jpg", JPEG_FILE_FILTER),
            "PNG": ("png", PNG_FILE_FILTER),
            "PDF": ("pdf", PDF_FILE_FILTER),
        }[options.format]
        path, _ = QFileDialog.getSaveFileName(
            self,
            f"高级导出单张 {options.format}",
            f"{self._export_basename()}.{extension}",
            file_filter,
        )
        if not path:
            return

        try:
            prepared = resample_to_dpi(
                source,
                width_mm,
                height_mm,
                options.dpi,
            )
            if options.format == "JPG":
                export_jpeg(
                    prepared,
                    path,
                    quality=options.quality,
                    dpi=options.dpi,
                )
            elif options.format == "PNG":
                export_png(prepared, path, dpi=options.dpi)
            else:
                export_pdf(
                    prepared,
                    path,
                    quality=options.quality,
                    dpi=options.dpi,
                )
        except (IOError, MemoryError, PermissionError) as error:
            self.status_label.setText(f"高级导出失败：{error}")
            return
        self.status_label.setText(f"单张 {options.format} 已导出：{path}")

    def _export_basename(self) -> str:
        size = self._spec_size_mm()
        if self._is_custom_pixel_spec() and size is not None:
            return f"{self._custom_width_px}x{self._custom_height_px}px"
        if self._is_custom_spec() and size is not None:
            width_mm, height_mm = size
            return f"{width_mm:g}x{height_mm:g}mm"
        return self.spec_combo.currentText()

    def _print_current_sheet(self) -> None:
        if self.sheet_image is None or self.sheet_layout is None:
            return
        self._ensure_full_quality_layout()
        preferred = ""
        if self._settings is not None:
            preferred = self._settings.value(PRINTER_PREFERENCE_KEY, "", type=str)
        outcome = print_sheet(
            self.sheet_image,
            self.sheet_layout,
            self,
            preferred_printer=preferred,
            remember_printer=self._remember_printer,
        )
        if outcome is PrintOutcome.NO_PRINTER:
            self.status_label.setText("没有可用打印机")
            message = QMessageBox(self)
            message.setIcon(QMessageBox.Icon.Information)
            message.setText("没有找到打印机")
            message.setInformativeText(no_printer_message())
            message.setWindowTitle("没有找到打印机")
            message.exec()
        elif outcome is PrintOutcome.CANCELLED:
            self.status_label.setText("已取消打印")
        elif outcome is PrintOutcome.PAPER_MISMATCH:
            self.status_label.setText("纸张太小，未打印")
            QMessageBox.warning(
                self,
                "纸张太小，未打印",
                "所选纸张放不下 6 寸相纸（4R，102 × 152 mm）。"
                "请在打印设置里选择 4R／4×6 英寸或更大的纸张后重试，照片始终按原尺寸打印。",
            )
        elif outcome is PrintOutcome.FAILED:
            self.status_label.setText("打印失败")
            QMessageBox.warning(
                self,
                "打印失败",
                "请检查打印机状态。如果要保存为 PDF，请确认输出路径可写。",
            )
        elif outcome is PrintOutcome.PRINTED:
            self.status_label.setText("打印任务已提交给打印系统")

    def _remember_printer(self, name: str) -> None:
        if self._settings is None:
            return
        if self._settings.value(PRINTER_PREFERENCE_KEY) != name:
            self._settings.setValue(PRINTER_PREFERENCE_KEY, name)
            self._settings.sync()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if _first_supported_local_image(event.mimeData()) is not None:
            self._set_drag_active(True)
            event.acceptProposedAction()
        else:
            self._set_drag_active(False)
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._set_drag_active(False)
        event.accept()

    def dropEvent(self, event: QDropEvent) -> None:
        self._set_drag_active(False)
        path = _first_supported_local_image(event.mimeData())
        if path is None:
            event.ignore()
            return
        self.load_image(path)
        event.acceptProposedAction()

    def _set_drag_active(self, active: bool) -> None:
        if self.app_shell.property("dragActive") == active:
            return
        self.app_shell.setProperty("dragActive", active)
        style = self.app_shell.style()
        style.unpolish(self.app_shell)
        style.polish(self.app_shell)
        self.app_shell.update()

    def load_image(self, path: str | Path) -> bool:
        """Load an image and return whether face-based cropping succeeded."""
        try:
            return self._load_image(path)
        finally:
            # A new photo is a new document; the old one's steps no longer
            # apply, and keeping them would keep the old photo in memory.
            self.undo_stack.clear()
            self._recorded_state = self._capture_state()

    def _load_image(self, path: str | Path) -> bool:
        self._invalidate_crop_revision()
        try:
            with Image.open(path) as opened:
                source = to_srgb(ImageOps.exif_transpose(opened))
        except (FileNotFoundError, OSError, ValueError) as error:
            self._reset_to_empty_state(f"无法读取照片：{error}")
            return False

        self._original_source_image = source
        self.source_image = source
        self._original_backdrop_is_white = background.is_white_backdrop(source)
        self._cut_lines_user_overridden = False
        self._apply_auto_cut_lines()
        self._photo_rotation_quarters = 0
        self._crop_orientation_landscape = False
        self.portrait_crop_radio.setChecked(True)
        self.face = None
        self.face_count = 0
        self._set_rotation_controls_enabled(True)
        self.crop_view.set_image(source)
        return self._detect_current_face_and_refresh(crop_on_detection_error=True)

    def _reset_to_empty_state(self, status_text: str) -> None:
        self._original_source_image = None
        self._original_backdrop_is_white = False
        self._cut_lines_user_overridden = False
        self._applying_auto_cut_lines = False
        self.source_image = None
        self._apply_auto_cut_lines()
        self._face_detection = None
        self._photo_rotation_quarters = 0
        self._crop_orientation_landscape = False
        self.portrait_crop_radio.setChecked(True)
        self.face_count = 0
        self._input_warnings = []
        self._wheel_commit_timer.stop()
        self._pending_wheel_box = None
        self._live_source_cache = None
        self.crop_view.clear_image()
        self._set_rotation_controls_enabled(False)
        self.reset_crop_button.setEnabled(False)
        self._clear_processed_previews()
        self._set_matting_progress(False)
        self._set_style_property(self.status_label, "hasWarning", False)
        self.status_label.setText(status_text)

    def _set_rotation_controls_enabled(self, enabled: bool) -> None:
        for control in (
            self.rotate_photo_left_button,
            self.rotate_photo_right_button,
            self.rotate_left_action,
            self.rotate_right_action,
        ):
            control.setEnabled(enabled)
        has_photo = self._original_source_image is not None
        self.clear_photo_button.setEnabled(has_photo)
        self.canvas_hint_label.setVisible(has_photo)
        self._refresh_crop_orientation_controls()

    def _refresh_crop_orientation_controls(self) -> None:
        custom = self._is_custom_spec()
        enabled = self.source_image is not None and not custom
        self.crop_orientation_control.setEnabled(enabled)
        for radio in (self.portrait_crop_radio, self.landscape_crop_radio):
            radio.setEnabled(enabled)

        if custom:
            tooltip = f"{self.spec_combo.currentText()}请直接调整宽高"
            self.crop_orientation_control.setToolTip(tooltip)
            self.portrait_crop_radio.setToolTip(tooltip)
            self.landscape_crop_radio.setToolTip(tooltip)
            return

        self.crop_orientation_control.setToolTip("")
        self.portrait_crop_radio.setToolTip(
            "使用竖版裁剪框；照片方向不变，不改变 6 寸相纸排版"
        )
        self.landscape_crop_radio.setToolTip(
            "使用横版裁剪框；照片方向不变，不改变 6 寸相纸排版"
        )

    def _photo_differs_from_ai_initial(self) -> bool:
        """Report whether resetting would actually change anything."""
        return bool(self._photo_rotation_quarters) or self._crop_orientation_landscape

    def _refresh_reset_availability(self, *, face_detected: bool) -> None:
        """Enable reset whenever there is a change to undo.

        Reset must not depend on face detection alone: rotating a photo
        upside down usually defeats the detector, and tying the button to it
        left the user with no way back to the original orientation.
        """
        self.reset_crop_button.setEnabled(
            face_detected or self._photo_differs_from_ai_initial()
        )

    def _detect_current_face_and_refresh(
        self, *, crop_on_detection_error: bool = False
    ) -> bool:
        assert self._original_source_image is not None
        self.source_image = _rotate_image_clockwise(
            self._original_source_image,
            self._photo_rotation_quarters,
        )
        self.crop_view.set_image(self.source_image)
        if detector_warmup.is_pending():
            self.status_label.setText("正在准备人脸检测，首次启动需要几秒…")
            self.status_label.repaint()
        try:
            detection = detect_face(np.asarray(self.source_image))
        except (ImportError, OSError, RuntimeError, ValueError) as error:
            self.face = None
            self._face_detection = None
            self.face_count = 0
            self._input_warnings = []
            if crop_on_detection_error and self._current_target_size() is not None:
                self._refresh_crop()
                self._crop_mode_note = f"人脸检测失败，已生成居中裁剪，可手动调整（{error}）"
                self._set_status("已导入照片")
                return False
            self._refresh_reset_availability(face_detected=False)
            self._clear_processed_previews()
            self._set_matting_progress(False)
            self.status_label.setText(f"人脸检测失败：{error}")
            return False

        if detection is None:
            self.face = None
            self._face_detection = None
            self.face_count = 0
            self._input_warnings = []
            self._refresh_crop()
            return False

        self._face_detection = detection
        self.face_count = detection.face_count
        self._refresh_current_detection()
        return True

    def _refresh_current_detection(
        self,
        *,
        layout_resample: Image.Resampling = Image.Resampling.LANCZOS,
    ) -> None:
        assert self._original_source_image is not None
        assert self._face_detection is not None
        self.source_image = _rotate_image_clockwise(
            self._original_source_image,
            self._photo_rotation_quarters,
        )
        self.face = self._face_detection.geometry
        self.crop_view.set_image(self.source_image)
        self._refresh_crop(layout_resample=layout_resample)

    def _on_spec_changed(self) -> None:
        if self._restoring_history:
            return
        self._sync_custom_size_rows()
        self._refresh_crop_orientation_controls()
        self._save_spec_preference()
        self._refresh_spec_meta()
        self._refresh_warning_banner()
        if self.source_image is not None:
            if self._face_detection is not None:
                self._refresh_current_detection(
                    layout_resample=Image.Resampling.BOX
                )
            else:
                self._refresh_crop(layout_resample=Image.Resampling.BOX)
            self._layout_refine_timer.start()
        else:
            self._refresh_preview_meta()
        self._record_edit("规格")

    def _sync_custom_size_rows(self) -> None:
        spec = self.spec_combo.currentText()
        self.custom_size_row.setVisible(spec == CUSTOM_SPEC_LABEL)
        self.custom_pixel_row.setVisible(spec == CUSTOM_PIXEL_SPEC_LABEL)

    def _restore_spec_preference(self) -> None:
        if self._settings is None:
            return
        try:
            stored = json.loads(self._settings.value(SPEC_PREFERENCE_KEY, "", type=str))
        except (TypeError, ValueError):
            return
        if not isinstance(stored, list) or not stored or not isinstance(stored[0], str):
            return
        spec, *dimensions = stored
        if spec in self.specs:
            self.spec_combo.setCurrentText(spec)
        elif spec in (CUSTOM_SPEC_LABEL, CUSTOM_PIXEL_SPEC_LABEL) and len(dimensions) == 2:
            unit = "mm" if spec == CUSTOM_SPEC_LABEL else "px"
            minimum, maximum = CUSTOM_SIZE_LIMITS[unit]
            try:
                width, height = map(float, dimensions)
            except (TypeError, ValueError, OverflowError):
                return
            if not (minimum <= width <= maximum and minimum <= height <= maximum):
                return
            if unit == "mm":
                self._custom_width_mm, self._custom_height_mm = width, height
                self.custom_width_spin.setValue(width)
                self.custom_height_spin.setValue(height)
            else:
                if not width.is_integer() or not height.is_integer():
                    return
                self._custom_width_px, self._custom_height_px = int(width), int(height)
                self.custom_pixel_width_spin.setValue(width)
                self.custom_pixel_height_spin.setValue(height)
            self.spec_combo.setCurrentText(spec)
        self._sync_custom_size_rows()
        self._refresh_crop_orientation_controls()

    def _save_spec_preference(self) -> None:
        if self._settings is None:
            return
        spec = self.spec_combo.currentText()
        dimensions = ()
        if spec == CUSTOM_SPEC_LABEL:
            dimensions = (self._custom_width_mm, self._custom_height_mm)
            if self._custom_size_error:
                return
        elif spec == CUSTOM_PIXEL_SPEC_LABEL:
            dimensions = (self._custom_width_px, self._custom_height_px)
            if self._custom_pixel_size_error:
                return
        if None in dimensions:
            return
        value = json.dumps([spec, *dimensions], ensure_ascii=False)
        if self._settings.value(SPEC_PREFERENCE_KEY) != value:
            self._settings.setValue(SPEC_PREFERENCE_KEY, value)
            self._settings.sync()

    def _on_custom_width_committed(self) -> None:
        self._commit_custom_dimension(
            self.custom_width_spin,
            value_attribute="_custom_width_mm",
            error_attribute="_custom_width_error",
            dimension_label="宽度",
        )

    def _on_custom_height_committed(self) -> None:
        self._commit_custom_dimension(
            self.custom_height_spin,
            value_attribute="_custom_height_mm",
            error_attribute="_custom_height_error",
            dimension_label="高度",
        )

    def _on_custom_pixel_width_committed(self) -> None:
        self._commit_custom_dimension(
            self.custom_pixel_width_spin,
            value_attribute="_custom_width_px",
            error_attribute="_custom_pixel_width_error",
            dimension_label="宽度",
            unit="px",
        )

    def _on_custom_pixel_height_committed(self) -> None:
        self._commit_custom_dimension(
            self.custom_pixel_height_spin,
            value_attribute="_custom_height_px",
            error_attribute="_custom_pixel_height_error",
            dimension_label="高度",
            unit="px",
        )

    def _commit_custom_dimension(
        self,
        spinbox: QDoubleSpinBox,
        *,
        value_attribute: str,
        error_attribute: str,
        dimension_label: str,
        unit: str = "mm",
    ) -> None:
        value = spinbox.value()
        minimum, maximum = CUSTOM_SIZE_LIMITS[unit]
        error = ""
        committed_value: float | None
        if value == 0.0:
            committed_value = None
        elif minimum <= value <= maximum:
            committed_value = value if unit == "mm" else round(value)
        else:
            committed_value = None
            error = (
                f"{dimension_label}需在 {minimum:g} - {maximum:g} {unit} 之间"
            )

        setattr(self, error_attribute, error)
        self._custom_size_error = (
            self._custom_width_error or self._custom_height_error
        )
        self._custom_pixel_size_error = (
            self._custom_pixel_width_error or self._custom_pixel_height_error
        )
        self._set_spinbox_invalid(spinbox, bool(error))
        self._refresh_warning_banner()
        if error:
            return

        setattr(self, value_attribute, committed_value)
        self._save_spec_preference()
        self._refresh_spec_meta()
        if self._is_custom_spec() and self.source_image is not None:
            if self._face_detection is not None:
                self._refresh_current_detection()
            else:
                self._refresh_crop()
        else:
            self._refresh_preview_meta()
        self._record_edit("自定义尺寸")

    @staticmethod
    def _set_spinbox_invalid(spinbox: QDoubleSpinBox, invalid: bool) -> None:
        if spinbox.property("invalid") == invalid:
            return
        spinbox.setProperty("invalid", invalid)
        style = spinbox.style()
        style.unpolish(spinbox)
        style.polish(spinbox)
        spinbox.update()

    def _rotate_photo_left(self) -> None:
        self._rotate_photo(-1)

    def _rotate_photo_right(self) -> None:
        self._rotate_photo(1)

    def _reset_to_ai_initial(self) -> None:
        if self._original_source_image is None:
            return
        self._invalidate_crop_revision()
        self._photo_rotation_quarters = 0
        self._crop_orientation_landscape = False
        self.portrait_crop_radio.setChecked(True)
        self.source_image = self._original_source_image
        self.crop_view.set_image(self.source_image)
        self._detect_current_face_and_refresh()
        self._record_edit("重置")

    def _rotate_photo(self, quarter_delta: int) -> None:
        if self._original_source_image is None:
            return
        self._invalidate_crop_revision()
        self._photo_rotation_quarters = (
            self._photo_rotation_quarters + quarter_delta
        ) % 4
        self.source_image = _rotate_image_clockwise(
            self._original_source_image,
            self._photo_rotation_quarters,
        )
        self.crop_view.set_image(self.source_image)
        self._detect_current_face_and_refresh()
        self._record_edit("旋转")

    def _on_crop_orientation_toggled(self, checked: bool) -> None:
        if not checked or self.source_image is None or self._restoring_history:
            return
        landscape = self.landscape_crop_radio.isChecked()
        if landscape == self._crop_orientation_landscape:
            return
        self._crop_orientation_landscape = landscape
        if self._face_detection is not None:
            self._refresh_current_detection()
        else:
            self._refresh_crop()
        self._record_edit("裁剪方向")

    def _refresh_crop(
        self,
        *,
        layout_resample: Image.Resampling = Image.Resampling.LANCZOS,
        crop_box: CropBox | None = None,
    ) -> None:
        """Recrop the photo, at ``crop_box`` if given, else automatically."""
        if self.source_image is None:
            return
        self._invalidate_crop_revision()
        size = self._spec_size_mm()
        if size is None:
            self.crop_view.set_image(self.source_image)
            self._clear_processed_previews(keep_face=True)
            self._set_matting_progress(False)
            self.reset_crop_button.setEnabled(False)
            self._set_custom_size_incomplete_state()
            return

        target = self._current_target_size()
        assert target is not None
        aspect_ratio = target.aspect_ratio
        if self.face is not None:
            self._input_warnings = []
            if self.face_count > 1:
                self._input_warnings.append(
                    "检测到多张人脸，已按最大的裁剪"
                )
            self._input_warnings.extend(pose_warnings(self.face))
            if self.face.face_height < minimum_face_height_for_300dpi(target):
                self._input_warnings.append("人脸太小，裁剪后像素不足")
            result = calculate_crop_box(
                self.face,
                self.source_image.width,
                self.source_image.height,
                target,
            )
            automatic_box = result.box
            self._crop_space_warning = (
                "原图裁剪空间不足，建议重拍留多点余量"
                if result.insufficient_space
                else ""
            )
            self._crop_mode_note = ""
            self._refresh_reset_availability(face_detected=True)
        else:
            automatic_box = self._centered_manual_box(aspect_ratio)
            self._input_warnings = []
            self._crop_space_warning = ""
            self._crop_mode_note = "未检测到人脸，已进入手动裁剪模式"
            self._refresh_reset_availability(face_detected=False)

        self.crop_view.set_content(
            self.source_image,
            automatic_box,
            aspect_ratio,
            target_size=target,
            crop_box=crop_box,
        )
        box = crop_box or automatic_box
        self._set_cropped_original(box)
        self._update_crop_warning(box, target)
        self._apply_background_selection(layout_resample=layout_resample)

    def _centered_manual_box(self, aspect_ratio: float) -> CropBox:
        assert self.source_image is not None
        maximum_width = self.source_image.width * 0.8
        maximum_height = self.source_image.height * 0.8
        width = min(maximum_width, maximum_height * aspect_ratio)
        height = width / aspect_ratio
        left = (self.source_image.width - width) / 2
        top = (self.source_image.height - height) / 2
        return CropBox(left, top, left + width, top + height)

    def _set_cropped_original(self, box: CropBox) -> None:
        assert self.source_image is not None
        target = self._current_target_size()
        assert target is not None
        self.cropped_original = self.source_image.crop(
            integer_crop_bounds(
                box,
                self.source_image.width,
                self.source_image.height,
                target.aspect_ratio,
            )
        )

    def _update_crop_warning(
        self,
        box: CropBox,
        target: TargetSize,
    ) -> None:
        warnings = list(self._input_warnings)
        if self._crop_space_warning:
            warnings.append(self._crop_space_warning)
        assert self.source_image is not None
        left, top, right, bottom = integer_crop_bounds(
            box,
            self.source_image.width,
            self.source_image.height,
            target.aspect_ratio,
        )
        integer_box = CropBox(0, 0, right - left, bottom - top)
        has_small_face_warning = "人脸太小，裁剪后像素不足" in warnings
        if (
            is_insufficient_resolution(integer_box, target)
            and not has_small_face_warning
        ):
            warnings.append("裁剪区域像素不足，放大后可能模糊")
        self._crop_warning = "；".join(warnings)

    def _live_source_pixmap_for_current_image(
        self,
    ) -> tuple[QPixmap, float, float] | None:
        """Return a lightweight cached QPixmap (<=1200px) and scale ratios."""
        if self.source_image is None:
            return None
        image_id = id(self.source_image)
        if (
            self._live_source_cache is not None
            and self._live_source_cache[0] == image_id
        ):
            _, pixmap, sx, sy = self._live_source_cache
            return pixmap, sx, sy

        src_w, src_h = self.source_image.size
        max_side = max(src_w, src_h)
        if max_side <= 1200:
            pixmap = self.crop_view.pixmap()
            if pixmap.isNull():
                pixmap = _pil_to_qpixmap(self.source_image)
            sx, sy = 1.0, 1.0
        else:
            scale = 1200.0 / max_side
            w = max(round(src_w * scale), 1)
            h = max(round(src_h * scale), 1)
            resized = self.source_image.resize((w, h), Image.Resampling.BILINEAR)
            pixmap = _pil_to_qpixmap(resized)
            sx = w / src_w
            sy = h / src_h
        self._live_source_cache = (image_id, pixmap, sx, sy)
        return pixmap, sx, sy

    def _update_live_previews(self, box: CropBox, target: TargetSize) -> None:
        """Update the visible right-hand preview in <0.3ms via QPainter."""
        live = self._live_source_pixmap_for_current_image()
        if live is None or self.source_image is None:
            return
        pixmap, sx, sy = live
        left, top, right, bottom = integer_crop_bounds(
            box,
            self.source_image.width,
            self.source_image.height,
            target.aspect_ratio,
        )
        crop_rect = QRectF(
            left * sx,
            top * sy,
            max((right - left) * sx, 1.0),
            max((bottom - top) * sy, 1.0),
        )
        if self.preview_stack.currentWidget() is self.crop_preview:
            self.crop_preview.set_live_crop(pixmap, crop_rect)
            return
        if self.sheet_layout is not None:
            size = self._spec_size_mm()
            if size is not None:
                width_mm, height_mm = size
                self.sheet_preview.set_live_sheet(
                    pixmap,
                    crop_rect,
                    layout=self.sheet_layout,
                    photo_w_mm=width_mm,
                    photo_h_mm=height_mm,
                    gap_mm=self.gap_spin.value(),
                    landscape_crop=(
                        self._crop_orientation_landscape
                        and not self._is_custom_spec()
                    ),
                    draw_cut_lines=self.cut_lines_check.isChecked(),
                )

    def _on_crop_box_changed(self, box: CropBox) -> None:
        if self.source_image is None:
            return
        self._invalidate_crop_revision()
        target = self._current_target_size()
        if target is None:
            return
        self._update_crop_warning(box, target)
        self._set_matting_progress(False)
        if self._selected_background() == ORIGINAL_BACKGROUND:
            self._set_status("保持原底，未执行抠图")
        else:
            self._set_status("正在调整裁剪框，松开后重新抠图")

        if self.crop_view.is_interacting or self.crop_view.is_wheel_step:
            self._sheet_preview_is_fast = True
            self._update_live_previews(box, target)
            return

        self._set_cropped_original(box)
        self.finished_photo = self.cropped_original
        self.crop_preview.set_image(self.finished_photo)
        self._refresh_layout(resample=Image.Resampling.BOX)

    def _commit_crop_box(self, box: CropBox) -> None:
        if self.source_image is None:
            return
        target = self._current_target_size()
        if target is None:
            return
        self._set_cropped_original(box)
        self._update_crop_warning(box, target)
        self.finished_photo = self.cropped_original
        if self._selected_background() == ORIGINAL_BACKGROUND:
            self.crop_preview.set_image(self.finished_photo)
            self._refresh_layout()
            self._set_status("保持原底，未执行抠图")
        else:
            self.crop_preview.set_image(self.finished_photo)
            self._refresh_layout(
                resample=Image.Resampling.BOX,
                fast_preview=True,
            )
            self._request_matting()

    def _flush_pending_wheel_commit(self) -> None:
        box = self._pending_wheel_box
        self._pending_wheel_box = None
        if box is not None and self.source_image is not None:
            self._commit_crop_box(box)

    def _on_crop_interaction_finished(self, box: CropBox) -> None:
        if self.source_image is None:
            return
        if self.crop_view.is_wheel_step:
            # Keep rapid mouse-wheel notches at 120Hz via live QPainter; build
            # the final 300-DPI LANCZOS sheet / matting once scrolling pauses.
            self._pending_wheel_box = box
            self._sheet_preview_is_fast = True
            self._wheel_commit_timer.start()
            self._record_edit("裁剪框", merge_key="crop")
            return
        self._wheel_commit_timer.stop()
        self._pending_wheel_box = None
        self._commit_crop_box(box)
        # Wheel and arrow-key steps each finish an interaction; a burst of
        # them is one adjustment to undo.
        self._record_edit("裁剪框", merge_key="crop")

    def _capture_state(self) -> EditState:
        return EditState(
            source=self._original_source_image,
            detection=self._face_detection,
            backdrop_is_white=self._original_backdrop_is_white,
            rotation_quarters=self._photo_rotation_quarters,
            landscape=self._crop_orientation_landscape,
            spec=self.spec_combo.currentText(),
            custom_mm=(self._custom_width_mm, self._custom_height_mm),
            custom_px=(self._custom_width_px, self._custom_height_px),
            crop_box=self.crop_view.crop_box,
            background=self._selected_background(),
            gap=self.gap_spin.value(),
            margin=self.margin_spin.value(),
            cut_lines=self.cut_lines_check.isChecked(),
            cut_lines_overridden=self._cut_lines_user_overridden,
        )

    def _record_edit(self, text: str, *, merge_key: str | None = None) -> None:
        """Make the change just applied one undoable step."""
        if self._restoring_history or self._suspend_history:
            return
        state = self._capture_state()
        if state == self._recorded_state:
            return
        self.undo_stack.push(
            EditCommand(
                text,
                self._recorded_state,
                state,
                self._restore_edit_state,
                merge_key=merge_key,
            )
        )
        self._recorded_state = state

    def _undo(self) -> None:
        # Restoring mid-drag would yank the box out from under the mouse.
        if not self.crop_view.is_dragging:
            self.undo_stack.undo()

    def _redo(self) -> None:
        if not self.crop_view.is_dragging:
            self.undo_stack.redo()

    def _refresh_history_controls(self) -> None:
        for action, button, verb, available, step in (
            (
                self.undo_action,
                self.undo_button,
                "撤销",
                self.undo_stack.canUndo(),
                self.undo_stack.undoText(),
            ),
            (
                self.redo_action,
                self.redo_button,
                "重做",
                self.undo_stack.canRedo(),
                self.undo_stack.redoText(),
            ),
        ):
            label = f"{verb} {step}" if step else verb
            action.setText(label)
            action.setEnabled(available)
            button.setEnabled(available)
            button.setToolTip(f"{label}（{self._shortcut_hint(action)}）")

    def _restore_edit_state(self, state: EditState) -> None:
        """Put a recorded state back, recropping only when the crop differs.

        Undoing a background, spacing or cut-line change keeps the crop and
        so the cached matting; anything that moves the crop rebuilds it with
        the recorded box rather than the automatic one.
        """
        previous = self._recorded_state
        recrop = not state.same_geometry(previous)
        self._recorded_state = state
        self._restoring_history = True
        try:
            if state.source is None:
                if self._original_source_image is not None:
                    self._invalidate_crop_revision()
                    self._reset_to_empty_state("已清除照片")
            else:
                self._original_source_image = state.source
                self._original_backdrop_is_white = state.backdrop_is_white
                self._face_detection = state.detection
                self.face_count = (
                    0 if state.detection is None else state.detection.face_count
                )
                self._photo_rotation_quarters = state.rotation_quarters
                self._crop_orientation_landscape = state.landscape
                self.source_image = _rotate_image_clockwise(
                    state.source,
                    state.rotation_quarters,
                )

            self.spec_combo.setCurrentText(state.spec)
            self._sync_custom_size_rows()
            self._custom_width_mm, self._custom_height_mm = state.custom_mm
            self._custom_width_px, self._custom_height_px = state.custom_px
            for spinbox, value in (
                (self.custom_width_spin, state.custom_mm[0]),
                (self.custom_height_spin, state.custom_mm[1]),
                (self.custom_pixel_width_spin, state.custom_px[0]),
                (self.custom_pixel_height_spin, state.custom_px[1]),
            ):
                spinbox.setValue(value or 0.0)
                self._set_spinbox_invalid(spinbox, False)
            self._custom_width_error = self._custom_height_error = ""
            self._custom_pixel_width_error = ""
            self._custom_pixel_height_error = ""
            self._custom_size_error = self._custom_pixel_size_error = ""

            self.gap_spin.setValue(state.gap)
            self.margin_spin.setValue(state.margin)
            # Through setChecked rather than with signals blocked: the glass
            # selectors follow their buttons' toggled signal.
            self._background_radio(state.background).setChecked(True)
            self.cut_lines_check.setChecked(state.cut_lines)
            self._cut_lines_user_overridden = state.cut_lines_overridden
            (
                self.landscape_crop_radio
                if state.landscape
                else self.portrait_crop_radio
            ).setChecked(True)
            self._set_rotation_controls_enabled(state.source is not None)
        finally:
            self._restoring_history = False

        if (state.spec, state.custom_mm, state.custom_px) != (
            previous.spec,
            previous.custom_mm,
            previous.custom_px,
        ):
            self._save_spec_preference()
        self._update_background_warning()
        self._refresh_spec_meta()
        if state.source is None:
            self._refresh_preview_meta()
            return
        if recrop:
            if state.detection is None:
                self.face = None
                self._input_warnings = []
            else:
                self.face = state.detection.geometry
            self._refresh_crop(crop_box=state.crop_box)
        elif self.cropped_original is not None:
            self._apply_background_selection()

    def _background_radio(self, background: str) -> QRadioButton:
        return {
            ORIGINAL_BACKGROUND: self.original_background_radio,
            "白": self.white_background_radio,
            "蓝": self.blue_background_radio,
            "红": self.red_background_radio,
        }[background]

    def _is_custom_spec(self) -> bool:
        return self.spec_combo.currentText() in (
            CUSTOM_SPEC_LABEL,
            CUSTOM_PIXEL_SPEC_LABEL,
        )

    def _is_custom_pixel_spec(self) -> bool:
        return self.spec_combo.currentText() == CUSTOM_PIXEL_SPEC_LABEL

    def _spec_size_mm(self) -> tuple[float, float] | None:
        """Return committed millimetres, or None when custom is incomplete.

        Pixel sizes become millimetres at the 300 DPI output resolution, which
        the rest of the pipeline turns back into exactly the pixels entered.
        """
        if self._is_custom_pixel_spec():
            if self._custom_width_px is None or self._custom_height_px is None:
                return None
            return (
                px_to_mm(self._custom_width_px),
                px_to_mm(self._custom_height_px),
            )
        if self._is_custom_spec():
            if self._custom_width_mm is None or self._custom_height_mm is None:
                return None
            return self._custom_width_mm, self._custom_height_mm

        spec = self.specs.get(self.spec_combo.currentText())
        assert spec is not None
        return float(spec["width_mm"]), float(spec["height_mm"])

    def _current_target_size(self) -> TargetSize | None:
        target = self._standard_target_size()
        if target is None:
            return None
        width_mm = target.width_mm
        height_mm = target.height_mm
        if self._crop_orientation_landscape and not self._is_custom_spec():
            width_mm, height_mm = height_mm, width_mm
        return TargetSize(width_mm, height_mm)

    def _standard_target_size(self) -> TargetSize | None:
        size = self._spec_size_mm()
        if size is None:
            return None
        return TargetSize(*size)

    def _set_custom_size_incomplete_state(self) -> None:
        self._crop_warning = ""
        self._crop_space_warning = ""
        self._crop_mode_note = ""
        self._input_warnings = []
        self._layout_error = ""
        self._refresh_warning_banner()
        self.status_label.setText("请填写自定义宽高")

    def _on_background_toggled(self, checked: bool) -> None:
        if not checked or self._restoring_history:
            return
        self._update_background_warning()
        if self.source_image is not None and not self._cut_lines_user_overridden:
            self._apply_auto_cut_lines()
        if self.cropped_original is not None:
            self._apply_background_selection()
        # Taken after the automatic cut-line change above, so both undo
        # together as the one step the user took.
        self._record_edit("底色")

    def _auto_cut_lines_enabled(self) -> bool:
        selected = self._selected_background()
        if selected == ORIGINAL_BACKGROUND:
            return self._original_backdrop_is_white
        return BACKGROUND_COLORS[selected] == (255, 255, 255)

    def _apply_auto_cut_lines(self) -> None:
        self._applying_auto_cut_lines = True
        try:
            self.cut_lines_check.setChecked(
                self.source_image is not None and self._auto_cut_lines_enabled()
            )
        finally:
            self._applying_auto_cut_lines = False

    def _on_cut_lines_toggled(self) -> None:
        if self._restoring_history:
            return
        if self._applying_auto_cut_lines:
            self._refresh_layout()
            return
        self._cut_lines_user_overridden = True
        self._refresh_layout()
        self._record_edit("裁剪线")

    def _on_gap_changed(self) -> None:
        if self._restoring_history:
            return
        self._refresh_layout()
        self._record_edit("间距", merge_key="gap")

    def _on_margin_changed(self) -> None:
        if self._restoring_history:
            return
        self._refresh_layout()
        self._record_edit("边距", merge_key="margin")

    def _selected_background(self) -> str:
        if self.white_background_radio.isChecked():
            return "白"
        if self.blue_background_radio.isChecked():
            return "蓝"
        if self.red_background_radio.isChecked():
            return "红"
        return ORIGINAL_BACKGROUND

    def _update_background_warning(self) -> None:
        self._background_note = ""
        self._refresh_warning_banner()

    def _refresh_warning_banner(self) -> None:
        """Render the highest-priority message: size > layout > background."""
        if self._is_custom_pixel_spec():
            size_error = self._custom_pixel_size_error
        elif self._is_custom_spec():
            size_error = self._custom_size_error
        else:
            size_error = ""
        message = size_error or self._layout_error or self._background_note
        severity = "error" if size_error or self._layout_error else ""
        self.warning_label.setText(message)
        self.warning_label.setVisible(bool(message))
        if self.warning_label.property("severity") == severity:
            return
        self.warning_label.setProperty("severity", severity)
        style = self.warning_label.style()
        style.unpolish(self.warning_label)
        style.polish(self.warning_label)
        self.warning_label.update()

    def _apply_background_selection(
        self,
        *,
        layout_resample: Image.Resampling = Image.Resampling.LANCZOS,
    ) -> None:
        if self.cropped_original is None:
            return
        background = self._selected_background()
        self._update_background_warning()
        if background == ORIGINAL_BACKGROUND:
            self._pending_matting = None
            self.finished_photo = self.cropped_original
            self.crop_preview.set_image(self.finished_photo)
            self._refresh_layout(resample=layout_resample)
            self._set_matting_progress(False)
            self._set_status("保持原底，未执行抠图")
            return

        if (
            self._foreground_cache is not None
            and self._foreground_cache[0] == self._crop_revision
        ):
            self.finished_photo = composite_background(
                self._foreground_cache[1],
                background,
            )
            self.crop_preview.set_image(self.finished_photo)
            self._refresh_layout(resample=layout_resample)
            self._set_matting_progress(False)
            self._set_status("换底完成")
            return

        self.finished_photo = self.cropped_original
        self.crop_preview.set_image(self.finished_photo)
        self._refresh_layout(resample=layout_resample)
        self._request_matting()

    def _request_matting(self) -> None:
        if self.cropped_original is None:
            return
        request = (self._crop_revision, self.cropped_original.copy())
        self._set_matting_progress(True)
        self._set_status("正在后台抠图…")
        if self._active_worker is not None:
            if self._active_matting_revision != self._crop_revision:
                self._pending_matting = request
            return
        self._start_matting_worker(*request)

    def _start_matting_worker(self, revision: int, image: Image.Image) -> None:
        worker = MattingWorker(revision, image)
        worker.signals.succeeded.connect(self._on_matting_succeeded)
        worker.signals.failed.connect(self._on_matting_failed)
        self._active_worker = worker
        self._active_matting_revision = revision
        self._thread_pool.start(worker)

    def _on_matting_succeeded(self, revision: int, foreground: Image.Image) -> None:
        self._active_worker = None
        self._active_matting_revision = None
        if revision == self._crop_revision:
            self._foreground_cache = (revision, foreground)
            if (
                self._pending_matting is not None
                and self._pending_matting[0] == revision
            ):
                self._pending_matting = None
            self._apply_background_selection()
        self._start_latest_pending_or_finish()

    def _on_matting_failed(self, revision: int, message: str) -> None:
        self._active_worker = None
        self._active_matting_revision = None
        if revision == self._crop_revision:
            self._pending_matting = None
            if self._selected_background() != ORIGINAL_BACKGROUND:
                self._suspend_history = True
                try:
                    self.original_background_radio.setChecked(True)
                finally:
                    self._suspend_history = False
                self._recorded_state = self._capture_state()
                self.status_label.setText(
                    f"抠图失败：{message}；已恢复保持原底，可重新选择底色重试"
                )
        self._start_latest_pending_or_finish()

    def _start_latest_pending_or_finish(self) -> None:
        if (
            self._pending_matting is not None
            and self._pending_matting[0] == self._crop_revision
            and self._selected_background() != ORIGINAL_BACKGROUND
            and not (
                self._foreground_cache is not None
                and self._foreground_cache[0] == self._crop_revision
            )
        ):
            revision, image = self._pending_matting
            self._pending_matting = None
            self._start_matting_worker(revision, image)
            return
        self._pending_matting = None
        if self._active_worker is None:
            self._set_matting_progress(False)

    def _invalidate_crop_revision(self) -> None:
        self._layout_refine_timer.stop()
        self._crop_revision += 1
        self._foreground_cache = None
        self._pending_matting = None

    def _set_status(self, message: str) -> None:
        has_warning = bool(self._crop_mode_note or self._crop_warning)
        if self._crop_mode_note:
            message = f"{message}；{self._crop_mode_note}"
        if self._crop_warning:
            message = f"{message}；{self._crop_warning}"
        self._set_style_property(self.status_label, "hasWarning", has_warning)
        self.status_label.setText(message)

    def _set_matting_progress(self, active: bool) -> None:
        self.progress_bar.setVisible(active)

    def _refine_layout_preview(self) -> None:
        if not self._sheet_preview_is_fast:
            return
        if (
            self._selected_background() != ORIGINAL_BACKGROUND
            and not (
                self._foreground_cache is not None
                and self._foreground_cache[0] == self._crop_revision
            )
        ):
            return
        self._refresh_layout()

    def _ensure_full_quality_layout(self) -> None:
        self._layout_refine_timer.stop()
        if self._wheel_commit_timer.isActive():
            self._wheel_commit_timer.stop()
            self._flush_pending_wheel_commit()
        if self._sheet_preview_is_fast:
            self._refresh_layout()

    def _refresh_layout(
        self,
        *,
        resample: Image.Resampling = Image.Resampling.LANCZOS,
        fast_preview: bool = False,
    ) -> None:
        if self.finished_photo is None:
            return
        size = self._spec_size_mm()
        if size is None:
            return
        width_mm, height_mm = size
        gap = self.gap_spin.value()
        margin = self.margin_spin.value()
        try:
            layout = solve_layout(
                width_mm,
                height_mm,
                gap=gap,
                margin=margin,
            )
        except LayoutTooLargeError as error:
            self._layout_error = str(error)
            self.sheet_image = None
            self.sheet_layout = None
            self._sheet_preview_is_fast = False
            self.sheet_preview.clear_image("当前参数无法排入相纸")
            self._set_count(0)
            self._refresh_preview_meta()
            self._refresh_output_actions_enabled()
            self._refresh_warning_banner()
            return

        self._layout_error = ""
        self._refresh_warning_banner()
        self.sheet_layout = layout
        layout_photo = self.finished_photo
        if self._crop_orientation_landscape and not self._is_custom_spec():
            layout_photo = layout_photo.transpose(Image.Transpose.ROTATE_270)
        self.sheet_image = compose_sheet(
            layout_photo,
            width_mm,
            height_mm,
            layout,
            gap=gap,
            draw_cut_lines=self.cut_lines_check.isChecked(),
            resample=resample,
        )
        self.sheet_preview.set_image(self.sheet_image, fast=fast_preview)
        self._sheet_preview_is_fast = resample != Image.Resampling.LANCZOS
        self._set_count(layout.count)
        self._refresh_preview_meta()
        self._refresh_output_actions_enabled()

    def _on_preview_tab_toggled(self, checked: bool) -> None:
        if not checked:
            return
        preview = (
            self.crop_preview
            if self.single_tab_radio.isChecked()
            else self.sheet_preview
        )
        self.preview_stack.setCurrentWidget(preview)

    def _on_preview_page_changed(self, index: int) -> None:
        widget = self.preview_stack.widget(index)
        if isinstance(widget, ImagePreview):
            widget._fit_pixmap()
        self._refresh_preview_meta()

    def _refresh_spec_meta(self) -> None:
        if self._is_custom_pixel_spec():
            if self._custom_width_px and self._custom_height_px:
                self.spec_dim_label.setText(
                    f"{self._custom_width_px} × {self._custom_height_px} px"
                )
            else:
                self.spec_dim_label.setText("自定义 px")
            return
        if self._is_custom_spec():
            if self._custom_width_mm and self._custom_height_mm:
                self.spec_dim_label.setText(
                    f"{self._custom_width_mm:g} × {self._custom_height_mm:g} mm"
                )
            else:
                self.spec_dim_label.setText("自定义 mm")
            return
        spec = self.specs.get(self.spec_combo.currentText())
        if spec is None:
            self.spec_dim_label.setText("")
            return
        self.spec_dim_label.setText(
            f"{spec['width_mm']} × {spec['height_mm']} mm"
        )

    def _refresh_preview_meta(self) -> None:
        if self.preview_stack.currentWidget() is self.crop_preview:
            target = self._current_target_size()
            if target is None:
                self.preview_meta_label.setText("单张成品预览")
                return
            if self._is_custom_pixel_spec():
                self.preview_meta_label.setText(
                    f"{self._custom_width_px} × {self._custom_height_px} px"
                )
                return
            self.preview_meta_label.setText(
                f"{target.width_mm:g} × {target.height_mm:g} mm · "
                f"{mm_to_px(target.width_mm)} × {mm_to_px(target.height_mm)} px"
            )
            return

        if self.sheet_layout is None:
            self.preview_meta_label.setText("102 × 152 mm (4R)")
            return
        orientation = "横向" if self.sheet_layout.paper_rotated else "竖向"
        self.preview_meta_label.setText(
            f"102 × 152 mm · "
            f"{self.sheet_layout.columns}列×{self.sheet_layout.rows}行 {orientation}"
        )

    def _refresh_output_actions_enabled(self) -> None:
        photo_enabled = self.finished_photo is not None
        sheet_enabled = self.sheet_image is not None
        self.export_photo_jpeg_action.setEnabled(photo_enabled)
        self.export_photo_png_action.setEnabled(photo_enabled)
        self.export_photo_pdf_action.setEnabled(photo_enabled)
        self.export_sheet_jpeg_action.setEnabled(sheet_enabled)
        self.export_sheet_png_action.setEnabled(sheet_enabled)
        self.export_sheet_pdf_action.setEnabled(sheet_enabled)
        self.advanced_export_action.setEnabled(photo_enabled)
        self.export_button.setEnabled(photo_enabled or sheet_enabled)
        self.export_menu_action.setEnabled(photo_enabled or sheet_enabled)
        self.print_button.setEnabled(sheet_enabled)
        self.print_action.setEnabled(sheet_enabled)
        # One primary button at a time, on the next step: import while there is
        # no photo, print once there is a sheet to print.
        self._set_style_property(
            self.import_button,
            "variant",
            "primary" if self._original_source_image is None else None,
        )
        self._set_style_property(
            self.print_button,
            "variant",
            "primary" if sheet_enabled else None,
        )

    def _set_count(self, count: int | None) -> None:
        if count is None:
            self.count_label.setText(EMPTY_COUNT_TEXT)
            self._set_style_property(self.count_label, "empty", True)
            return
        self.count_label.setText(f"共 {count} 张")
        self._set_style_property(self.count_label, "empty", False)

    @staticmethod
    def _set_style_property(widget: QWidget, name: str, value: object) -> None:
        """Set a property the stylesheet selects on, restyling only on change."""
        if widget.property(name) == value:
            return
        widget.setProperty(name, value)
        # Before its first polish the widget picks the property up anyway.
        # Polishing it early on macOS drops the push-button layout margins the
        # header is aligned around, lifting just that button 2px.
        if not widget.testAttribute(Qt.WidgetAttribute.WA_WState_Polished):
            return
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()

    def _clear_processed_previews(self, *, keep_face: bool = False) -> None:
        if not keep_face:
            self.face = None
        self.cropped_original = None
        self.finished_photo = None
        self.sheet_image = None
        self.sheet_layout = None
        self._sheet_preview_is_fast = False
        self._layout_error = ""
        self.crop_preview.clear_image("等待自动裁剪")
        self.sheet_preview.clear_image("等待生成相纸排版")
        self._set_count(None)
        self._refresh_preview_meta()
        self._refresh_output_actions_enabled()
        self._refresh_warning_banner()

    def _release_background_work(self) -> None:
        self._wheel_commit_timer.stop()
        self._pending_wheel_box = None
        self._invalidate_crop_revision()
        self._thread_pool.clear()

    def _restore_hidden_window(self, state: Qt.ApplicationState) -> None:
        if state != Qt.ApplicationState.ApplicationActive or not self.isHidden():
            return
        self.show()
        self.raise_()
        self.activateWindow()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._unified_titlebar and not self._titlebar_ready:
            self._titlebar_ready = style_unified_titlebar(self)

    def nativeEvent(self, event_type: QByteArray, message: int) -> object:
        # Cocoa provides the original NSEvent before queuing Qt mouse events.
        if self._titlebar_ready and handle_titlebar_press(int(message), self.header_panel):
            return True, 0
        return super().nativeEvent(event_type, message)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.hide_on_close:
            event.ignore()
            self.hide()
            return
        self._release_background_work()
        super().closeEvent(event)
