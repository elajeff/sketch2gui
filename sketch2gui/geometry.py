"""Recognize components from freehand strokes with geometry rules."""
from __future__ import annotations

import math
import re
from collections.abc import Callable
from typing import Any

from .models import DEFAULT_PLACEHOLDER, DesignDocument, Stroke, UIElement, overlap_ratio
from .sample_images import draw_ink, ink_bounds

OCRCallable = Callable[[Any], Any]
BoundedStroke = tuple[Stroke, tuple[float, float, float, float]]
# Pairing every line with every other line becomes expensive on dense sketches.
MAX_LINE_STROKES = 120


def _limit_confidence_with_ocr(base_confidence: float, ocr_confidence: float | None) -> float:
    """Lower the confidence when the OCR score is weak or missing."""
    if ocr_confidence is None:
        return min(base_confidence, 0.55)
    return min(base_confidence, 0.35 + 0.5 * ocr_confidence)


def _normalize_ocr_confidence(value: Any) -> float | None:
    """Return a finite OCR score in [0, 1], or None when the engine omits it."""
    try:
        score = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(score):
        return None
    return min(1.0, max(0.0, score))


def _distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def stroke_bounds(stroke: Stroke) -> tuple[float, float, float, float]:
    xs = [p[0] for p in stroke.points]
    ys = [p[1] for p in stroke.points]
    return min(xs), min(ys), max(xs), max(ys)


def _is_closed(stroke: Stroke) -> bool:
    if len(stroke.points) < 8:
        return False
    x1, y1, x2, y2 = stroke_bounds(stroke)
    diagonal = math.hypot(x2 - x1, y2 - y1)
    return diagonal >= 12 and _distance(stroke.points[0], stroke.points[-1]) <= max(min(15.0, diagonal * 0.25), diagonal * 0.10)


def _line_straightness(stroke: Stroke) -> float:
    if len(stroke.points) < 2:
        return 0.0
    direct = _distance(stroke.points[0], stroke.points[-1])
    travel = sum(_distance(a, b) for a, b in zip(stroke.points, stroke.points[1:]))
    return direct / max(travel, 1e-6)


def _ellipse_error(stroke: Stroke) -> float:
    x1, y1, x2, y2 = stroke_bounds(stroke)
    rx, ry = max((x2 - x1) / 2, 1), max((y2 - y1) / 2, 1)
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    values = [abs(math.sqrt(((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2) - 1) for x, y in stroke.points]
    return sum(values) / len(values)


def classify_stroke(stroke: Stroke) -> tuple[str, float] | None:
    """Return (shape, confidence) for a single stroke; unknown strokes return None."""
    if len(stroke.points) < 2:
        return None
    x1, y1, x2, y2 = stroke_bounds(stroke)
    width, height = x2 - x1, y2 - y1
    if width < 3 and height < 3:
        return None
    if _is_closed(stroke):
        if width < 14 or height < 14:
            return None
        ellipse_error = _ellipse_error(stroke)
        points = stroke.points
        area = abs(sum(ax * by - bx * ay for (ax, ay), (bx, by) in zip(points, [*points[1:], points[0]]))) / 2
        # An ellipse fills about pi/4 of its bounding box, a hand-drawn box more.
        # The margin above pi/4 is for small circles snapped to whole pixels.
        if ellipse_error < 0.13 and area / (width * height) < 0.82:
            return "ellipse", max(0.55, min(0.92, 0.92 - ellipse_error * 1.8))
        confidence = 0.88 if ellipse_error > 0.20 else 0.70
        return "rectangle", confidence
    if _line_straightness(stroke) >= 0.88 and max(width, height) >= 24:
        return "line", min(0.97, 0.70 + _line_straightness(stroke) * 0.28)
    return None


def _contains(bounds: tuple[float, float, float, float], inner: tuple[float, float, float, float], margin: float = 1) -> bool:
    x1, y1, x2, y2 = bounds
    a, b, c, d = inner
    return a >= x1 + margin and b >= y1 + margin and c <= x2 - margin and d <= y2 - margin


def _area(bounds: tuple[float, float, float, float]) -> float:
    return (bounds[2] - bounds[0]) * (bounds[3] - bounds[1])


def _is_letter(shape: Stroke, strokes: list[Stroke]) -> bool:
    """Tell a closed letter such as D or O from a small box or circle by the writing tight beside it."""
    x1, y1, x2, y2 = stroke_bounds(shape)
    height = y2 - y1
    if x2 - x1 > height * 1.5:
        return False
    for other in strokes:
        a, b, c, d = stroke_bounds(other)
        if len(other.points) < 2 or _contains((x1, y1, x2, y2), (a, b, c, d), margin=0):
            continue
        # Radio buttons and checkboxes come before their label, so allow less room on the right.
        if a < x1:
            gap, limit = x1 - c, (d - b) * 0.8
        else:
            gap, limit = a - x2, (d - b) * 0.4
        if (-height * 0.5 <= gap <= limit and d - b <= height * 3.5
                and min(y2, d) - max(y1, b) >= height / 3):
            return True
    return False


def _horizontal_rule(stroke: Stroke, bounds: tuple[float, float, float, float]) -> bool:
    x1, y1, x2, y2 = stroke_bounds(stroke)
    outer_w, outer_h = bounds[2] - bounds[0], bounds[3] - bounds[1]
    return (x2 - x1 >= outer_w * 0.35 and (y2 - y1) <= max(6, outer_h * 0.09)
            and x1 > bounds[0] and x2 < bounds[2] and y1 > bounds[1] and y2 < bounds[3])


def _vertical_rule(stroke: Stroke, bounds: tuple[float, float, float, float]) -> bool:
    """Return whether a stroke looks like an internal vertical table divider."""
    x1, y1, x2, y2 = stroke_bounds(stroke)
    outer_w, outer_h = bounds[2] - bounds[0], bounds[3] - bounds[1]
    return (y2 - y1 >= outer_h * 0.20 and (x2 - x1) <= max(6, outer_w * 0.09)
            and x1 > bounds[0] and x2 < bounds[2] and y1 > bounds[1] and y2 < bounds[3])


def _axis_line_kind(stroke: Stroke) -> str | None:
    """Classify a long, nearly horizontal/vertical stroke for grid grouping."""
    if len(stroke.points) < 2 or _line_straightness(stroke) < 0.72:
        return None
    x1, y1, x2, y2 = stroke_bounds(stroke)
    width, height = x2 - x1, y2 - y1
    if width >= 32 and height <= max(10.0, width * 0.10):
        return "horizontal"
    if height >= 32 and width <= max(10.0, height * 0.10):
        return "vertical"
    return None


def _distinct_coordinates(values: list[float], tolerance: float) -> list[float]:
    """Merge near-identical coordinates caused by double-traced freehand lines."""
    centers: list[float] = []
    for value in sorted(values):
        if not centers or value - centers[-1] > tolerance:
            centers.append(value)
        else:
            centers[-1] = (centers[-1] + value) / 2
    return centers


def _split_by_direction(strokes: list[Stroke]) -> tuple[list[BoundedStroke], list[BoundedStroke]]:
    """Return the horizontal and vertical line strokes, each paired with its bounds."""
    horizontal: list[tuple[Stroke, tuple[float, float, float, float]]] = []
    vertical: list[tuple[Stroke, tuple[float, float, float, float]]] = []
    for stroke in strokes:
        kind = _axis_line_kind(stroke)
        if kind == "horizontal":
            horizontal.append((stroke, stroke_bounds(stroke)))
        elif kind == "vertical":
            vertical.append((stroke, stroke_bounds(stroke)))
    return horizontal, vertical


def _largest_without_overlap(candidates: list[tuple[UIElement, set[str]]], max_overlap: float) -> tuple[list[UIElement], set[str]]:
    """Keep the largest candidates and drop any that mostly cover one already kept."""
    candidates.sort(key=lambda candidate: candidate[0].width * candidate[0].height, reverse=True)
    accepted: list[tuple[UIElement, set[str]]] = []
    for element, ids in candidates:
        if all(overlap_ratio(element, kept) < max_overlap for kept, _ in accepted):
            accepted.append((element, ids))
    return [element for element, _ in accepted], set().union(*(ids for _, ids in accepted))


def _detect_multistroke_tables(
    strokes: list[Stroke], horizontal: list[BoundedStroke], vertical: list[BoundedStroke],
) -> tuple[list[UIElement], set[str]]:
    """Recognize a simple table drawn as separate horizontal/vertical strokes.

    Requires a rectangular pair of horizontal edges, matching vertical sides,
    and at least one internal row/column divider.
    """
    candidates: list[tuple[UIElement, set[str]]] = []
    for i, (_first, a) in enumerate(horizontal):
        for _second, b in horizontal[i + 1:]:
            ya, yb = (a[1] + a[3]) / 2, (b[1] + b[3]) / 2
            if ya == yb:
                continue
            top_box, bottom_box = (a, b) if ya < yb else (b, a)
            top_y = (top_box[1] + top_box[3]) / 2
            bottom_y = (bottom_box[1] + bottom_box[3]) / 2
            height = bottom_y - top_y
            if height < 30:
                continue
            shorter_width = min(top_box[2] - top_box[0], bottom_box[2] - bottom_box[0])
            overlap = min(top_box[2], bottom_box[2]) - max(top_box[0], bottom_box[0])
            if shorter_width <= 0 or overlap / shorter_width < 0.68:
                continue

            left = (top_box[0] + bottom_box[0]) / 2
            right = (top_box[2] + bottom_box[2]) / 2
            width = right - left
            if width < 55:
                continue
            tolerance = max(10.0, min(22.0, min(width, height) * 0.10))

            member_h = []
            for stroke, box in horizontal:
                cy = (box[1] + box[3]) / 2
                span = min(right, box[2]) - max(left, box[0])
                if (top_y - tolerance <= cy <= bottom_y + tolerance
                        and span >= width * 0.68
                        and box[0] <= left + tolerance and box[2] >= right - tolerance):
                    member_h.append((stroke, box))

            member_v = []
            for stroke, box in vertical:
                cx = (box[0] + box[2]) / 2
                span = min(bottom_y, box[3]) - max(top_y, box[1])
                if (left - tolerance <= cx <= right + tolerance
                        and span >= height * 0.68
                        and box[1] <= top_y + tolerance and box[3] >= bottom_y - tolerance):
                    member_v.append((stroke, box))

            v_xs = [(box[0] + box[2]) / 2 for _, box in member_v]
            if not (any(abs(x - left) <= tolerance for x in v_xs)
                    and any(abs(x - right) <= tolerance for x in v_xs)):
                continue
            h_levels = _distinct_coordinates(
                [(box[1] + box[3]) / 2 for _, box in member_h], max(6.0, height * 0.035)
            )
            v_levels = _distinct_coordinates(v_xs, max(6.0, width * 0.025))
            if len(h_levels) < 2 or len(v_levels) < 2:
                continue
            if len(h_levels) < 3 and len(v_levels) < 3:
                continue

            member_ids = {stroke.stroke_id for stroke, _ in (*member_h, *member_v)}
            element = UIElement(
                "table", left, top_y, width, height,
                confidence=0.84, alternatives=["panel"], confirmed=False,
                table_rows=len(h_levels) - 1, table_columns=len(v_levels) - 1,
                source_stroke_ids=[s.stroke_id for s in strokes if s.stroke_id in member_ids],
            )
            candidates.append((element, member_ids))

    # Prefer a whole table over smaller candidate grids formed by adjacent rows.
    return _largest_without_overlap(candidates, 0.65)


def _interior_image(strokes: list[Stroke], bounds: tuple[float, float, float, float]):
    """Render non-outline strokes inside bounds to a white PIL image for line OCR."""
    candidates = [s for s in strokes if len(s.points) >= 2 and _contains(bounds, stroke_bounds(s), margin=1)]
    if not candidates:
        return None
    # Table rules are not text; don't send them to OCR.
    if sum(_horizontal_rule(s, bounds) for s in candidates) >= 2:
        return None
    left, top, right, bottom = ink_bounds(candidates)
    if right - left < 4 or bottom - top < 4:
        return None
    pad = 8
    scale = min(2.0, 1180 / (right - left + pad * 2), 280 / (bottom - top + pad * 2))
    w, h = max(32, int((right - left + pad * 2) * scale)), max(24, int((bottom - top + pad * 2) * scale))
    return draw_ink(candidates, size=(w, h), origin=(left, top), scale=scale, padding=pad, line_width=2)


def _render_strokes(strokes: list[Stroke]):
    """Render a group of freehand strokes as a padded image for line OCR."""
    bounds = ink_bounds(strokes)
    if bounds is None:
        return None
    left, top, right, bottom = bounds
    if right - left < 5 or bottom - top < 4:
        return None
    pad = 10
    scale = min(3.0, 1380 / (right - left + 2 * pad), 300 / (bottom - top + 2 * pad))
    width = max(32, int((right - left + 2 * pad) * scale))
    height = max(28, int((bottom - top + 2 * pad) * scale))
    return draw_ink(
        strokes, size=(width, height), origin=(left, top), scale=scale, padding=pad, line_width=3,
    )


def _cluster_text_strokes(strokes: list[Stroke], excluded_ids: set[str]) -> list[list[Stroke]]:
    """Group nearby non-container strokes into rough handwritten text lines."""
    candidates = [s for s in strokes if s.stroke_id not in excluded_ids and len(s.points) >= 2]
    candidates.sort(key=lambda s: (stroke_bounds(s)[1], stroke_bounds(s)[0]))
    groups: list[list[Stroke]] = []
    group_bounds: list[list[float]] = []

    for stroke in candidates:
        x1, y1, x2, y2 = stroke_bounds(stroke)
        stroke_height = max(1.0, y2 - y1)
        stroke_center_y = (y1 + y2) / 2.0

        matched = None
        best_key = None

        for i, group_box in enumerate(group_bounds):
            gx1, gy1, gx2, gy2 = group_box
            group_height = max(1.0, gy2 - gy1)
            group_center_y = (gy1 + gy2) / 2.0

            line_height = max(8.0, min(stroke_height, group_height))
            vertical_gap = max(0.0, max(gy1, y1) - min(gy2, y2))
            horizontal_gap = max(0.0, max(gx1, x1) - min(gx2, x2))
            center_delta = abs(group_center_y - stroke_center_y)

            same_line = (
                center_delta <= max(14.0, line_height * 0.9)
                and vertical_gap <= max(6.0, line_height * 0.35)
                and horizontal_gap <= max(30.0, line_height * 3.0)
            )
            if not same_line:
                continue

            key = (horizontal_gap, center_delta)
            if best_key is None or key < best_key:
                matched = i
                best_key = key

        if matched is None:
            groups.append([stroke])
            group_bounds.append([x1, y1, x2, y2])
        else:
            groups[matched].append(stroke)
            b = group_bounds[matched]
            b[0], b[1], b[2], b[3] = min(b[0], x1), min(b[1], y1), max(b[2], x2), max(b[3], y2)

    # A small round letter may sit below taller handwritten strokes.
    # Attach isolated ellipses only when close to an existing text group.
    for index in range(len(groups) - 1, -1, -1):
        if len(groups[index]) != 1:
            continue

        oval = groups[index][0]
        classification = classify_stroke(oval)
        if classification is None or classification[0] != "ellipse":
            continue

        x1, y1, x2, y2 = group_bounds[index]
        oval_height = y2 - y1
        best = None

        for target, group in enumerate(groups):
            if target == index or len(group) < 2:
                continue

            gx1, gy1, gx2, gy2 = group_bounds[target]
            horizontal_gap = max(0.0, max(gx1, x1) - min(gx2, x2))
            vertical_overlap = max(0.0, min(gy2, y2) - max(gy1, y1))

            if (
                horizontal_gap <= max(32.0, oval_height * 1.2)
                and vertical_overlap >= oval_height * 0.5
                and oval_height <= max(45.0, (gy2 - gy1) * 0.7)
            ):
                score = (horizontal_gap, abs((gy1 + gy2) - (y1 + y2)), target)
                if best is None or score < best:
                    best = score

        if best is not None:
            target = best[2]
            groups[target].append(oval)
            bounds = group_bounds[target]
            bounds[:] = [
                min(bounds[0], x1), min(bounds[1], y1),
                max(bounds[2], x2), max(bounds[3], y2),
            ]
            del groups[index]
            del group_bounds[index]

    # A single stroke is more likely a line than a word.
    return [group for group in groups if len(group) >= 2]


def _detect_multistroke_rectangles(
    horizontal: list[BoundedStroke], vertical: list[BoundedStroke],
) -> tuple[list[UIElement], set[str]]:
    """Group four separate axis-aligned strokes into a box outline."""
    candidates = []
    for index, (top_stroke, top_box) in enumerate(horizontal):
        top_y = (top_box[1] + top_box[3]) / 2
        top_width = top_box[2] - top_box[0]
        if top_width < 35:
            continue
        for bottom_stroke, bottom_box in horizontal[index + 1:]:
            bottom_y = (bottom_box[1] + bottom_box[3]) / 2
            height = abs(bottom_y - top_y)
            if height < 25:
                continue
            upper, lower = (top_box, bottom_box) if top_y < bottom_y else (bottom_box, top_box)
            top_y2 = (upper[1] + upper[3]) / 2
            bottom_y2 = (lower[1] + lower[3]) / 2
            short_width = min(upper[2] - upper[0], lower[2] - lower[0])
            overlap = min(upper[2], lower[2]) - max(upper[0], lower[0])
            if short_width <= 0 or overlap / short_width < 0.78:
                continue
            left = (upper[0] + lower[0]) / 2
            right = (upper[2] + lower[2]) / 2
            width = right - left
            if width < 35:
                continue
            tolerance = max(8.0, min(18.0, min(width, height) * 0.09))
            side_candidates = []
            for x_expected in (left, right):
                matches = []
                for stroke, box in vertical:
                    cx = (box[0] + box[2]) / 2
                    span = min(bottom_y2, box[3]) - max(top_y2, box[1])
                    if (abs(cx - x_expected) <= tolerance and span >= height * 0.72
                            and box[1] <= top_y2 + tolerance and box[3] >= bottom_y2 - tolerance):
                        matches.append((abs(cx - x_expected), stroke, box))
                if not matches:
                    side_candidates = []
                    break
                side_candidates.append(min(matches, key=lambda item: item[0]))
            if len(side_candidates) != 2 or side_candidates[0][1].stroke_id == side_candidates[1][1].stroke_id:
                continue
            ids = {top_stroke.stroke_id, bottom_stroke.stroke_id,
                   side_candidates[0][1].stroke_id, side_candidates[1][1].stroke_id}
            element = UIElement("panel", left, top_y2, width, bottom_y2-top_y2,
                                confidence=0.56, alternatives=["button", "text_field"],
                                confirmed=False, source_stroke_ids=[top_stroke.stroke_id, bottom_stroke.stroke_id, side_candidates[0][1].stroke_id, side_candidates[1][1].stroke_id])
            candidates.append((element, ids))

    return _largest_without_overlap(candidates, 0.82)


def _run_ocr(ocr: OCRCallable, image) -> tuple[str, float | None] | None:
    result = ocr(image)
    if result is None:
        return None
    text = str(getattr(result, "text", "") or "").strip()
    return text, _normalize_ocr_confidence(getattr(result, "confidence", None))


def _has_stacked_lines(strokes: list[Stroke]) -> bool:
    lines = [ink_bounds(group) for group in _cluster_text_strokes(strokes, set())]
    return any(upper[3] < lower[1] for upper in lines for lower in lines)


def _classify_rectangle(bounds, has_nested: bool, contained: list[Stroke], rules: list[Stroke],
                        vertical_rules: list[Stroke], ocr: OCRCallable | None):
    """Guess what a drawn rectangle is from what was drawn inside it.

    Returns the element type, confidence, alternatives, OCR text and OCR confidence.
    """
    x1, y1, x2, y2 = bounds
    width, height = x2 - x1, y2 - y1
    ratio = width / max(height, 1)
    if has_nested:
        return "panel", 0.86, ["panel", "button"], "", None
    if len(rules) >= 2 or len(vertical_rules) >= 2 or (rules and vertical_rules):
        return "table", 0.82, ["panel", "search_field"], "", None
    if not contained:
        if ratio > 3.8 and height <= 60:
            return "text_field", 0.56, ["search_field", "button"], "", None
        # Empty rectangles are commonly panels, but may be unfinished controls.
        return "panel", 0.60, ["button", "text_field"], "", None

    top, bottom = ink_bounds(contained)[1::2]
    if height > max(100, (bottom - top) * 4) or _has_stacked_lines(contained):
        # A button holds one line of writing that fills a good part of its height.
        return "panel", 0.60, ["button", "text_field"], "", None

    crop = _interior_image(contained, bounds) if ocr else None
    read = _run_ocr(ocr, crop) if crop is not None else None
    if read is None:
        if ratio >= 3.4:
            return "text_field", 0.59, ["search_field", "button"], "", None
        return "button", 0.58, ["text_field", "panel"], "", None

    text, ocr_confidence = read
    normal = " ".join(text.lower().replace("_", " ").split())
    if re.search(r"\b(search|find|filter)\b", normal) and ratio > 2.0:
        guess = "search_field", 0.90, ["text_field", "button"]
    elif re.search(r"\b(email|password|username|enter text)\b", normal) and ratio > 2.0:
        guess = "text_field", 0.86, ["search_field", "button"]
    elif text:
        guess = "button", 0.78, ["label", "text_field"]
    else:
        guess = "button", 0.58, ["text_field", "search_field"]
    element_type, confidence, alternatives = guess
    if text:
        confidence = _limit_confidence_with_ocr(confidence, ocr_confidence)
    return element_type, confidence, alternatives, text, ocr_confidence


def _ocr_labels(strokes: list[Stroke], enclosed_ids: set[str], ocr: OCRCallable) -> list[UIElement]:
    """Read text drawn outside any enclosing control as labels."""
    labels: list[UIElement] = []
    for group in _cluster_text_strokes(strokes, enclosed_ids):
        image = _render_strokes(group)
        read = _run_ocr(ocr, image) if image is not None else None
        if not read or not read[0]:
            continue
        text, ocr_confidence = read
        points = [p for s in group for p in s.points]
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        labels.append(UIElement(
            "label", min(xs), min(ys), max(24, max(xs)-min(xs)), max(18, max(ys)-min(ys)),
            text=text, confidence=_limit_confidence_with_ocr(0.84, ocr_confidence), alternatives=[], confirmed=False,
            source_stroke_ids=[s.stroke_id for s in group],
            ocr_confidence=ocr_confidence,
        ))
    return labels


def _loose_shapes(shape_strokes: list, used_strokes: set[str]) -> list[UIElement]:
    """Keep standalone lines and ovals so the user can still see and correct simple marks."""
    elements: list[UIElement] = []
    for stroke, shape, confidence, bounds in shape_strokes:
        if stroke.stroke_id in used_strokes:
            continue
        x1, y1, x2, y2 = bounds
        if shape == "line":
            width, height = x2 - x1, y2 - y1
            if min(width, height) > max(4.0, max(width, height) * 0.10):
                continue
            elements.append(UIElement("line", x1, y1, max(8, x2-x1), max(8, y2-y1), confidence=confidence,
                                       alternatives=["panel"], source_stroke_ids=[stroke.stroke_id]))
        elif shape == "ellipse":
            # Not a radio button by default. An ellipse is only an outline, so ink inside it stays visible.
            elements.append(UIElement("ellipse", x1, y1, max(18, x2-x1), max(18, y2-y1), confidence=0.78,
                                       alternatives=["panel", "radio_button"], source_stroke_ids=[stroke.stroke_id]))
    return elements


def recognize_sketch(
    document: DesignDocument, ocr: OCRCallable | None = None, *,
    on_grouping_skipped: Callable[[], None] | None = None,
) -> list[UIElement]:
    """Convert freehand strokes into candidate GUI elements."""
    strokes = document.strokes
    shape_strokes: list[tuple[Stroke, str, float, tuple[float, float, float, float]]] = []
    for stroke in strokes:
        result = classify_stroke(stroke)
        if result and (result[0] == "line" or not _is_letter(stroke, strokes)):
            shape_strokes.append((stroke, result[0], result[1], stroke_bounds(stroke)))

    elements: list[UIElement] = []
    used_strokes: set[str] = set()
    # Outlines as (stroke ids, confidence, bounds), drawn in one stroke or as four lines.
    boxes = [([stroke.stroke_id], confidence, bounds) for stroke, shape, confidence, bounds in shape_strokes
             if shape == "rectangle"]
    ellipse_ids = {stroke.stroke_id for stroke, shape, _, _ in shape_strokes if shape == "ellipse"}
    horizontal, vertical = _split_by_direction(strokes)
    if len(horizontal) + len(vertical) <= MAX_LINE_STROKES:
        tables, table_ids = _detect_multistroke_tables(strokes, horizontal, vertical)
        outlines, _ = _detect_multistroke_rectangles(
            [entry for entry in horizontal if entry[0].stroke_id not in table_ids],
            [entry for entry in vertical if entry[0].stroke_id not in table_ids],
        )
        elements.extend(tables)
        used_strokes.update(table_ids)
        boxes.extend((box.source_stroke_ids, box.confidence, (box.x, box.y, box.x + box.width, box.y + box.height))
                     for box in outlines)
    elif on_grouping_skipped is not None:
        on_grouping_skipped()

    outline_ids = {stroke_id for ids, _, _ in boxes for stroke_id in ids}
    for ids, shape_conf, bounds in sorted(boxes, key=lambda box: _area(box[2]), reverse=True):
        x1, y1, x2, y2 = bounds
        nested_bounds = [inner for _, _, inner in boxes
                         if inner != bounds and _contains(bounds, inner, margin=2) and _area(inner) < _area(bounds) * 0.95]
        contained = [s for s in strokes if len(s.points) >= 2
                     and s.stroke_id not in outline_ids | ellipse_ids
                     and s.stroke_id not in used_strokes
                     and _contains(bounds, stroke_bounds(s), margin=1)
                     and not any(_contains(inner, stroke_bounds(s), margin=0) for inner in nested_bounds)]
        rules = [s for s in contained if _horizontal_rule(s, bounds)]
        vertical_rules = [s for s in contained if _vertical_rule(s, bounds)]
        element_type, confidence, alternatives, text, ocr_confidence = _classify_rectangle(
            bounds, bool(nested_bounds), contained, rules, vertical_rules, ocr,
        )

        # Titles and shapes inside a panel are components of their own.
        children_ids = [] if element_type == "panel" else [s.stroke_id for s in contained]
        used_strokes.update(ids)
        used_strokes.update(children_ids)
        placeholder = (text or DEFAULT_PLACEHOLDER[element_type]) if element_type in DEFAULT_PLACEHOLDER else ""
        elements.append(UIElement(
            element_type, x1, y1, x2 - x1, y2 - y1,
            # A word written inside a field is its hint, not something the user typed.
            text="" if element_type in DEFAULT_PLACEHOLDER else text, placeholder=placeholder,
            confidence=min(confidence, shape_conf + 0.12), alternatives=alternatives,
            confirmed=False, source_stroke_ids=[*ids, *children_ids],
            ocr_confidence=ocr_confidence,
            table_rows=len(rules) + 1 if element_type == "table" else 3,
            table_columns=len(vertical_rules) + 1 if element_type == "table" else 3,
        ))

    if ocr:
        labels = _ocr_labels(strokes, used_strokes | ellipse_ids, ocr)
        elements.extend(labels)
        used_strokes.update(stroke_id for label in labels for stroke_id in label.source_stroke_ids)

    elements.extend(_loose_shapes(shape_strokes, used_strokes))
    # Strokes that no element uses stay in the document as ink.
    # Minimum sizes can push a shape drawn at the edge past it.
    for element in elements:
        document.keep_on_canvas(element)
    return elements
