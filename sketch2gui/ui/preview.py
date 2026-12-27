from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from ..models import DEFAULT_PLACEHOLDER, MAX_CELL_CHARS, DesignDocument, UIElement
from ..styles import WIDGET_STYLES
from .painting import paint_chart, paint_tick


class _ChartPreviewWidget(QWidget):
    """Simple line chart driven by the values configured in Properties."""
    values: list[float] = []

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("white"))
        paint_chart(painter, QRectF(self.rect()), self.values)


class _EllipsePreviewWidget(QWidget):
    """Transparent outline so original strokes inside an oval remain visible."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#64748B"), 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(self.rect().adjusted(1, 1, -1, -1))


class _CheckBoxPreview(QCheckBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        # Fusion draws a near-white box outline in dark mode, which is lost on the white page.
        self.setStyleSheet("QCheckBox::indicator { width:13px; height:13px; border:1px solid #8A94A6; }")

    def paintEvent(self, event):
        super().paintEvent(event)
        # Qt leaves the tick out once the box has its own style.
        if self.isChecked():
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            paint_tick(painter, QRectF(0, (self.height() - 15) / 2, 15, 15))


class _StrokePreviewLayer(QWidget):
    """Paint original sketch strokes below the interactive preview widgets."""

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)

    def paintEvent(self, event):
        document = self.owner.document
        scale, offset_x, offset_y, _, _ = self.owner._preview_transform()
        if scale <= 0:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.save()
        painter.translate(offset_x, offset_y)
        painter.scale(scale, scale)
        painter.setClipRect(0, 0, document.width, document.height)
        for stroke in document.unclaimed_strokes():
            if len(stroke.points) < 2:
                continue
            path = QPainterPath(QPointF(*stroke.points[0]))
            for point in stroke.points[1:]:
                path.lineTo(QPointF(*point))
            # Keep freehand strokes clearly visible in a small preview while
            # preserving their relative width on larger previews.
            display_minimum = 4.0 / scale
            pen_width = max(float(stroke.width), display_minimum)
            painter.setPen(QPen(
                QColor("#202938"), pen_width, Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin,
            ))
            painter.drawPath(path)
        painter.restore()


class PreviewOverlay(QWidget):
    """Paint editor-only selection and review marks above real preview widgets."""
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.owner.paint_editor_overlays(painter)


class _TableCellDelegate(QStyledItemDelegate):
    def setModelData(self, editor, model, index):
        model.setData(index, editor.text()[:MAX_CELL_CHARS], Qt.ItemDataRole.EditRole)


class PreviewSurface(QWidget):
    element_selected = Signal(object)
    text_edit_finished = Signal(str, str)
    table_cells_changed = Signal(str, list, str)
    selection_toggled = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.document = DesignDocument()
        self.selected_id: str | None = None
        self.selected_ids: set[str] = set()
        self._widgets: list[QWidget] = []
        self._editing_widget: QLineEdit | None = None
        self._editing_original = ""
        self._stroke_layer = _StrokePreviewLayer(self)
        self.overlay = PreviewOverlay(self)
        self.setStyleSheet("background: white; color: #172033;")
        self.setMinimumSize(320, 240)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)

    def set_design(self, document: DesignDocument, selected_id: str | None) -> None:
        self.document = document
        self.selected_id = selected_id
        self._editing_widget = None
        for widget in self._widgets:
            widget.removeEventFilter(self)
            if isinstance(widget, QTableWidget):
                widget.viewport().removeEventFilter(self)
            widget.hide()
            widget.deleteLater()
        self._widgets.clear()
        for element in document.ordered_elements():
            widget = self._make_widget(element)
            widget.setProperty("element_id", element.element_id)
            widget.installEventFilter(self)
            widget.setCursor(Qt.CursorShape.PointingHandCursor)
            if isinstance(widget, QTableWidget):
                # Intercept table-body clicks for selection but leave the headers and scrollbars usable.
                widget.viewport().setProperty("element_id", element.element_id)
                widget.viewport().setProperty("is_table_viewport", True)
                widget.viewport().installEventFilter(self)
                widget.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
                widget.cellChanged.connect(
                    lambda row, column, element_id=element.element_id, table=widget:
                    self.table_cells_changed.emit(
                        element_id, [(row, column)],
                        table.item(row, column).text() if table.item(row, column) else "",
                    )
                )
            self._widgets.append(widget)
        self.update_geometry()

    def update_strokes(self) -> None:
        """Redraw original ink without rebuilding the interactive component widgets."""
        self._stroke_layer.update()
        self.update()

    def update_element(self, element: UIElement) -> None:
        for widget in self._widgets:
            if widget.property("element_id") == element.element_id:
                self._fill_widget(widget, element)
                break

    def set_selected_many(self, element_ids, primary: str | None = None) -> None:
        self.selected_ids = set(element_ids or ())
        self.selected_id = primary if primary in self.selected_ids else next(iter(self.selected_ids), None)
        self.overlay.update()
        self.update()

    def _make_widget(self, element: UIElement) -> QWidget:
        t = element.element_type
        if t == "button":
            widget = QPushButton(self)
        elif t in ("text_field", "search_field"):
            widget = QLineEdit(self)
            widget.setReadOnly(True)
            widget.editingFinished.connect(lambda current=widget: self._finish_inline_edit(current))
        elif t == "label":
            widget = QLabel(self)
            widget.setTextFormat(Qt.TextFormat.PlainText)
            widget.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        elif t == "checkbox":
            widget = _CheckBoxPreview(self)
        elif t == "dropdown":
            widget = QComboBox(self)
        elif t == "table":
            widget = QTableWidget(self)
            widget.setItemDelegate(_TableCellDelegate(widget))
            widget.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed | QAbstractItemView.EditTrigger.AnyKeyPressed)
        elif t == "chart":
            widget = _ChartPreviewWidget(self)
        elif t == "ellipse":
            widget = _EllipsePreviewWidget(self)
        elif t == "panel":
            widget = QFrame(self)
            widget.setFrameShape(QFrame.Shape.StyledPanel)
        elif t == "radio_button":
            widget = QRadioButton(self)
        else:  # line
            widget = QFrame(self)
        if t in WIDGET_STYLES:
            widget.setStyleSheet(WIDGET_STYLES[t])
        self._fill_widget(widget, element)
        return widget

    @staticmethod
    def _fill_widget(widget: QWidget, element: UIElement) -> None:
        if isinstance(widget, QLineEdit):
            widget.setText(element.text)
            widget.setPlaceholderText(element.placeholder or DEFAULT_PLACEHOLDER[element.element_type])
            widget.setEchoMode(QLineEdit.EchoMode.Password if element.is_password else QLineEdit.EchoMode.Normal)
        elif isinstance(widget, QComboBox):
            widget.clear()
            widget.addItems(element.dropdown_items)
        elif isinstance(widget, QPushButton):
            widget.setText((element.text or "Button").replace("&", "&&"))
        elif isinstance(widget, QLabel):
            widget.setText(element.text or "Label")
        elif isinstance(widget, (QCheckBox, QRadioButton)):
            widget.setText((element.text or "Option").replace("&", "&&"))
            if isinstance(widget, QCheckBox):
                widget.setChecked(element.checked)
        elif isinstance(widget, QTableWidget):
            with QSignalBlocker(widget):
                widget.setRowCount(element.table_rows)
                widget.setColumnCount(element.table_columns)
                widget.setHorizontalHeaderLabels([f"Column {index + 1}" for index in range(element.table_columns)])
                widget.setVerticalHeaderLabels([str(index + 1) for index in range(element.table_rows)])
                # Qt only stretches the remaining sections after a removal when the mode is set again.
                widget.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
                widget.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
                for row in range(element.table_rows):
                    for column in range(element.table_columns):
                        widget.setItem(row, column, QTableWidgetItem(element.table_cells[row][column]))
        elif isinstance(widget, _ChartPreviewWidget):
            widget.values = element.chart_values
            widget.update()

    def _preview_transform(self) -> tuple[float, int, int, int, int]:
        """Return the shared scale, centered offset and rendered canvas size."""
        scale = min(
            self.width() / max(self.document.width, 1),
            self.height() / max(self.document.height, 1),
        )
        rendered_w = int(self.document.width * scale)
        rendered_h = int(self.document.height * scale)
        offset_x = max(0, (self.width() - rendered_w) // 2)
        offset_y = max(0, (self.height() - rendered_h) // 2)
        return scale, offset_x, offset_y, rendered_w, rendered_h

    def update_geometry(self) -> None:
        scale, offset_x, offset_y, _, _ = self._preview_transform()
        widgets = {widget.property("element_id"): widget for widget in self._widgets}
        for element in self.document.ordered_elements():
            widget = widgets.pop(element.element_id, None)
            if widget is None:
                continue
            x = offset_x + int(element.x * scale)
            y = offset_y + int(element.y * scale)
            w = max(12, int(element.width * scale))
            h = max(12, int(element.height * scale))
            widget.setGeometry(x, y, w, h)
            if element.element_type == "line":
                widget.setFrameShape(QFrame.Shape.VLine if element.height > element.width else QFrame.Shape.HLine)
            widget.raise_()
            widget.setVisible(True)
        for widget in widgets.values():
            widget.hide()
        self._stroke_layer.setGeometry(self.rect())
        self._stroke_layer.lower()
        self._stroke_layer.update()
        self.overlay.setGeometry(self.rect())
        self.overlay.raise_()
        self.overlay.update()
        self.update()

    def resizeEvent(self, event):
        self.update_geometry()
        super().resizeEvent(event)

    def _finish_inline_edit(self, widget: QLineEdit) -> None:
        if self._editing_widget is not widget:
            return
        element_id = str(widget.property("element_id") or "")
        original = self._editing_original
        updated = widget.text()
        self._editing_widget = None
        widget.setReadOnly(True)
        if element_id and updated != original:
            self.text_edit_finished.emit(element_id, updated)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (isinstance(watched, QTableWidget)
                and event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress)
                and event.key() == Qt.Key.Key_Delete):
            # Claim Delete before the window shortcut removes the whole table.
            if event.type() == QEvent.Type.ShortcutOverride:
                event.accept()
            else:
                items = watched.selectedItems()
                # One signal for all of them, so that one undo brings the whole block back.
                with QSignalBlocker(watched):
                    for item in items:
                        item.setText("")
                self.table_cells_changed.emit(
                    watched.property("element_id"), [(item.row(), item.column()) for item in items], "",
                )
            return True
        if event.type() == QEvent.Type.MouseButtonPress:
            element_id = watched.property("element_id")
            if element_id:
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                    # Leave the field or table, so that Delete removes the selected components.
                    self.setFocus(Qt.FocusReason.MouseFocusReason)
                    self.selection_toggled.emit(str(element_id))
                    return True
                if self._editing_widget is not None and self._editing_widget is not watched:
                    self._finish_inline_edit(self._editing_widget)
                self.element_selected.emit(str(element_id))
                if isinstance(watched, QLineEdit):
                    if self._editing_widget is not watched:
                        self._editing_widget = watched
                        self._editing_original = watched.text()
                    watched.setReadOnly(False)
                    watched.setFocus(Qt.FocusReason.MouseFocusReason)
                    return False
                if isinstance(watched, QTableWidget) or watched.property("is_table_viewport"):
                    return False
                return True
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event):
        self.element_selected.emit(None)
        super().mousePressEvent(event)

    def paint_editor_overlays(self, painter: QPainter) -> None:
        scale, offset_x, offset_y, _, _ = self._preview_transform()
        for element in self.document.elements:
            x = offset_x + int(element.x * scale)
            y = offset_y + int(element.y * scale)
            w = int(element.width * scale)
            h = int(element.height * scale)
            if element.element_id == self.selected_id or element.element_id in self.selected_ids:
                painter.setPen(QPen(QColor("#2563EB"), 2, Qt.PenStyle.DashLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(x - 3, y - 3, w + 6, h + 6, 5, 5)
            if element.needs_review:
                painter.setPen(QPen(Qt.PenStyle.NoPen))
                painter.setBrush(QColor("#D99A31"))
                painter.drawEllipse(x + w - 7, y - 4, 8, 8)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#F7F8FA"))
        scale, offset_x, offset_y, rendered_w, rendered_h = self._preview_transform()
        painter.fillRect(offset_x, offset_y, rendered_w, rendered_h, QColor("white"))
