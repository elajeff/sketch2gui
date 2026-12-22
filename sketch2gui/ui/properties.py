from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..models import COMPONENT_NAMES, MAX_CHART_VALUES, MAX_TABLE_SIZE, UIElement, normalize_chart_values


class PropertiesPanel(QWidget):
    change_requested = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._element_id: str | None = None
        self._loading = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(12)
        self.heading = QLabel("Select a component")
        self.heading.setStyleSheet("font-size:15px;font-weight:600;")
        self.hint = QLabel("Click an element in the preview or canvas to inspect it.")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color:#667085;")
        outer.addWidget(self.heading)
        outer.addWidget(self.hint)

        general_box = QGroupBox("Component")
        general = QFormLayout(general_box)
        self.type_combo = QComboBox()
        for key, name in sorted(COMPONENT_NAMES.items(), key=lambda item: item[1]):
            self.type_combo.addItem(name, key)
        self.text_edit = QLineEdit()
        self.placeholder_edit = QLineEdit()
        general.addRow("Type", self.type_combo)
        general.addRow("Text / label", self.text_edit)
        general.addRow("Placeholder", self.placeholder_edit)
        self.options_edit = QLineEdit()
        self.options_edit.setPlaceholderText("e.g. Small, Medium, Large")
        self.options_edit.setToolTip("Dropdown choices, separated by commas. The text above is shown until one is picked.")
        general.addRow("Choices", self.options_edit)
        self.checked_box = QCheckBox()
        general.addRow("Ticked", self.checked_box)
        outer.addWidget(general_box)

        chart_box = QGroupBox("Chart data")
        chart_form = QFormLayout(chart_box)
        self.chart_values_edit = QLineEdit()
        self.chart_values_edit.setPlaceholderText("e.g. 4, 7, 3, 8")
        self.chart_values_edit.setToolTip(f"Enter up to {MAX_CHART_VALUES} comma-separated numeric values. At least two values draw a line.")
        chart_form.addRow("Values", self.chart_values_edit)
        outer.addWidget(chart_box)

        table_box = QGroupBox("Table")
        table_form = QFormLayout(table_box)
        self.table_rows_spin = QSpinBox()
        self.table_rows_spin.setRange(1, MAX_TABLE_SIZE)
        self.table_columns_spin = QSpinBox()
        self.table_columns_spin.setRange(1, MAX_TABLE_SIZE)
        # Report a typed number once, not after every digit.
        self.table_rows_spin.setKeyboardTracking(False)
        self.table_columns_spin.setKeyboardTracking(False)
        table_form.addRow("Rows", self.table_rows_spin)
        table_form.addRow("Columns", self.table_columns_spin)
        outer.addWidget(table_box)

        bounds_box = QGroupBox("Position and size")
        bounds = QFormLayout(bounds_box)
        self.x_spin = self._spin()
        self.y_spin = self._spin()
        self.width_spin = self._spin(8, 3000)
        self.height_spin = self._spin(8, 3000)
        bounds.addRow("X", self.x_spin)
        bounds.addRow("Y", self.y_spin)
        bounds.addRow("Width", self.width_spin)
        bounds.addRow("Height", self.height_spin)
        outer.addWidget(bounds_box)

        self.confidence_label = QLabel("Recognition status: —")
        self.confidence_label.setWordWrap(True)
        self.confidence_label.setStyleSheet("color:#667085;")
        outer.addWidget(self.confidence_label)
        self.accept_button = QPushButton("Looks right")
        self.accept_button.setToolTip("Keep this component as it is when you interpret the sketch again.")
        outer.addWidget(self.accept_button)
        outer.addStretch(1)

        self.type_combo.currentIndexChanged.connect(self._type_changed)
        self.accept_button.clicked.connect(lambda: self._send("confirmed", True))
        self.checked_box.toggled.connect(lambda checked: self._send("checked", checked))
        self.text_edit.editingFinished.connect(lambda: self._send("text", self.text_edit.text()))
        self.options_edit.editingFinished.connect(self._options_changed)
        self.chart_values_edit.editingFinished.connect(self._chart_values_changed)
        self.table_rows_spin.valueChanged.connect(lambda value: self._send("table_rows", value))
        self.table_columns_spin.valueChanged.connect(lambda value: self._send("table_columns", value))
        self.placeholder_edit.editingFinished.connect(lambda: self._send("placeholder", self.placeholder_edit.text()))
        for field, spin in (("x", self.x_spin), ("y", self.y_spin), ("width", self.width_spin), ("height", self.height_spin)):
            spin.valueChanged.connect(lambda value, name=field: self._send(name, value))
        self.set_element(None)

    @staticmethod
    def _spin(minimum: int = 0, maximum: int = 3000) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(minimum, maximum)
        spin.setSingleStep(5)
        spin.setKeyboardTracking(False)
        return spin

    def _options_changed(self) -> None:
        options = [option.strip() for option in self.options_edit.text().split(",")]
        self._send("options", [option for option in options if option])

    def _chart_values_changed(self) -> None:
        if self._loading or not self._element_id:
            return
        raw = self.chart_values_edit.text().strip()
        try:
            if not raw:
                values = []
            else:
                parts = [part.strip() for part in raw.split(",")]
                values = normalize_chart_values(parts)
        except ValueError:
            self.chart_values_edit.setStyleSheet("QLineEdit { border: 1px solid #D92D20; }")
            self.chart_values_edit.setToolTip(f"Enter up to {MAX_CHART_VALUES} comma-separated finite numbers, e.g. 4, 7, 3, 8.")
            return
        self.chart_values_edit.setStyleSheet("")
        self.chart_values_edit.setToolTip(f"Enter up to {MAX_CHART_VALUES} comma-separated numeric values. At least two values draw a line.")
        self.change_requested.emit("chart_values", values)

    def _send(self, field: str, value: object) -> None:
        if not self._loading and self._element_id:
            self.change_requested.emit(field, value)

    def _type_changed(self, index: int) -> None:
        if not self._loading and self._element_id:
            self.change_requested.emit("element_type", self.type_combo.itemData(index))

    def set_element(self, element: UIElement | None) -> None:
        self._loading = True
        self._element_id = element.element_id if element else None
        enabled = element is not None
        self.accept_button.setVisible(enabled and not element.confirmed)
        for control in (self.type_combo, self.text_edit, self.placeholder_edit,
                        self.x_spin, self.y_spin, self.width_spin, self.height_spin, self.chart_values_edit, self.table_rows_spin, self.table_columns_spin, self.checked_box, self.options_edit):
            control.setEnabled(enabled)
        if not element:
            self.heading.setText("Select a component")
            self.hint.setText("Click an element in the preview or canvas to inspect it.")
            self.text_edit.clear()
            self.placeholder_edit.clear()
            self.options_edit.clear()
            self.checked_box.setChecked(False)
            self.chart_values_edit.clear()
            self.table_rows_spin.setValue(3)
            self.table_columns_spin.setValue(3)
            self.confidence_label.setText("Recognition status: —")
            self._loading = False
            return
        self.heading.setText(f"{COMPONENT_NAMES[element.element_type]} · {element.element_id}")
        self.hint.setText("Edit the detected component. Your changes update the preview and generated code.")
        index = self.type_combo.findData(element.element_type)
        self.type_combo.setCurrentIndex(max(0, index))
        self.text_edit.setText(element.text)
        self.placeholder_edit.setText(element.placeholder)
        self.options_edit.setText(", ".join(element.options))
        self.options_edit.setEnabled(element.element_type == "dropdown")
        self.checked_box.setChecked(element.checked)
        self.checked_box.setEnabled(element.element_type == "checkbox")
        self.chart_values_edit.setText(", ".join(repr(value).removesuffix(".0") for value in element.chart_values))
        self.chart_values_edit.setEnabled(element.element_type == "chart")
        self.table_rows_spin.setValue(element.table_rows)
        self.table_columns_spin.setValue(element.table_columns)
        self.table_rows_spin.setEnabled(element.element_type == "table")
        self.table_columns_spin.setEnabled(element.element_type == "table")
        self.x_spin.setValue(int(round(element.x)))
        self.y_spin.setValue(int(round(element.y)))
        self.width_spin.setValue(int(round(element.width)))
        self.height_spin.setValue(int(round(element.height)))
        if element.confirmed:
            status = "Confirmed by you"
            color = "#237A57"
        elif element.needs_review:
            options = ", ".join(COMPONENT_NAMES[x] for x in element.alternatives if x in COMPONENT_NAMES)
            status = f"Needs review · {element.confidence:.0%} confidence"
            if options:
                status += f"\nOther possibilities: {options}"
            color = "#9A6816"
        else:
            status = f"Best guess · {element.confidence:.0%} confidence"
            color = "#667085"
        if element.ocr_confidence is not None:
            status += f"\nOCR score: {element.ocr_confidence:.0%}"
        self.confidence_label.setText(status)
        self.confidence_label.setStyleSheet(f"color:{color};")
        self._loading = False
