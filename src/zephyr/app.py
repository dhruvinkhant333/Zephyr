from pathlib import Path
import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from zephyr import APP_ID, __version__
from zephyr.core.single_instance import SingleInstanceGuard
from zephyr.ui.main_window import MainWindow


def resolve_app_icon_path() -> Path | None:
    """Resolve bundled SVG icon path in both source and PyInstaller frozen builds."""
    icon_name = f"{APP_ID}.svg"
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        base = Path(meipass)
        candidates.append(base / "zephyr" / "assets" / icon_name)
        candidates.append(base / "assets" / icon_name)
    candidates.append(Path(__file__).resolve().parent / "assets" / icon_name)

    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def resolve_app_icon() -> QIcon:
    bundled = resolve_app_icon_path()
    if bundled is not None:
        return QIcon.fromTheme(APP_ID, QIcon(str(bundled)))
    return QIcon.fromTheme(APP_ID)


def configure_application(app: QApplication) -> QIcon:
    app.setApplicationName("Zephyr")
    app.setApplicationDisplayName("Zephyr")
    app.setOrganizationName("Zephyr")
    app.setOrganizationDomain("io.github.dhruvinkhant333.Zephyr")
    app.setApplicationVersion(__version__)
    app.setDesktopFileName("io.github.dhruvinkhant333.Zephyr")
    icon = resolve_app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)
    return icon


def main():
    if "--version" in sys.argv[1:]:
        print(f"Zephyr {__version__}")
        return 0

    app = QApplication(sys.argv)
    icon = configure_application(app)

    guard = SingleInstanceGuard(parent=app)
    if not guard.try_acquire():
        return 0

    window = MainWindow()
    if not icon.isNull():
        window.set_app_icon(icon)

    guard.activate_requested.connect(window.activate_from_external)
    app.aboutToQuit.connect(guard.release)
    app.aboutToQuit.connect(window.notification_service.cleanup)

    window.show()
    return app.exec()
