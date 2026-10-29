"""Liquid-glass selection thumb for segmented controls."""

from __future__ import annotations

import math
from typing import Sequence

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
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import QAbstractButton, QFrame, QWidget

from ui.theme import COLORS


SLIDE_DURATION_MS = 420
LIFT_DURATION_MS = 160
DRAG_THRESHOLD_PX = 3.0
# Peak horizontal stretch while the thumb travels, as a fraction of its width.
TRAVEL_STRETCH = 0.28
# Brief narrowing as it lands, the drop settling back into shape.
LANDING_SQUASH = 0.06
LIFT_GROWTH_PX = 2.0
THUMB_INSET_PX = 2.0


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


def paint_glass_capsule(painter: QPainter, rect: QRectF, lift: float) -> None:
    """Paint a clear capsule lit like a drop of glass.

    Qt cannot refract what lies behind a widget, so the material is carried by
    light alone: a soft shadow lifts it, a bright rim catches light along the
    top edge, a darker inner edge gives it thickness, light gathers again along
    the bottom edge as it would passing through a lens, and a thin sheen sits
    just under the top.  ``lift`` (0-1) brightens all of it while held.
    """
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)

    for spread, alpha in ((2.4, 30), (1.2, 50)):
        shadow = rect.adjusted(-spread, -spread * 0.3 + 1.0, spread, spread + 1.0)
        painter.fillPath(_capsule(shadow), QColor(0, 0, 0, alpha))

    path = _capsule(rect)
    body = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    body.setColorAt(0.0, QColor(255, 255, 255, round(54 + 22 * lift)))
    body.setColorAt(0.55, QColor(255, 255, 255, round(12 + 10 * lift)))
    body.setColorAt(1.0, QColor(255, 255, 255, round(40 + 14 * lift)))
    painter.fillPath(path, body)
    # The faintest warm tint keeps the glass in the app's amber family
    # without turning it into a brown pill.
    painter.fillPath(path, QColor(232, 176, 75, 14))

    painter.setClipPath(path)
    sheen_rect = QRectF(
        rect.left() + rect.width() * 0.12,
        rect.top() + 1.5,
        rect.width() * 0.76,
        rect.height() * 0.42,
    )
    sheen = QLinearGradient(sheen_rect.topLeft(), sheen_rect.bottomLeft())
    sheen.setColorAt(0.0, QColor(255, 255, 255, round(70 + 40 * lift)))
    sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.fillPath(_capsule(sheen_rect), sheen)

    edge = QPen(QColor(0, 0, 0, 46), 1.6)
    painter.setPen(edge)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(_capsule(rect.adjusted(1.6, 1.6, -1.6, -1.6)))
    painter.setClipping(False)

    rim = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    rim.setColorAt(0.0, QColor(255, 255, 255, round(190 + 50 * lift)))
    rim.setColorAt(0.4, QColor(255, 255, 255, 40))
    rim.setColorAt(0.75, QColor(255, 255, 255, 40))
    rim.setColorAt(1.0, QColor(255, 255, 255, round(120 + 40 * lift)))
    painter.setPen(QPen(QBrush(rim), 1.0))
    painter.drawPath(_capsule(rect.adjusted(0.5, 0.5, -0.5, -0.5)))
    painter.restore()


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
        self.setProperty("liquidGlass", True)
        self._buttons: list[QAbstractButton] = []
        self._position = 0.0
        self._stretch = 0.0
        self._lift = 0.0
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

    @property
    def thumb_position(self) -> float:
        """Fractional segment index under the thumb's centre."""
        return self._position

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
        growth = LIFT_GROWTH_PX * self._lift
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

        track = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        track_path = _capsule(track)
        painter.fillPath(track_path, QColor(COLORS["preview_background"]))
        painter.save()
        painter.setClipPath(track_path)
        groove = QLinearGradient(track.topLeft(), track.bottomLeft())
        groove.setColorAt(0.0, QColor(0, 0, 0, 90))
        groove.setColorAt(0.35, QColor(0, 0, 0, 0))
        painter.fillRect(track, groove)
        painter.restore()
        painter.setPen(QPen(QColor(COLORS["border"]), 1.0))
        painter.drawPath(track_path)

        if self._buttons and self._checked_index() >= 0:
            paint_glass_capsule(painter, self.thumb_rect(), self._lift)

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
        self._stretch = _travel_stretch(
            self._slide.currentTime() / max(self._slide.duration(), 1)
        )
        self._repaint_all()

    def _on_slide_finished(self) -> None:
        self._position = float(self._slide_target)
        self._stretch = 0.0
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
