import importlib
import importlib.util
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


def relative_luminance(color: str) -> float:
    channels = [int(color[index : index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [
        value / 12.92
        if value <= 0.04045
        else ((value + 0.055) / 1.055) ** 2.4
        for value in channels
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(foreground: str, background: str) -> float:
    lighter, darker = sorted(
        (relative_luminance(foreground), relative_luminance(background)),
        reverse=True,
    )
    return (lighter + 0.05) / (darker + 0.05)


class ThemeTests(unittest.TestCase):
    def load_theme(self):
        spec = importlib.util.find_spec("ui.theme")
        self.assertIsNotNone(spec, "ui.theme must centralize the visual tokens")
        return importlib.import_module("ui.theme")

    def test_darkroom_theme_colors_meet_aa_contrast(self) -> None:
        theme = self.load_theme()

        expected = {
            "background": "#0C0D10",
            "surface": "#141519",
            "control": "#1C1F26",
            "control_hover": "#242832",
            "border": "#2A2E38",
            "text": "#ECEEF2",
            "muted_text": "#8E94A0",
            "primary": "#ECEEF2",
            "on_primary": "#0E1014",
            "accent": "#2F6FE8",
            "on_accent": "#FFFFFF",
            "focus": "#5A94FF",
        }
        for name, color in expected.items():
            with self.subTest(token=name):
                self.assertEqual(theme.COLORS[name], color)

        self.assertGreaterEqual(
            contrast_ratio(theme.COLORS["text"], theme.COLORS["surface"]),
            4.5,
        )
        self.assertGreaterEqual(
            contrast_ratio(
                theme.COLORS["muted_text"],
                theme.COLORS["surface"],
            ),
            4.5,
        )
        self.assertGreaterEqual(
            contrast_ratio(
                theme.COLORS["on_primary"],
                theme.COLORS["primary"],
            ),
            4.5,
        )
        self.assertGreaterEqual(
            contrast_ratio(
                theme.COLORS["on_accent"],
                theme.COLORS["accent"],
            ),
            4.5,
        )

    def test_surfaces_step_from_canvas_to_unified_chrome_and_preview_well(self) -> None:
        theme = self.load_theme()
        luminance = {
            name: relative_luminance(theme.COLORS[name])
            for name in ("background", "preview_background", "surface", "surface_elevated")
        }

        self.assertLess(luminance["background"], luminance["surface"])
        self.assertLess(luminance["preview_background"], luminance["surface"])
        self.assertLess(luminance["surface"], luminance["surface_elevated"])
        stylesheet = theme.APP_STYLESHEET
        start = stylesheet.index("QFrame#inspectorPanel {")
        inspector_block = stylesheet[start : stylesheet.index("}", start)]
        self.assertIn(
            f'border-left: 1px solid {theme.COLORS["card_border"]}',
            inspector_block,
        )
        self.assertNotIn('QFrame[card="true"]', stylesheet)

    def test_native_controls_are_fully_redrawn(self) -> None:
        theme = self.load_theme()

        stylesheet = theme.APP_STYLESHEET
        required_fragments = (
            "QComboBox::down-arrow",
            "chevron-down.svg",
            "QDoubleSpinBox::up-arrow",
            "spin-up.svg",
            "QDoubleSpinBox::down-arrow",
            "spin-down.svg",
            'QRadioButton[segment="true"]',
            'QWidget[segmentedControl="true"]',
            'QPushButton[segmentItem="true"]',
            # The orientation segments paint themselves (SegmentRadioButton),
            # so only their metrics come from the sheet.
            'QRadioButton[segmentItem="true"]',
            'QFrame[segmentDivider="true"]',
            "QCheckBox::indicator:checked",
            "checkmark.svg",
            "QToolButton::menu-indicator",
            "QMenu::item:selected",
            "QMenu::item:disabled",
        )
        for fragment in required_fragments:
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, stylesheet)

        for path in theme.CONTROL_ICON_PATHS.values():
            with self.subTest(icon=path.name):
                self.assertTrue(path.is_file())

    def test_control_icons_fade_when_disabled_instead_of_brightening(
        self,
    ) -> None:
        import numpy as np
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QIcon, QImage
        from PySide6.QtWidgets import QApplication

        QApplication.instance() or QApplication([])
        theme = self.load_theme()
        icon = theme.control_icon("trash")

        def peak_pixel(mode: QIcon.Mode, scale: float) -> np.ndarray:
            image = icon.pixmap(QSize(16, 16), scale, mode).toImage()
            self.assertEqual(image.width(), round(16 * scale))
            image = image.convertToFormat(QImage.Format.Format_RGBA8888)
            pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(
                image.height(), image.bytesPerLine() // 4, 4
            )[:, : image.width()]
            flat = pixels.reshape(-1, 4)
            return flat[flat[:, 3].argmax()].astype(float)

        for scale in (1.0, 2.0):
            with self.subTest(scale=scale):
                normal = peak_pixel(QIcon.Mode.Normal, scale)
                disabled = peak_pixel(QIcon.Mode.Disabled, scale)
                self.assertAlmostEqual(
                    disabled[3] / normal[3],
                    theme.DISABLED_ICON_OPACITY,
                    delta=0.02,
                )
                # Same stroke colour, only fainter: not remapped toward white.
                np.testing.assert_allclose(disabled[:3], normal[:3], atol=4)

    def test_quiet_actions_stay_borderless_across_visual_states(self) -> None:
        theme = self.load_theme()
        stylesheet = theme.APP_STYLESHEET

        selectors = (
            'QPushButton[variant="quiet"] {',
            'QPushButton[variant="quiet"]:hover {',
            'QPushButton[variant="quiet"]:pressed {',
            'QPushButton[variant="quiet"]:disabled {',
            'QPushButton[variant="quiet"]:focus {',
        )
        for selector in selectors:
            with self.subTest(selector=selector):
                start = stylesheet.index(selector)
                block = stylesheet[start : stylesheet.index("}", start)]
                self.assertIn("border-color: transparent", block)

        enabled_start = stylesheet.index(selectors[0])
        enabled_block = stylesheet[
            enabled_start : stylesheet.index("}", enabled_start)
        ]
        self.assertIn(f'color: {theme.COLORS["text"]}', enabled_block)

        disabled_start = stylesheet.index(selectors[3])
        disabled_block = stylesheet[
            disabled_start : stylesheet.index("}", disabled_start)
        ]
        self.assertIn(f'color: {theme.COLORS["disabled_text"]}', disabled_block)
        self.assertIn("background: transparent", disabled_block)

    def test_background_choices_are_self_painted_segments_without_native_overrides(self) -> None:
        """All background options are SegmentRadioButtons painted directly.

        No per-option checked or indicator QSS overrides are needed because the
        widget paints its own colour swatch and label while the liquid-glass
        thumb marks the selection.
        """
        stylesheet = self.load_theme().APP_STYLESHEET
        for object_name in (
            "backgroundOriginal",
            "backgroundWhite",
            "backgroundBlue",
            "backgroundRed",
        ):
            with self.subTest(object_name=object_name):
                self.assertNotIn(f"QRadioButton#{object_name}", stylesheet)

    def test_control_icons_resolve_from_pyinstaller_bundle(self) -> None:
        theme = self.load_theme()

        with TemporaryDirectory() as bundle_root:
            bundled_icon_dir = Path(bundle_root) / "ui" / "icons"
            bundled_icon_dir.mkdir(parents=True)
            for source_path in theme.CONTROL_ICON_PATHS.values():
                shutil.copy2(source_path, bundled_icon_dir / source_path.name)

            spec = importlib.util.spec_from_file_location(
                "ui._bundled_theme_test",
                theme.__file__,
            )
            self.assertIsNotNone(spec)
            self.assertIsNotNone(spec.loader)
            bundled_theme = importlib.util.module_from_spec(spec)
            with patch.object(sys, "_MEIPASS", bundle_root, create=True):
                spec.loader.exec_module(bundled_theme)

            self.assertEqual(bundled_theme._ICON_DIR, bundled_icon_dir)
            self.assertEqual(len(bundled_theme.CONTROL_ICON_PATHS), 11)
            for path in bundled_theme.CONTROL_ICON_PATHS.values():
                with self.subTest(icon=path.name):
                    self.assertTrue(path.is_file())

    def test_add_photo_icon_exists(self) -> None:
        theme = self.load_theme()

        self.assertTrue(theme.CONTROL_ICON_PATHS["add_photo"].is_file())

    def test_stylesheet_keeps_a_one_pixel_amber_focus_state(self) -> None:
        theme = self.load_theme()

        self.assertIn("QDoubleSpinBox:focus", theme.APP_STYLESHEET)
        self.assertIn(
            f'border: 1px solid {theme.COLORS["focus"]}',
            theme.APP_STYLESHEET,
        )
        self.assertIn(theme.COLORS["focus"], theme.APP_STYLESHEET)
        self.assertNotIn("outline: none", theme.APP_STYLESHEET.lower())

    def test_pointer_hides_control_outline_and_keyboard_restores_it(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QVBoxLayout, QWidget

        theme = self.load_theme()
        application = QApplication.instance() or QApplication([])
        theme.apply_theme(application)
        if application.findChild(theme._KeyboardFocusOutline) is None:
            event_filter = theme._KeyboardFocusOutline(application)
            self.addCleanup(event_filter.setParent, None)
            self.addCleanup(application.removeEventFilter, event_filter)

        window = QWidget()
        self.addCleanup(window.close)
        layout = QVBoxLayout(window)
        combo = QComboBox()
        combo.addItems(["一寸", "二寸"])
        checkbox = QCheckBox("显示裁剪线")
        layout.addWidget(combo)
        layout.addWidget(checkbox)
        window.show()
        window.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(window))

        def assert_outline(widget, visible: bool) -> None:
            self.assertEqual(
                widget.hasFocus() and bool(widget.property("keyboardFocus")), visible
            )
            if sys.platform == "win32":
                image = widget.grab().toImage()
                center = image.width() // 2
                color = QColor(theme.COLORS["focus"])
                self.assertEqual(image.pixelColor(center, 0) == color, visible)

        checkbox.setFocus()
        combo.setFocus(Qt.FocusReason.TabFocusReason)
        assert_outline(combo, True)
        QTest.mouseClick(checkbox, Qt.MouseButton.LeftButton)
        self.assertTrue(checkbox.hasFocus())
        assert_outline(combo, False)
        assert_outline(checkbox, False)

        QTest.keyClick(checkbox, Qt.Key.Key_Space)
        assert_outline(checkbox, True)
        combo.setFocus(Qt.FocusReason.BacktabFocusReason)
        assert_outline(combo, True)
        QTest.mouseClick(checkbox, Qt.MouseButton.LeftButton)
        assert_outline(checkbox, False)

    def test_error_states_use_dedicated_non_pure_red_tokens(self) -> None:
        theme = self.load_theme()

        self.assertEqual(theme.COLORS["error"], "#E05252")
        self.assertEqual(theme.COLORS["error_text"], "#F28B8B")
        self.assertNotEqual(theme.COLORS["error"], "#FF0000")
        self.assertNotEqual(theme.COLORS["error_text"], "#FF0000")
        self.assertIn('QDoubleSpinBox[invalid="true"]', theme.APP_STYLESHEET)
        self.assertIn(
            'QLabel#warningLabel[severity="error"]',
            theme.APP_STYLESHEET,
        )

    def test_header_has_no_legacy_wordmark_rules(self) -> None:
        theme = self.load_theme()

        self.assertFalse(hasattr(theme, "APP_TITLE_GRADIENT"))
        self.assertNotIn("QLabel#appTitle", theme.APP_STYLESHEET)
        self.assertNotIn("QLabel#appSubtitle", theme.APP_STYLESHEET)
        self.assertEqual(theme.COLORS["gold"], "#E8B856")


if __name__ == "__main__":
    unittest.main()
