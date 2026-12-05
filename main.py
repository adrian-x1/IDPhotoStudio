"""Desktop entry point for the ID-photo application."""

from __future__ import annotations

import os
from pathlib import Path
import sys


def _resource_root() -> Path:
    bundle_root = getattr(sys, "_MEIPASS", None)
    if bundle_root is not None:
        return Path(bundle_root)
    return Path(__file__).resolve().parent


def _configure_model_environment() -> None:
    os.environ["U2NET_HOME"] = str(_resource_root() / "assets" / "models")
    os.environ["MODEL_CHECKSUM_DISABLED"] = "1"


def _configure_matplotlib_cache() -> None:
    """Keep the bundled app's Matplotlib font cache across launches.

    PyInstaller's pyi_rth_mplconfig uses a temporary directory for onefile
    bundles. Our onedir bundle can reuse the font cache across launches.
    """
    if getattr(sys, "_MEIPASS", None) is None:
        return

    if sys.platform == "darwin":
        cache_root = Path.home() / "Library" / "Caches"
    elif sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        cache_root = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    else:
        xdg_cache_home = os.environ.get("XDG_CACHE_HOME")
        cache_root = Path(xdg_cache_home) if xdg_cache_home else Path.home() / ".cache"

    cache_dir = cache_root / "IDPhotoStudio" / "matplotlib"
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    os.environ["MPLCONFIGDIR"] = str(cache_dir)


_configure_model_environment()
_configure_matplotlib_cache()

from PySide6.QtCore import QLibraryInfo, QSettings, QTimer, QTranslator  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui import detector_warmup  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402


QT_TRANSLATION_NAME = "qtbase_zh_CN"


def _translation_directories() -> list[Path]:
    """Where the Qt catalogue may sit, most authoritative first.

    PyInstaller's Qt hook keeps the bundled layout platform-specific: every
    platform gets PySide6/Qt/translations except Windows, which drops the Qt
    level.  Both are listed so neither packaged platform loses its Chinese.
    """
    bundle_root = _resource_root()
    return [
        Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)),
        bundle_root / "PySide6" / "Qt" / "translations",
        bundle_root / "PySide6" / "translations",
    ]


def install_chinese_translations(app: QApplication) -> QTranslator | None:
    """Give Qt's own widgets Chinese text.

    Nothing here is picked up from the system locale: macOS reports this
    process as English unless the bundle claims Chinese support, which leaves
    Qt-drawn strings -- the line edit context menu, standard dialog buttons --
    in English even on a Chinese system.  Loading the catalogue by name sets
    them regardless.  The native file panel is localised separately, by the
    CFBundleLocalizations entry in build.spec.
    """
    translator = QTranslator(app)
    for directory in _translation_directories():
        if translator.load(QT_TRANSLATION_NAME, str(directory)):
            app.installTranslator(translator)
            return translator
    return None


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    if sys.platform == "darwin":
        app.setQuitOnLastWindowClosed(False)
    # Held on the app so the catalogue outlives this function.
    app._chinese_translator = install_chinese_translations(app)
    window = MainWindow(settings=QSettings("adrian-x1", "IDPhotoStudio"))
    window.show()
    QTimer.singleShot(0, detector_warmup.start)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
