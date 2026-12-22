import subprocess
import sys
import unittest

CLOSE_WHILE_OCR_RUNS = """
import time
from PySide6.QtCore import QThreadPool, QTimer
from sketch2gui import app
QTimer.singleShot(0, lambda: QThreadPool.globalInstance().start(lambda: time.sleep(60)))
app.main(smoke_test=True)
"""


class ApplicationExitTests(unittest.TestCase):
    def test_closing_does_not_wait_for_ocr(self):
        result = subprocess.run([sys.executable, "-c", CLOSE_WHILE_OCR_RUNS], timeout=20)
        self.assertEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
