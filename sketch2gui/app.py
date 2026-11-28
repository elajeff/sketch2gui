from __future__ import annotations

import sys
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from .app_icon import load_app_icon
from .ui.main_window import MainWindow


def main(*, smoke_test: bool = False) -> int:
    app = QApplication(sys.argv)
    app.setWindowIcon(load_app_icon())
    app.setApplicationName("Sketch2GUI")
    app.setOrganizationName("Sketch2GUI")
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    if smoke_test:
        QTimer.singleShot(0, app.quit)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
