"""Readable, deterministic Python source generation from the shared model."""
from __future__ import annotations

from .models import DEFAULT_PLACEHOLDER, DesignDocument, Stroke, UIElement
from .styles import WIDGET_STYLES


def _format_stroke_assignment(strokes: list[Stroke]) -> list[str]:
    """Format non-empty stroke coordinates readably in generated Python source."""
    lines = ["        self._sketch_strokes = ["]
    for stroke in strokes:
        lines.extend(["            (", "                ["])
        for offset in range(0, len(stroke.points), 2):
            points = stroke.points[offset:offset + 2]
            rendered_points = ", ".join(
                f"({x!r}, {y!r})" for x, y in points
            )
            lines.append(f"                    {rendered_points},")
        lines.extend([
            "                ],",
            f"                {float(stroke.width)!r},",
            "            ),",
        ])
    lines.append("        ]")
    return lines


def generate_python(document: DesignDocument) -> str:
    """Generate a standalone PySide6 QWidget program using absolute coordinates."""
    element_types = {element.element_type for element in document.elements}
    visible_strokes = list(document.unclaimed_strokes())
    has_strokes = bool(visible_strokes)
    has_chart = "chart" in element_types
    has_ellipse = "ellipse" in element_types

    imports = ["import sys"]
    core_names = (["QPointF"] if has_strokes else []) + ["Qt"]
    imports.append(f"from PySide6.QtCore import {', '.join(core_names)}")
    gui_names = ["QColor", "QPainter"]
    if has_strokes:
        gui_names.extend(("QPainterPath", "QPen"))
    elif has_chart or has_ellipse:
        gui_names.append("QPen")
    imports.append(f"from PySide6.QtGui import {', '.join(gui_names)}")

    widget_imports = ["QApplication", "QWidget"]
    for element_type, names in (
        ("button", ("QPushButton",)),
        ("text_field", ("QLineEdit",)),
        ("search_field", ("QLineEdit",)),
        ("label", ("QLabel",)),
        ("checkbox", ("QCheckBox",)),
        ("dropdown", ("QComboBox",)),
        ("table", ("QTableWidget", "QTableWidgetItem", "QHeaderView")),
        ("panel", ("QFrame",)),
        ("line", ("QFrame",)),
        ("radio_button", ("QRadioButton", "QButtonGroup")),
    ):
        if element_type in element_types:
            for name in names:
                if name not in widget_imports:
                    widget_imports.append(name)
    imports.extend(["from PySide6.QtWidgets import (", *(f"    {name}," for name in widget_imports), ")"])
    imports.append("")
    imports.extend(f'{element_type.upper()}_STYLE = """{style}"""' for element_type, style in WIDGET_STYLES.items()
                   if element_type in element_types)
    imports.extend(("", ""))

    helper_classes: list[str] = []
    if has_chart:
        helper_classes.extend([
            "class ChartWidget(QWidget):",
            "    def __init__(self, values, parent=None):",
            "        super().__init__(parent)",
            "        self.values = list(values)",
            "",
            "    def paintEvent(self, event):",
            "        painter = QPainter(self)",
            "        painter.setRenderHint(QPainter.RenderHint.Antialiasing)",
            "        painter.fillRect(self.rect(), QColor('white'))",
            "        left, right = 8, max(9, self.width() - 8)",
            "        top, bottom = 8, max(9, self.height() - 8)",
            "        painter.setPen(QPen(QColor('#E2E8F0'), 1))",
            "        for level in (1, 2, 3):",
            "            y = top + (bottom - top) * level / 4",
            "            painter.drawLine(left, int(y), right, int(y))",
            "        painter.setPen(QPen(QColor('#64748B'), 1.2))",
            "        painter.drawLine(left, top, left, bottom)",
            "        painter.drawLine(left, bottom, right, bottom)",
            "        if len(self.values) < 2:",
            "            return",
            "        magnitude = max((abs(value) for value in self.values), default=0.0) or 1.0",
            "        values = [value / magnitude for value in self.values]",
            "        low, high = min(values), max(values)",
            "        span = high - low or 1.0",
            "        points = [",
            "            (left + (right - left) * index / (len(values) - 1),",
            "             bottom - (value - low) / span * (bottom - top))",
            "            for index, value in enumerate(values)",
            "        ]",
            "        painter.setPen(QPen(QColor('#2563EB'), 2.2))",
            "        for first, second in zip(points, points[1:]):",
            "            painter.drawLine(round(first[0]), round(first[1]), round(second[0]), round(second[1]))",
            "        painter.setBrush(QColor('#2563EB'))",
            "        for x, y in points:",
            "            painter.drawEllipse(round(x) - 2, round(y) - 2, 4, 4)",
            "",
            "",
        ])
    if has_ellipse:
        helper_classes.extend([
            "class EllipseWidget(QWidget):",
            "    def paintEvent(self, event):",
            "        painter = QPainter(self)",
            "        painter.setRenderHint(QPainter.RenderHint.Antialiasing)",
            "        painter.setPen(QPen(QColor('#64748B'), 1.5))",
            "        painter.setBrush(Qt.BrushStyle.NoBrush)",
            "        painter.drawEllipse(self.rect().adjusted(1, 1, -1, -1))",
            "",
            "",
        ])

    widget_initialization: list[str] = []
    panels = sorted(
        (element for element in document.elements if element.element_type == "panel"),
        key=lambda panel: panel.width * panel.height,
    )
    radio_groups: dict[str | None, str] = {}
    for index, element in enumerate(document.ordered_elements(), start=1):
        widget_initialization.extend(_element_code(element, index))
        if element.element_type == "radio_button":
            panel_id = next(
                (panel.element_id for panel in panels if panel.contains(element)), None,
            )
            if panel_id not in radio_groups:
                group = f"radio_group_{len(radio_groups) + 1}"
                radio_groups[panel_id] = group
                widget_initialization.append(f"        {group} = QButtonGroup(self)")
            widget_initialization.append(f"        {radio_groups[panel_id]}.addButton(widget_{index})")

    class_lines = [
        "class GeneratedWindow(QWidget):",
        "    def __init__(self):",
        "        super().__init__()",
        f"        self.setWindowTitle({document.name!r})",
        f"        self.resize({document.width}, {document.height})",
        f"        self.setMinimumSize({min(document.width, 240)}, {min(document.height, 180)})",
    ]
    if has_strokes:
        class_lines.extend(_format_stroke_assignment(visible_strokes))
    class_lines.extend(widget_initialization)
    class_lines.extend([
        "",
        "    def paintEvent(self, event):",
        "        painter = QPainter(self)",
        "        painter.setRenderHint(QPainter.RenderHint.Antialiasing)",
        "        painter.fillRect(self.rect(), QColor('white'))",
    ])
    if has_strokes:
        class_lines.extend([
            "        for points, width in self._sketch_strokes:",
            "            if len(points) < 2:",
            "                continue",
            "            path = QPainterPath(QPointF(*points[0]))",
            "            for point in points[1:]:",
            "                path.lineTo(QPointF(*point))",
            "            painter.setPen(QPen(QColor('#202938'), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))",
            "            painter.drawPath(path)",
        ])

    tail = [
        "",
        "",
        "if __name__ == '__main__':",
        "    app = QApplication(sys.argv)",
        "    app.setStyle('Fusion')",
        "    app.styleHints().setColorScheme(Qt.ColorScheme.Light)",
        "    window = GeneratedWindow()",
        "    window.show()",
        "    sys.exit(app.exec())",
        "",
    ]
    return "\n".join(imports + helper_classes + class_lines + tail)


def _element_code(element: UIElement, index: int) -> list[str]:
    x, y, w, h = [max(0, int(round(v))) for v in (element.x, element.y, element.width, element.height)]
    widget = f"widget_{index}"
    t = element.element_type
    lines: list[str] = []
    if t == "button":
        lines.append(f"        {widget} = QPushButton({(element.text or 'Button').replace('&', '&&')!r}, self)")
    elif t in ("text_field", "search_field"):
        lines.append(f"        {widget} = QLineEdit(self)")
        if element.text:
            lines.append(f"        {widget}.setText({element.text!r})")
        placeholder = element.placeholder or DEFAULT_PLACEHOLDER[t]
        lines.append(f"        {widget}.setPlaceholderText({placeholder!r})")
        if element.is_password:
            lines.append(f"        {widget}.setEchoMode(QLineEdit.EchoMode.Password)")
    elif t == "label":
        lines.append(f"        {widget} = QLabel({element.text or 'Label'!r}, self)")
        lines.append(f"        {widget}.setTextFormat(Qt.TextFormat.PlainText)")
    elif t == "checkbox":
        lines.append(f"        {widget} = QCheckBox({(element.text or 'Option').replace('&', '&&')!r}, self)")
        if element.checked:
            lines.append(f"        {widget}.setChecked(True)")
    elif t == "dropdown":
        lines.append(f"        {widget} = QComboBox(self)")
        lines.append(f"        {widget}.addItems({element.dropdown_items!r})")
    elif t == "table":
        lines.append(f"        {widget} = QTableWidget({element.table_rows}, {element.table_columns}, self)")
        table_headers = [f"Column {i + 1}" for i in range(element.table_columns)]
        lines.append(f"        {widget}.setHorizontalHeaderLabels({table_headers!r})")
        lines.append(f"        {widget}.setVerticalHeaderLabels({[str(i + 1) for i in range(element.table_rows)]!r})")
        lines.append(f"        {widget}.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)")
        lines.append(f"        {widget}.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)")
        for row_index, row in enumerate(element.table_cells):
            for column_index, value in enumerate(row):
                if value:
                    lines.append(f"        {widget}.setItem({row_index}, {column_index}, QTableWidgetItem({value!r}))")
    elif t == "chart":
        lines.append(f"        {widget} = ChartWidget({element.chart_values!r}, self)")
    elif t == "ellipse":
        lines.append(f"        {widget} = EllipseWidget(self)")
    elif t == "panel":
        lines.append(f"        {widget} = QFrame(self)")
        lines.append(f"        {widget}.setFrameShape(QFrame.Shape.StyledPanel)")
    elif t == "radio_button":
        lines.append(f"        {widget} = QRadioButton({(element.text or 'Option').replace('&', '&&')!r}, self)")
    elif t == "line":
        lines.append(f"        {widget} = QFrame(self)")
        orientation = "VLine" if element.height > element.width else "HLine"
        lines.append(f"        {widget}.setFrameShape(QFrame.Shape.{orientation})")
    else:
        raise ValueError(f"Unsupported element type: {t}")
    lines.append(f"        {widget}.setGeometry({x}, {y}, {w}, {h})")
    if t in WIDGET_STYLES:
        lines.append(f"        {widget}.setStyleSheet({t.upper()}_STYLE)")
    lines.append("")
    return lines
