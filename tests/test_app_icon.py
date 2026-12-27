import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from sketch2gui.app_icon import app_icon_path, load_app_icon


class ApplicationIconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_icon_asset_loads_from_project(self):
        self.assertTrue(app_icon_path().is_file())
        self.assertFalse(load_app_icon().isNull())


if __name__ == "__main__":
    unittest.main()
