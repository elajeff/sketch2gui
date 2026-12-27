from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ..models import COMPONENT_NAMES, DEFAULT_PLACEHOLDER, DesignDocument, Stroke, UIElement, clamp
from .painting import paint_chart, paint_tick

DRAWING_FOOTER_HEIGHT = 28
DRAW_TOOL_NAMES = {
    "freehand": "Freehand",
    "select": "Select",
    **{key: COMPONENT_NAMES[key]
       for key in ("panel", "button", "text_field", "label", "table", "chart", "ellipse", "line")},
}


class DrawingCanvas(QWidget):
    stroke_added = Signal(object)
    element_added = Signal(object)
    element_selected = Signal(object)
    selection_toggled = Signal(object)
    element_geometry_changed = Signal(str, float, float, float, float)
    selection_moved = Signal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 260)
        self.setMouseTracking(True)
        # Taking focus makes a properties field report its text before the selection changes.
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.document = DesignDocument()
        self.selected_id: str | None = None
        self.selected_ids: set[str] = set()
        self.drawing_enabled = True
        self._current_points: list[tuple[float, float]] = []
        self._dragged = False
        self.active_tool = "freehand"
        self.snap_enabled = True
        self._reset_component_drag()
        self._shape_start: tuple[float, float] | None = None
        self._shape_end: tuple[float, float] | None = None
        self._drag_tool: str | None = None

    def _reset_component_drag(self) -> None:
        self._component_drag_id: str | None = None
        self._component_drag_mode: str | None = None
        self._component_drag_start: tuple[float, float] | None = None
        self._component_drag_bounds: tuple[float, float, float, float] | None = None
        self._component_drag_current: tuple[float, float, float, float] | None = None
        self._component_dragged = False

    def set_tool(self, tool: str) -> None:
        if tool not in DRAW_TOOL_NAMES:
            raise ValueError(f"Unsupported drawing tool: {tool}")
        self.active_tool = tool
        self._current_points = []
        self._shape_start = None
        self._shape_end = None
        self._drag_tool = None
        self.update()

    def set_selected_many(self, element_ids, primary: str | None = None) -> None:
        self.selected_ids = set(element_ids or ())
        self.selected_id = primary if primary in self.selected_ids else next(iter(self.selected_ids), None)
        self.update()

    def _snap_value(self, value: float) -> float:
        return round(value / 10.0) * 10.0 if self.snap_enabled else value

    def _widget_to_document(self, pos, *, clamp: bool = False) -> tuple[float, float]:
        scale, offset_x, offset_y = self._canvas_transform()
        x = (float(pos.x()) - offset_x) / max(scale, 1e-9)
        y = (float(pos.y()) - offset_y) / max(scale, 1e-9)
        if clamp:
            x = min(float(self.document.width), max(0.0, x))
            y = min(float(self.document.height), max(0.0, y))
        return x, y

    def set_document(self, document: DesignDocument) -> None:
        self.document = document
        self.update()

    def _drawing_height(self) -> int:
        """Height of the drawable region, leaving the instruction footer clear."""
        return max(1, self.height() - DRAWING_FOOTER_HEIGHT)

    def _canvas_transform(self) -> tuple[float, float, float]:
        """Fit the page in the drawable area with one scale, as the preview does, and center it."""
        scale = min(
            self.width() / max(self.document.width, 1),
            self._drawing_height() / max(self.document.height, 1),
        )
        offset_x = (self.width() - self.document.width * scale) / 2
        offset_y = (self._drawing_height() - self.document.height * scale) / 2
        return scale, offset_x, offset_y

    def _element_at(self, point: tuple[float, float]) -> UIElement | None:
        """Return the topmost component containing a document-space point."""
        x, y = point
        return next(
            (element for element in reversed(self.document.ordered_elements())
             if element.x <= x <= element.x + element.width
             and element.y <= y <= element.y + element.height),
            None,
        )

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or not self.drawing_enabled:
            return super().mousePressEvent(event)
        pos = event.position()
        if pos.y() >= self._drawing_height():
            self.element_selected.emit(None)
            return super().mousePressEvent(event)
        point = self._widget_to_document(pos)
        if not (0 <= point[0] <= self.document.width and 0 <= point[1] < self.document.height):
            self.element_selected.emit(None)
            self._current_points = []
            self.update()
            return super().mousePressEvent(event)

        if self.active_tool == "select":
            hit = self._element_at(point)
            if hit is None:
                # Rounding can put a click just outside a corner, so handles accept nearby points.
                resize_handle_tolerance = 12.0
                for element in reversed(self.document.ordered_elements()):
                    corners = (
                        (element.x, element.y),
                        (element.x + element.width, element.y),
                        (element.x, element.y + element.height),
                        (element.x + element.width, element.y + element.height),
                    )
                    if any(
                        math.hypot(point[0] - cx, point[1] - cy) <= resize_handle_tolerance
                        for cx, cy in corners
                    ):
                        hit = element
                        break
            modifiers = event.modifiers()
            if modifiers & Qt.KeyboardModifier.ShiftModifier:
                self.selection_toggled.emit(hit.element_id if hit else None)
                return super().mousePressEvent(event)
            # Pressing on a selected component may start a drag of the whole selection.
            if hit is None or hit.element_id not in self.selected_ids:
                self.element_selected.emit(hit.element_id if hit else None)
            self._reset_component_drag()
            if hit is not None:
                self._component_drag_id = hit.element_id
                self._component_drag_start = point
                self._component_drag_bounds = (hit.x, hit.y, hit.width, hit.height)
                self._component_drag_current = self._component_drag_bounds
                x, y, w, h = hit.x, hit.y, hit.width, hit.height
                corners = {
                    "resize-tl": (x, y), "resize-tr": (x+w, y),
                    "resize-bl": (x, y+h), "resize-br": (x+w, y+h),
                }
                close_corner = min(corners, key=lambda key: math.hypot(point[0]-corners[key][0], point[1]-corners[key][1]))
                self._component_drag_mode = close_corner if math.hypot(point[0]-corners[close_corner][0], point[1]-corners[close_corner][1]) <= 12 else "move"
            self.update()
            return super().mousePressEvent(event)

        if self.active_tool != "freehand":
            self.element_selected.emit(None)
            self._shape_start = point
            self._shape_end = point
            self._drag_tool = self.active_tool
            self.update()
            return

        selected_element = self._element_at(point)
        self.element_selected.emit(selected_element.element_id if selected_element else None)
        self._current_points = [point]
        self._dragged = False
        self.update()

    def _update_component_drag(self, point: tuple[float, float]) -> None:
        """Apply a drag position once, including the final mouse-release position."""
        sx, sy = self._component_drag_start
        x, y, w, h = self._component_drag_bounds
        dx, dy = point[0] - sx, point[1] - sy
        mode = self._component_drag_mode
        if mode == "move":
            bounds = (x + dx, y + dy, w, h)
        else:
            left, top, right, bottom = x, y, x + w, y + h
            resize_left = mode in ("resize-tl", "resize-bl")
            resize_right = mode in ("resize-tr", "resize-br")
            resize_top = mode in ("resize-tl", "resize-tr")
            resize_bottom = mode in ("resize-bl", "resize-br")
            if resize_left:
                left = min(x + dx, right - 8)
            if resize_right:
                right = max(x + w + dx, left + 8)
            if resize_top:
                top = min(y + dy, bottom - 8)
            if resize_bottom:
                bottom = max(y + h + dy, top + 8)
            bounds = (left, top, right - left, bottom - top)
        self._component_drag_current = bounds
        self._component_dragged = self._component_dragged or math.hypot(dx, dy) >= 2
        self.update()

    def mouseMoveEvent(self, event):
        interaction_active = (
            self._component_drag_id is not None
            or (self._shape_start is not None and self._drag_tool is not None)
            or bool(self._current_points)
        )
        if self.drawing_enabled and interaction_active:
            pos = event.position()
            point = self._widget_to_document(pos, clamp=True)
            if self._component_drag_id:
                self._update_component_drag(point)
                return super().mouseMoveEvent(event)
            if self._shape_start is not None and self._drag_tool:
                self._shape_end = point
                self.update()
                return super().mouseMoveEvent(event)
            if self._current_points:
                if abs(point[0] - self._current_points[-1][0]) + abs(point[1] - self._current_points[-1][1]) >= 1.5:
                    self._current_points.append(point)
                    start_x, start_y = self._current_points[0]
                    self._dragged = self._dragged or math.hypot(point[0] - start_x, point[1] - start_y) >= 4.0
                    self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            # Mouse release can be the only event carrying the final drag position.
            release_point = self._widget_to_document(event.position(), clamp=True)
            if self._component_drag_id:
                self._finish_drag(release_point)
            elif self._shape_start is not None and self._drag_tool:
                self._finish_shape(release_point)
            elif self._current_points:
                self._finish_stroke(release_point, event.position().y() < self._drawing_height())
            self.update()
        super().mouseReleaseEvent(event)

    def _finish_drag(self, release_point: tuple[float, float]) -> None:
        if self.drawing_enabled:
            self._update_component_drag(release_point)
        element_id = self._component_drag_id
        start_x, start_y = self._component_drag_bounds[:2]
        bounds = self._component_drag_current
        moved = self._component_dragged
        mode = self._component_drag_mode
        self._reset_component_drag()
        if not moved:
            self.element_selected.emit(element_id)
        elif mode == "move":
            self.selection_moved.emit(self._snap_value(bounds[0]) - start_x, self._snap_value(bounds[1]) - start_y)
        else:
            x, y, width, height = bounds
            if self.snap_enabled:
                # Snap the dragged corner and leave the opposite one where it is.
                right, bottom = x + width, y + height
                if mode in ("resize-tl", "resize-bl"):
                    x = self._snap_value(x)
                else:
                    right = self._snap_value(right)
                if mode in ("resize-tl", "resize-tr"):
                    y = self._snap_value(y)
                else:
                    bottom = self._snap_value(bottom)
                width, height = max(8.0, right - x), max(8.0, bottom - y)
            x = clamp(x, 0.0, max(0.0, self.document.width-width))
            y = clamp(y, 0.0, max(0.0, self.document.height-height))
            width = min(width, float(self.document.width)-x)
            height = min(height, float(self.document.height)-y)
            self.element_geometry_changed.emit(element_id, x, y, width, height)

    def _finish_shape(self, release_point: tuple[float, float]) -> None:
        if self.drawing_enabled:
            self._shape_end = release_point
        start = self._shape_start
        end = self._shape_end or start
        tool = self._drag_tool
        self._shape_start = None
        self._shape_end = None
        self._drag_tool = None
        if self.snap_enabled:
            start = (self._snap_value(start[0]), self._snap_value(start[1]))
            end = (self._snap_value(end[0]), self._snap_value(end[1]))
        x, y = min(start[0], end[0]), min(start[1], end[1])
        width, height = abs(end[0] - start[0]), abs(end[1] - start[1])
        if tool == "line":
            dx, dy = end[0] - start[0], end[1] - start[1]
            if math.hypot(dx, dy) >= 18:
                if abs(dx) >= abs(dy):
                    line_x, line_y = min(start[0], end[0]), (start[1] + end[1]) / 2
                    line_width, line_height = max(8.0, abs(dx)), 8.0
                else:
                    line_x, line_y = (start[0] + end[0]) / 2, min(start[1], end[1])
                    line_width, line_height = 8.0, max(8.0, abs(dy))
                self.element_added.emit(UIElement(
                    "line", line_x, line_y, line_width, line_height,
                    confidence=1.0, confirmed=True,
                ))
            return

        min_width, min_height = (50, 40) if tool in ("table", "chart") else (18, 16)
        if width >= min_width and height >= min_height:
            defaults = {
                "button": {"text": "Button"},
                "text_field": {"placeholder": DEFAULT_PLACEHOLDER["text_field"]},
                "label": {"text": "Label"},
            }
            element = UIElement(
                tool, x, y, width, height,
                text=defaults.get(tool, {}).get("text", ""),
                placeholder=defaults.get(tool, {}).get("placeholder", ""),
                confidence=1.0, confirmed=True,
            )
            self.element_added.emit(element)

    def _finish_stroke(self, release_point: tuple[float, float], on_drawing_area: bool) -> None:
        # Qt may deliver a release at a new position without an intermediate move event.
        if self.active_tool == "freehand" and on_drawing_area:
            last_x, last_y = self._current_points[-1]
            if math.hypot(release_point[0] - last_x, release_point[1] - last_y) >= 1.0:
                self._current_points.append(release_point)

            # Do not rely on mouseMoveEvent to recognise a drag.
            start_x, start_y = self._current_points[0]
            self._dragged = self._dragged or (
                math.hypot(release_point[0] - start_x, release_point[1] - start_y) >= 4.0
            )
        if len(self._current_points) >= 2 and self._dragged:
            self.stroke_added.emit(Stroke(points=list(self._current_points)))
        self._current_points = []

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#F7F8FA"))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale, offset_x, offset_y = self._canvas_transform()
        painter.save()
        painter.translate(offset_x, offset_y)
        painter.scale(scale, scale)
        painter.setClipRect(0, 0, self.document.width, self.document.height)
        self._paint_page(painter)
        self._paint_strokes(painter)
        self._paint_new_shape(painter)
        # Recognized components are already visible as ink.
        for element in self.document.ordered_elements():
            if not element.source_stroke_ids:
                self._paint_component(painter, element)
        self._paint_drag_outline(painter)
        self._paint_marks(painter)
        painter.restore()
        self._paint_footer(painter)

    def _paint_page(self, painter: QPainter) -> None:
        painter.fillRect(0, 0, self.document.width, self.document.height, QColor("#FFFFFF"))
        grid_pen = QPen(QColor("#EEF1F5"), 1)
        painter.setPen(grid_pen)
        for x in range(0, self.document.width, 25):
            painter.drawLine(x, 0, x, self.document.height)
        for y in range(0, self.document.height, 25):
            painter.drawLine(0, y, self.document.width, y)

    def _paint_strokes(self, painter: QPainter) -> None:
        pen = QPen(QColor("#202938"), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        for stroke in self.document.strokes:
            if not stroke.points:
                continue
            path = QPainterPath(QPointF(*stroke.points[0]))
            for point in stroke.points[1:]:
                path.lineTo(QPointF(*point))
            pen.setWidthF(stroke.width)
            painter.setPen(pen)
            painter.drawPath(path)
        if self._current_points:
            path = QPainterPath(QPointF(*self._current_points[0]))
            for point in self._current_points[1:]:
                path.lineTo(QPointF(*point))
            painter.setPen(QPen(QColor("#2563EB"), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPath(path)

    def _paint_new_shape(self, painter: QPainter) -> None:
        """Outline the shape being dragged out with a component tool."""
        if self._shape_start is not None and self._shape_end is not None:
            x1, y1 = self._shape_start
            x2, y2 = self._shape_end
            painter.setPen(QPen(QColor("#2563EB"), 2, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if self._drag_tool == "line":
                if abs(x2 - x1) >= abs(y2 - y1):
                    middle_y = (y1 + y2) / 2
                    painter.drawLine(int(min(x1, x2)), int(middle_y), int(max(x1, x2)), int(middle_y))
                else:
                    middle_x = (x1 + x2) / 2
                    painter.drawLine(int(middle_x), int(min(y1, y2)), int(middle_x), int(max(y1, y2)))
            else:
                painter.drawRect(int(min(x1, x2)), int(min(y1, y2)), int(abs(x2-x1)), int(abs(y2-y1)))

    def _paint_component(self, painter: QPainter, element: UIElement) -> None:
        x, y, w, h = element.x, element.y, element.width, element.height
        painter.setPen(QPen(QColor("#2563EB" if element.element_id == self.selected_id else "#5B6473"), 2 if element.element_id == self.selected_id else 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if element.element_type == "ellipse":
            painter.drawEllipse(int(x), int(y), int(w), int(h))
        elif element.element_type == "chart":
            painter.drawRect(int(x), int(y), int(w), int(h))
            paint_chart(painter, QRectF(x, y, w, h), element.chart_values)
        elif element.element_type == "table":
            painter.drawRect(int(x), int(y), int(w), int(h))
            for col in range(1, element.table_columns):
                painter.drawLine(int(x+w*col/element.table_columns), int(y), int(x+w*col/element.table_columns), int(y+h))
            for row in range(1, element.table_rows):
                painter.drawLine(int(x), int(y+h*row/element.table_rows), int(x+w), int(y+h*row/element.table_rows))
        elif element.element_type == "button":
            painter.drawRoundedRect(int(x), int(y), int(w), int(h), 5, 5)
            painter.drawText(int(x), int(y), int(w), int(h), Qt.AlignmentFlag.AlignCenter, element.text or "Button")
        elif element.element_type in ("text_field", "search_field", "dropdown"):
            painter.drawRoundedRect(int(x), int(y), int(w), int(h), 4, 4)
            if element.element_type == "dropdown":
                shown = element.dropdown_items[0]
            else:
                text = "●" * len(element.text) if element.is_password else element.text
                shown = text or element.placeholder or DEFAULT_PLACEHOLDER[element.element_type]
            painter.drawText(int(x+8), int(y), max(0, int(w-16)), int(h), Qt.AlignmentFlag.AlignVCenter, shown)
            if element.element_type == "dropdown":
                painter.drawText(int(x+w-22), int(y), 18, int(h), Qt.AlignmentFlag.AlignVCenter, "▾")
        elif element.element_type in ("checkbox", "radio_button"):
            size = max(8, min(18, int(w), int(h)))
            yy = int(y + (h - size) / 2)
            if element.element_type == "checkbox":
                painter.drawRect(int(x), yy, size, size)
            else:
                painter.drawEllipse(int(x), yy, size, size)
            painter.drawText(int(x+size+6), int(y), max(0, int(w-size-6)), int(h),
                             Qt.AlignmentFlag.AlignVCenter, element.text or "Option")
            if element.element_type == "checkbox" and element.checked:
                paint_tick(painter, QRectF(x, yy, size, size))
        elif element.element_type == "panel":
            painter.drawRect(int(x), int(y), int(w), int(h))
        elif element.element_type == "label":
            painter.setPen(QColor("#202938"))
            painter.drawText(int(x), int(y), int(w), int(h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, element.text or "Label")
        elif element.element_type == "line":
            if h > w:
                painter.drawLine(int(x+w/2), int(y), int(x+w/2), int(y+h))
            else:
                painter.drawLine(int(x), int(y+h/2), int(x+w), int(y+h/2))

    def _paint_drag_outline(self, painter: QPainter) -> None:
        """Outline where the components being moved or resized will go."""
        if self._component_drag_current is not None:
            x, y, width, height = self._component_drag_current
            painter.setPen(QPen(QColor("#2563EB"), 2, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if self._component_drag_mode == "move":
                dx, dy = x - self._component_drag_bounds[0], y - self._component_drag_bounds[1]
                for element in self.document.with_contents(self.selected_ids):
                    painter.drawRect(int(element.x + dx), int(element.y + dy), int(element.width), int(element.height))
            else:
                painter.drawRect(int(x), int(y), int(width), int(height))

    def _paint_marks(self, painter: QPainter) -> None:
        """Draw the selection outline, resize handles and the dot on components to review."""
        for element in self.document.elements:
            if element.element_id == self.selected_id or element.element_id in self.selected_ids:
                painter.setPen(QPen(QColor("#2563EB"), 2, Qt.PenStyle.DashLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(int(element.x), int(element.y), int(element.width), int(element.height), 4, 4)
                if self.active_tool == "select":
                    painter.setPen(QPen(QColor("#2563EB"), 1))
                    painter.setBrush(QColor("white"))
                    for hx, hy in ((element.x, element.y), (element.x+element.width, element.y),
                                   (element.x, element.y+element.height), (element.x+element.width, element.y+element.height)):
                        painter.drawRect(int(hx)-4, int(hy)-4, 8, 8)
            if element.needs_review:
                painter.setPen(QPen(Qt.PenStyle.NoPen))
                painter.setBrush(QColor("#D99A31"))
                painter.drawEllipse(QPointF(element.x + element.width - 8, element.y + 8), 4, 4)

    def _paint_footer(self, painter: QPainter) -> None:
        footer_top = self._drawing_height()
        painter.fillRect(0, footer_top, self.width(), self.height() - footer_top, QColor("#FFFFFF"))
        painter.setPen(QPen(QColor("#E5E7EB"), 1))
        painter.drawLine(0, footer_top, self.width(), footer_top)
        painter.setPen(QColor("#687386"))
        painter.setFont(QFont("Segoe UI", 9))
        hints = {
            "freehand": "Freehand: draw anything · strokes also appear in the preview",
            "select": "Drag to move, drag a corner to resize · Shift+click selects more",
            "panel": "Drag to place a box",
            "button": "Drag to place a button",
            "text_field": "Drag to place a text field",
            "label": "Drag to place a label",
            "table": "Drag to place a table",
            "chart": "Drag to place a chart",
            "ellipse": "Drag to place an ellipse",
            "line": "Drag to place a horizontal or vertical line",
        }
        painter.drawText(10, self.height() - 10, hints[self.active_tool])
