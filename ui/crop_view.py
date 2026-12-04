"""Interactive fixed-ratio crop overlay rendered over the source image."""

from __future__ import annotations

from PIL import Image
from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPaintEvent,
    QPainter,
    QPen,
    QPixmap,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QStyle, QStyleOption, QWidget

from core.crop import (
    CropBox,
    TargetSize,
    integer_crop_bounds,
    is_insufficient_resolution,
)
from ui.theme import COLORS, CONTROL_ICON_PATHS


def _pil_to_qpixmap(image: Image.Image) -> QPixmap:
    """Convert a PIL image to QPixmap without unnecessary RGBA expansion."""
    if image.mode == "RGB":
        raw = image.tobytes("raw", "RGB")
        qimage = QImage(
            raw,
            image.width,
            image.height,
            image.width * 3,
            QImage.Format.Format_RGB888,
        )
        return QPixmap.fromImage(qimage.copy())
    rgba = image.convert("RGBA")
    raw = rgba.tobytes("raw", "RGBA")
    qimage = QImage(
        raw,
        rgba.width,
        rgba.height,
        rgba.width * 4,
        QImage.Format.Format_RGBA8888,
    )
    return QPixmap.fromImage(qimage.copy())


class CropView(QWidget):
    """Show an image with a movable, corner-resizable crop rectangle."""

    cropBoxChanged = Signal(object)
    interactionFinished = Signal(object)
    emptyStateActivated = Signal()

    HANDLE_HIT_RADIUS = 16.0
    MIN_CROP_VIEW_SIZE = 48.0
    MASK_OPACITY = 0.55
    FRAME_OPACITY = 0.70
    CORNER_MARK_LENGTH = 18.0
    CORNER_MARK_WIDTH = 2.5
    # Keeps the photo off the rounded stage edge drawn by the theme.
    STAGE_INSET = 10
    EMPTY_TITLE = "拖入照片"
    EMPTY_HELPER = "或点击选择 JPG / PNG / WEBP 等"

    _CORNER_SIGNS = {
        "top_left": (-1, -1),
        "top_right": (1, -1),
        "bottom_right": (1, 1),
        "bottom_left": (-1, 1),
    }

    def __init__(self) -> None:
        super().__init__()
        self._source_image: Image.Image | None = None
        self._pixmap: QPixmap | None = None
        self._display_pixmap: QPixmap | None = None
        self._display_cache_key: tuple[int, int, float] | None = None
        self._image_width = 0.0
        self._image_height = 0.0
        self._crop_box: CropBox | None = None
        self._automatic_box: CropBox | None = None
        self._aspect_ratio = 1.0
        self._target_size: TargetSize | None = None
        self._drag_mode: str | None = None
        self._drag_start_point: QPointF | None = None
        self._drag_start_box: CropBox | None = None
        self._drag_changed = False
        self._empty_hovered = False
        self._wheel_active = False
        self._wheel_step_in_progress = False
        self._wheel_idle_timer = QTimer(self)
        self._wheel_idle_timer.setSingleShot(True)
        self._wheel_idle_timer.setInterval(140)
        self._wheel_idle_timer.timeout.connect(self._finish_wheel_interaction)

        self.setMinimumSize(160, 220)
        self.setObjectName("cropCanvas")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setContentsMargins(
            self.STAGE_INSET,
            self.STAGE_INSET,
            self.STAGE_INSET,
            self.STAGE_INSET,
        )
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("原图裁剪框")
        self.setAccessibleDescription("拖入照片，或按 Enter、Space 选择照片")

    @property
    def crop_box(self) -> CropBox | None:
        return self._crop_box

    @property
    def is_dragging(self) -> bool:
        return self._drag_mode is not None

    @property
    def is_wheel_active(self) -> bool:
        return self._wheel_active

    @property
    def is_wheel_step(self) -> bool:
        return self._wheel_step_in_progress

    @property
    def is_interacting(self) -> bool:
        return self._drag_mode is not None or self._wheel_active

    def pixmap(self) -> QPixmap:
        return self._pixmap or QPixmap()

    def set_image(self, image: Image.Image) -> None:
        self._wheel_idle_timer.stop()
        self._wheel_active = False
        self._source_image = image
        self._pixmap = _pil_to_qpixmap(image)
        self._display_pixmap = None
        self._display_cache_key = None
        self._image_width = float(image.width)
        self._image_height = float(image.height)
        self._crop_box = None
        self._automatic_box = None
        self._drag_mode = None
        self.update()

    def set_content(
        self,
        image: Image.Image,
        automatic_box: CropBox,
        aspect_ratio: float,
        *,
        target_size: TargetSize | None = None,
        crop_box: CropBox | None = None,
    ) -> None:
        """Show ``image`` with ``crop_box``, or the automatic box if omitted."""
        if aspect_ratio <= 0:
            raise ValueError("crop aspect ratio must be positive")
        self.set_image(image)
        self._aspect_ratio = aspect_ratio
        self._target_size = target_size
        self._validate_box(automatic_box)
        if crop_box is not None:
            self._validate_box(crop_box)
        self._automatic_box = automatic_box
        self._crop_box = crop_box or automatic_box
        self.update()

    def clear_image(self) -> None:
        self._wheel_idle_timer.stop()
        self._wheel_active = False
        self._source_image = None
        self._pixmap = None
        self._display_pixmap = None
        self._display_cache_key = None
        self._image_width = 0.0
        self._image_height = 0.0
        self._crop_box = None
        self._automatic_box = None
        self._target_size = None
        self._drag_mode = None
        self.update()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._display_pixmap = None
        self._display_cache_key = None

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.DevicePixelRatioChange:
            self._display_pixmap = None
            self._display_cache_key = None
            self.update()

    def _display_pixmap_for(self, image_rect: QRectF) -> QPixmap:
        assert self._pixmap is not None
        dpr = max(self.devicePixelRatioF(), 1.0)
        target_w = max(round(image_rect.width() * dpr), 1)
        target_h = max(round(image_rect.height() * dpr), 1)
        key = (target_w, target_h, round(dpr, 3))
        if self._display_cache_key == key and self._display_pixmap is not None:
            return self._display_pixmap

        if self._source_image is not None and (
            target_w < self._source_image.width
            or target_h < self._source_image.height
        ):
            resized = self._source_image.resize(
                (target_w, target_h), Image.Resampling.LANCZOS
            )
            pixmap = _pil_to_qpixmap(resized)
        else:
            pixmap = self._pixmap.scaled(
                target_w,
                target_h,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        pixmap.setDevicePixelRatio(dpr)
        self._display_pixmap = pixmap
        self._display_cache_key = key
        return pixmap

    @property
    def crop_pixel_size(self) -> tuple[int, int] | None:
        if self._crop_box is None:
            return None
        left, top, right, bottom = integer_crop_bounds(
            self._crop_box,
            round(self._image_width),
            round(self._image_height),
            self._aspect_ratio,
        )
        return right - left, bottom - top

    @property
    def crop_size_text(self) -> str:
        size = self.crop_pixel_size
        if size is None:
            return ""
        return f"{size[0]} × {size[1]}"

    @property
    def crop_size_is_insufficient(self) -> bool:
        size = self.crop_pixel_size
        if size is None or self._target_size is None:
            return False
        return is_insufficient_resolution(
            CropBox(0, 0, size[0], size[1]),
            self._target_size,
        )

    def reset_to_auto(self) -> None:
        if self._automatic_box is None or self._crop_box == self._automatic_box:
            return
        self._crop_box = self._automatic_box
        self.update()
        self.cropBoxChanged.emit(self._crop_box)
        self.interactionFinished.emit(self._crop_box)

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        painter = QPainter(self)
        style_option = QStyleOption()
        style_option.initFrom(self)
        self.style().drawPrimitive(
            QStyle.PrimitiveElement.PE_Widget,
            style_option,
            painter,
            self,
        )
        if self._pixmap is None or self._pixmap.isNull():
            self._paint_empty_state(painter)
            return

        image_rect = self._image_rect()
        display_pixmap = self._display_pixmap_for(image_rect)
        painter.drawPixmap(
            image_rect,
            display_pixmap,
            QRectF(display_pixmap.rect()),
        )
        if self._crop_box is None:
            return

        crop_rect = self._crop_rect_widget()
        shade = QColor(0, 0, 0, round(255 * self.MASK_OPACITY))
        painter.fillRect(
            QRectF(image_rect.left(), image_rect.top(), image_rect.width(), crop_rect.top() - image_rect.top()),
            shade,
        )
        painter.fillRect(
            QRectF(image_rect.left(), crop_rect.bottom(), image_rect.width(), image_rect.bottom() - crop_rect.bottom()),
            shade,
        )
        painter.fillRect(
            QRectF(image_rect.left(), crop_rect.top(), crop_rect.left() - image_rect.left(), crop_rect.height()),
            shade,
        )
        painter.fillRect(
            QRectF(crop_rect.right(), crop_rect.top(), image_rect.right() - crop_rect.right(), crop_rect.height()),
            shade,
        )

        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._drag_mode is not None:
            guide_pen = QPen(QColor(255, 255, 255, 58), 1.0)
            painter.setPen(guide_pen)
            center_x = crop_rect.center().x()
            eye_y = crop_rect.top() + crop_rect.height() * 0.42
            painter.drawLine(
                QPointF(center_x, crop_rect.top()),
                QPointF(center_x, crop_rect.bottom()),
            )
            painter.drawLine(
                QPointF(crop_rect.left(), eye_y),
                QPointF(crop_rect.right(), eye_y),
            )

        frame_color = QColor(
            255,
            255,
            255,
            round(255 * self.FRAME_OPACITY),
        )
        painter.setPen(QPen(frame_color, 1))
        painter.drawRect(crop_rect)

        corner_pen = QPen(QColor(255, 255, 255), self.CORNER_MARK_WIDTH)
        corner_pen.setCapStyle(Qt.PenCapStyle.SquareCap)
        corner_pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(corner_pen)
        directions = {
            "top_left": (1, 1),
            "top_right": (-1, 1),
            "bottom_right": (-1, -1),
            "bottom_left": (1, -1),
        }
        for name, point in self._handle_points().items():
            horizontal, vertical = directions[name]
            painter.drawLine(
                point,
                QPointF(
                    point.x() + horizontal * self.CORNER_MARK_LENGTH,
                    point.y(),
                ),
            )
            painter.drawLine(
                point,
                QPointF(
                    point.x(),
                    point.y() + vertical * self.CORNER_MARK_LENGTH,
                ),
            )
        self._paint_crop_size(painter, image_rect)

    def _paint_empty_state(self, painter: QPainter) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bounds = QRectF(self.contentsRect())
        card_width = min(max(bounds.width() - 40.0, 120.0), 380.0)
        card_height = min(max(bounds.height() - 40.0, 160.0), 236.0)
        card_rect = QRectF(
            bounds.center().x() - card_width / 2.0,
            bounds.center().y() - card_height / 2.0,
            card_width,
            card_height,
        )

        painter.setBrush(
            QColor(COLORS["surface_elevated"] if self._empty_hovered else COLORS["surface"])
        )
        border_color = QColor(
            COLORS["focus"] if self._empty_hovered else COLORS["drop_zone"]
        )
        drop_zone_pen = QPen(border_color, 1.5)
        drop_zone_pen.setDashPattern([5.0, 4.0])
        painter.setPen(drop_zone_pen)
        painter.drawRoundedRect(card_rect, 16.0, 16.0)

        medallion_size = 54.0
        medallion_top = card_rect.center().y() - 56.0
        medallion_rect = QRectF(
            card_rect.center().x() - medallion_size / 2.0,
            medallion_top,
            medallion_size,
            medallion_size,
        )
        painter.setPen(QPen(QColor(COLORS["border"]), 1.0))
        painter.setBrush(QColor(COLORS["control"]))
        painter.drawEllipse(medallion_rect)

        icon_size = 24
        icon = QIcon(str(CONTROL_ICON_PATHS["add_photo"]))
        painter.drawPixmap(
            QRect(
                round(medallion_rect.center().x() - icon_size / 2),
                round(medallion_rect.center().y() - icon_size / 2),
                icon_size,
                icon_size,
            ),
            icon.pixmap(icon_size, icon_size),
        )

        font = painter.font()
        font.setPixelSize(15)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(COLORS["text"]))
        title_rect = QRectF(
            card_rect.left() + 16.0,
            medallion_rect.bottom() + 16.0,
            card_rect.width() - 32.0,
            22.0,
        )
        painter.drawText(title_rect, Qt.AlignmentFlag.AlignCenter, self.EMPTY_TITLE)

        font.setPixelSize(12)
        font.setWeight(QFont.Weight.Normal)
        painter.setFont(font)
        painter.setPen(QColor(COLORS["muted_text"]))
        helper_rect = QRectF(
            card_rect.left() + 16.0,
            title_rect.bottom() + 4.0,
            card_rect.width() - 32.0,
            20.0,
        )
        painter.drawText(
            helper_rect,
            Qt.AlignmentFlag.AlignCenter,
            self.EMPTY_HELPER,
        )
        painter.restore()

    def _paint_crop_size(self, painter: QPainter, image_rect: QRectF) -> None:
        text = self.crop_size_text
        if not text:
            return
        painter.save()
        font = painter.font()
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.Medium)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        padding_x = 9.0
        padding_y = 4.0
        width = metrics.horizontalAdvance(text) + padding_x * 2
        height = metrics.height() + padding_y * 2
        badge = QRectF(
            image_rect.right() - width - 10.0,
            image_rect.bottom() - height - 10.0,
            width,
            height,
        )
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(255, 255, 255, 32), 1.0))
        painter.setBrush(QColor(12, 13, 16, 196))
        painter.drawRoundedRect(badge, 6.0, 6.0)
        color_name = (
            COLORS["warning_text"]
            if self.crop_size_is_insufficient
            else COLORS["text"]
        )
        painter.setPen(QColor(color_name))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if (
            event.button() == Qt.MouseButton.LeftButton
            and (self._pixmap is None or self._pixmap.isNull())
        ):
            self.setFocus()
            self.emptyStateActivated.emit()
            event.accept()
            return
        if (
            event.button() != Qt.MouseButton.LeftButton
            or self._crop_box is None
        ):
            super().mousePressEvent(event)
            return
        mode = self._hit_test(event.position())
        if mode is None:
            super().mousePressEvent(event)
            return
        self._drag_mode = mode
        self._drag_start_point = self._widget_to_image(event.position())
        self._drag_start_box = self._crop_box
        self._drag_changed = False
        self.grabMouse()
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_mode is None:
            if self._pixmap is None or self._pixmap.isNull():
                if not self._empty_hovered:
                    self._empty_hovered = True
                    self.update()
                self.setCursor(Qt.CursorShape.PointingHandCursor)
                super().mouseMoveEvent(event)
                return
            self._update_cursor(event.position())
            super().mouseMoveEvent(event)
            return
        self._update_drag(event.position())
        event.accept()

    def leaveEvent(self, event) -> None:
        if self._empty_hovered:
            self._empty_hovered = False
            self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if (
            event.button() != Qt.MouseButton.LeftButton
            or self._drag_mode is None
        ):
            super().mouseReleaseEvent(event)
            return
        self._update_drag(event.position())
        self.releaseMouse()
        self._drag_mode = None
        self._drag_start_point = None
        self._drag_start_box = None
        self.unsetCursor()
        if self._drag_changed and self._crop_box is not None:
            self.interactionFinished.emit(self._crop_box)
        event.accept()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self._crop_box is None:
            super().wheelEvent(event)
            return

        if event.phase() == Qt.ScrollPhase.ScrollEnd:
            if self._wheel_active:
                self._finish_wheel_interaction()
            event.accept()
            return

        pixel_delta_y = event.pixelDelta().y()
        angle_delta_y = event.angleDelta().y()
        has_trackpad_pixels = not event.pixelDelta().isNull()

        if has_trackpad_pixels:
            if pixel_delta_y == 0:
                event.accept()
                return
            # macOS trackpad emits smooth high-frequency pixel deltas; 16px
            # matches one tactile wheel notch while staying silky at 120Hz.
            steps = max(min(pixel_delta_y / 16.0, 6.0), -6.0)
        else:
            if angle_delta_y == 0:
                super().wheelEvent(event)
                return
            steps = angle_delta_y / 120.0

        base = (
            1.005
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            else 1.02
        )
        new_box = self._scale_box(base**steps)

        if has_trackpad_pixels:
            # Continuous trackpad gesture: stream live crop updates at 120Hz
            # and commit one interactionFinished once fingers/momentum settle.
            self._wheel_active = True
            self._wheel_idle_timer.start()
            if new_box != self._crop_box:
                self._crop_box = new_box
                self.update()
                self.cropBoxChanged.emit(new_box)
            event.accept()
            return

        self._wheel_step_in_progress = True
        try:
            self._apply_discrete_box(new_box)
        finally:
            self._wheel_step_in_progress = False
        event.accept()

    def _finish_wheel_interaction(self) -> None:
        self._wheel_idle_timer.stop()
        if not self._wheel_active:
            return
        self._wheel_active = False
        if self._crop_box is not None:
            self.interactionFinished.emit(self._crop_box)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if (
            self._pixmap is None or self._pixmap.isNull()
        ) and event.key() in (
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
            Qt.Key.Key_Space,
        ):
            self.emptyStateActivated.emit()
            event.accept()
            return
        directions = {
            Qt.Key.Key_Left: (-1.0, 0.0),
            Qt.Key.Key_Right: (1.0, 0.0),
            Qt.Key.Key_Up: (0.0, -1.0),
            Qt.Key.Key_Down: (0.0, 1.0),
        }
        direction = directions.get(event.key())
        if self._crop_box is None or direction is None:
            super().keyPressEvent(event)
            return
        distance = (
            10.0
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            else 1.0
        )
        self._apply_discrete_box(
            self._move_by(direction[0] * distance, direction[1] * distance)
        )
        event.accept()

    def _apply_discrete_box(self, box: CropBox) -> None:
        if box == self._crop_box:
            return
        self._crop_box = box
        self.update()
        self.cropBoxChanged.emit(box)
        self.interactionFinished.emit(box)

    def _scale_box(self, factor: float) -> CropBox:
        box = self._crop_box
        assert box is not None
        center_x = (box.left + box.right) / 2.0
        center_y = (box.top + box.bottom) / 2.0
        scale = self._image_scale()
        minimum_width = (
            self.MIN_CROP_VIEW_SIZE / scale * max(1.0, self._aspect_ratio)
        )
        maximum_width = min(
            2.0 * min(center_x, self._image_width - center_x),
            2.0
            * min(center_y, self._image_height - center_y)
            * self._aspect_ratio,
        )
        width = min(max(box.width * factor, minimum_width), maximum_width)
        height = width / self._aspect_ratio
        return CropBox(
            center_x - width / 2.0,
            center_y - height / 2.0,
            center_x + width / 2.0,
            center_y + height / 2.0,
        )

    def _move_by(self, delta_x: float, delta_y: float) -> CropBox:
        box = self._crop_box
        assert box is not None
        left = min(
            max(box.left + delta_x, 0.0),
            self._image_width - box.width,
        )
        top = min(
            max(box.top + delta_y, 0.0),
            self._image_height - box.height,
        )
        return CropBox(left, top, left + box.width, top + box.height)

    def _update_drag(self, widget_point: QPointF) -> None:
        if (
            self._drag_mode is None
            or self._drag_start_point is None
            or self._drag_start_box is None
        ):
            return
        image_point = self._widget_to_image(widget_point)
        if self._drag_mode == "move":
            new_box = self._move_box(image_point)
        else:
            new_box = self._resize_box(image_point)
        if new_box == self._crop_box:
            return
        self._crop_box = new_box
        self._drag_changed = True
        self.update()
        self.cropBoxChanged.emit(new_box)

    def _move_box(self, image_point: QPointF) -> CropBox:
        start = self._drag_start_box
        origin = self._drag_start_point
        assert start is not None and origin is not None
        left = start.left + image_point.x() - origin.x()
        top = start.top + image_point.y() - origin.y()
        left = min(max(left, 0.0), self._image_width - start.width)
        top = min(max(top, 0.0), self._image_height - start.height)
        return CropBox(left, top, left + start.width, top + start.height)

    def _resize_box(self, image_point: QPointF) -> CropBox:
        start = self._drag_start_box
        mode = self._drag_mode
        assert start is not None and mode in self._CORNER_SIGNS
        sign_x, sign_y = self._CORNER_SIGNS[mode]
        anchor_x = start.right if sign_x < 0 else start.left
        anchor_y = start.bottom if sign_y < 0 else start.top

        raw_width = max(0.0, sign_x * (image_point.x() - anchor_x))
        raw_height = max(0.0, sign_y * (image_point.y() - anchor_y))
        desired_width = max(raw_width, raw_height * self._aspect_ratio)

        scale = self._image_scale()
        minimum_width = (
            self.MIN_CROP_VIEW_SIZE / scale * max(1.0, self._aspect_ratio)
        )
        maximum_width_x = anchor_x if sign_x < 0 else self._image_width - anchor_x
        maximum_height = anchor_y if sign_y < 0 else self._image_height - anchor_y
        maximum_width = min(
            maximum_width_x,
            maximum_height * self._aspect_ratio,
        )
        width = min(max(desired_width, minimum_width), maximum_width)
        height = width / self._aspect_ratio

        left = anchor_x - width if sign_x < 0 else anchor_x
        right = anchor_x if sign_x < 0 else anchor_x + width
        top = anchor_y - height if sign_y < 0 else anchor_y
        bottom = anchor_y if sign_y < 0 else anchor_y + height
        return CropBox(left, top, right, bottom)

    def _hit_test(self, widget_point: QPointF) -> str | None:
        radius_squared = self.HANDLE_HIT_RADIUS**2
        for name, handle in self._handle_points().items():
            delta = widget_point - handle
            if delta.x() ** 2 + delta.y() ** 2 <= radius_squared:
                return name
        if self._crop_rect_widget().contains(widget_point):
            return "move"
        return None

    def _update_cursor(self, widget_point: QPointF) -> None:
        mode = self._hit_test(widget_point) if self._crop_box is not None else None
        if mode in {"top_left", "bottom_right"}:
            cursor = Qt.CursorShape.SizeFDiagCursor
        elif mode in {"top_right", "bottom_left"}:
            cursor = Qt.CursorShape.SizeBDiagCursor
        elif mode == "move":
            cursor = Qt.CursorShape.SizeAllCursor
        else:
            cursor = Qt.CursorShape.ArrowCursor
        self.setCursor(cursor)

    def _handle_points(self) -> dict[str, QPointF]:
        rect = self._crop_rect_widget()
        return {
            "top_left": rect.topLeft(),
            "top_right": rect.topRight(),
            "bottom_right": rect.bottomRight(),
            "bottom_left": rect.bottomLeft(),
        }

    def _crop_rect_widget(self) -> QRectF:
        if self._crop_box is None:
            return QRectF()
        top_left = self._image_to_widget(
            QPointF(self._crop_box.left, self._crop_box.top)
        )
        bottom_right = self._image_to_widget(
            QPointF(self._crop_box.right, self._crop_box.bottom)
        )
        return QRectF(top_left, bottom_right).normalized()

    def _image_rect(self) -> QRectF:
        if self._image_width <= 0 or self._image_height <= 0:
            return QRectF()
        bounds = self.contentsRect()
        scale = min(
            bounds.width() / self._image_width,
            bounds.height() / self._image_height,
        )
        width = self._image_width * scale
        height = self._image_height * scale
        return QRectF(
            bounds.left() + (bounds.width() - width) / 2,
            bounds.top() + (bounds.height() - height) / 2,
            width,
            height,
        )

    def _image_scale(self) -> float:
        rect = self._image_rect()
        return rect.width() / self._image_width

    def _image_to_widget(self, image_point: QPointF) -> QPointF:
        rect = self._image_rect()
        scale = self._image_scale()
        return QPointF(
            rect.left() + image_point.x() * scale,
            rect.top() + image_point.y() * scale,
        )

    def _widget_to_image(self, widget_point: QPointF) -> QPointF:
        rect = self._image_rect()
        scale = self._image_scale()
        return QPointF(
            (widget_point.x() - rect.left()) / scale,
            (widget_point.y() - rect.top()) / scale,
        )

    def _validate_box(self, box: CropBox) -> None:
        if box.width <= 0 or box.height <= 0:
            raise ValueError("crop box must have positive dimensions")
        if (
            box.left < 0
            or box.top < 0
            or box.right > self._image_width
            or box.bottom > self._image_height
        ):
            raise ValueError("crop box must stay inside the image")
        if abs(box.width / box.height - self._aspect_ratio) >= 1e-6:
            raise ValueError("crop box must match the configured aspect ratio")
