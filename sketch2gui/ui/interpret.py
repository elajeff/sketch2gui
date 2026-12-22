"""Recognition on a background thread."""
from __future__ import annotations

from PySide6.QtCore import QObject, QRunnable, Signal

from ..geometry import recognize_sketch
from ..models import MAX_PROJECT_ELEMENTS, DesignDocument
from ..ocr import load_backend


class WorkerSignals(QObject):
    finished = Signal(object, object, bool)  # components, OCR or interpretation error, grouping skipped


class InterpretWorker(QRunnable):
    def __init__(self, document: DesignDocument, engine_name: str):
        super().__init__()
        self.document = document
        self.engine_name = engine_name
        self.signals = WorkerSignals()

    def run(self):
        ocr_error = None
        grouping_skipped = False

        def mark_grouping_skipped():
            nonlocal grouping_skipped
            grouping_skipped = True

        try:
            ocr_callable = None
            if self.engine_name != "off":
                backend = load_backend(self.engine_name)

                def ocr_callable(image):
                    nonlocal ocr_error
                    if ocr_error is None:
                        try:
                            return backend.recognize(image)
                        except Exception as exc:
                            ocr_error = f"{type(exc).__name__}: {exc}"
                    return None

            result = recognize_sketch(
                self.document, ocr=ocr_callable, on_grouping_skipped=mark_grouping_skipped,
            )
            if len(result) > MAX_PROJECT_ELEMENTS:
                raise ValueError(f"Recognition produced more than {MAX_PROJECT_ELEMENTS} components")
            self.signals.finished.emit(result, ocr_error, grouping_skipped)
        except Exception as exc:
            self.signals.finished.emit(None, f"{type(exc).__name__}: {exc}", False)
