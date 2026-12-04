import importlib
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication


class MainEntryTests(unittest.TestCase):
    def test_import_defers_mediapipe_and_matplotlib(self) -> None:
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import main; import sys; "
                "print('mediapipe' in sys.modules, 'matplotlib' in sys.modules)",
            ],
            cwd=Path(__file__).resolve().parents[1],
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.stdout.strip(), "False False")

    def test_import_configures_bundled_matting_model_before_ui_imports(self) -> None:
        os.environ.pop("U2NET_HOME", None)
        os.environ.pop("MODEL_CHECKSUM_DISABLED", None)

        import main

        importlib.reload(main)

        self.assertEqual(
            Path(os.environ["U2NET_HOME"]),
            Path(__file__).resolve().parents[1] / "assets" / "models",
        )
        self.assertEqual(os.environ["MODEL_CHECKSUM_DISABLED"], "1")

    def test_import_configures_bundled_matplotlib_cache_on_macos(self) -> None:
        import main

        with (
            TemporaryDirectory() as home_dir,
            patch.dict(os.environ, {"MPLCONFIGDIR": "sentinel"}),
            patch.object(sys, "_MEIPASS", home_dir, create=True),
            patch.object(sys, "platform", "darwin"),
            patch.object(Path, "home", return_value=Path(home_dir)),
        ):
            importlib.reload(main)

            cache_dir = Path(home_dir) / "Library" / "Caches" / "IDPhotoStudio" / "matplotlib"
            self.assertEqual(os.environ["MPLCONFIGDIR"], str(cache_dir))
            self.assertTrue(cache_dir.is_dir())

    def test_import_configures_bundled_matplotlib_cache_on_windows(self) -> None:
        import main

        with (
            TemporaryDirectory() as local_app_data,
            patch.dict(os.environ, {"MPLCONFIGDIR": "sentinel", "LOCALAPPDATA": local_app_data}),
            patch.object(sys, "_MEIPASS", local_app_data, create=True),
            patch.object(sys, "platform", "win32"),
        ):
            importlib.reload(main)

            cache_dir = Path(local_app_data) / "IDPhotoStudio" / "matplotlib"
            self.assertEqual(os.environ["MPLCONFIGDIR"], str(cache_dir))
            self.assertTrue(cache_dir.is_dir())

    def test_import_preserves_matplotlib_cache_when_running_from_source(self) -> None:
        import main

        with patch.dict(os.environ, {"MPLCONFIGDIR": "sentinel"}):
            importlib.reload(main)

            self.assertEqual(os.environ["MPLCONFIGDIR"], "sentinel")

    def test_import_preserves_matplotlib_cache_if_directory_creation_fails(self) -> None:
        import main

        with (
            TemporaryDirectory() as home_dir,
            patch.dict(os.environ, {"MPLCONFIGDIR": "sentinel"}),
            patch.object(sys, "_MEIPASS", home_dir, create=True),
            patch.object(sys, "platform", "darwin"),
            patch.object(Path, "home", return_value=Path(home_dir)),
            patch.object(Path, "mkdir", side_effect=OSError) as mkdir,
        ):
            importlib.reload(main)

            mkdir.assert_called_once_with(parents=True, exist_ok=True)
            self.assertEqual(os.environ["MPLCONFIGDIR"], "sentinel")

    def test_qt_widgets_get_chinese_text_regardless_of_system_locale(self) -> None:
        """The catalogue is loaded by name, not by locale detection.

        macOS reports this process as English unless the bundle claims Chinese
        support, so relying on QLocale.system() would leave Qt's own strings in
        English on the very machines this app targets.
        """
        import main

        app = QApplication.instance() or QApplication([])
        translator = main.install_chinese_translations(app)
        self.addCleanup(app.removeTranslator, translator)

        self.assertIsNotNone(translator)
        self.assertEqual(
            QCoreApplication.translate("QPlatformTheme", "Cancel"),
            "取消",
        )
        self.assertEqual(
            QCoreApplication.translate("QLineEdit", "Select All"),
            "全选",
        )


if __name__ == "__main__":
    unittest.main()
