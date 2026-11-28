"""Render sketch ink for recognition and saved OCR samples."""
from __future__ import annotations

import math
from pathlib import Path
from typing import TYPE_CHECKING, Iterable

from .models import Stroke

if TYPE_CHECKING:
    from PIL import Image


def ink_bounds(strokes: Iterable[Stroke]) -> tuple[float, float, float, float] | None:
    points = [point for stroke in strokes for point in stroke.points]
    if not points:
        return None
    x, y = zip(*points)
    return min(x), min(y), max(x), max(y)


def draw_ink(strokes: Iterable[Stroke], *, size: tuple[int, int], origin: tuple[float, float],
             scale: float, padding: float, line_width: int):
    from PIL import Image, ImageDraw

    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    left, top = origin
    for stroke in strokes:
        coords = [
            ((x - left + padding) * scale, (y - top + padding) * scale)
            for x, y in stroke.points
        ]
        if len(coords) >= 2:
            draw.line(coords, fill="black", width=line_width, joint="curve")
        elif coords:
            x, y = coords[0]
            radius = max(1, line_width // 2)
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill="black")
    return image


def render_strokes(
    strokes: Iterable[Stroke],
    *,
    scale: float = 2.0,
    padding: float = 24.0,
    max_dimension: int = 3200,
):
    """Render every stroke into a white PNG-friendly image without cropping.

    The output is tightly fitted to the stroke bounds plus padding. Large designs
    are scaled down uniformly to stay within ``max_dimension``; content is never
    truncated to a fixed width or height.
    """
    stroke_list = list(strokes)
    bounds = ink_bounds(stroke_list)
    if bounds is None:
        raise ValueError("No strokes to save")
    if scale <= 0:
        raise ValueError("Scale must be greater than zero")
    if padding < 0:
        raise ValueError("Padding cannot be negative")
    if max_dimension < 48:
        raise ValueError("Maximum image dimension must be at least 48 pixels")

    left, top, right, bottom = bounds

    content_width = max(right - left, 1.0)
    content_height = max(bottom - top, 1.0)
    desired_width = content_width + padding * 2
    desired_height = content_height + padding * 2

    # Apply one scale factor to both axes so the entire drawing fits without
    # distortion. This replaces the old fixed 600 px height that clipped tall
    # drawings after rendering them at 2x resolution.
    actual_scale = min(scale, max_dimension / desired_width, max_dimension / desired_height)
    width = max(48, int(math.ceil(desired_width * actual_scale)))
    height = max(48, int(math.ceil(desired_height * actual_scale)))

    return draw_ink(
        stroke_list, size=(width, height), origin=(left, top), padding=padding,
        scale=actual_scale, line_width=max(1, int(round(2.0 * actual_scale))),
    )


def write_labeled_sample(image: Image.Image, target: Path, truth: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    truth_path = target.with_suffix(".txt")
    created = []
    try:
        with target.open("xb") as image_file:
            created.append(target)
            image.save(image_file, format="PNG")
        with truth_path.open("x", encoding="utf-8") as truth_file:
            created.append(truth_path)
            truth_file.write(truth)
    except Exception as exc:
        for path in reversed(created):
            try:
                path.unlink(missing_ok=True)
            except OSError as cleanup_error:
                exc.add_note(f"Could not remove {path}: {cleanup_error}")
        raise
