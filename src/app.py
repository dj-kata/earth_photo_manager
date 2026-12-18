from __future__ import annotations

import sys

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from src.app_paths import app_icon_path
from src.main_window import MainWindow
from src.update import start_auto_update_check


def main() -> int:
    smoke_test = sys.argv[1:] == ["--smoke-test"]
    app = QApplication(sys.argv[:1] if smoke_test else sys.argv)
    app.setApplicationName("Earth Photo Manager")
    app.setOrganizationName("earth_photo_manager")
    icon_path = app_icon_path()
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    window = MainWindow()
    window.show()
    if smoke_test:
        # Surface a missing bundled RAW decoder instead of silently disabling it.
        import rawpy

        print("LibRaw:", rawpy.libraw_version)
        # Let Qt enter the event loop, then close the actual main window.
        QTimer.singleShot(0, window.close)
    elif sys.platform == "win32":
        # The public updater only serves the Windows release asset.
        start_auto_update_check(window)
    return app.exec()
