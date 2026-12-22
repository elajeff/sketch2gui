from __future__ import annotations

import os
import sys

from PySide6.QtCore import QThreadPool, QTimer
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
    exit_code = app.exec()
    if not QThreadPool.globalInstance().waitForDone(0):
        # OCR can't be cancelled, and a normal exit would wait for it with no window open.
        os._exit(exit_code)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
