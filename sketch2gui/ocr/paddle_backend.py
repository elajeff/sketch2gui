"""PaddleOCR PP-OCRv5 mobile English text-line recognizer adapter."""
from __future__ import annotations

import tempfile
import time
from pathlib import Path

from PIL import Image

from .base import OCRResult
from .preprocessing import binary_image, crop_and_pad


def _read_prediction(predictions: list[dict]) -> tuple[str, float | None]:
    if len(predictions) != 1 or not isinstance(predictions[0], dict):
        raise ValueError("PaddleOCR did not return one text-line result")
    # TextRecResult is a dict. Its JSON form wraps the same fields in "res".
    result = predictions[0].get("res", predictions[0])
    if not isinstance(result, dict) or not isinstance(result.get("rec_text"), str):
        raise ValueError("PaddleOCR result is missing rec_text")
    score = result.get("rec_score")
    try:
        confidence = float(score) if score is not None else None
    except (TypeError, ValueError, OverflowError):
        confidence = None
    return result["rec_text"].strip(), confidence


def preprocess_for_paddle(image: Image.Image) -> Image.Image:
    return binary_image(crop_and_pad(image))


class PaddleOCRBackend:
    name = "PaddleOCR PP-OCRv5 mobile English"

    def __init__(self, *, preprocess: bool = True) -> None:
        self.use_preprocessing = preprocess
        try:
            from paddleocr import TextRecognition
        except ImportError as exc:
            raise RuntimeError(
                "PaddleOCR is not installed. Follow the optional installation steps in README.md."
            ) from exc
        # Lazy model construction makes startup light; first use may download model files.
        self._model = TextRecognition(model_name="en_PP-OCRv5_mobile_rec")

    def recognize(self, image: Image.Image) -> OCRResult:
        start = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="sketch2gui-ocr-") as folder:
            path = Path(folder) / "text-line.png"
            prepared = preprocess_for_paddle(image) if self.use_preprocessing else image.convert("RGB")
            prepared.save(path)
            output = self._model.predict(input=str(path), batch_size=1)
        text, score = _read_prediction(output)
        return OCRResult(text=text, confidence=score,
                         duration_ms=(time.perf_counter() - start) * 1000)
