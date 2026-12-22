import unittest

from PIL import Image, ImageDraw

from sketch2gui.ocr.paddle_backend import preprocess_for_paddle


class PaddlePreprocessingTests(unittest.TestCase):
    def test_preprocessing_crops_ink_adds_padding_and_returns_rgb(self):
        image = Image.new("RGB", (100, 60), "white")
        draw = ImageDraw.Draw(image)
        draw.line((30, 25, 69, 25), fill=(30, 30, 30), width=2)

        result = preprocess_for_paddle(image)

        # Ink crop is 40x2 with a 10 px margin per side, scaled to the model's height.
        self.assertEqual(result.mode, "RGB")
        self.assertEqual(result.size, (round(60 * 48 / 22), 48))
        self.assertEqual(result.getpixel((0, 0)), (255, 255, 255))
        self.assertLess(result.getpixel((result.width // 2, 24))[0], 60)

    def test_thin_lines_survive_the_scaling(self):
        image = Image.new("RGB", (400, 300), "white")
        draw = ImageDraw.Draw(image)
        draw.rectangle((20, 20, 380, 280), outline="black", width=2)

        result = preprocess_for_paddle(image).convert("L")

        # Both sides are still there, and equally dark.
        row = [result.getpixel((x, 24)) for x in range(result.width)]
        left, right = min(row[:result.width // 2]), min(row[result.width // 2:])
        self.assertLess(max(left, right), 230)
        self.assertLess(abs(left - right), 30)

    def test_blank_image_stays_white(self):
        result = preprocess_for_paddle(Image.new("RGBA", (20, 10), (248, 248, 248, 255)))

        self.assertEqual(result.mode, "RGB")
        self.assertEqual(result.size, (96, 48))
        self.assertGreaterEqual(min(result.tobytes()), 245)
