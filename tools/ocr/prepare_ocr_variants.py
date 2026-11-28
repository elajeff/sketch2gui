"""Create comparable OCR preprocessing variants without modifying labeled originals.

Usage:
    python tools/ocr/prepare_ocr_variants.py --samples benchmark/line_samples --output benchmark/preprocessed

Creates output/{tight_pad,thicker_ink,binary}/ with PNGs and matching TXT labels.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys

from PIL import Image, ImageFilter, ImageOps

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from sketch2gui.ocr.preprocessing import binary_image, crop_and_pad

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
VARIANTS = ("tight_pad", "thicker_ink", "binary")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=Path, required=True, help="Original paired image/TXT samples")
    parser.add_argument("--output", type=Path, required=True, help="Output root for preprocessing variants")
    args = parser.parse_args()

    if not args.samples.is_dir():
        parser.error(f"Sample folder does not exist: {args.samples}")

    samples = []
    for path in sorted(args.samples.iterdir()):
        if path.suffix.lower() not in IMAGE_SUFFIXES:
            continue
        truth_path = path.with_suffix(".txt")
        if not truth_path.is_file():
            print(f"Skipping {path.name}: matching .txt label missing")
            continue
        if not truth_path.read_text(encoding="utf-8").strip():
            print(f"Skipping {path.name}: label is empty")
            continue
        samples.append((path, truth_path))

    if not samples:
        parser.error(f"No labeled images found in {args.samples}")

    args.output.mkdir(parents=True, exist_ok=True)
    for variant in VARIANTS:
        (args.output / variant).mkdir(parents=True, exist_ok=True)

    print(f"Preparing {len(samples)} labeled samples; originals will not be changed.")
    for image_path, truth_path in samples:
        with Image.open(image_path) as opened:
            original_size = opened.size
            image = opened.convert("RGB")
        padded = crop_and_pad(image)
        gray = ImageOps.grayscale(padded)
        thick = gray.filter(ImageFilter.MinFilter(3))
        variant_images = {
            "tight_pad": padded,
            "thicker_ink": Image.merge("RGB", (thick, thick, thick)),
            "binary": binary_image(padded),
        }
        for variant_name, variant_image in variant_images.items():
            output_dir = args.output / variant_name
            variant_image.save(output_dir / f"{image_path.stem}.png")
            shutil.copyfile(truth_path, output_dir / f"{image_path.stem}.txt")
        print(
            f"{image_path.name}: {original_size[0]}x{original_size[1]} -> "
            f"{padded.width}x{padded.height} (padded crop)"
        )

    print("\nCreated variants:")
    for name in VARIANTS:
        print(f"  {args.output / name}: {len(samples)} PNG/TXT pairs")
    print("Run tools/ocr/benchmark_ocr.py on each variant folder; compare to the original baseline.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
