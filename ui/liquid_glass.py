"""Liquid-glass selection thumb for segmented controls.

The look follows how current Liquid Glass recreations build the material
rather than the glossy gel buttons of older phones: no sheen band, a body that
is almost clear, and light only on the rim, strongest where the edge faces the
light.  The rim model is the one Kyant0/AndroidLiquidGlass uses for its
highlight shader -- intensity is |dot(edge normal, light direction)| raised to
a falloff -- with the light at 45 degrees from the top left, as in
rdev/liquid-glass-react's 135-degree rim gradient.  As in iOS 26, the thumb
is a plain flat pill at rest and only turns to glass while it is held, dragged
or travelling, and there is no track outline -- only the thumb.

The glass is also a lens.  Whatever lies under it is re-rendered magnified,
with the magnification easing back to none across a band at the rim, so the
content bends continuously into the glass as it would under a drop of water.
That is the refraction model of shuding/liquid-glass and liquid-glass-react,
done on the CPU with OpenCV's remap because Qt widgets have no shader stage.
"""

from __future__ import annotations

import math
from typing import Sequence

import cv2
import numpy as np

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPointF,
    QRectF,
    Qt,
    QVariantAnimation,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QImage,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QResizeEvent,
)
from PySide6.QtWidgets import QAbstractButton, QFrame, QWidget

from ui.theme import COLORS


SLIDE_DURATION_MS = 420
LIFT_DURATION_MS = 160
DRAG_THRESHOLD_PX = 3.0
# Peak horizontal stretch while the thumb travels, as a fraction of its width.
TRAVEL_STRETCH = 0.18
# Brief narrowing as it lands, the drop settling back into shape.
LANDING_SQUASH = 0.05
LIFT_GROWTH_PX = 2.0
THUMB_INSET_PX = 2.0
# Screen angle the light comes from: 135 degrees is the top left.
LIGHT_ANGLE_DEG = 135.0
# Higher values pull the rim light into the two corners facing toward and
# away from the light, leaving the long edges dim.
RIM_FALLOFF = 2.2
# Magnification at the centre of fully formed glass.
LENS_ZOOM = 1.28
# Width of the rim band, in logical pixels, across which the magnification
# eases from LENS_ZOOM down to none -- where the content visibly bends.
LENS_BAND_PX = 9.0


def _travel_stretch(progress: float) -> float:
    """Stretch a drop through its travel, then squash it briefly on landing."""
    if progress < 0.7:
        return TRAVEL_STRETCH * math.sin(math.pi * progress / 0.7)
    return -LANDING_SQUASH * math.sin(math.pi * (progress - 0.7) / 0.3)


def _capsule(rect: QRectF) -> QPainterPath:
    radius = rect.height() / 2
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def _rim_intensity(normal_angle_deg: float) -> float:
    """Light caught by an edge whose outward normal points at this angle."""
    facing = math.cos(math.radians(normal_angle_deg - LIGHT_ANGLE_DEG))
    return abs(facing) ** RIM_FALLOFF


def _paint_rim(painter: QPainter, rect: QRectF, peak_alpha: float) -> None:
    """Stroke the capsule outline lit by edge direction.

    The rounded ends take their light from a conical gradient centred on each
    end circle, where the angle from the centre is exactly the edge normal;
    the straight top and bottom edges face straight up and down, so each gets
    a single value.
    """
    radius = rect.height() / 2
    left_center = QPointF(rect.left() + radius, rect.center().y())
    right_center = QPointF(rect.right() - radius, rect.center().y())

    def lit(alpha_scale: float) -> QColor:
        return QColor(255, 255, 255, round(peak_alpha * alpha_scale))

    for center, start, span in ((left_center, 90, 180), (right_center, -90, 180)):
        ring = QConicalGradient(center, 0.0)
        for step in range(0, 361, 15):
            ring.setColorAt(step / 360.0, lit(_rim_intensity(step)))
        painter.setPen(QPen(QBrush(ring), 1.1))
        arc = QRectF(center.x() - radius, rect.top(), 2 * radius, 2 * radius)
        painter.drawArc(arc, start * 16, span * 16)

    for y, normal in ((rect.top(), 90.0), (rect.bottom(), 270.0)):
        painter.setPen(QPen(lit(_rim_intensity(normal)), 1.1))
        painter.drawLine(QPointF(left_center.x(), y), QPointF(right_center.x(), y))


def paint_flat_pill(painter: QPainter, rect: QRectF, opacity: float) -> None:
    """Paint the resting thumb: a crisp elevated capsule inside the track."""
    if opacity <= 0.0:
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setOpacity(opacity)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.fillPath(_capsule(rect), QColor(COLORS["thumb"]))
    painter.setPen(QPen(QColor(255, 255, 255, 24), 0.8))
    painter.drawPath(_capsule(rect.adjusted(0.4, 0.4, -0.4, -0.4)))
    _paint_rim(painter, rect.adjusted(0.6, 0.6, -0.6, -0.6), 44)
    painter.restore()


def lens_maps(
    width: int,
    height: int,
    zoom: float,
    band: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Source coordinates that magnify a capsule of this pixel size.

    Each pixel samples from nearer the centre by the local zoom, which is
    ``zoom`` in the interior and eases (smoothstep) to 1 at the capsule edge
    over ``band`` pixels.  Sampling the identity at the edge keeps the lensed
    image continuous with what surrounds the glass.
    """
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float32) + 0.5
    center_x, center_y = width / 2.0, height / 2.0
    dx, dy = xs - center_x, ys - center_y
    radius = height / 2.0
    # Signed distance to the capsule (negative inside), as in the shaders.
    qx = np.abs(dx) - (center_x - radius)
    qy = np.abs(dy) - (center_y - radius)
    outside = np.hypot(np.maximum(qx, 0.0), np.maximum(qy, 0.0))
    inside = np.minimum(np.maximum(qx, qy), 0.0)
    depth = np.clip(-(outside + inside - radius) / max(band, 1e-3), 0.0, 1.0)
    local_zoom = 1.0 + (zoom - 1.0) * depth * depth * (3.0 - 2.0 * depth)
    map_x = (center_x + dx / local_zoom - 0.5).astype(np.float32)
    map_y = (center_y + dy / local_zoom - 0.5).astype(np.float32)
    return map_x, map_y


def paint_glass(
    painter: QPainter,
    rect: QRectF,
    glass: float,
    lensed: QImage | None,
) -> None:
    """Paint clear glass over ``rect``, showing ``lensed`` through it.

    Qt cannot refract what lies behind a widget, so the caller supplies the
    content already passed through the lens; this adds what light does at a
    glass surface: a faint lifted shadow, light gathered just inside the rim,
    a hairline that defines the edge and the directional rim highlight.
    """
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.setPen(Qt.PenStyle.NoPen)

    for spread, alpha in ((3.0, 10), (1.5, 18)):
        shadow = rect.adjusted(-spread, -spread * 0.5 + 1.5, spread, spread + 1.5)
        shadow_path = _capsule(shadow).subtracted(_capsule(rect))
        painter.fillPath(shadow_path, QColor(0, 0, 0, round(alpha * glass)))

    path = _capsule(rect)
    painter.setClipPath(path)
    if lensed is not None:
        painter.drawImage(rect, lensed)
    painter.fillPath(path, QColor(255, 255, 255, 10))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for width, alpha in ((5.0, 8), (2.4, 14)):
        painter.setPen(QPen(QColor(255, 255, 255, alpha), width))
        painter.drawPath(path)
    painter.setClipping(False)

    painter.setPen(QPen(QColor(255, 255, 255, 48), 0.8))
    painter.drawPath(_capsule(rect.adjusted(0.4, 0.4, -0.4, -0.4)))
    _paint_rim(painter, rect.adjusted(0.6, 0.6, -0.6, -0.6), 230)
    painter.restore()


class _GlassLens(QWidget):
    """Overlay that draws the glass on top of the segment labels.

    The labels are child widgets and paint after their parent, so glass that
    shows them magnified has to sit above them.  It never takes the mouse; the
    segments underneath keep every click and drag.
    """

    def __init__(self, control: "LiquidGlassSegmentedControl") -> None:
        super().__init__(control)
        self._control = control
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        glass = self._control.glassiness
        if glass <= 0.0 or not self._control.isEnabled():
            return
        rect = self._control.thumb_rect()
        painter = QPainter(self)
        # Fade in fast so a tap still reads as glass, but crossfade with the
        # flat pill underneath rather than popping.
        painter.setOpacity(min(1.0, glass * 2.5))
        paint_glass(painter, rect, glass, self._lensed_content(rect, glass))

    def _lensed_content(self, rect: QRectF, glass: float) -> QImage:
        ratio = self.devicePixelRatioF()
        source = self._control.backdrop_image(ratio).convertToFormat(
            QImage.Format.Format_RGBA8888
        )
        width_px, height_px = source.width(), source.height()
        pixels = np.frombuffer(source.constBits(), dtype=np.uint8).reshape(
            height_px, source.bytesPerLine() // 4, 4
        )[:, :width_px]

        thumb_width = max(round(rect.width() * ratio), 1)
        thumb_height = max(round(rect.height() * ratio), 1)
        zoom = 1.0 + (LENS_ZOOM - 1.0) * glass
        map_x, map_y = lens_maps(
            thumb_width, thumb_height, zoom, LENS_BAND_PX * ratio
        )
        map_x += rect.left() * ratio
        map_y += rect.top() * ratio
        lensed = cv2.remap(
            np.ascontiguousarray(pixels),
            map_x,
            map_y,
            interpolation=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )
        return QImage(
            lensed.data,
            thumb_width,
            thumb_height,
            thumb_width * 4,
            QImage.Format.Format_RGBA8888,
        ).copy()


class LiquidGlassSegmentedControl(QFrame):
    """A capsule track whose selection is a glass thumb that slides and drags.

    The segment buttons still own clicks, focus, keyboard and accessibility,
    so screen readers keep hearing radio buttons.  This frame only paints the
    track and the thumb beneath them, watches their mouse events to let the
    thumb be dragged, and tells each segment how much of it the thumb covers
    so its label can light up as the glass passes over.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._buttons: list[QAbstractButton] = []
        self._position = 0.0
        self._stretch = 0.0
        self._lift = 0.0
        self._travel_glass = 0.0
        self._press_x: float | None = None
        self._dragging = False
        self._slide_from = 0.0
        self._slide_target = 0.0

        self._slide = QVariantAnimation(self)
        self._slide.setDuration(SLIDE_DURATION_MS)
        self._slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.valueChanged.connect(self._on_slide_frame)
        self._slide.finished.connect(self._on_slide_finished)

        self._lift_animation = QVariantAnimation(self)
        self._lift_animation.setDuration(LIFT_DURATION_MS)
        self._lift_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._lift_animation.valueChanged.connect(self._on_lift_frame)

        # Segments sit inside a recessed darkroom track so options read as one
        # grounded group instead of loose labels floating on the panel.
        self.backdrop_color = QColor(COLORS["track"])
        self._lens = _GlassLens(self)

    def set_buttons(self, buttons: Sequence[QAbstractButton]) -> None:
        self._buttons = list(buttons)
        for button in self._buttons:
            button.toggled.connect(self._on_button_toggled)
            button.installEventFilter(self)
            # The glass already shows which segment is selected.  A focus ring
            # left behind by a mouse click would draw a second, competing
            # outline, so only keyboard users -- who need it -- get one.
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._position = float(self._checked_index())
        self._lens.setGeometry(self.rect())
        self._lens.raise_()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._lens.setGeometry(self.rect())

    def backdrop_image(self, ratio: float) -> QImage:
        """The control as it looks without glass: backdrop and labels only."""
        pixmap = QPixmap(
            max(round(self.width() * ratio), 1),
            max(round(self.height() * ratio), 1),
        )
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(self.backdrop_color)
        painter = QPainter(pixmap)
        for button in self._buttons:
            button.render(
                painter,
                button.pos(),
                renderFlags=QWidget.RenderFlag.DrawChildren,
            )
        painter.end()
        return pixmap.toImage()

    @property
    def thumb_position(self) -> float:
        """Fractional segment index under the thumb's centre."""
        return self._position

    @property
    def glassiness(self) -> float:
        """0 for the flat pill at rest, 1 for clear glass while interacting."""
        return max(self._lift, self._travel_glass)

    def thumb_rect(self) -> QRectF:
        if not self._buttons:
            return QRectF()
        lower = min(max(math.floor(self._position), 0), len(self._buttons) - 1)
        upper = min(lower + 1, len(self._buttons) - 1)
        fraction = self._position - lower
        start = QRectF(self._buttons[lower].geometry())
        end = QRectF(self._buttons[upper].geometry())
        center_x = (
            start.center().x() + (end.center().x() - start.center().x()) * fraction
        )
        width = start.width() + (end.width() - start.width()) * fraction

        track = QRectF(self.rect()).adjusted(
            THUMB_INSET_PX, THUMB_INSET_PX, -THUMB_INSET_PX, -THUMB_INSET_PX
        )
        width *= 1.0 + self._stretch
        height = track.height() * (1.0 - max(self._stretch, 0.0) * 0.3)
        growth = LIFT_GROWTH_PX * self.glassiness
        width += 2 * growth
        height += 2 * growth * 0.5
        # Held against the track ends, so a stretching thumb pulls away from
        # the edge it is leaving instead of poking through it.
        left = min(
            max(center_x - width / 2, track.left() - growth),
            track.right() + growth - width,
        )
        return QRectF(left, track.center().y() - height / 2, width, height)

    def coverage(self, button: QAbstractButton) -> float:
        """Share (0-1) of ``button`` the thumb currently covers horizontally."""
        segment = QRectF(button.geometry())
        thumb = self.thumb_rect()
        overlap = min(segment.right(), thumb.right()) - max(
            segment.left(), thumb.left()
        )
        if segment.width() <= 0:
            return 0.0
        return min(max(overlap / segment.width(), 0.0), 1.0)

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not self.isEnabled():
            painter.setOpacity(0.45)

        track_rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if track_rect.width() > 0 and track_rect.height() > 0:
            track_path = _capsule(track_rect)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.fillPath(track_path, self.backdrop_color)
            painter.setPen(QPen(QColor(COLORS["card_border"]), 1.0))
            painter.drawPath(track_path)

        # At rest the thumb is an elevated capsule under the labels; the lens
        # overlay takes over while held, dragged, or travelling.
        if self._buttons and self._checked_index() >= 0:
            fade = min(1.0, self.glassiness * 2.5) if self.isEnabled() else 0.0
            paint_flat_pill(painter, self.thumb_rect(), 1.0 - fade)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched not in self._buttons or not self.isEnabled():
            return super().eventFilter(watched, event)
        event_type = event.type()
        if (
            event_type == QEvent.Type.MouseButtonPress
            and isinstance(event, QMouseEvent)
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self._press_x = self._x_in_track(watched, event)
            self._dragging = False
            self._animate_lift(1.0)
        elif (
            event_type == QEvent.Type.MouseMove
            and isinstance(event, QMouseEvent)
            and self._press_x is not None
        ):
            x = self._x_in_track(watched, event)
            if not self._dragging and abs(x - self._press_x) >= DRAG_THRESHOLD_PX:
                self._dragging = True
                self._slide.stop()
                self._stretch = 0.0
            if self._dragging:
                self._position = self._position_for_x(x)
                self._repaint_all()
                return True
        elif (
            event_type == QEvent.Type.MouseButtonRelease
            and isinstance(event, QMouseEvent)
            and self._press_x is not None
        ):
            self._press_x = None
            self._animate_lift(0.0)
            if self._dragging:
                self._dragging = False
                watched.setDown(False)
                target = self._buttons[round(self._position)]
                if target.isChecked():
                    self._slide_to(self._checked_index())
                else:
                    target.setChecked(True)
                return True
        return super().eventFilter(watched, event)

    def _x_in_track(self, button: QAbstractButton, event: QMouseEvent) -> float:
        return button.mapTo(self, event.position().toPoint()).x()

    def _position_for_x(self, x: float) -> float:
        centers = [QRectF(button.geometry()).center().x() for button in self._buttons]
        if x <= centers[0]:
            return 0.0
        for index in range(len(centers) - 1):
            if x <= centers[index + 1]:
                span = centers[index + 1] - centers[index]
                return index + (x - centers[index]) / span if span else float(index)
        return float(len(centers) - 1)

    def _checked_index(self) -> int:
        for index, button in enumerate(self._buttons):
            if button.isChecked():
                return index
        return -1

    def _on_button_toggled(self, checked: bool) -> None:
        if checked:
            self._slide_to(self._checked_index())

    def _slide_to(self, index: int) -> None:
        if index < 0:
            return
        self._slide.stop()
        if not self.isVisible() or abs(self._position - index) < 1e-6:
            self._position = float(index)
            self._stretch = 0.0
            self._travel_glass = 0.0
            self._repaint_all()
            return
        self._slide_from = self._position
        self._slide_target = float(index)
        self._slide.setStartValue(0.0)
        self._slide.setEndValue(1.0)
        self._slide.start()

    def _on_slide_frame(self, value: object) -> None:
        # The animation's value is already eased; the stretch follows raw time
        # so the drop is longest mid-flight whatever the easing does.
        travelled = float(value)
        self._position = (
            self._slide_from + (self._slide_target - self._slide_from) * travelled
        )
        elapsed = self._slide.currentTime() / max(self._slide.duration(), 1)
        self._stretch = _travel_stretch(elapsed)
        # The pill turns to glass on the way and settles back to flat.
        self._travel_glass = math.sin(math.pi * min(elapsed, 1.0))
        self._repaint_all()

    def _on_slide_finished(self) -> None:
        self._position = float(self._slide_target)
        self._stretch = 0.0
        self._travel_glass = 0.0
        self._repaint_all()

    def _animate_lift(self, target: float) -> None:
        self._lift_animation.stop()
        self._lift_animation.setStartValue(self._lift)
        self._lift_animation.setEndValue(target)
        self._lift_animation.start()

    def _on_lift_frame(self, value: object) -> None:
        self._lift = float(value)
        self._repaint_all()

    def _repaint_all(self) -> None:
        self.update()
        for button in self._buttons:
            button.update()
        self._lens.update()
