"""Shared, serializable design model used by the canvas, preview, and code generator."""
from __future__ import annotations

import copy
import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import Any
from uuid import uuid4

# Every component type and the name shown for it.
COMPONENT_NAMES = {
    "button": "Button", "text_field": "Text field", "search_field": "Search field",
    "label": "Label", "checkbox": "Checkbox", "dropdown": "Dropdown",
    "table": "Table", "panel": "Box", "radio_button": "Radio button", "line": "Line",
    "chart": "Chart", "ellipse": "Ellipse",
}

DEFAULT_DROPDOWN_OPTIONS = ("Option 1", "Option 2")
DEFAULT_PLACEHOLDER = {"search_field": "Search...", "text_field": "Enter text..."}

MAX_PROJECT_STROKES = 2_000
MAX_PROJECT_ELEMENTS = 2_000
MAX_STROKE_POINTS = 25_000
MAX_PROJECT_POINTS = 250_000
MAX_CHART_VALUES = 100
MAX_TABLE_SIZE = 20
MAX_CELL_CHARS = 500


def new_id(prefix: str = "element") -> str:
    return f"{prefix}_{uuid4().hex[:8]}"


def _loaded_text(value: Any) -> str:
    return "" if value is None else str(value)


def clamp(value: float, low: float, high: float) -> float:
    return min(max(low, value), high)


@dataclass(frozen=True)
class Stroke:
    points: Sequence[tuple[float, float]]
    stroke_id: str = field(default_factory=lambda: new_id("stroke"))
    width: float = 3.0

    def __post_init__(self) -> None:
        try:
            width = float(self.width)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Stroke width must be a finite number") from exc
        if not math.isfinite(width):
            raise ValueError("Stroke width must be a finite number")
        object.__setattr__(self, "width", min(20.0, max(0.5, width)))

        if not isinstance(self.points, (list, tuple)):
            raise ValueError("Stroke points must be a list of coordinate pairs")
        normalized_points: list[tuple[float, float]] = []
        for point in self.points:
            if not isinstance(point, (list, tuple)) or len(point) != 2:
                raise ValueError("Invalid stroke points")
            try:
                x, y = float(point[0]), float(point[1])
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError("Stroke coordinates must be finite numbers") from exc
            if not math.isfinite(x) or not math.isfinite(y):
                raise ValueError("Stroke coordinates must be finite numbers")
            normalized_points.append((x, y))
        object.__setattr__(self, "points", tuple(normalized_points))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.stroke_id,
            "points": [[round(x, 2), round(y, 2)] for x, y in self.points],
            "width": self.width,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Stroke:
        if not isinstance(data, dict):
            raise ValueError("Each project stroke must be a JSON object")
        points = data.get("points", [])
        if not isinstance(points, list):
            raise ValueError("Invalid stroke points")
        return cls(points, str(data.get("id") or new_id("stroke")), data.get("width", 3.0))


@dataclass
class UIElement:
    element_type: str
    x: float
    y: float
    width: float
    height: float
    text: str = ""
    placeholder: str = ""
    element_id: str = field(default_factory=lambda: new_id())
    confidence: float = 1.0
    alternatives: list[str] = field(default_factory=list)
    confirmed: bool = False
    source_stroke_ids: list[str] = field(default_factory=list)
    ocr_confidence: float | None = None
    chart_values: list[float] = field(default_factory=list)
    table_rows: int = 3
    table_columns: int = 3
    table_cells: list[list[str]] = field(default_factory=list)
    checked: bool = False
    options: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.element_type not in COMPONENT_NAMES:
            raise ValueError(f"Unsupported component type: {self.element_type}")
        try:
            self.x, self.y, self.width, self.height = (
                float(value) for value in (self.x, self.y, self.width, self.height)
            )
            confidence = float(self.confidence)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Component geometry and confidence must be finite numbers") from exc
        if not all(math.isfinite(value) for value in (self.x, self.y, self.width, self.height, confidence)):
            raise ValueError("Component geometry and confidence must be finite numbers")
        self.width = max(8.0, self.width)
        self.height = max(8.0, self.height)
        self.confidence = clamp(confidence, 0.0, 1.0)
        if self.ocr_confidence is not None:
            try:
                ocr_confidence = float(self.ocr_confidence)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError("OCR confidence must be a finite number or None") from exc
            if not math.isfinite(ocr_confidence):
                raise ValueError("OCR confidence must be a finite number or None")
            self.ocr_confidence = clamp(ocr_confidence, 0.0, 1.0)
        self.chart_values = normalize_chart_values(self.chart_values)
        if self.element_type == "table":
            self.table_rows, self.table_columns, self.table_cells = resized_table(
                self.table_rows, self.table_columns, self.table_cells,
            )
        else:
            self.table_rows, self.table_columns = table_dimensions(self.table_rows, self.table_columns)
            self.table_cells = []

    @property
    def needs_review(self) -> bool:
        return not self.confirmed and self.confidence < 0.68

    @property
    def dropdown_items(self) -> list[str]:
        """The text shown until something is picked, then the choices."""
        return [self.text or "Choose...", *(self.options or DEFAULT_DROPDOWN_OPTIONS)]

    @property
    def is_password(self) -> bool:
        return self.element_type == "text_field" and "password" in self.placeholder.lower()

    def contains(self, other: UIElement) -> bool:
        return (self.x <= other.x and other.x + other.width <= self.x + self.width
                and self.y <= other.y and other.y + other.height <= self.y + self.height)

    def confirm(self) -> None:
        """Mark the component as checked by the user, so interpreting again keeps it."""
        self.confirmed = True
        self.confidence = 1.0
        self.alternatives = []

    def set_type(self, element_type: str) -> None:
        if element_type not in COMPONENT_NAMES:
            raise ValueError(f"Unsupported component type: {element_type}")
        previous_type = self.element_type
        if element_type == "table" and previous_type != "table":
            self.table_rows, self.table_columns, self.table_cells = resized_table(
                self.table_rows, self.table_columns, [],
            )
        elif previous_type == "table" and element_type != "table":
            self.table_cells = []
        self.element_type = element_type
        if element_type in DEFAULT_PLACEHOLDER and previous_type not in DEFAULT_PLACEHOLDER:
            # A label such as "Name" says what to type, so it isn't the field's content.
            self.placeholder = self.text or self.placeholder or DEFAULT_PLACEHOLDER[element_type]
            self.text = ""
        elif previous_type in DEFAULT_PLACEHOLDER and element_type not in DEFAULT_PLACEHOLDER:
            if not self.text and self.placeholder != DEFAULT_PLACEHOLDER[previous_type]:
                self.text = self.placeholder
        self.confirm()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.element_id, "type": self.element_type,
            "bounds": {"x": self.x, "y": self.y, "width": self.width, "height": self.height},
            "text": self.text, "placeholder": self.placeholder,
            "confidence": self.confidence, "alternatives": list(self.alternatives),
            "confirmed": self.confirmed,
            "source_stroke_ids": list(self.source_stroke_ids),
            "ocr_confidence": self.ocr_confidence,
            "chart_values": list(self.chart_values),
            "table_rows": self.table_rows,
            "table_columns": self.table_columns,
            "table_cells": [list(row) for row in self.table_cells],
            "checked": self.checked,
            "options": list(self.options),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UIElement:
        if not isinstance(data, dict):
            raise ValueError("Each project element must be a JSON object")
        bounds = data.get("bounds") or data
        if not isinstance(bounds, dict):
            raise ValueError("Project element bounds must be a JSON object")
        alternatives = data.get("alternatives", [])
        source_stroke_ids = data.get("source_stroke_ids", [])
        options = data.get("options", [])
        if not isinstance(source_stroke_ids, list):
            raise ValueError("Project source stroke IDs must be a JSON array")
        if not isinstance(alternatives, list):
            raise ValueError("Project element alternatives must be a JSON array")
        if not isinstance(options, list):
            raise ValueError("Project dropdown choices must be a JSON array")
        return cls(
            element_type=str(data.get("type", "panel")),
            x=float(bounds.get("x", 0)), y=float(bounds.get("y", 0)),
            width=float(bounds.get("width", 100)), height=float(bounds.get("height", 40)),
            text=_loaded_text(data.get("text")), placeholder=_loaded_text(data.get("placeholder")),
            element_id=str(data.get("id") or new_id()), confidence=float(data.get("confidence", 1.0)),
            alternatives=[str(x) for x in alternatives if x in COMPONENT_NAMES],
            confirmed=bool(data.get("confirmed", False)),
            source_stroke_ids=[str(x) for x in source_stroke_ids],
            ocr_confidence=(None if data.get("ocr_confidence") is None else float(data["ocr_confidence"])),
            chart_values=data.get("chart_values", []),
            table_rows=data.get("table_rows", 3), table_columns=data.get("table_columns", 3),
            table_cells=data.get("table_cells", []), checked=bool(data.get("checked", False)),
            options=[str(x) for x in options if x is not None],
        )


def normalize_chart_values(values: list) -> list[float]:
    if not isinstance(values, list) or len(values) > MAX_CHART_VALUES:
        raise ValueError(f"Chart values must be a list containing at most {MAX_CHART_VALUES} numbers")
    try:
        numbers = [float(value) for value in values]
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Chart values must be finite numbers") from exc
    if not all(math.isfinite(number) for number in numbers):
        raise ValueError("Chart values must be finite numbers")
    return numbers


def table_dimensions(rows: int, columns: int) -> tuple[int, int]:
    try:
        return (
            max(1, min(MAX_TABLE_SIZE, int(rows))),
            max(1, min(MAX_TABLE_SIZE, int(columns))),
        )
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"Table dimensions must be integers between 1 and {MAX_TABLE_SIZE}") from exc


def resized_table(rows: int, columns: int, cells: list[list[str]]) -> tuple[int, int, list[list[str]]]:
    rows, columns = table_dimensions(rows, columns)
    if not isinstance(cells, list):
        raise ValueError("Table cells must be a list of rows")
    grid = []
    for row_index in range(rows):
        row = cells[row_index] if row_index < len(cells) else []
        if not isinstance(row, list):
            raise ValueError("Each table row must be a list")
        grid.append([_loaded_text(row[col])[:MAX_CELL_CHARS] if col < len(row) else "" for col in range(columns)])
    return rows, columns, grid


def overlap_ratio(a: UIElement, b: UIElement) -> float:
    """Share of the smaller element's area that the two elements have in common."""
    smaller_area = min(a.width * a.height, b.width * b.height)
    if smaller_area <= 0:
        return 0.0
    intersection = (
        max(0.0, min(a.x + a.width, b.x + b.width) - max(a.x, b.x))
        * max(0.0, min(a.y + a.height, b.y + b.height) - max(a.y, b.y))
    )
    return intersection / smaller_area


def preserve_manual_edits(previous: list[UIElement], detected: list[UIElement]) -> list[UIElement]:
    """Retain manual edits while replacing only the recognition results."""
    saved = {
        frozenset(element.source_stroke_ids): element
        for element in previous
        if element.confirmed and element.source_stroke_ids
    }
    manual_elements = [
        element for element in previous
        if element.confirmed and not element.source_stroke_ids
    ]

    def overlaps_manual(candidate: UIElement, manual: UIElement) -> bool:
        smaller_area = min(manual.width * manual.height, candidate.width * candidate.height)
        larger_area = max(manual.width * manual.height, candidate.width * candidate.height)
        return (
            larger_area > 0
            and smaller_area / larger_area >= 0.50
            and overlap_ratio(candidate, manual) >= 0.72
        )

    # Edited elements are always kept, so only new detections are dropped here.
    candidates = [
        candidate for candidate in detected
        if not any(overlaps_manual(candidate, manual) for manual in manual_elements)
        # Without OCR a checkbox comes back as its square and the lines of its word.
        and not any(set(candidate.source_stroke_ids) < stroke_ids for stroke_ids in saved)
    ]
    result: list[UIElement] = []
    matched: set[frozenset[str]] = set()
    for candidate in candidates:
        source_ids = frozenset(candidate.source_stroke_ids)
        if source_ids in matched:
            continue
        key = source_ids if source_ids in saved else next(
            (
                key for key, original in saved.items()
                if key not in matched
                and key < source_ids
                and overlaps_manual(candidate, original)
            ),
            None,
        )
        if key is None:
            result.append(candidate)
        else:
            preserved = copy.deepcopy(saved[key])
            preserved.source_stroke_ids = list(dict.fromkeys(
                [*preserved.source_stroke_ids, *candidate.source_stroke_ids]
            ))
            result.append(preserved)
            matched.add(key)

    result.extend(copy.deepcopy(element) for key, element in saved.items() if key not in matched)
    result.extend(copy.deepcopy(element) for element in manual_elements)
    return result


@dataclass
class DesignDocument:
    width: int = 800
    height: int = 600
    strokes: list[Stroke] = field(default_factory=list)
    elements: list[UIElement] = field(default_factory=list)
    name: str = "Untitled sketch"

    def snapshot(self) -> DesignDocument:
        # Strokes are immutable and can be shared by the editor, worker and history.
        return replace(self, strokes=self.strokes.copy(), elements=copy.deepcopy(self.elements))

    def keep_on_canvas(self, element: UIElement) -> None:
        element.width = min(element.width, float(self.width))
        element.height = min(element.height, float(self.height))
        element.x = clamp(element.x, 0.0, self.width - element.width)
        element.y = clamp(element.y, 0.0, self.height - element.height)

    def place(self, element: UIElement, x: float, y: float, width: float, height: float) -> None:
        """Move or resize an element together with the strokes it was recognized from."""
        scale_x, scale_y = width / element.width, height / element.height
        self.strokes = [
            replace(stroke, points=[
                (x + (px - element.x) * scale_x, y + (py - element.y) * scale_y) for px, py in stroke.points
            ]) if stroke.stroke_id in element.source_stroke_ids else stroke
            for stroke in self.strokes
        ]
        element.x, element.y, element.width, element.height = x, y, width, height

    def with_contents(self, element_ids: set[str]) -> list[UIElement]:
        """Return the elements with these ids and everything inside the panels among them."""
        panels = [e for e in self.elements if e.element_id in element_ids and e.element_type == "panel"]
        return [e for e in self.elements if e.element_id in element_ids or any(panel.contains(e) for panel in panels)]

    def edited_values(self, element: UIElement, field: str, value: Any) -> dict[str, Any]:
        """Return the attributes a property edit changes, limited to what the component and canvas allow."""
        if field in ("x", "y", "width", "height"):
            requested = float(value)
            if not math.isfinite(requested):
                raise ValueError("Component geometry must be a finite number")
            box = copy.copy(element)
            self.keep_on_canvas(box)
            low, high = {
                "x": (0.0, self.width - box.width), "y": (0.0, self.height - box.height),
                "width": (8.0, self.width - box.x), "height": (8.0, self.height - box.y),
            }[field]
            return {"x": box.x, "y": box.y, "width": box.width, "height": box.height, field: clamp(requested, low, high)}
        if field in ("text", "placeholder"):
            return {field: str(value)}
        if field in ("checked", "confirmed"):
            return {field: bool(value)}
        if field == "options" and element.element_type == "dropdown":
            return {field: [str(option) for option in value]}
        if field == "chart_values" and element.element_type == "chart":
            return {field: normalize_chart_values(value)}
        if field in ("table_rows", "table_columns") and element.element_type == "table":
            size = {"table_rows": element.table_rows, "table_columns": element.table_columns, field: value}
            rows, columns, cells = resized_table(size["table_rows"], size["table_columns"], element.table_cells)
            return {"table_rows": rows, "table_columns": columns, "table_cells": cells}
        raise ValueError(f"Can't change {field} of a {element.element_type}")

    def aligned_positions(
        self, elements: list[UIElement], anchor: UIElement, mode: str,
    ) -> list[tuple[UIElement, float, float]] | None:
        """Return where the other elements go to line up with the anchor, or None if one would leave the canvas."""
        positions = []
        for element in elements:
            if element is anchor:
                continue
            x, y = {
                "left": (anchor.x, element.y),
                "center_x": (anchor.x + (anchor.width - element.width) / 2, element.y),
                "right": (anchor.x + anchor.width - element.width, element.y),
                "top": (element.x, anchor.y),
                "center_y": (element.x, anchor.y + (anchor.height - element.height) / 2),
                "bottom": (element.x, anchor.y + anchor.height - element.height),
            }[mode]
            if not (0 <= x <= self.width - element.width and 0 <= y <= self.height - element.height):
                return None
            positions.append((element, x, y))
        return positions

    def duplicates(self, elements: list[UIElement]) -> list[UIElement]:
        """Copy the elements, shifted as one block towards the side that has room."""
        dx = 20 if max(e.x + e.width for e in elements) + 20 <= self.width else -20
        dy = 20 if max(e.y + e.height for e in elements) + 20 <= self.height else -20
        copies = copy.deepcopy(elements)
        for element in copies:
            element.element_id = new_id()
            element.source_stroke_ids = []
            element.x = max(0.0, element.x + dx)
            element.y = max(0.0, element.y + dy)
            element.confirm()
        return copies

    def element(self, element_id: str | None) -> UIElement | None:
        return next((element for element in self.elements if element.element_id == element_id), None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": "sketch2gui", "version": 1, "name": self.name,
            "canvas": {"width": self.width, "height": self.height},
            "strokes": [s.to_dict() for s in self.strokes],
            "elements": [e.to_dict() for e in self.elements],
        }

    def ordered_elements(self) -> list[UIElement]:
        """Panels first, then top to bottom and left to right, so panels stay behind their contents."""
        return sorted(self.elements, key=lambda element: (element.element_type != "panel", element.y, element.x))

    def unclaimed_strokes(self) -> Iterator[Stroke]:
        claimed = {stroke_id for element in self.elements for stroke_id in element.source_stroke_ids}
        return (stroke for stroke in self.strokes if stroke.stroke_id not in claimed)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DesignDocument:
        if not isinstance(data, dict):
            raise ValueError("Project data must be a JSON object")
        if data.get("format") not in (None, "sketch2gui"):
            raise ValueError("This is not a Sketch2GUI project file")
        version = data.get("version", 1)
        if isinstance(version, bool) or version != 1:
            raise ValueError(f"Unsupported Sketch2GUI project version: {version!r}")
        canvas = data.get("canvas", {})
        if not isinstance(canvas, dict):
            raise ValueError("Project canvas must be a JSON object")
        strokes_data = data.get("strokes", [])
        elements_data = data.get("elements", [])
        if not isinstance(strokes_data, list) or not isinstance(elements_data, list):
            raise ValueError("Project strokes and elements must be JSON arrays")
        if len(strokes_data) > MAX_PROJECT_STROKES:
            raise ValueError(f"Project has more than {MAX_PROJECT_STROKES} strokes")
        if len(elements_data) > MAX_PROJECT_ELEMENTS:
            raise ValueError(f"Project has more than {MAX_PROJECT_ELEMENTS} components")
        if any(not isinstance(item, dict) for item in strokes_data + elements_data):
            raise ValueError("Each project stroke and element must be a JSON object")
        total_points = 0
        for stroke_data in strokes_data:
            points = stroke_data.get("points", [])
            if isinstance(points, list):
                if len(points) > MAX_STROKE_POINTS:
                    raise ValueError(f"A stroke has more than {MAX_STROKE_POINTS} points")
                total_points += len(points)
                if total_points > MAX_PROJECT_POINTS:
                    raise ValueError(f"Project has more than {MAX_PROJECT_POINTS} stroke points")
        try:
            width = max(200, min(3000, int(canvas.get("width", 800))))
            height = max(200, min(3000, int(canvas.get("height", 600))))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Project canvas dimensions must be integers between 200 and 3000") from exc
        # Recognition measures every stroke, which needs at least one point.
        strokes = [stroke for stroke in map(Stroke.from_dict, strokes_data) if stroke.points]
        elements = [UIElement.from_dict(element) for element in elements_data]
        if len({stroke.stroke_id for stroke in strokes}) != len(strokes):
            raise ValueError("Project contains duplicate stroke IDs")
        if len({element.element_id for element in elements}) != len(elements):
            raise ValueError("Project contains duplicate component IDs")

        document = cls(
            width=width, height=height, name=str(data.get("name") or "Untitled sketch"),
            strokes=strokes,
            elements=elements,
        )
        # A finite number can still be far outside the canvas, and Qt widgets get these bounds.
        for element in elements:
            document.keep_on_canvas(element)
        return document
