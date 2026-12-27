"""Recognize components from freehand strokes with geometry rules."""
from __future__ import annotations

import math
import re
from bisect import bisect
from collections.abc import Callable, Sequence
from typing import Any, NamedTuple

from .models import DEFAULT_PLACEHOLDER, DesignDocument, Stroke, UIElement
from .sample_images import draw_ink, ink_bounds

OCRCallable = Callable[[Any], Any]


class Side(NamedTuple):
    """One straight part of a drawing, from left to right or top to bottom."""
    stroke_ids: frozenset[str]
    start: tuple[float, float]
    end: tuple[float, float]

    @property
    def length(self) -> float:
        return _distance(self.start, self.end)


# Shorter straight parts belong to letters.
MIN_SIDE = 12
# How far apart two sides may end at a corner, as a share of the shorter side.
MAX_CORNER_GAP = 0.25
# Pairing every line with every other line becomes expensive on dense sketches.
MAX_LINE_STROKES = 120
# Share of the box a table line has to cross. Tall letters cover less.
MIN_RULE_SPAN = 0.65
# Height of a checkbox compared with its label. Larger squares are containers.
MAX_CHECKBOX_SCALE = 1.7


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
    return diagonal >= 12 and _distance(stroke.points[0], stroke.points[-1]) <= diagonal * 0.25


def _line_straightness(stroke: Stroke) -> float:
    if len(stroke.points) < 2:
        return 0.0
    direct = _distance(stroke.points[0], stroke.points[-1])
    travel = sum(_distance(a, b) for a, b in zip(stroke.points, stroke.points[1:]))
    return direct / max(travel, 1e-6)


def _corner_gaps(stroke: Stroke) -> list[float]:
    """Distance from each bounding box corner to the stroke, in half widths and heights."""
    x1, y1, x2, y2 = stroke_bounds(stroke)
    rx, ry = (x2 - x1) / 2, (y2 - y1) / 2
    return [
        min(math.hypot((x - corner_x) / rx, (y - corner_y) / ry) for x, y in stroke.points)
        for corner_x in (x1, x2) for corner_y in (y1, y2)
    ]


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
        # The gap is about 0.41 for an ellipse and close to 0 for a box, even a shaky one.
        corner_gap = sum(_corner_gaps(stroke)) / 4
        if corner_gap >= 0.35:
            return "ellipse", 0.85
        return "rectangle", 0.88 if corner_gap < 0.20 else 0.70
    if _line_straightness(stroke) >= 0.88 and max(width, height) >= 24:
        return "line", min(0.97, 0.70 + _line_straightness(stroke) * 0.28)
    return None


def _contains(bounds: tuple[float, float, float, float], inner: tuple[float, float, float, float], margin: float = 1) -> bool:
    x1, y1, x2, y2 = bounds
    a, b, c, d = inner
    return a >= x1 + margin and b >= y1 + margin and c <= x2 - margin and d <= y2 - margin


def _area(bounds: tuple[float, float, float, float]) -> float:
    return (bounds[2] - bounds[0]) * (bounds[3] - bounds[1])


def _is_letter(bounds: tuple[float, float, float, float], strokes: list[Stroke]) -> bool:
    """Tell a closed letter such as D or O from a drawn box or circle by how it sits in its line of writing."""
    x1, y1, x2, y2 = bounds
    height = y2 - y1
    if x2 - x1 > height * 1.5:
        return False
    spans: list[list[float]] = []
    writing_height = 0.0
    for a, b, c, d in sorted(stroke_bounds(other) for other in strokes if len(other.points) >= 2):
        on_this_line = d - b <= height * 3.5 and (y1 <= (b + d) / 2 <= y2 or b <= (y1 + y2) / 2 <= d)
        if not on_this_line or _contains(bounds, (a, b, c, d), margin=0) or _contains((a, b, c, d), bounds, margin=0):
            continue
        if a < x1:
            # Circles are drawn before their label, so with writing just left of it this is a letter.
            if x1 - c <= (d - b) * 0.8:
                return True
            continue
        writing_height = max(writing_height, d - b)
        # Strokes of one letter, such as the stem and arms of a K, almost touch.
        if spans and a <= spans[-1][1] + writing_height * 0.08:
            spans[-1][1] = max(spans[-1][1], c)
        else:
            spans.append([a, c])
    if not spans:
        return False
    # Compare the space after it with the space between the letters that follow.
    gaps = sorted(right[0] - left[1] for left, right in zip(spans, spans[1:]))
    usual_gap = gaps[len(gaps) // 2] if gaps else writing_height * 0.3
    return spans[0][0] - x2 <= usual_gap + writing_height * 0.12


def _is_inside(bounds: tuple[float, float, float, float], stroke: Stroke) -> bool:
    """Ink often touches or crosses the outline, so most of it has to be inside, not all."""
    x1, y1, x2, y2 = bounds
    a, b, c, d = stroke_bounds(stroke)
    if c < x1 or a > x2 or d < y1 or b > y2:
        return False
    inside = sum(x1 <= x <= x2 and y1 <= y <= y2 for x, y in stroke.points)
    return inside >= len(stroke.points) * 0.6


def _horizontal_rule(stroke: Stroke, bounds: tuple[float, float, float, float]) -> bool:
    """Return whether a stroke looks like a table line. It may stop short of the outline or cross it."""
    x1, y1, x2, y2 = stroke_bounds(stroke)
    outer_w, outer_h = bounds[2] - bounds[0], bounds[3] - bounds[1]
    return (min(x2, bounds[2]) - max(x1, bounds[0]) >= outer_w * MIN_RULE_SPAN
            and y2 - y1 <= max(6, outer_h * 0.09, (x2 - x1) * 0.05) and y1 > bounds[1] and y2 < bounds[3])


def _vertical_rule(stroke: Stroke, bounds: tuple[float, float, float, float]) -> bool:
    x1, y1, x2, y2 = stroke_bounds(stroke)
    outer_w, outer_h = bounds[2] - bounds[0], bounds[3] - bounds[1]
    return (min(y2, bounds[3]) - max(y1, bounds[1]) >= outer_h * MIN_RULE_SPAN
            and x2 - x1 <= max(6, outer_w * 0.09, (y2 - y1) * 0.05) and x1 > bounds[0] and x2 < bounds[2])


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


def _table_lines(positions: list[float], size: float) -> list[float]:
    """Return where the lines of a table are, taking one that was traced twice as one."""
    positions = sorted(positions)
    return positions[:1] + [b for a, b in zip(positions, positions[1:]) if b - a > max(6.0, size * 0.035)]


def _interior_image(strokes: list[Stroke], bounds: tuple[float, float, float, float]):
    """Render the writing inside a box for line OCR, or None for the rules of a table."""
    # Table rules are not text; don't send them to OCR.
    if sum(_horizontal_rule(s, bounds) for s in strokes) >= 2:
        return None
    return _render_strokes(strokes)


def _smooth(stroke: Stroke, radius: float) -> Stroke:
    """Average the stroke over a short distance, because a mouse draws in small steps that OCR misreads."""
    step = radius / 5
    points = [stroke.points[0]]
    travelled = 0.0
    for start, end in zip(stroke.points, stroke.points[1:]):
        length = _distance(start, end)
        while len(points) * step <= travelled + length:
            share = (len(points) * step - travelled) / length
            points.append((start[0] + (end[0] - start[0]) * share, start[1] + (end[1] - start[1]) * share))
        travelled += length
    points.append(stroke.points[-1])
    smoothed = []
    for index in range(len(points)):
        # Fewer neighbours near the ends, so the stroke keeps its length.
        reach = min(5, index, len(points) - 1 - index)
        near = points[index - reach:index + reach + 1]
        smoothed.append((sum(x for x, _ in near) / len(near), sum(y for _, y in near) / len(near)))
    return Stroke(smoothed)


def _render_strokes(strokes: list[Stroke]):
    """Render a group of freehand strokes as a padded image for line OCR."""
    bounds = ink_bounds(strokes)
    if bounds is None:
        return None
    left, top, right, bottom = bounds
    if max(right - left, bottom - top) < 5:
        return None
    pad = 10
    scale = min(3.0, 1380 / (right - left + 2 * pad), 300 / (bottom - top + 2 * pad))
    width = max(32, int((right - left + 2 * pad) * scale))
    height = max(28, int((bottom - top + 2 * pad) * scale))
    # The OCR model shrinks the image to a fixed height, and thin lines fade out.
    line_width = max(2, round((bottom - top) * scale * 0.05))
    # At least half a pixel: level ink has next to no height, and tiny steps take forever.
    radius = max((bottom - top) * 0.05, 0.5 / scale)
    return draw_ink(
        [_smooth(stroke, radius) for stroke in strokes], size=(width, height), origin=(left, top), scale=scale, padding=pad, line_width=line_width,
    )


def _cluster_text_strokes(
    strokes: list[Stroke], excluded_ids: set[str], shapes: Sequence[tuple[float, float, float, float]] = (),
) -> list[list[Stroke]]:
    """Group nearby non-container strokes into rough handwritten text lines.

    A shape between two words, such as the next checkbox in a row, keeps them apart.
    """
    candidates = [s for s in strokes if s.stroke_id not in excluded_ids and len(s.points) >= 2]
    # A tall straight line is a divider, not a letter.
    candidates = [s for s in candidates
                  if _axis_line_kind(s) != "vertical" or stroke_bounds(s)[3] - stroke_bounds(s)[1] <= 100]
    candidates.sort(key=lambda s: stroke_bounds(s)[0])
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

            # The dot of an i can sit slightly above the rest of the word.
            slack = group_height * 0.15
            same_line = (
                (center_delta <= max(14.0, line_height * 0.9)
                 or gy1 - slack <= stroke_center_y <= gy2 + slack or y1 <= group_center_y <= y2)
                and vertical_gap <= max(6.0, line_height * 0.35)
                and horizontal_gap <= max(30.0, line_height * 3.0)
            )
            if not same_line or any(
                    gx1 < left and right < x2 and gx2 <= (left + right) / 2 <= x1 and top <= stroke_center_y <= bottom
                    for left, top, right, bottom in shapes):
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
            # The arms of an E can start their own groups before the stem connects them.
            for i in range(len(groups) - 1, -1, -1):
                gx1, gy1, gx2, gy2 = group_bounds[i]
                if i != matched and b[0] <= (gx1 + gx2) / 2 <= b[2] and b[1] <= (gy1 + gy2) / 2 <= b[3]:
                    b[0], b[1], b[2], b[3] = min(b[0], gx1), min(b[1], gy1), max(b[2], gx2), max(b[3], gy2)
                    groups[matched].extend(groups[i])
                    groups[i] = []
            group_bounds = [bounds for bounds, group in zip(group_bounds, groups) if group]
            groups = [group for group in groups if group]

    # A single stroke is more likely a line than a word.
    return [group for group in groups if len(group) >= 2]


def _straight_parts(points: Sequence[tuple[float, float]], tolerance: float) -> list[tuple[float, float]]:
    """Reduce a stroke to its corners and ends (Ramer-Douglas-Peucker)."""
    (x1, y1), (x2, y2) = points[0], points[-1]
    length = math.hypot(x2 - x1, y2 - y1)
    if length < 1:
        distances = [math.hypot(x - x1, y - y1) for x, y in points]
    else:
        distances = [abs((x2 - x1) * (y1 - y) - (x1 - x) * (y2 - y1)) / length for x, y in points]
    split = max(range(len(points)), key=distances.__getitem__)
    if distances[split] <= tolerance:
        return [points[0], points[-1]]
    return _straight_parts(points[:split + 1], tolerance)[:-1] + _straight_parts(points[split:], tolerance)


def _find_sides(strokes: list[Stroke]) -> tuple[list[Side], list[Side]]:
    """Return the horizontal and vertical straight parts of all strokes, however many each stroke has."""
    horizontal: list[Side] = []
    vertical: list[Side] = []
    for stroke in strokes:
        if len(stroke.points) < 2:
            continue
        x1, y1, x2, y2 = stroke_bounds(stroke)
        corners = _straight_parts(stroke.points, max(3.0, min(x2 - x1, y2 - y1) * 0.12))
        runs: list[tuple[bool | None, tuple[float, float], tuple[float, float]]] = []
        for start, end in zip(corners, corners[1:]):
            dx, dy = abs(end[0] - start[0]), abs(end[1] - start[1])
            across = True if dy <= dx * 0.4 else False if dx <= dy * 0.4 else None
            if runs and runs[-1][0] == across:
                start = runs.pop()[1]
            runs.append((across, start, end))
        for across, start, end in runs:
            if across is not None and _distance(start, end) >= MIN_SIDE:
                axis = 0 if across else 1
                first, last = sorted((start, end), key=lambda point: point[axis])
                (horizontal if across else vertical).append(Side(frozenset([stroke.stroke_id]), first, last))
    for sides, axis in ((horizontal, 0), (vertical, 1)):
        # A side can be drawn in two pieces.
        sides.extend([
            Side(a.stroke_ids | b.stroke_ids, a.start, b.end) for a in sides for b in sides
            if a.start[axis] < b.start[axis] and a.end[axis] < b.end[axis]
            and _distance(a.end, b.start) <= min(a.length, b.length) * 0.2
        ])
    return horizontal, vertical


def _find_boxes(strokes: list[Stroke]) -> list[tuple[list[str], float, tuple[float, float, float, float]]]:
    """Find four sides whose corners roughly meet, as (stroke ids, confidence, bounds)."""
    horizontal, vertical = _find_sides(strokes)
    lengths = {s.stroke_id: sum(_distance(a, b) for a, b in zip(s.points, s.points[1:])) for s in strokes}
    candidates = []
    for top in horizontal:
        for left in vertical:
            if not _corner_meets(top.start, left.start, top, left):
                continue
            for right in vertical:
                if right is left or not _corner_meets(top.end, right.start, top, right):
                    continue
                for bottom in horizontal:
                    if (bottom is top or not _corner_meets(bottom.start, left.end, bottom, left)
                            or not _corner_meets(bottom.end, right.end, bottom, right)):
                        continue
                    sides = (top, bottom, left, right)
                    ids = frozenset().union(*(side.stroke_ids for side in sides))
                    # Letters have strokes that go elsewhere too.
                    if sum(side.length for side in sides) < sum(lengths[i] for i in ids) * 0.8:
                        continue
                    x1, x2 = (left.start[0] + left.end[0]) / 2, (right.start[0] + right.end[0]) / 2
                    y1, y2 = (top.start[1] + top.end[1]) / 2, (bottom.start[1] + bottom.end[1]) / 2
                    if not _has_arms((x1, y1, x2, y2), [s for s in strokes if s.stroke_id not in ids]):
                        candidates.append((ids, (x1, y1, x2, y2)))
    boxes: list[tuple[list[str], float, tuple[float, float, float, float]]] = []
    used: set[str] = set()
    for ids, bounds in sorted(candidates, key=lambda candidate: _area(candidate[1]), reverse=True):
        outline = [s for s in strokes if s.stroke_id in ids]
        # A stroke outlines one box, a box traced twice is still one box, and lines right across a box are table lines.
        if used.isdisjoint(ids) and not any(
                _contains(kept, bounds, margin=8) and _area(bounds) > _area(kept) * 0.7
                or all(_horizontal_rule(s, kept) or _vertical_rule(s, kept) for s in outline) for _, _, kept in boxes):
            used.update(ids)
            boxes.append(([s.stroke_id for s in outline], 0.75, bounds))
    return boxes


def _has_arms(bounds: tuple[float, float, float, float], others: list[Stroke]) -> bool:
    """An E and the stem of the next letter look like a small box, but the arms of letters start on its sides.

    A table line does too, but it reaches the other side.
    """
    x1, y1, x2, y2 = bounds
    if x2 - x1 > (y2 - y1) * 1.5:
        return False
    near = min(6.0, (x2 - x1) * 0.12)
    for other in others:
        a, b, c, d = stroke_bounds(other)
        if (d - b <= (c - a) * 0.4 and c - a >= (x2 - x1) * 0.25 and y1 - near <= b and d <= y2 + near
                and min(abs(a - x1), abs(a - x2)) <= near and not (a <= x1 + near and c >= x2 - near)):
            return True
    return False


def _corner_meets(a: tuple[float, float], b: tuple[float, float], first: Side, second: Side) -> bool:
    # Both ways separately, because a rounded corner stops short on both sides.
    return max(abs(a[0] - b[0]), abs(a[1] - b[1])) <= max(6.0, min(first.length, second.length) * MAX_CORNER_GAP)


def _run_ocr(ocr: OCRCallable, image) -> tuple[str, float | None] | None:
    result = ocr(image)
    if result is None:
        return None
    text = str(getattr(result, "text", "") or "").strip()
    return text, _normalize_ocr_confidence(getattr(result, "confidence", None))


def _read_cells(writing: list[Stroke], rows: list[float], columns: list[float],
                ocr: OCRCallable | None) -> tuple[list[list[str]], float]:
    """Read the writing between the lines of a table, and how sure the least certain cell is."""
    ink: dict[tuple[int, int], list[Stroke]] = {}
    for stroke in writing:
        x1, y1, x2, y2 = stroke_bounds(stroke)
        ink.setdefault((bisect(rows, (y1 + y2) / 2), bisect(columns, (x1 + x2) / 2)), []).append(stroke)
    cells = [[""] * (len(columns) + 1) for _ in range(len(rows) + 1)]
    confidence = 0.82
    for (row, column), strokes in ink.items():
        image = _render_strokes(strokes) if ocr else None
        text, score = (_run_ocr(ocr, image) if image is not None else None) or ("", None)
        cells[row][column] = text
        confidence = min(confidence, _limit_confidence_with_ocr(0.82, score if text else None))
    return cells, confidence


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

    # Writing on a button fills or centers in it. A hint starts at the left edge of a longer field.
    left, _, right, _ = ink_bounds(contained)
    looks_like_field = ratio >= 3.4 and left - x1 < width * 0.15 and x2 - right > width / 2
    crop = _interior_image(contained, bounds) if ocr else None
    read = _run_ocr(ocr, crop) if crop is not None else None
    if read is None:
        if looks_like_field:
            return "text_field", 0.59, ["search_field", "button"], "", None
        return "button", 0.58, ["text_field", "panel"], "", None

    text, ocr_confidence = read
    normal = " ".join(text.lower().replace("_", " ").split())
    if re.search(r"\b(search|find|filter)\b", normal) and ratio > 2.0:
        guess = "search_field", 0.90, ["text_field", "button"]
    elif re.search(r"\b(email|password|username|enter text)\b", normal) and ratio > 2.0:
        guess = "text_field", 0.86, ["search_field", "button"]
    elif text and looks_like_field:
        guess = "text_field", 0.60, ["button", "search_field"]
    elif text:
        guess = "button", 0.78, ["label", "text_field"]
    else:
        guess = "button", 0.58, ["text_field", "search_field"]
    element_type, confidence, alternatives = guess
    if text:
        confidence = _limit_confidence_with_ocr(confidence, ocr_confidence)
    return element_type, confidence, alternatives, text, ocr_confidence


def _ocr_labels(
    strokes: list[Stroke], enclosed_ids: set[str], shapes: list[tuple[float, float, float, float]], ocr: OCRCallable,
) -> list[UIElement]:
    """Read text drawn outside any enclosing control as labels."""
    labels: list[UIElement] = []
    for group in _cluster_text_strokes(strokes, enclosed_ids, shapes):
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


def _join_checkboxes(elements: list[UIElement], filled_ids: set[str]) -> list[UIElement]:
    """Turn a small square and the label to its right into one checkbox."""
    joined: set[str] = set()
    for square in elements:
        if (square.element_type not in ("panel", "button")
                or not 0.6 <= square.width / square.height <= 1.7):
            continue
        middle = square.y + square.height / 2
        right = square.x + square.width
        label = min(
            (e for e in elements if e.element_type == "label" and e.element_id not in joined
             and square.height <= e.height * MAX_CHECKBOX_SCALE
             and e.y <= middle <= e.y + e.height and square.x < e.x <= right + e.height * 2),
            key=lambda e: e.x, default=None,
        )
        if label is None:
            continue
        joined.add(label.element_id)
        top, bottom = min(square.y, label.y), max(square.y + square.height, label.y + label.height)
        square.element_type, square.text = "checkbox", label.text
        square.checked = square.element_id in filled_ids
        square.y, square.width, square.height = top, label.x + label.width - square.x, bottom - top
        square.confidence, square.ocr_confidence = label.confidence, label.ocr_confidence
        square.alternatives = []
        square.source_stroke_ids += label.source_stroke_ids
    return [element for element in elements if element.element_id not in joined]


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
        # No letter reaches all four corners of its bounds.
        if result and (result[0] == "line" or max(_corner_gaps(stroke)) < 0.25
                       or not _is_letter(stroke_bounds(stroke), strokes)):
            shape_strokes.append((stroke, result[0], result[1], stroke_bounds(stroke)))

    elements: list[UIElement] = []
    used_strokes: set[str] = set()
    filled_ids: set[str] = set()
    ellipse_ids = {stroke.stroke_id for stroke, shape, _, _ in shape_strokes if shape == "ellipse"}
    # Outlines as (stroke ids, confidence, bounds).
    boxes = []
    if sum(_axis_line_kind(stroke) is not None for stroke in strokes) <= MAX_LINE_STROKES:
        boxes = _find_boxes([stroke for stroke in strokes if stroke.stroke_id not in ellipse_ids])
    elif on_grouping_skipped is not None:
        on_grouping_skipped()
    # Three sides can pass for a closed shape, so look for whole boxes first.
    boxed_ids = {stroke_id for ids, _, _ in boxes for stroke_id in ids}
    boxes.extend(([stroke.stroke_id], confidence, bounds) for stroke, shape, confidence, bounds in shape_strokes
                 if shape == "rectangle" and stroke.stroke_id not in boxed_ids)

    outline_ids = {stroke_id for ids, _, _ in boxes for stroke_id in ids}
    for ids, shape_conf, bounds in sorted(boxes, key=lambda box: _area(box[2]), reverse=True):
        x1, y1, x2, y2 = bounds
        nested_bounds = [inner for _, _, inner in boxes
                         if inner != bounds and _contains(bounds, inner, margin=2) and _area(inner) < _area(bounds) * 0.95]
        contained = [s for s in strokes if len(s.points) >= 2
                     and s.stroke_id not in outline_ids | ellipse_ids
                     and s.stroke_id not in used_strokes
                     and _is_inside(bounds, s)
                     and not any(_is_inside(inner, s) for inner in nested_bounds)]
        rules = [s for s in contained if _horizontal_rule(s, bounds)]
        vertical_rules = [s for s in contained if _vertical_rule(s, bounds)]
        element_type, confidence, alternatives, text, ocr_confidence = _classify_rectangle(
            bounds, bool(nested_bounds), contained, rules, vertical_rules, ocr,
        )

        row_lines: list[float] = []
        column_lines: list[float] = []
        table_cells: list[list[str]] = []
        if element_type == "table":
            row_lines = _table_lines([sum(stroke_bounds(s)[1::2]) / 2 for s in rules], y2 - y1)
            column_lines = _table_lines([sum(stroke_bounds(s)[::2]) / 2 for s in vertical_rules], x2 - x1)
            # A circle in a cell is a zero or an O.
            contained += [s for s in strokes if s.stroke_id in ellipse_ids and _is_inside(bounds, s)]
            writing = [s for s in contained if s not in rules and s not in vertical_rules]
            table_cells, confidence = _read_cells(writing, row_lines, column_lines, ocr)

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
            table_rows=len(row_lines) + 1 if element_type == "table" else 3,
            table_columns=len(column_lines) + 1 if element_type == "table" else 3,
            table_cells=table_cells,
        ))
        if contained:
            left, top, right, bottom = ink_bounds(contained)
            # Ticks and crosses slant. A flat line is a side of the box that was drawn slightly inside it.
            if min(right - left, bottom - top) > max(right - left, bottom - top) * 0.35:
                filled_ids.add(elements[-1].element_id)

    if ocr:
        shapes = [bounds for _, _, bounds in boxes]
        shapes.extend(bounds for _, shape, _, bounds in shape_strokes if shape == "ellipse")
        labels = _ocr_labels(strokes, used_strokes | ellipse_ids, shapes, ocr)
        elements.extend(labels)
        used_strokes.update(stroke_id for label in labels for stroke_id in label.source_stroke_ids)
        elements = _join_checkboxes(elements, filled_ids)

    elements.extend(_loose_shapes(shape_strokes, used_strokes))
    # Strokes that no element uses stay in the document as ink.
    # Minimum sizes can push a shape drawn at the edge past it.
    for element in elements:
        document.keep_on_canvas(element)
    return elements
