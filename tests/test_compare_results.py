import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.ocr import compare_ocr_results


class CompareReportsTests(unittest.TestCase):
    def test_compares_samples_from_the_requested_engines(self):
        def report(image):
            return {"samples": [{"image": image, "truth": "Login"}], "exact_match_accuracy": 1.0}

        with tempfile.TemporaryDirectory() as folder:
            paddle = Path(folder) / "paddle.json"
            trocr = Path(folder) / "trocr.json"
            paddle.write_text(json.dumps({"engines": {"trocr": report("other.png"), "paddle": report("a.png")}}))
            trocr.write_text(json.dumps({"engines": {"paddle": report("other.png"), "trocr": report("b.png")}}))
            result = subprocess.run(
                [sys.executable, str(compare_ocr_results.__file__), "--paddle-json", str(paddle), "--trocr-json", str(trocr)],
                capture_output=True, text=True,
            )
        self.assertEqual(result.returncode, 2)
        self.assertIn("same image filenames", result.stderr)
