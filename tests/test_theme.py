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
            "background": "#111214",
            "surface": "#1B1D20",
            "control": "#26292D",
            "control_hover": "#30343A",
            "border": "#34383D",
            "text": "#E8E6E3",
            "muted_text": "#9A9A96",
            "primary": "#E8B04B",
            "focus": "#E8B04B",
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
            contrast_ratio(theme.COLORS["background"], theme.COLORS["primary"]),
            4.5,
        )

    def test_surfaces_step_from_window_to_card_to_recessed_stage(self) -> None:
        theme = self.load_theme()
        luminance = {
            name: relative_luminance(theme.COLORS[name])
            for name in ("background", "preview_background", "surface")
        }

        self.assertLess(luminance["background"], luminance["surface"])
        self.assertLess(luminance["preview_background"], luminance["surface"])
        stylesheet = theme.APP_STYLESHEET
        start = stylesheet.index('QFrame[card="true"] {')
        card_block = stylesheet[start : stylesheet.index("}", start)]
        self.assertIn(f'border: 1px solid {theme.COLORS["card_border"]}', card_block)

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

    def test_hidden_radio_indicators_disable_the_native_drawing(self) -> None:
        """Zero-sizing an indicator is not enough on macOS.

        QMacStyle keeps painting its native blue check mark unless the
        indicator is also given an explicit empty image and background, which
        showed up as a stray blue circle in the frozen app but not in a source
        checkout.
        """
        stylesheet = self.load_theme().APP_STYLESHEET

        hidden_indicators = ("QRadioButton#backgroundOriginal::indicator",)
        for selector in hidden_indicators:
            with self.subTest(selector=selector):
                start = stylesheet.index(selector)
                block = stylesheet[start : stylesheet.index("}", start)]
                self.assertIn("image: none", block)
                self.assertIn("background: transparent", block)
                self.assertIn("border: 0", block)

    def test_background_choices_share_one_selected_rule(self) -> None:
        theme = self.load_theme()
        stylesheet = theme.APP_STYLESHEET
        selector = 'QRadioButton[segment="true"]:checked {'
        start = stylesheet.index(selector)
        block = stylesheet[start : stylesheet.index("}", start)]

        # The liquid-glass thumb marks the selection; a filled or outlined
        # segment underneath would show through the clear glass.
        self.assertIn("background: transparent", block)
        self.assertIn("border: 1px solid transparent", block)
        for object_name in (
            "backgroundOriginal",
            "backgroundWhite",
            "backgroundBlue",
            "backgroundRed",
        ):
            with self.subTest(object_name=object_name):
                self.assertNotIn(f"QRadioButton#{object_name}:checked", stylesheet)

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

    def test_error_states_use_dedicated_non_pure_red_tokens(self) -> None:
        theme = self.load_theme()

        self.assertEqual(theme.COLORS["error"], "#E05252")
        self.assertEqual(theme.COLORS["error_text"], "#F08A8A")
        self.assertNotEqual(theme.COLORS["error"], "#FF0000")
        self.assertNotEqual(theme.COLORS["error_text"], "#FF0000")
        self.assertIn('QDoubleSpinBox[invalid="true"]', theme.APP_STYLESHEET)
        self.assertIn(
            'QLabel#warningLabel[severity="error"]',
            theme.APP_STYLESHEET,
        )

    def test_header_title_uses_a_horizontal_rainbow_gradient(self) -> None:
        theme = self.load_theme()

        self.assertEqual(len(theme.APP_TITLE_GRADIENT), 7)
        self.assertEqual(theme.APP_TITLE_GRADIENT[0][0], 0.0)
        self.assertEqual(theme.APP_TITLE_GRADIENT[-1][0], 1.0)
        self.assertEqual(
            [position for position, _color in theme.APP_TITLE_GRADIENT],
            sorted(position for position, _color in theme.APP_TITLE_GRADIENT),
        )
        title_rule = theme.APP_STYLESHEET.split("QLabel#appTitle {", 1)[1]
        title_rule = title_rule.split("}", 1)[0]
        self.assertIn(f'color: {theme.COLORS["text"]}', title_rule)
        self.assertIn("font-size: 24px", title_rule)
        self.assertNotIn("QLabel#appSubtitle", theme.APP_STYLESHEET)


if __name__ == "__main__":
    unittest.main()
