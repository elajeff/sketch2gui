# OCR evaluation and preprocessing experiments

## Current choice

The standard application uses PaddleOCR PP-OCRv5 mobile English (`en_PP-OCRv5_mobile_rec`) on smoothed, softly scaled text lines. OCR remains optional; users can choose geometry-only interpretation. Model weights are fetched lazily on first PaddleOCR use rather than at application startup.

An earlier comparison on a small set of mouse-written words also covered original crops, tight crops, thicker ink and TrOCR Base Handwritten. PaddleOCR with black-and-white images did as well as any of them, and TrOCR was much slower. The set was too small to say how well OCR does on handwriting in general.

Mouse strokes move in small steps, and the model shrinks every image to 48 px high, which broke thin lines in the black-and-white images. The editor now averages each stroke over 5% of the writing height before drawing it. The preprocessing finds dark-ink bounds using a grayscale threshold of 245, crops to the bounds, adds white padding (`max(10 px, 40% of height)` horizontally and `max(10 px, 15% of height)` vertically), then scales the image to 48 px high with a Lanczos filter. It is implemented in `sketch2gui/ocr/paddle_backend.py` as `preprocess_for_paddle`.

| Words read correctly | Binary preprocessing | Smoothed and scaled |
|---|---:|---:|
| Five mouse-written words, tilted and stretched into 90 variations | 66/90 | 86/90 |
| 90 words drawn with stroke fonts | 80/90 | 84/90 |

The mouse-written words all come from one drawing by one person, so other handwriting can score lower.

OCR output remains a suggestion. The confidence values exposed by OCR engines are model-specific and not calibrated probabilities. The current heuristic caps a base recognition score at `min(base_score, 0.35 + 0.5 * OCR_score)` when a usable OCR score exists, and at `0.55` when it does not. These are review heuristics, not statistically calibrated confidence estimates.

## Running a benchmark

Use real mouse-drawn text samples. Each image must have a same-stem `.txt` file containing the expected text. Add samples through Sketch2GUI's **Save OCR sample…** command or place paired files in `benchmark/samples/`. Do not mix different sample sets when comparing models.

Run the selected PaddleOCR pipeline:

```powershell
.\.venv\Scripts\python.exe .\tools\ocr\benchmark_ocr.py --samples .\benchmark\samples --engines paddle --output .\benchmark\results-paddle
```

TrOCR is an optional, larger alternative. Install its extra requirements before benchmarking it:

```powershell
.\.venv\Scripts\python.exe -m pip install -r .\requirements-ocr-trocr.txt
.\.venv\Scripts\python.exe .\tools\ocr\benchmark_ocr.py --samples .\benchmark\samples --engines paddle,trocr --output .\benchmark\results-compare
```

Benchmark output folders and local sample images are ignored by Git. Treat small differences as tentative and report the sample count with any results.
