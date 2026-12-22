import unittest

from sketch2gui.ocr.paddle_backend import _read_prediction


class PaddleResultParserTests(unittest.TestCase):
    def test_reads_the_saved_result_wrapper(self):
        result = {"input_path": "crop.png", "rec_text": " Search ", "rec_score": 0.87}
        self.assertEqual(_read_prediction([{"res": result}]), ("Search", 0.87))

    def test_invalid_score_is_treated_as_unavailable(self):
        self.assertEqual(_read_prediction([{"rec_text": "Login", "rec_score": "not-a-number"}]), ("Login", None))

    def test_does_not_read_an_input_filename_as_recognized_text(self):
        with self.assertRaisesRegex(ValueError, "missing rec_text"):
            _read_prediction([{"res": {"input_path": "crop.png"}}])

    def test_rejects_a_missing_line_result(self):
        with self.assertRaisesRegex(ValueError, "one text-line result"):
            _read_prediction([])
