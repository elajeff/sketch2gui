"""Line up components that were drawn nearly in line."""
from __future__ import annotations

from collections.abc import Callable

from .models import UIElement

# Edges closer than this were probably meant to line up.
MAX_OFFSET = 20
# Controls of one type whose sizes differ by less than this share get the same size.
MAX_SIZE_DIFFERENCE = 0.2
# A group is centered in its panel when its side margins differ by less than this share.
MAX_MARGIN_DIFFERENCE = 0.35
# Lining up two edges can bring others within reach. Real layouts settle in two or three rounds.
MAX_ROUNDS = 10
SAME_SIZE_TYPES = ("button", "text_field", "search_field", "dropdown")


class _Box:
    def __init__(self, element: UIElement) -> None:
        self.element_id, self.type = element.element_id, element.element_type
        self.x, self.y = round(element.x), round(element.y)
        self.width, self.height = round(element.width), round(element.height)
        self.children: list[_Box] = []

    @property
    def bounds(self) -> tuple[int, int, int, int]:
        return self.x, self.y, self.width, self.height

    @property
    def middle(self) -> float:
        return self.y + self.height / 2

    def move(self, dx: int, dy: int) -> None:
        self.x += dx
        self.y += dy
        for child in self.children:
            child.move(dx, dy)

    def contains(self, other: _Box) -> bool:
        return (self.x - 2 <= other.x and self.y - 2 <= other.y
                and other.x + other.width <= self.x + self.width + 2
                and other.y + other.height <= self.y + self.height + 2)

    def overlaps(self, other: _Box) -> bool:
        return (self.x < other.x + other.width and other.x < self.x + self.width
                and self.y < other.y + other.height and other.y < self.y + self.height)


def tidy(elements: list[UIElement]) -> dict[str, tuple[int, int, int, int]]:
    """Return the tidied x, y, width and height of every component by its id."""
    boxes = [_Box(element) for element in elements]
    panels = sorted((box for box in boxes if box.type == "panel"), key=lambda box: box.width * box.height)
    outermost = []
    for box in boxes:
        parent = next((panel for panel in panels if panel is not box and panel.contains(box)
                       and panel.width * panel.height > box.width * box.height), None)
        (parent.children if parent else outermost).append(box)

    for _ in range(MAX_ROUNDS):
        before = [box.bounds for box in boxes]
        _line_up(outermost)
        for panel in panels:
            _line_up(panel.children)
            _center(panel)
        if [box.bounds for box in boxes] == before:
            break
    return {box.element_id: box.bounds for box in boxes}


def _line_up(boxes: list[_Box]) -> None:
    for kind in SAME_SIZE_TYPES:
        alike = [box for box in boxes if box.type == kind]
        for group in _nearly_equal(
            alike, lambda box: box.width, lambda width: width * MAX_SIZE_DIFFERENCE, _indented,
        ):
            width = _median([box.width for box in group])
            for box in group:
                _change(box, boxes, width=width)
        for group in _nearly_equal(alike, lambda box: box.height, lambda height: height * MAX_SIZE_DIFFERENCE):
            height = _median([box.height for box in group])
            for box in group:
                _change(box, boxes, dy=round((box.height - height) / 2), height=height)
    for group in _nearly_equal(boxes, lambda box: box.x, lambda _: MAX_OFFSET, _side_by_side):
        x = _median([box.x for box in group])
        for box in group:
            _change(box, boxes, dx=x - box.x)
    for group in _nearly_equal(boxes, lambda box: box.middle, lambda _: MAX_OFFSET, _stacked):
        middle = _median([box.middle for box in group])
        for box in group:
            _change(box, boxes, dy=round(middle - box.middle))


def _change(box: _Box, boxes: list[_Box], dx: int = 0, dy: int = 0,
            width: int | None = None, height: int | None = None) -> None:
    """Move or resize a box, unless it would then cover a neighbour."""
    old_size = box.width, box.height
    touching = [other for other in boxes if other is not box and box.overlaps(other)]
    box.move(dx, dy)
    box.width, box.height = width or box.width, height or box.height
    if any(box.overlaps(other) for other in boxes if other is not box and other not in touching):
        box.move(-dx, -dy)
        box.width, box.height = old_size


def _center(panel: _Box) -> None:
    if not panel.children:
        return
    left = min(box.x for box in panel.children) - panel.x
    right = panel.x + panel.width - max(box.x + box.width for box in panel.children)
    if abs(left - right) < max(left, right) * MAX_MARGIN_DIFFERENCE:
        for box in panel.children:
            box.move(round((right - left) / 2), 0)


def _nearly_equal(
    boxes: list[_Box], value: Callable[[_Box], float], limit: Callable[[float], float],
    apart: Callable[[_Box, _Box], bool] = lambda a, b: False,
) -> list[list[_Box]]:
    """Group boxes with nearly the same value, leaving out pairs that belong apart."""
    groups: list[list[_Box]] = []
    for box in sorted(boxes, key=value):
        for group in reversed(groups):
            if value(box) - value(group[0]) <= limit(value(box)) and not any(apart(box, other) for other in group):
                group.append(box)
                break
        else:
            groups.append([box])
    return [group for group in groups if len(group) > 1]


def _side_by_side(a: _Box, b: _Box) -> bool:
    shared = min(a.y + a.height, b.y + b.height) - max(a.y, b.y)
    return shared > min(a.height, b.height) / 2


def _stacked(a: _Box, b: _Box) -> bool:
    return min(a.x + a.width, b.x + b.width) > max(a.x, b.x)


def _indented(a: _Box, b: _Box) -> bool:
    return _stacked(a, b) and abs(a.x - b.x) > MAX_OFFSET


def _median(values: list):
    return sorted(values)[len(values) // 2]
