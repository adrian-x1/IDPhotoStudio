"""Darkroom visual theme for the desktop interface."""

from __future__ import annotations

from pathlib import Path
import sys

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QIconEngine, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication


# Three depths: the window sits darkest, cards rise above it, and photos rest
# on recessed stages cut back down to window depth, like prints on a light
# table.  Card edges stay softer than control borders so the controls, not the
# containers, catch the eye.
COLORS = {
    "background": "#111214",
    "surface": "#1B1D20",
    "surface_muted": "#26292D",
    "control": "#26292D",
    "control_hover": "#30343A",
    "preview_background": "#131416",
    "stage_border": "#24272B",
    "card_border": "#26292D",
    "drop_zone": "#44484E",
    "text": "#E8E6E3",
    "muted_text": "#9A9A96",
    "disabled_text": "#666865",
    "border": "#34383D",
    "border_strong": "#34383D",
    "primary": "#E8B04B",
    "primary_hover": "#F0C674",
    "primary_pressed": "#CF9530",
    "focus": "#E8B04B",
    "on_primary": "#17181A",
    "warning_background": "rgba(232, 176, 75, 20)",
    "warning_border": "rgba(232, 176, 75, 72)",
    "warning_text": "#F0C674",
    "error": "#E05252",
    "error_text": "#F08A8A",
}

APP_TITLE_GRADIENT = (
    (0.00, "#FF5F7E"),
    (0.18, "#FF7968"),
    (0.38, "#FFAA3D"),
    (0.55, "#FFD666"),
    (0.70, "#64D8FF"),
    (0.85, "#4B8CFF"),
    (1.00, "#C36CFF"),
)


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


# The near-white strokes drawn at this opacity over the window and card
# surfaces land on the disabled_text grey, so a disabled icon fades exactly as
# far as the disabled label beside it.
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


APP_STYLESHEET = f"""
QWidget {{
    color: {COLORS["text"]};
    font-size: 13px;
    selection-color: {COLORS["on_primary"]};
    selection-background-color: {COLORS["primary"]};
}}

QMainWindow,
QWidget#appShell {{
    background: {COLORS["background"]};
}}

QWidget#appShell {{
    border: 1px solid transparent;
}}

QWidget#appShell[dragActive="true"] {{
    border: 1px dashed {COLORS["focus"]};
}}

QWidget#headerPanel {{
    background: transparent;
}}

QFrame[card="true"] {{
    background: {COLORS["surface"]};
    border: 1px solid {COLORS["card_border"]};
    border-radius: 12px;
}}

QFrame#panelDivider {{
    min-height: 1px;
    max-height: 1px;
    background: {COLORS["card_border"]};
    border: 0;
}}

QFrame#outputSeparator {{
    color: {COLORS["border"]};
}}

QLabel#dialogTitle {{
    color: {COLORS["text"]};
    font-size: 18px;
    font-weight: 600;
}}

QLabel#dialogNote {{
    color: {COLORS["muted_text"]};
    background: {COLORS["surface"]};
    border: 1px solid {COLORS["border"]};
    border-radius: 8px;
    padding: 9px 11px;
}}

QLabel#estimateValue,
QLabel#numericValue {{
    color: {COLORS["text"]};
}}

/* Avenir Next is the macOS face; Segoe UI takes over on Windows, and the rest
   are fallbacks so the wordmark keeps its proportions wherever it lands.  The
   weight here covers "ID Photo"; the lighter "Studio" is set on its own span
   in APP_TITLE_HTML. */
QLabel#appTitle {{
    color: {COLORS["text"]};
    font-size: 24px;
    font-family: "Avenir Next", "Segoe UI", "Helvetica Neue", sans-serif;
    font-weight: 600;
    letter-spacing: 0.5px;
}}

QLabel#cardSubtitle,
QLabel#statusLabel {{
    color: {COLORS["muted_text"]};
}}

QLabel#cardTitle,
QLabel#sectionTitle {{
    color: {COLORS["text"]};
    font-size: 14px;
    font-weight: 600;
}}

QLabel#cardSubtitle,
QLabel#fieldLabel,
QLabel#statusLabel {{
    font-size: 12px;
}}

QLabel#fieldLabel {{
    color: {COLORS["muted_text"]};
    font-weight: 500;
}}

QLabel#countBadge {{
    color: {COLORS["primary"]};
    background: transparent;
    border: 0;
    font-weight: 600;
}}

QLabel#countNumber {{
    color: {COLORS["primary"]};
    font-size: 64px;
    font-weight: 700;
}}

/* Before there is a sheet the dash is a placeholder, not a result; at 64px
   bold in the accent colour it read as a stray amber bar. */
QLabel#countNumber[empty="true"] {{
    color: {COLORS["disabled_text"]};
    font-size: 40px;
    font-weight: 300;
}}

/* A custom 10x10mm spec fits 117 photos, and three digits at 64px overflow the
   76px counter column -- both edges of the number get clipped.  Only the fixed
   built-in specs stay inside two digits. */
QLabel#countNumber[wide="true"] {{
    font-size: 40px;
}}

QLabel#countUnit {{
    color: {COLORS["muted_text"]};
    font-size: 12px;
}}

QLabel#paperPreview {{
    color: {COLORS["muted_text"]};
    background: transparent;
    border: 0;
}}

QFrame#statusBar {{
    background: transparent;
    border-top: 1px solid {COLORS["card_border"]};
}}

QLabel#warningLabel {{
    color: {COLORS["warning_text"]};
    background: {COLORS["warning_background"]};
    border: 1px solid {COLORS["warning_border"]};
    border-left: 3px solid {COLORS["primary"]};
    border-radius: 8px;
    padding: 7px 12px;
}}

QLabel#warningLabel[severity="error"] {{
    color: {COLORS["error_text"]};
    background: rgba(224, 82, 82, 20);
    border: 1px solid rgba(224, 82, 82, 72);
    border-left: 3px solid {COLORS["error"]};
}}

/* Recessed stages under every photo.  The crop view keeps its own contents
   margins; the label previews get theirs from the padding here. */
QWidget#previewCanvas,
QFrame#sheetContent {{
    color: {COLORS["muted_text"]};
    background: {COLORS["preview_background"]};
    border: 1px solid {COLORS["stage_border"]};
    border-radius: 8px;
}}

QLabel#previewCanvas {{
    padding: 10px;
}}

QPushButton {{
    min-height: 34px;
    padding: 0 14px;
    color: {COLORS["text"]};
    background: {COLORS["control"]};
    border: 1px solid {COLORS["border"]};
    border-radius: 8px;
    font-weight: 500;
}}

QPushButton:hover {{
    background: {COLORS["control_hover"]};
}}

QPushButton:pressed {{
    background: {COLORS["border"]};
}}

QPushButton[variant="primary"] {{
    color: {COLORS["on_primary"]};
    background: {COLORS["primary"]};
    border-color: {COLORS["primary"]};
    font-weight: 600;
}}

QPushButton[variant="primary"]:hover {{
    background: {COLORS["primary_hover"]};
    border-color: {COLORS["primary_hover"]};
}}

QPushButton[variant="primary"]:pressed {{
    background: {COLORS["primary_pressed"]};
    border-color: {COLORS["primary_pressed"]};
}}

QPushButton[variant="quiet"] {{
    min-height: 30px;
    padding: 0 8px;
    color: {COLORS["text"]};
    background: transparent;
    border-color: transparent;
}}

QPushButton[variant="quiet"]:hover {{
    color: {COLORS["text"]};
    background: {COLORS["control"]};
    border-color: transparent;
}}

QPushButton[variant="quiet"]:pressed {{
    background: {COLORS["border"]};
    border-color: transparent;
}}

/* Grouped segments show no frame, as in Apple's toolbars: the liquid-glass
   selectors draw only their thumb, and the rotation pair reads as two quiet
   icon buttons.  Borders stay transparent rather than zero so the segments'
   geometry does not shift. */
QWidget[segmentedControl="true"] {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 17px;
}}

/* Only the metrics live here.  SegmentRadioButton paints its own background,
   focus ring and centred label, which is what keeps QMacStyle from drawing a
   native indicator over the selected segment in the packaged app. */
QRadioButton[segmentItem="true"] {{
    min-height: 30px;
    padding: 0 8px;
    background: transparent;
    border: 0;
    font-size: 11px;
    font-weight: 500;
}}

QPushButton[segmentItem="true"] {{
    min-height: 30px;
    padding: 0 8px;
    color: {COLORS["muted_text"]};
    background: transparent;
    border: 1px solid transparent;
    border-radius: 15px;
    font-size: 11px;
    font-weight: 500;
    text-align: center;
}}

QPushButton[segmentItem="true"]:hover {{
    color: {COLORS["text"]};
    background: {COLORS["control_hover"]};
}}

QPushButton[segmentItem="true"]:pressed {{
    color: {COLORS["text"]};
    background: rgba(232, 176, 75, 31);
}}

QPushButton[segmentItem="true"]:focus {{
    color: {COLORS["text"]};
    border: 1px solid {COLORS["focus"]};
}}

QPushButton[segmentItem="true"]:disabled {{
    color: {COLORS["disabled_text"]};
    background: transparent;
    border-color: transparent;
}}

/* Kept for the layout's even split, but unseen: without a frame a lone
   rule between two icons reads as noise, and under the glass it would show
   through the clear thumb as it slides past. */
QFrame[segmentDivider="true"] {{
    min-width: 1px;
    max-width: 1px;
    margin: 7px 0;
    color: transparent;
    background: transparent;
    border: 0;
}}

QPushButton:disabled {{
    color: {COLORS["disabled_text"]};
    background: {COLORS["control"]};
    border-color: {COLORS["border"]};
}}

QPushButton[variant="quiet"]:disabled {{
    color: {COLORS["disabled_text"]};
    background: transparent;
    border-color: transparent;
}}

QToolButton {{
    min-height: 34px;
    padding: 0 14px 0 5px;
    color: {COLORS["text"]};
    background: {COLORS["control"]};
    border: 1px solid {COLORS["border"]};
    border-radius: 8px;
    font-weight: 500;
}}

QToolButton:hover {{
    background: {COLORS["control_hover"]};
}}

QToolButton:pressed {{
    background: {COLORS["border"]};
}}

QToolButton:disabled {{
    color: {COLORS["disabled_text"]};
    background: {COLORS["control"]};
    border-color: {COLORS["border"]};
}}

QToolButton::menu-indicator {{
    image: url({_icon_url("chevron_down")});
    subcontrol-origin: padding;
    subcontrol-position: right center;
    right: 6px;
    width: 10px;
    height: 6px;
}}

QMenu {{
    color: {COLORS["text"]};
    background: {COLORS["control"]};
    border: 1px solid {COLORS["border"]};
    padding: 6px;
}}

QMenu::item {{
    padding: 7px 26px 7px 12px;
    border-radius: 6px;
}}

QMenu::item:selected {{
    color: {COLORS["on_primary"]};
    background: {COLORS["primary"]};
}}

QMenu::item:disabled {{
    color: {COLORS["muted_text"]};
    background: transparent;
    font-size: 11px;
}}

QMenu::separator {{
    height: 1px;
    margin: 5px 8px;
    background: {COLORS["border"]};
}}

QPushButton:focus,
QToolButton:focus,
QComboBox:focus,
QDoubleSpinBox:focus,
QRadioButton:focus,
QCheckBox:focus {{
    border: 1px solid {COLORS["focus"]};
}}

QPushButton[variant="quiet"]:focus {{
    background: {COLORS["control"]};
    border-color: transparent;
}}

QComboBox {{
    min-height: 34px;
    padding: 0 32px 0 10px;
    color: {COLORS["text"]};
    background: {COLORS["control"]};
    border: 1px solid {COLORS["border"]};
    border-radius: 8px;
}}

QComboBox:hover {{
    background: {COLORS["control_hover"]};
}}

QComboBox:disabled {{
    color: {COLORS["disabled_text"]};
    background: {COLORS["control"]};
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
    background: {COLORS["control"]};
    border: 1px solid {COLORS["border"]};
    selection-color: {COLORS["on_primary"]};
    selection-background-color: {COLORS["primary"]};
}}

QDoubleSpinBox {{
    min-height: 34px;
    padding: 0 28px 0 10px;
    color: {COLORS["text"]};
    background: {COLORS["control"]};
    border: 1px solid {COLORS["border"]};
    border-radius: 8px;
}}

QDoubleSpinBox:disabled {{
    color: {COLORS["disabled_text"]};
}}

QDoubleSpinBox[invalid="true"] {{
    border: 1px solid {COLORS["error"]};
}}

/* Reset knob sits inside the gap/margin fields, left of the step arrows, so
   those fields need room on the right that the plain spin boxes do not. */
QDoubleSpinBox[withResetKnob="true"] {{
    padding-right: 60px;
}}

QToolButton[resetKnob="true"] {{
    min-height: 0;
    padding: 0;
    background: transparent;
    border: 0;
    border-radius: 14px;
}}

QToolButton[resetKnob="true"]:hover {{
    background: {COLORS["control_hover"]};
}}

QToolButton[resetKnob="true"]:pressed {{
    background: {COLORS["border"]};
}}

QDoubleSpinBox:hover {{
    background: {COLORS["control_hover"]};
}}

QDoubleSpinBox::up-button,
QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    width: 22px;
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
    background: {COLORS["control_hover"]};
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

/* The background choices ride the same liquid-glass track as the crop
   orientation toggle.  The glass thumb marks the selection, so the segments
   themselves stay clear; only their labels respond. */
QRadioButton[segment="true"] {{
    min-height: 30px;
    padding: 0 9px;
    spacing: 6px;
    color: {COLORS["muted_text"]};
    background: transparent;
    border: 1px solid transparent;
    border-radius: 15px;
    font-size: 11px;
}}

QRadioButton[segment="true"]:hover {{
    color: {COLORS["text"]};
}}

QRadioButton[segment="true"]:checked {{
    color: {COLORS["text"]};
    background: transparent;
    border: 1px solid transparent;
}}

QRadioButton#backgroundOriginal::indicator {{
    width: 0;
    height: 0;
    image: none;
    background: transparent;
    border: 0;
}}

QRadioButton#backgroundWhite::indicator,
QRadioButton#backgroundBlue::indicator,
QRadioButton#backgroundRed::indicator {{
    subcontrol-origin: content;
    subcontrol-position: center;
    width: 12px;
    height: 12px;
    margin: 0;
    border-radius: 6px;
    border: 1px solid rgba(232, 230, 227, 90);
}}

QRadioButton#backgroundWhite::indicator {{
    background: #FFFFFF;
}}

QRadioButton#backgroundBlue::indicator {{
    background: #438EDB;
}}

QRadioButton#backgroundRed::indicator {{
    background: #FF0000;
}}

QCheckBox {{
    min-height: 30px;
    padding: 1px 4px;
    spacing: 7px;
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
}}

/* No :hover rule on purpose.  The check box stretches across the whole panel,
   so a hover background lit up the entire row for a control that only needs to
   report checked or unchecked. */

QCheckBox::indicator {{
    width: 14px;
    height: 14px;
    background: {COLORS["control"]};
    border: 1px solid {COLORS["border"]};
    border-radius: 4px;
}}

QCheckBox::indicator:checked {{
    image: url({_icon_url("checkmark")});
    background: {COLORS["primary"]};
    border-color: {COLORS["primary"]};
}}

QSlider::groove:horizontal {{
    height: 4px;
    background: {COLORS["border"]};
    border-radius: 2px;
}}

QSlider::sub-page:horizontal {{
    background: {COLORS["primary"]};
    border-radius: 2px;
}}

QSlider::handle:horizontal {{
    width: 16px;
    margin: -6px 0;
    background: {COLORS["text"]};
    border: 1px solid {COLORS["border"]};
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
    min-height: 2px;
    max-height: 2px;
    background: {COLORS["border"]};
    border: 0;
}}

QProgressBar::chunk {{
    background: {COLORS["primary"]};
}}

QSplitter::handle {{
    background: transparent;
}}

QSplitter::handle:hover {{
    background: {COLORS["border"]};
}}

QToolTip {{
    color: {COLORS["text"]};
    background: {COLORS["control"]};
    border: 1px solid {COLORS["border"]};
    padding: 5px 8px;
}}
"""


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
    palette.setColor(QPalette.ColorRole.Highlight, QColor(COLORS["primary"]))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(COLORS["on_primary"]))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(COLORS["control"]))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(COLORS["text"]))
    if hasattr(QPalette.ColorRole, "Accent"):
        palette.setColor(QPalette.ColorRole.Accent, QColor(COLORS["primary"]))
    application.setPalette(palette)
    application.setStyleSheet(APP_STYLESHEET)
