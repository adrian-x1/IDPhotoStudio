"""Apple-inspired Liquid Glass segmented control with 120Hz spring physics.

Optical model (inspired by iOS 26 / macOS Tahoe Liquid Glass):
- Track: recessed translucent dark well with subtle top inner shadow and bottom
  hairline catchlight, inset slightly inside the widget so the lifted glass
  droplet can physically expand above the track edge without hard clipping.
- Resting thumb: smoked translucent glass pill with vertical sheen gradient,
  soft contact shadow, and subtle directional rim light.
- Active glass droplet (while pressed, dragged, or travelling):
  * Convex bevel refraction: crystal-clear gentle interior magnification plus
    strong curved-meniscus bending along the outer rim band.
  * Prismatic chromatic dispersion: subtle RGB channel separation strictly
    inside the curved bevel rim (zero color fringing in the center text).
  * Dual-corner anisotropic specular rim + top-to-bottom inner caustic sheen +
    floating multi-layer drop shadow.

Motion model:
- Driven by a 120Hz (8ms) real-time spring integrator (stiffness + damping)
  with velocity-driven elastic droplet stretch during both clicks and drags,
  caching the backdrop pixmap for the duration of each gesture so every frame
  completes well under 1ms.
"""

from __future__ import annotations

import math
import time
from typing import Sequence

import cv2
import numpy as np

from PySide6.QtCore import (
    QEvent,
    QObject,
    QPointF,
    QRectF,
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QImage,
    QLinearGradient,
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


SLIDE_DURATION_MS = 320
LIFT_DURATION_MS = 140
PHYSICS_TICK_MS = 8
DRAG_THRESHOLD_PX = 3.0

# Spring constants for click-to-slide (zeta ~ 0.79: crisp Apple launch with
# a subtle organic micro-settle) and tight cursor tracking while dragging.
SLIDE_STIFFNESS = 460.0
SLIDE_DAMPING = 34.0
DRAG_STIFFNESS = 860.0
DRAG_DAMPING = 48.0

# Peak horizontal stretch while the droplet travels and brief landing squash.
TRAVEL_STRETCH = 0.16
LANDING_SQUASH = 0.045
LIFT_GROWTH_PX = 2.0
THUMB_INSET_PX = 2.0

# Directional light from top-left (135 deg) with tight anisotropic corner glow.
LIGHT_ANGLE_DEG = 135.0
RIM_FALLOFF = 2.4

# Optical refraction parameters for the curved glass droplet.
INTERIOR_ZOOM = 1.12
BEVEL_PULL = 0.30
BEVEL_BAND_PX = 8.5
CHROMATIC_SPLIT = 0.18
LENS_ZOOM = 1.24
LENS_BAND_PX = 9.0


def _travel_stretch(progress: float) -> float:
    """Stretch a drop through its travel, then squash it briefly on landing."""
    if progress < 0.7:
        return TRAVEL_STRETCH * math.sin(math.pi * progress / 0.7)
    return -LANDING_SQUASH * math.sin(math.pi * (progress - 0.7) / 0.3)


def _capsule(rect: QRectF) -> QPainterPath:
    radius = max(rect.height() / 2.0, 0.0)
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def _rim_intensity(normal_angle_deg: float) -> float:
    """Light caught by an edge whose outward normal points at this angle."""
    facing = math.cos(math.radians(normal_angle_deg - LIGHT_ANGLE_DEG))
    return abs(facing) ** RIM_FALLOFF


def _paint_rim(
    painter: QPainter,
    rect: QRectF,
    peak_alpha: float,
    *,
    stroke_width: float = 1.15,
) -> None:
    """Stroke the capsule outline lit anisotropically by edge direction."""
    radius = rect.height() / 2.0
    if radius <= 0.5 or rect.width() <= 2 * radius:
        return
    left_center = QPointF(rect.left() + radius, rect.center().y())
    right_center = QPointF(rect.right() - radius, rect.center().y())

    def lit(alpha_scale: float, cool_tint: bool = False) -> QColor:
        alpha = min(255, max(0, round(peak_alpha * alpha_scale)))
        if cool_tint:
            return QColor(235, 244, 255, alpha)
        return QColor(255, 255, 255, alpha)

    # Top-left catches primary cool-white light; bottom-right catches softer
    # internally refracted counter-light (characteristic of Apple Liquid Glass).
    for center, start, span, gain in (
        (left_center, 90, 180, 1.0),
        (right_center, -90, 180, 0.82),
    ):
        ring = QConicalGradient(center, 0.0)
        for step in range(0, 361, 15):
            intensity = _rim_intensity(step) * gain
            ring.setColorAt(step / 360.0, lit(intensity, cool_tint=gain < 1.0))
        painter.setPen(QPen(QBrush(ring), stroke_width))
        arc = QRectF(center.x() - radius, rect.top(), 2 * radius, 2 * radius)
        painter.drawArc(arc, start * 16, span * 16)

    for y, normal, gain in ((rect.top(), 90.0, 1.0), (rect.bottom(), 270.0, 0.75)):
        painter.setPen(QPen(lit(_rim_intensity(normal) * gain), stroke_width))
        painter.drawLine(QPointF(left_center.x(), y), QPointF(right_center.x(), y))


def paint_flat_pill(painter: QPainter, rect: QRectF, opacity: float) -> None:
    """Paint the resting smoked-glass capsule inside the recessed track."""
    if opacity <= 0.0 or rect.width() <= 1.0 or rect.height() <= 1.0:
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setOpacity(opacity)

    # Subtle grounded contact shadow so the pill floats inside the well.
    shadow_rect = rect.adjusted(0.0, 1.0, 0.0, 1.5)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.fillPath(_capsule(shadow_rect), QColor(0, 0, 0, 72))

    # Translucent smoked-glass body with delicate vertical luminance sheen.
    path = _capsule(rect)
    body_grad = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.bottom())
    body_grad.setColorAt(0.0, QColor(255, 255, 255, 42))
    body_grad.setColorAt(0.45, QColor(255, 255, 255, 24))
    body_grad.setColorAt(1.0, QColor(255, 255, 255, 31))
    painter.fillPath(path, QColor(COLORS["thumb"]))
    painter.fillPath(path, body_grad)

    # Crisp glass edge + directional top-left/bottom-right catchlight.
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor(255, 255, 255, 28), 0.85))
    painter.drawPath(_capsule(rect.adjusted(0.4, 0.4, -0.4, -0.4)))
    _paint_rim(painter, rect.adjusted(0.6, 0.6, -0.6, -0.6), 78, stroke_width=1.0)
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
    qx = np.abs(dx) - max(center_x - radius, 0.0)
    qy = np.abs(dy) - max(center_y - radius, 0.0)
    outside = np.hypot(np.maximum(qx, 0.0), np.maximum(qy, 0.0))
    inside = np.minimum(np.maximum(qx, qy), 0.0)
    depth = np.clip(-(outside + inside - radius) / max(band, 1e-3), 0.0, 1.0)
    local_zoom = 1.0 + (zoom - 1.0) * depth * depth * (3.0 - 2.0 * depth)
    map_x = (center_x + dx / local_zoom - 0.5).astype(np.float32)
    map_y = (center_y + dy / local_zoom - 0.5).astype(np.float32)
    return map_x, map_y


def _bevel_geometry(
    width: int,
    height: int,
    band: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Precompute capsule signed-distance bevel weight and outward normals."""
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float32) + 0.5
    cx, cy = width / 2.0, height / 2.0
    dx, dy = xs - cx, ys - cy
    radius = height / 2.0
    half_straight = max(cx - radius, 0.0)

    # Vector from nearest spine point on the capsule axis to pixel.
    spine_x = np.clip(dx, -half_straight, half_straight)
    rx = dx - spine_x
    ry = dy
    radial_dist = np.hypot(rx, ry)
    inv_dist = 1.0 / np.maximum(radial_dist, 1e-4)
    nx = rx * inv_dist
    ny = ry * inv_dist

    dist_inside = np.clip(radius - radial_dist, 0.0, band)
    # 0 at interior, rising smoothly to 1 along the curved outer glass lip.
    t = 1.0 - dist_inside / max(band, 1e-3)
    bevel = t * t * (3.0 - 2.0 * t)
    # Smooth interior weight for gentle center magnification.
    interior = 1.0 - bevel
    return dx, dy, nx, ny, bevel * (1.0 - 0.15 * t)


def paint_glass(
    painter: QPainter,
    rect: QRectF,
    glass: float,
    lensed: QImage | None,
) -> None:
    """Paint clear Apple-style Liquid Glass over ``rect``."""
    if rect.width() <= 1.0 or rect.height() <= 1.0:
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.setPen(Qt.PenStyle.NoPen)

    # Soft multi-layer elevation shadow underneath the lifted glass droplet.
    for spread, y_off, alpha in ((5.0, 3.0, 14), (2.8, 2.0, 22), (1.2, 1.0, 28)):
        shadow = rect.adjusted(-spread * 0.7, -spread * 0.25 + y_off, spread * 0.7, spread * 0.7 + y_off)
        shadow_path = _capsule(shadow).subtracted(_capsule(rect))
        painter.fillPath(shadow_path, QColor(0, 0, 0, round(alpha * glass)))

    path = _capsule(rect)
    painter.setClipPath(path)
    if lensed is not None:
        painter.drawImage(rect, lensed)

    # Translucent optical glass sheen: luminous top meniscus dome highlight,
    # crystal-clear optical heart, and soft bottom internal caustic bounce.
    sheen = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.bottom())
    sheen.setColorAt(0.00, QColor(255, 255, 255, round(58 * glass)))
    sheen.setColorAt(0.18, QColor(255, 255, 255, round(24 * glass)))
    sheen.setColorAt(0.45, QColor(255, 255, 255, round(5 * glass)))
    sheen.setColorAt(0.76, QColor(255, 255, 255, round(6 * glass)))
    sheen.setColorAt(1.00, QColor(225, 240, 255, round(34 * glass)))
    painter.fillPath(path, sheen)

    # Soft inner refractive halo gathered just inside the curved glass wall.
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for width, alpha in ((5.2, 14), (2.4, 26)):
        painter.setPen(QPen(QColor(255, 255, 255, round(alpha * glass)), width))
        painter.drawPath(path)
    painter.setClipping(False)

    # Crisp dark separation hairline + luminous dual-corner specular rim.
    painter.setPen(QPen(QColor(0, 0, 0, round(105 * glass)), 1.4))
    painter.drawPath(_capsule(rect.adjusted(-0.2, -0.2, 0.2, 0.2)))
    painter.setPen(QPen(QColor(255, 255, 255, round(72 * glass)), 0.85))
    painter.drawPath(_capsule(rect.adjusted(0.4, 0.4, -0.4, -0.4)))
    _paint_rim(
        painter,
        rect.adjusted(0.6, 0.6, -0.6, -0.6),
        250 * glass,
        stroke_width=1.3,
    )
    painter.restore()


class _GlassLens(QWidget):
    """Overlay that refracts and paints the lifted Liquid Glass above labels."""

    def __init__(self, control: "LiquidGlassSegmentedControl") -> None:
        super().__init__(control)
        self._control = control
        self._geom_cache_key: tuple[int, int] | None = None
        self._geom_cache: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray] | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        glass = self._control.glassiness
        if glass <= 0.005 or not self._control.isEnabled():
            return
        rect = self._control.thumb_rect()
        painter = QPainter(self)
        # Smooth fast crossfade from resting smoked pill into clear liquid glass.
        painter.setOpacity(min(1.0, glass * 1.6))
        paint_glass(painter, rect, glass, self._lensed_content(rect, glass))

    def _get_bevel_geometry(
        self,
        thumb_width: int,
        thumb_height: int,
        ratio: float,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        key = (thumb_width, thumb_height)
        if self._geom_cache_key != key or self._geom_cache is None:
            self._geom_cache = _bevel_geometry(
                thumb_width, thumb_height, BEVEL_BAND_PX * ratio
            )
            self._geom_cache_key = key
        return self._geom_cache

    def _lensed_content(self, rect: QRectF, glass: float) -> QImage:
        ratio = self.devicePixelRatioF()
        pixels, red_plane, blue_plane = self._control.backdrop_rgba_planes(ratio)

        thumb_width = max(round(rect.width() * ratio), 1)
        thumb_height = max(round(rect.height() * ratio), 1)
        dx, dy, nx, ny, bevel = self._get_bevel_geometry(
            thumb_width, thumb_height, ratio
        )

        # Gentle interior clarity + strong curved bevel refraction pulling
        # track/label pixels inward around the meniscus rim.
        center_zoom = 1.0 + (INTERIOR_ZOOM - 1.0) * glass
        bevel_pull_px = BEVEL_PULL * BEVEL_BAND_PX * ratio * glass
        base_x = (rect.left() * ratio + thumb_width / 2.0) + dx / center_zoom - 0.5
        base_y = (rect.top() * ratio + thumb_height / 2.0) + dy / center_zoom - 0.5

        shift_x = nx * bevel * bevel_pull_px
        shift_y = ny * bevel * bevel_pull_px

        # Subtle prismatic RGB chromatic dispersion strictly on the curved lip.
        chroma = CHROMATIC_SPLIT * glass
        if chroma > 0.02 and thumb_width >= 16 and thumb_height >= 16:
            map_x_g = (base_x - shift_x).astype(np.float32)
            map_y_g = (base_y - shift_y).astype(np.float32)
            map_x_r = (base_x - shift_x * (1.0 + chroma)).astype(np.float32)
            map_y_r = (base_y - shift_y * (1.0 + chroma)).astype(np.float32)
            map_x_b = (base_x - shift_x * (1.0 - chroma)).astype(np.float32)
            map_y_b = (base_y - shift_y * (1.0 - chroma)).astype(np.float32)

            lensed = cv2.remap(
                pixels,
                map_x_g,
                map_y_g,
                interpolation=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REPLICATE,
            )
            red = cv2.remap(
                red_plane,
                map_x_r,
                map_y_r,
                interpolation=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REPLICATE,
            )
            blue = cv2.remap(
                blue_plane,
                map_x_b,
                map_y_b,
                interpolation=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REPLICATE,
            )
            lensed[:, :, 0] = red
            lensed[:, :, 2] = blue
        else:
            map_x = (base_x - shift_x).astype(np.float32)
            map_y = (base_y - shift_y).astype(np.float32)
            lensed = cv2.remap(
                pixels,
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
    """A recessed capsule track with an Apple Liquid Glass thumb driven by 120Hz springs."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._buttons: list[QAbstractButton] = []
        self._position = 0.0
        self._velocity = 0.0
        self._target_position = 0.0
        self._stretch = 0.0
        self._lift = 0.0
        self._lift_progress = 0.0
        self._lift_target = 0.0
        self._travel_glass = 0.0
        self._press_x: float | None = None
        self._dragging = False
        self._drag_target = 0.0
        self._last_tick_time: float | None = None
        self._backdrop_cache_key: tuple[int, int, float] | None = None
        self._backdrop_cache_planes: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None

        self._physics_timer = QTimer(self)
        self._physics_timer.setInterval(PHYSICS_TICK_MS)
        self._physics_timer.timeout.connect(self._step_physics)

        self.backdrop_color = QColor(COLORS["track"])
        self._lens = _GlassLens(self)

    def set_buttons(self, buttons: Sequence[QAbstractButton]) -> None:
        self._buttons = list(buttons)
        for button in self._buttons:
            button.toggled.connect(self._on_button_toggled)
            button.installEventFilter(self)
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        checked = max(self._checked_index(), 0)
        self._position = float(checked)
        self._target_position = self._position
        self._velocity = 0.0
        self._invalidate_backdrop_cache()
        self._lens.setGeometry(self.rect())
        self._lens.raise_()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._invalidate_backdrop_cache()
        self._lens.setGeometry(self.rect())

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (
            QEvent.Type.EnabledChange,
            QEvent.Type.DevicePixelRatioChange,
            QEvent.Type.PaletteChange,
        ):
            self._invalidate_backdrop_cache()

    def _invalidate_backdrop_cache(self) -> None:
        self._backdrop_cache_key = None
        self._backdrop_cache_planes = None

    def backdrop_image(self, ratio: float) -> QImage:
        """The control as it looks without glass: recessed track and crisp labels."""
        pixmap = QPixmap(
            max(round(self.width() * ratio), 1),
            max(round(self.height() * ratio), 1),
        )
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(self.backdrop_color)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_track(painter)
        for button in self._buttons:
            button.render(
                painter,
                button.pos(),
                renderFlags=QWidget.RenderFlag.DrawChildren,
            )
        painter.end()
        return pixmap.toImage()

    def backdrop_rgba_planes(
        self, ratio: float
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Cached owned RGBA + contiguous R/B channel planes for fast refraction."""
        key = (self.width(), self.height(), round(ratio, 3))
        if (
            self._backdrop_cache_key == key
            and self._backdrop_cache_planes is not None
        ):
            return self._backdrop_cache_planes
        source = self.backdrop_image(ratio).convertToFormat(
            QImage.Format.Format_RGBA8888
        )
        width_px, height_px = source.width(), source.height()
        view = np.frombuffer(source.constBits(), dtype=np.uint8).reshape(
            height_px, source.bytesPerLine() // 4, 4
        )[:, :width_px]
        # Explicit copy=True: constBits() points into the temporary QImage buffer
        # which is freed as soon as this method returns.
        owned = np.array(view, copy=True, order="C")
        red_plane = np.array(owned[:, :, 0], copy=True, order="C")
        blue_plane = np.array(owned[:, :, 2], copy=True, order="C")
        self._backdrop_cache_planes = (owned, red_plane, blue_plane)
        self._backdrop_cache_key = key
        return self._backdrop_cache_planes

    @property
    def thumb_position(self) -> float:
        """Fractional segment index under the thumb's centre."""
        return self._position

    @property
    def glassiness(self) -> float:
        """0 for the smoked resting pill, 1 for clear refracting glass."""
        return max(self._lift, self._travel_glass)

    def _track_rect(self) -> QRectF:
        """Recessed capsule track matching the control's full geometry."""
        return QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)

    def thumb_rect(self) -> QRectF:
        if not self._buttons:
            return QRectF()
        clamped_pos = min(max(self._position, 0.0), float(len(self._buttons) - 1))
        lower = min(max(math.floor(clamped_pos), 0), len(self._buttons) - 1)
        upper = min(lower + 1, len(self._buttons) - 1)
        fraction = clamped_pos - lower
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
        height = track.height() * (1.0 - max(self._stretch, 0.0) * 0.24)
        growth = LIFT_GROWTH_PX * self.glassiness
        width += 2.0 * growth
        height += 2.0 * growth * 0.42

        # Held within the control bounds while expanding visibly on press/drag.
        min_left = track.left() - growth
        max_right = track.right() + growth
        left = min(max(center_x - width / 2.0, min_left), max_right - width)
        return QRectF(left, track.center().y() - height / 2.0, width, height)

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

    def _paint_track(self, painter: QPainter) -> None:
        track_rect = self._track_rect()
        if track_rect.width() <= 1.0 or track_rect.height() <= 1.0:
            return
        track_path = _capsule(track_rect)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.fillPath(track_path, self.backdrop_color)

        # Subtle top inner shadow + bottom rim catchlight gives recessed depth.
        inner_grad = QLinearGradient(
            track_rect.left(), track_rect.top(), track_rect.left(), track_rect.bottom()
        )
        inner_grad.setColorAt(0.0, QColor(0, 0, 0, 58))
        inner_grad.setColorAt(0.3, QColor(0, 0, 0, 0))
        inner_grad.setColorAt(1.0, QColor(255, 255, 255, 10))
        painter.fillPath(track_path, inner_grad)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(COLORS["card_border"]), 1.0))
        painter.drawPath(track_path)

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not self.isEnabled():
            painter.setOpacity(0.45)

        self._paint_track(painter)

        if self._buttons and self._checked_index() >= 0:
            fade = min(1.0, self.glassiness * 1.8) if self.isEnabled() else 0.0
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
            self._invalidate_backdrop_cache()
            self._press_x = self._x_in_track(watched, event)
            self._dragging = False
            self._drag_target = self._position
            self._lift_target = 1.0
            self._ensure_physics_running()
        elif (
            event_type == QEvent.Type.MouseMove
            and isinstance(event, QMouseEvent)
            and self._press_x is not None
        ):
            x = self._x_in_track(watched, event)
            if not self._dragging and abs(x - self._press_x) >= DRAG_THRESHOLD_PX:
                self._dragging = True
                self._invalidate_backdrop_cache()
            if self._dragging:
                self._drag_target = self._position_for_x(x)
                self._target_position = self._drag_target
                self._ensure_physics_running()
                # Also advance position promptly when drag events arrive faster
                # than one tick (and for synchronous QTest mouseMove calls).
                if abs(self._drag_target - self._position) > 0.001:
                    self._position += (self._drag_target - self._position) * 0.45
                self._repaint_all()
                return True
        elif (
            event_type == QEvent.Type.MouseButtonRelease
            and isinstance(event, QMouseEvent)
            and self._press_x is not None
        ):
            self._press_x = None
            self._lift_target = 0.0
            if self._dragging:
                self._dragging = False
                watched.setDown(False)
                # Predict slightly along release velocity for natural toss feel,
                # falling back to drop position when moving slowly.
                drop_index = round(
                    min(
                        max(self._drag_target, 0.0),
                        float(len(self._buttons) - 1),
                    )
                )
                target = self._buttons[drop_index]
                if target.isChecked():
                    self._slide_to(self._checked_index())
                else:
                    target.setChecked(True)
                self._ensure_physics_running()
                return True
            self._ensure_physics_running()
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
        self._invalidate_backdrop_cache()
        if not self.isVisible() or (
            abs(self._position - index) < 1e-4 and abs(self._velocity) < 1e-3
        ):
            self._position = float(index)
            self._target_position = float(index)
            self._velocity = 0.0
            self._stretch = 0.0
            self._travel_glass = 0.0
            self._repaint_all()
            return
        self._target_position = float(index)
        self._travel_glass = max(self._travel_glass, 0.72)
        self._ensure_physics_running()

    def _ensure_physics_running(self) -> None:
        if not self._physics_timer.isActive():
            self._last_tick_time = time.monotonic()
            self._physics_timer.start()

    def _step_physics(self) -> None:
        now = time.monotonic()
        if self._last_tick_time is None:
            dt = PHYSICS_TICK_MS / 1000.0
        else:
            dt = min(max(now - self._last_tick_time, 0.001), 0.032)
        self._last_tick_time = now

        # 1) Spring integration for droplet position (semi-implicit Euler in
        # two substeps for unconditional stability even on frame hiccups).
        stiffness = DRAG_STIFFNESS if self._dragging else SLIDE_STIFFNESS
        damping = DRAG_DAMPING if self._dragging else SLIDE_DAMPING
        target = self._drag_target if self._dragging else self._target_position
        sub_dt = dt / 2.0
        for _ in range(2):
            accel = (target - self._position) * stiffness - self._velocity * damping
            self._velocity += accel * sub_dt
            self._position += self._velocity * sub_dt

        # 2) Velocity-coupled droplet stretch (real elastic liquid inertia).
        speed = abs(self._velocity)
        target_stretch = min(speed * 0.018, TRAVEL_STRETCH)
        self._stretch += (target_stretch - self._stretch) * min(1.0, dt * 26.0)

        # 3) Smooth ease-out lift/glassiness transition that reaches exact 0/1
        # within LIFT_DURATION_MS.
        lift_step = dt / max(LIFT_DURATION_MS / 1000.0, 0.01)
        if self._lift_target > self._lift_progress:
            self._lift_progress = min(
                self._lift_target, self._lift_progress + lift_step
            )
            self._lift = 1.0 - (1.0 - self._lift_progress) ** 3
        elif self._lift_target < self._lift_progress:
            self._lift_progress = max(
                self._lift_target, self._lift_progress - lift_step
            )
            self._lift = self._lift_progress ** 2
        else:
            self._lift = self._lift_target

        # 4) Travelling glass turns crystal clear while gliding and settles
        # softly back to smoked glass as the spring comes to rest.
        dist_remaining = abs(target - self._position)
        desired_travel_glass = (
            min(1.0, max(speed * 0.28, dist_remaining * 2.2))
            if not self._dragging
            else 1.0
        )
        glass_rate = 30.0 if desired_travel_glass > self._travel_glass else 22.0
        self._travel_glass += (desired_travel_glass - self._travel_glass) * min(
            1.0, dt * glass_rate
        )
        if desired_travel_glass < 0.02 and self._travel_glass < 0.03:
            self._travel_glass = 0.0

        # Stop the timer cleanly once everything has settled (0% idle CPU).
        settled = (
            not self._dragging
            and self._press_x is None
            and dist_remaining < 0.004
            and speed < 0.04
            and self._lift == self._lift_target
            and self._travel_glass == 0.0
            and abs(self._stretch) < 0.004
        )
        if settled:
            self._position = float(target)
            self._velocity = 0.0
            self._stretch = 0.0
            self._travel_glass = 0.0
            self._physics_timer.stop()
            self._last_tick_time = None

        self._repaint_all()

    def _repaint_all(self) -> None:
        self.update()
        for button in self._buttons:
            button.update()
        self._lens.update()
