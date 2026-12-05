"""Refined neutral darkroom theme for ID Photo Studio."""

from __future__ import annotations

from pathlib import Path
import sys

from PySide6.QtCore import QEvent, QObject, QRect, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QIconEngine, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QWidget


# Neutral darkroom palette inspired by Linear and Lightroom:
# - Deep neutral canvas stage (#0C0D10) keeps skin tones and ID backdrop colors
#   unbiased.
# - Unified chrome (#141519) separates from the canvas via 1px hairline borders
#   instead of stacked boxes.
# - Monochrome alabaster CTA (#ECEEF2) directs the next step without clashing
#   with white/blue/red photo swatches; restrained cobalt (#2F6FE8 / #5A94FF)
#   handles focus and active states.
COLORS = {
    "background": "#0C0D10",
    "surface": "#141519",
    "surface_elevated": "#191B21",
    "surface_muted": "#1D2028",
    "track": "#0E1014",
    "thumb": "#272B35",
    "control": "#1C1F26",
    "control_hover": "#242832",
    "control_pressed": "#2D323E",
    "preview_background": "#0E1013",
    "stage_border": "#21242C",
    "card_border": "#21242C",
    "drop_zone": "#343946",
    "text": "#ECEEF2",
    "muted_text": "#8E94A0",
    "subtle_text": "#666C78",
    "disabled_text": "#525663",
    "border": "#2A2E38",
    "border_hover": "#3B4150",
    "border_strong": "#3B4150",
    "primary": "#ECEEF2",
    "primary_hover": "#FFFFFF",
    "primary_pressed": "#D4D8E0",
    "on_primary": "#0E1014",
    "accent": "#2F6FE8",
    "accent_hover": "#4380F5",
    "on_accent": "#FFFFFF",
    "focus": "#5A94FF",
    "gold": "#E8B856",
    "warning_background": "rgba(229, 169, 59, 18)",
    "warning_border": "rgba(229, 169, 59, 72)",
    "warning_text": "#F0C060",
    "warning_accent": "#E5A93B",
    "error": "#E05252",
    "error_text": "#F28B8B",
    "danger_hover_bg": "rgba(224, 82, 82, 34)",
    "danger_pressed_bg": "rgba(224, 82, 82, 54)",
}


def _resource_root() -> Path:
    bundle_root = getattr(sys, "_MEIPASS", None)
    if bundle_root is not None:
        return Path(bundle_root)
    return Path(__file__).resolve().parents[1]


_ICON_DIR = _resource_root() / "ui" / "icons"
CONTROL_ICON_PATHS = {
    "chevron_down": _ICON_DIR / "chevron-down.svg",
    "spin_up": _ICON_DIR / "spin-up.svg",
    "spin_down": _ICON_DIR / "spin-down.svg",
    "checkmark": _ICON_DIR / "checkmark.svg",
    "rotate_left": _ICON_DIR / "rotate-left.svg",
    "rotate_right": _ICON_DIR / "rotate-right.svg",
    "reset_spin": _ICON_DIR / "reset-spin.svg",
    "add_photo": _ICON_DIR / "add-photo.svg",
    "trash": _ICON_DIR / "trash.svg",
    "undo": _ICON_DIR / "undo.svg",
    "redo": _ICON_DIR / "redo.svg",
}


# Near-white strokes drawn at this opacity over dark surfaces land on
# disabled_text grey, so disabled icons fade in lockstep with disabled labels.
DISABLED_ICON_OPACITY = 0.38


def _icon_url(name: str) -> str:
    return CONTROL_ICON_PATHS[name].as_posix()


class _FadingIconEngine(QIconEngine):
    """Draw an icon file, faded rather than recoloured when disabled.

    Qt derives a disabled icon by remapping its grey levels toward the window
    colour, which turns these near-white strokes pure white: disabled buttons
    looked brighter than enabled ones.
    """

    def __init__(self, path: Path) -> None:
        super().__init__()
        self._path = path
        self._icon = QIcon(str(path))

    def scaledPixmap(
        self,
        size: QSize,
        mode: QIcon.Mode,
        state: QIcon.State,
        scale: float,
    ) -> QPixmap:
        pixmap = self._icon.pixmap(size, scale, QIcon.Mode.Normal, state)
        if mode != QIcon.Mode.Disabled or pixmap.isNull():
            return pixmap
        faded = QPixmap(pixmap.size())
        faded.setDevicePixelRatio(pixmap.devicePixelRatio())
        faded.fill(Qt.GlobalColor.transparent)
        painter = QPainter(faded)
        painter.setOpacity(DISABLED_ICON_OPACITY)
        painter.drawPixmap(0, 0, pixmap)
        painter.end()
        return faded

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        return self.scaledPixmap(size, mode, state, 1.0)

    def paint(
        self,
        painter: QPainter,
        rect: QRect,
        mode: QIcon.Mode,
        state: QIcon.State,
    ) -> None:
        scale = painter.device().devicePixelRatioF()
        painter.drawPixmap(rect, self.scaledPixmap(rect.size(), mode, state, scale))

    def clone(self) -> QIconEngine:
        return _FadingIconEngine(self._path)


def control_icon(name: str) -> QIcon:
    """The named control icon, which fades like text when disabled."""
    return QIcon(_FadingIconEngine(CONTROL_ICON_PATHS[name]))


_CONTROL_FOCUS = '[keyboardFocus="true"]:focus' if sys.platform == "win32" else ":focus"

APP_STYLESHEET = f"""
QWidget {{
    color: {COLORS["text"]};
    font-size: 13px;
    selection-color: {COLORS["on_accent"]};
    selection-background-color: {COLORS["accent"]};
}}

QMainWindow,
QWidget#appShell {{
    background: {COLORS["background"]};
}}

QDialog {{
    background: {COLORS["surface"]};
}}

QWidget#appShell {{
    border: 1px solid transparent;
}}

QWidget#appShell[dragActive="true"] {{
    border: 1px dashed {COLORS["focus"]};
}}

QFrame#headerPanel {{
    background: {COLORS["surface"]};
    border: 0;
    border-bottom: 1px solid {COLORS["card_border"]};
}}

QFrame#canvasWorkspace {{
    background: {COLORS["background"]};
    border: 0;
}}

QFrame#canvasToolbar {{
    background: qlineargradient(
        x1: 0, y1: 0, x2: 0, y2: 1,
        stop: 0 #1E2129,
        stop: 1 #171920
    );
    border: 1px solid #2A2E3A;
    border-top-color: #393F4F;
    border-radius: 13px;
}}

QFrame#inspectorPanel {{
    background: {COLORS["surface"]};
    border: 0;
    border-left: 1px solid {COLORS["card_border"]};
}}

QFrame#panelDivider {{
    min-height: 1px;
    max-height: 1px;
    background: {COLORS["card_border"]};
    border: 0;
}}

QFrame#toolbarDivider {{
    min-width: 1px;
    max-width: 1px;
    min-height: 16px;
    max-height: 16px;
    background: {COLORS["border"]};
    border: 0;
}}

QLabel#dialogTitle {{
    color: {COLORS["text"]};
    font-size: 17px;
    font-weight: 600;
}}

QLabel#dialogSubtitle {{
    color: {COLORS["muted_text"]};
    font-size: 12px;
}}

QLabel#dialogNote {{
    color: {COLORS["muted_text"]};
    background: {COLORS["surface_elevated"]};
    border: 1px solid {COLORS["card_border"]};
    border-radius: 8px;
    padding: 9px 11px;
    font-size: 12px;
}}

QLabel#estimateValue,
QLabel#numericValue {{
    color: {COLORS["text"]};
    font-weight: 500;
}}

QLabel#sectionTitle {{
    color: {COLORS["text"]};
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 0.3px;
}}

QLabel#fieldLabel {{
    color: {COLORS["muted_text"]};
    font-size: 12px;
    font-weight: 500;
}}

QLabel#fieldMeta,
QLabel#previewMeta,
QLabel#canvasHint {{
    color: {COLORS["muted_text"]};
    font-size: 11px;
}}

QLabel#canvasHint {{
    color: {COLORS["subtle_text"]};
}}

QLabel#statusLabel {{
    color: {COLORS["muted_text"]};
    font-size: 12px;
}}

QLabel#statusLabel[hasWarning="true"] {{
    color: {COLORS["warning_text"]};
}}

QLabel#countBadge {{
    color: {COLORS["gold"]};
    background: transparent;
    border: 0;
    padding: 0 2px;
    font-size: 14px;
    font-weight: 700;
}}

QLabel#countBadge[empty="true"] {{
    color: {COLORS["subtle_text"]};
    background: transparent;
    border: 0;
    font-weight: 500;
}}

QFrame#previewWell {{
    background: {COLORS["preview_background"]};
    border: 1px solid #20232C;
    border-bottom-color: #2B303C;
    border-radius: 10px;
}}

QWidget#cropCanvas {{
    background: transparent;
    border: 0;
}}

QLabel#previewCanvas,
QLabel#paperPreview {{
    color: {COLORS["subtle_text"]};
    background: transparent;
    border: 0;
    padding: 8px;
    font-size: 12px;
}}

QFrame#statusBar {{
    background: {COLORS["surface"]};
    border: 0;
    border-top: 1px solid {COLORS["card_border"]};
}}

QLabel#warningLabel {{
    color: {COLORS["warning_text"]};
    background: {COLORS["warning_background"]};
    border: 1px solid {COLORS["warning_border"]};
    border-left: 3px solid {COLORS["warning_accent"]};
    border-radius: 8px;
    padding: 8px 10px;
    font-size: 12px;
}}

QLabel#warningLabel[severity="error"] {{
    color: {COLORS["error_text"]};
    background: rgba(224, 82, 82, 20);
    border: 1px solid rgba(224, 82, 82, 72);
    border-left: 3px solid {COLORS["error"]};
}}

QPushButton {{
    min-height: 32px;
    padding: 0 13px;
    color: {COLORS["text"]};
    background: qlineargradient(
        x1: 0, y1: 0, x2: 0, y2: 1,
        stop: 0 #232731,
        stop: 1 #1B1E26
    );
    border: 1px solid #2D323E;
    border-top-color: #3A4050;
    border-radius: 8px;
    font-size: 12px;
    font-weight: 500;
}}

QPushButton:hover {{
    background: qlineargradient(
        x1: 0, y1: 0, x2: 0, y2: 1,
        stop: 0 #2B303C,
        stop: 1 #222630
    );
    border-color: #3D4353;
    border-top-color: #4A5164;
}}

QPushButton:pressed {{
    background: #181B22;
    border-color: #2D323E;
}}

QPushButton[variant="primary"] {{
    color: {COLORS["on_primary"]};
    background: qlineargradient(
        x1: 0, y1: 0, x2: 0, y2: 1,
        stop: 0 #F7F8FA,
        stop: 1 #E3E6EE
    );
    border: 1px solid #DCE0E8;
    border-top-color: #FFFFFF;
    font-weight: 600;
}}

QPushButton[variant="primary"]:hover {{
    background: qlineargradient(
        x1: 0, y1: 0, x2: 0, y2: 1,
        stop: 0 #FFFFFF,
        stop: 1 #ECEFF5
    );
    border-color: #FFFFFF;
}}

QPushButton[variant="primary"]:pressed {{
    background: {COLORS["primary_pressed"]};
    border-color: {COLORS["primary_pressed"]};
}}

QPushButton[variant="quiet"] {{
    min-height: 28px;
    padding: 0 9px;
    color: {COLORS["text"]};
    background: transparent;
    border-color: transparent;
    border-radius: 7px;
}}

QPushButton[variant="quiet"][iconOnly="true"] {{
    min-width: 30px;
    min-height: 30px;
    padding: 0;
}}

QPushButton[variant="quiet"]:hover {{
    color: {COLORS["text"]};
    background: {COLORS["control_hover"]};
    border-color: transparent;
}}

QPushButton[variant="quiet"]:pressed {{
    background: {COLORS["control_pressed"]};
    border-color: transparent;
}}

QPushButton[variant="quiet"][danger="true"]:hover {{
    color: {COLORS["error_text"]};
    background: {COLORS["danger_hover_bg"]};
    border-color: transparent;
}}

QPushButton[variant="quiet"][danger="true"]:pressed {{
    color: {COLORS["error_text"]};
    background: {COLORS["danger_pressed_bg"]};
    border-color: transparent;
}}

QPushButton:disabled {{
    color: {COLORS["disabled_text"]};
    background: {COLORS["control"]};
    border-color: {COLORS["card_border"]};
}}

QPushButton[variant="quiet"]:disabled {{
    color: {COLORS["disabled_text"]};
    background: transparent;
    border-color: transparent;
}}

/* Segmented controls sit inside a recessed capsule track painted by
   LiquidGlassSegmentedControl; rotation icons sit cleanly without a track. */
QWidget[segmentedControl="true"] {{
    background: transparent;
    border: 0;
    border-radius: 16px;
}}

QRadioButton[segmentItem="true"],
QRadioButton[segment="true"] {{
    min-height: 28px;
    padding: 0 8px;
    background: transparent;
    border: 0;
    font-size: 12px;
    font-weight: 500;
}}

QPushButton[segmentItem="true"] {{
    min-height: 28px;
    padding: 0 6px;
    color: {COLORS["muted_text"]};
    background: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    font-size: 12px;
    font-weight: 500;
    text-align: center;
}}

QPushButton[segmentItem="true"]:hover {{
    color: {COLORS["text"]};
    background: {COLORS["control_hover"]};
}}

QPushButton[segmentItem="true"]:pressed {{
    color: {COLORS["text"]};
    background: {COLORS["control_pressed"]};
}}

QPushButton[segmentItem="true"]{_CONTROL_FOCUS} {{
    color: {COLORS["text"]};
    border: 1px solid {COLORS["focus"]};
}}

QPushButton[segmentItem="true"]:disabled {{
    color: {COLORS["disabled_text"]};
    background: transparent;
    border-color: transparent;
}}

QFrame[segmentDivider="true"] {{
    min-width: 1px;
    max-width: 1px;
    margin: 6px 0;
    color: transparent;
    background: transparent;
    border: 0;
}}

QToolButton {{
    min-height: 32px;
    padding: 0 24px 0 12px;
    color: {COLORS["text"]};
    background: qlineargradient(
        x1: 0, y1: 0, x2: 0, y2: 1,
        stop: 0 #232731,
        stop: 1 #1B1E26
    );
    border: 1px solid #2D323E;
    border-top-color: #3A4050;
    border-radius: 8px;
    font-size: 12px;
    font-weight: 500;
}}

QToolButton:hover {{
    background: qlineargradient(
        x1: 0, y1: 0, x2: 0, y2: 1,
        stop: 0 #2B303C,
        stop: 1 #222630
    );
    border-color: #3D4353;
    border-top-color: #4A5164;
}}

QToolButton:pressed {{
    background: #181B22;
    border-color: #2D323E;
}}

QToolButton:disabled {{
    color: {COLORS["disabled_text"]};
    background: {COLORS["control"]};
    border-color: {COLORS["card_border"]};
}}

QToolButton::menu-indicator {{
    image: url({_icon_url("chevron_down")});
    subcontrol-origin: padding;
    subcontrol-position: right center;
    right: 9px;
    width: 9px;
    height: 5px;
}}

QMenu {{
    color: {COLORS["text"]};
    background: #1A1D24;
    border: 1px solid #303543;
    border-radius: 10px;
    padding: 6px;
}}

QMenu::item {{
    padding: 7px 26px 7px 11px;
    border-radius: 6px;
    font-size: 12px;
}}

QMenu::item:selected {{
    color: {COLORS["text"]};
    background: #2A2F3D;
}}

QMenu::item:disabled {{
    color: {COLORS["subtle_text"]};
    background: transparent;
    font-size: 11px;
    font-weight: 600;
}}

QMenu::separator {{
    height: 1px;
    margin: 5px 8px;
    background: {COLORS["border"]};
}}

QDoubleSpinBox:focus,
QPushButton{_CONTROL_FOCUS},
QToolButton{_CONTROL_FOCUS},
QComboBox{_CONTROL_FOCUS},
QRadioButton{_CONTROL_FOCUS},
QCheckBox{_CONTROL_FOCUS} {{
    border: 1px solid {COLORS["focus"]};
}}

QPushButton[variant="quiet"]:focus {{
    background: {COLORS["control"]};
    border-color: transparent;
}}

QComboBox {{
    min-height: 34px;
    padding: 0 32px 0 12px;
    color: {COLORS["text"]};
    background: qlineargradient(
        x1: 0, y1: 0, x2: 0, y2: 1,
        stop: 0 #232731,
        stop: 1 #1B1E26
    );
    border: 1px solid #2D323E;
    border-top-color: #3A4050;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 500;
}}

QComboBox:hover {{
    background: qlineargradient(
        x1: 0, y1: 0, x2: 0, y2: 1,
        stop: 0 #2A2F3B,
        stop: 1 #21252F
    );
    border-color: #3D4353;
    border-top-color: #4A5164;
}}

QComboBox:on {{
    background: #1C2029;
    border: 1px solid {COLORS["focus"]};
}}

QComboBox:disabled {{
    color: {COLORS["disabled_text"]};
    background: {COLORS["control"]};
    border-color: {COLORS["card_border"]};
}}

QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 30px;
    background: transparent;
    border: 0;
}}

QComboBox::down-arrow {{
    image: url({_icon_url("chevron_down")});
    width: 10px;
    height: 6px;
}}

QComboBox QAbstractItemView {{
    color: {COLORS["text"]};
    background: #181B22;
    border: 1px solid #323746;
    border-radius: 10px;
    padding: 5px;
    outline: 0;
    selection-color: {COLORS["text"]};
    selection-background-color: #2A2F3D;
}}

QComboBox QAbstractItemView::item {{
    min-height: 32px;
    padding: 0 10px;
    border-radius: 6px;
}}

QComboBox QScrollBar:vertical {{
    width: 6px;
    margin: 4px 2px 4px 0;
    background: transparent;
}}

QComboBox QScrollBar::handle:vertical {{
    min-height: 24px;
    background: #363C4A;
    border-radius: 3px;
}}

QComboBox QScrollBar::add-line:vertical,
QComboBox QScrollBar::sub-line:vertical {{
    height: 0;
}}

QDoubleSpinBox {{
    min-height: 32px;
    padding: 0 24px 0 10px;
    color: {COLORS["text"]};
    background: qlineargradient(
        x1: 0, y1: 0, x2: 0, y2: 1,
        stop: 0 #1B1E26,
        stop: 1 #181B22
    );
    border: 1px solid #2A2E3A;
    border-top-color: #232732;
    border-radius: 8px;
    font-size: 13px;
}}

QDoubleSpinBox:hover {{
    background: #20242E;
    border-color: #3A404F;
}}

QDoubleSpinBox:disabled {{
    color: {COLORS["disabled_text"]};
    border-color: {COLORS["card_border"]};
}}

QDoubleSpinBox[invalid="true"] {{
    border: 1px solid {COLORS["error"]};
}}

/* Reset knob sits inside the gap/margin fields, left of the step arrows, so
   those fields reserve room on the right that plain spin boxes do not. */
QDoubleSpinBox[withResetKnob="true"] {{
    padding-right: 52px;
}}

QToolButton[resetKnob="true"] {{
    min-height: 0;
    padding: 0;
    background: transparent;
    border: 0;
    border-radius: 12px;
}}

QToolButton[resetKnob="true"]:hover {{
    background: {COLORS["control_pressed"]};
}}

QToolButton[resetKnob="true"]:pressed {{
    background: {COLORS["border_hover"]};
}}

QDoubleSpinBox::up-button,
QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    width: 20px;
    background: transparent;
    border: 0;
}}

QDoubleSpinBox::up-button {{
    subcontrol-position: top right;
}}

QDoubleSpinBox::down-button {{
    subcontrol-position: bottom right;
}}

QDoubleSpinBox::up-button:hover,
QDoubleSpinBox::down-button:hover {{
    background: {COLORS["control_pressed"]};
}}

QDoubleSpinBox::up-arrow {{
    image: url({_icon_url("spin_up")});
    width: 7px;
    height: 5px;
}}

QDoubleSpinBox::down-arrow {{
    image: url({_icon_url("spin_down")});
    width: 7px;
    height: 5px;
}}

QCheckBox {{
    min-height: 28px;
    padding: 1px 2px;
    spacing: 8px;
    color: {COLORS["text"]};
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    font-size: 12px;
}}

QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    background: {COLORS["control"]};
    border: 1px solid {COLORS["border"]};
    border-radius: 4px;
}}

QCheckBox::indicator:hover {{
    border-color: {COLORS["border_hover"]};
}}

QCheckBox::indicator:checked {{
    image: url({_icon_url("checkmark")});
    background: {COLORS["accent"]};
    border-color: {COLORS["accent"]};
}}

QSlider::groove:horizontal {{
    height: 4px;
    background: {COLORS["border"]};
    border-radius: 2px;
}}

QSlider::sub-page:horizontal {{
    background: {COLORS["accent"]};
    border-radius: 2px;
}}

QSlider::handle:horizontal {{
    width: 15px;
    height: 15px;
    margin: -6px 0;
    background: {COLORS["text"]};
    border: 1px solid {COLORS["border_hover"]};
    border-radius: 8px;
}}

QSlider::handle:horizontal:hover,
QSlider::handle:horizontal:focus {{
    border-color: {COLORS["focus"]};
}}

QSlider::sub-page:horizontal:disabled,
QSlider::handle:horizontal:disabled {{
    background: {COLORS["disabled_text"]};
}}

QProgressBar {{
    min-height: 3px;
    max-height: 3px;
    background: {COLORS["border"]};
    border: 0;
    border-radius: 1px;
}}

QProgressBar::chunk {{
    background: {COLORS["accent"]};
    border-radius: 1px;
}}

QSplitter::handle {{
    background: transparent;
}}

QSplitter::handle:hover {{
    background: {COLORS["border_hover"]};
}}

QToolTip {{
    color: {COLORS["text"]};
    background: {COLORS["surface_elevated"]};
    border: 1px solid {COLORS["border"]};
    border-radius: 6px;
    padding: 5px 8px;
    font-size: 12px;
}}
"""


class _KeyboardFocusOutline(QObject):
    """Track Windows input modality without changing Qt's actual focus."""

    def __init__(self, application: QApplication) -> None:
        super().__init__(application)
        self._keyboard = False
        application.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        match event.type():
            case QEvent.Type.MouseButtonPress:
                self._keyboard = False
                self._update_outline(QApplication.focusWidget())
            case QEvent.Type.KeyPress:
                self._keyboard = True
                self._update_outline(QApplication.focusWidget())
            case QEvent.Type.FocusIn:
                reason = event.reason()
                if reason == Qt.FocusReason.MouseFocusReason:
                    self._keyboard = False
                elif reason in (
                    Qt.FocusReason.TabFocusReason,
                    Qt.FocusReason.BacktabFocusReason,
                    Qt.FocusReason.ShortcutFocusReason,
                ):
                    self._keyboard = True
                self._update_outline(watched)
        return super().eventFilter(watched, event)

    def _update_outline(self, widget: QObject | None) -> None:
        if not isinstance(widget, (QAbstractButton, QComboBox)):
            return
        if bool(widget.property("keyboardFocus")) == self._keyboard:
            return
        widget.setProperty("keyboardFocus", self._keyboard)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()


def has_control_focus_outline(widget: QWidget) -> bool:
    """Give custom-painted controls the same focus treatment as styled widgets."""
    return widget.hasFocus() and (
        sys.platform != "win32" or bool(widget.property("keyboardFocus"))
    )


def apply_theme(application: QApplication) -> None:
    """Apply the shared darkroom theme to the current Qt application."""
    palette = application.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor(COLORS["background"]))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(COLORS["text"]))
    palette.setColor(QPalette.ColorRole.Base, QColor(COLORS["control"]))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(COLORS["surface"]))
    palette.setColor(QPalette.ColorRole.Text, QColor(COLORS["text"]))
    palette.setColor(QPalette.ColorRole.Button, QColor(COLORS["control"]))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(COLORS["text"]))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(COLORS["accent"]))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(COLORS["on_accent"]))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(COLORS["surface_elevated"]))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(COLORS["text"]))
    if hasattr(QPalette.ColorRole, "Accent"):
        palette.setColor(QPalette.ColorRole.Accent, QColor(COLORS["accent"]))
    application.setPalette(palette)
    application.setStyleSheet(APP_STYLESHEET)
    if sys.platform == "win32" and application.findChild(_KeyboardFocusOutline) is None:
        _KeyboardFocusOutline(application)
