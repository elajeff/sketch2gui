import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

from tools.ocr.prepare_ocr_samples import CropWindow, map_display_rect_to_image, safe_stem


class OCRCropHelperTests(unittest.TestCase):
    def test_maps_display_box_to_original_image_coordinates(self):
        self.assertEqual(
            map_display_rect_to_image((10, 20, 30, 40), 2.0, 3.0, 200, 300),
            (20, 60, 60, 120),
        )

    def test_normalizes_reverse_drag_and_clips_bounds(self):
        self.assertEqual(
            map_display_rect_to_image((30, 40, -5, -10), 2.0, 2.0, 100, 100),
            (0, 0, 60, 80),
        )

    def test_safe_stem_uses_label_and_sequence(self):
        self.assertEqual(safe_stem("Search field!", 2), "sample_002_Search_field")
        self.assertEqual(safe_stem("!!!", 3), "sample_003_label")

    def test_a_file_in_place_of_the_output_folder_shows_an_error(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "crops"
            output.write_text("", encoding="utf-8")
            window = SimpleNamespace(
                canvas=Mock(), rect_id=1, scale_x=1, scale_y=1, original_width=50, original_height=50,
                image=Image.new("RGB", (50, 50)), output_dir=output, root=None,
            )
            window.canvas.coords.return_value = [0, 0, 40, 20]
            with patch("tools.ocr.prepare_ocr_samples.simpledialog.askstring", return_value="Name"), \
                 patch("tools.ocr.prepare_ocr_samples.messagebox.showerror") as show_error:
                CropWindow.save_crop(window)
            show_error.assert_called_once()


if __name__ == "__main__":
    unittest.main()
