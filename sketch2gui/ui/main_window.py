from __future__ import annotations

import importlib.util
import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, QThreadPool, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..app_icon import load_app_icon
from ..codegen import generate_python
from ..layout import tidy
from ..models import (
    COMPONENT_NAMES,
    MAX_CELL_CHARS,
    MAX_PROJECT_ELEMENTS,
    MAX_PROJECT_POINTS,
    MAX_PROJECT_STROKES,
    MAX_STROKE_POINTS,
    DesignDocument,
    Stroke,
    UIElement,
    clamp,
    preserve_manual_edits,
)
from ..project_file import read_project, write_project, write_text
from ..sample_images import render_strokes, write_labeled_sample
from .canvas import DRAW_TOOL_NAMES, DrawingCanvas
from .code_view import CodeView
from .interpret import InterpretWorker
from .preview import PreviewSurface
from .properties import PropertiesPanel

# Batch source updates when rebuilding the code for dense ink can stall the editor.
CODE_REFRESH_POINT_LIMIT = 10_000
CODE_REFRESH_DELAY_MS = 150


def _optional_modules_available(*module_names: str) -> bool:
    """Return whether every optional dependency is discoverable without importing it."""
    try:
        return all(importlib.util.find_spec(name) is not None for name in module_names)
    except (ImportError, ValueError):
        return False


def _paddle_dependencies_available() -> bool:
    """Avoid selecting Paddle by default when its optional dependencies are missing."""
    return _optional_modules_available("paddle", "paddleocr")


def _trocr_dependencies_available() -> bool:
    """Expose the experimental TrOCR option only when its optional packages exist."""
    return _optional_modules_available("torch", "transformers")


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowIcon(load_app_icon())
        self.resize(1540, 930)
        self.setMinimumSize(1120, 720)
        self.document = DesignDocument()
        self.selected_id: str | None = None
        self.selected_ids: set[str] = set()
        self._undo_stack: list[DesignDocument] = []
        self._redo_stack: list[DesignDocument] = []
        self._history_limit = 60
        self._pending_before: DesignDocument | None = None
        self._pending_engine: str | None = None
        self._current_file: Path | None = None
        self._saved_state = self.document.snapshot()
        self._busy = False
        self._pool = QThreadPool.globalInstance()
        self._worker: InterpretWorker | None = None
        self._code_timer = QTimer(self)
        self._code_timer.setSingleShot(True)
        self._code_timer.setInterval(CODE_REFRESH_DELAY_MS)
        self._code_timer.timeout.connect(self._update_code_editor)

        self._build_ui()
        self._build_actions()
        self._refresh_all()
        self.statusBar().showMessage("Draw a rough interface on the left, then choose Interpret sketch.")

    def _build_ui(self):
        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(10, 8, 10, 8)
        root_layout.setSpacing(8)
        root_layout.addLayout(self._build_toolbar())

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self._build_canvas_panel())
        middle_splitter = QSplitter(Qt.Orientation.Vertical)
        middle_splitter.addWidget(self._build_preview_panel())
        middle_splitter.addWidget(self._build_code_panel())
        middle_splitter.setSizes([440, 360])

        self.properties = PropertiesPanel()
        self.properties.setMinimumWidth(235)
        splitter.addWidget(middle_splitter)
        splitter.addWidget(self.properties)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 4)
        splitter.setStretchFactor(2, 2)
        splitter.setSizes([470, 630, 290])
        root_layout.addWidget(splitter, 1)
        self.setCentralWidget(root)
        self._connect_signals()

    def _build_toolbar(self) -> QHBoxLayout:
        toolbar = QHBoxLayout()
        self.interpret_button = QPushButton("Interpret sketch")
        self.interpret_button.setStyleSheet("QPushButton { background:#2563EB; color:white; border:0; border-radius:5px; padding:8px 14px; font-weight:600; } QPushButton:hover { background:#1D4ED8; } QPushButton:focus { border:2px solid #93C5FD; }")
        self.undo_button = QPushButton("Undo")
        self.redo_button = QPushButton("Redo")
        self.clear_button = QPushButton("Clear drawing")
        self.save_button = QPushButton("Save project")
        self.save_as_button = QPushButton("Save as…")
        self.open_button = QPushButton("Open project")
        self.export_button = QPushButton("Export Python")
        self.delete_button = QPushButton("Delete component")
        self.sample_button = QPushButton("Save OCR sample…")
        self.engine_combo = QComboBox()
        self.engine_combo.addItem("OCR off (geometry only)", "off")
        self.engine_combo.addItem("PaddleOCR · English (recommended)", "paddle")
        if _trocr_dependencies_available():
            self.engine_combo.addItem("TrOCR · handwritten (experimental)", "trocr")
        self.engine_combo.setToolTip(
            "PaddleOCR is the recommended OCR based on a small local test. "
            "When installed, it is selected automatically. OCR models may download on first use; "
            "choose OCR off for geometry-only operation."
        )
        if _paddle_dependencies_available():
            self.engine_combo.setCurrentIndex(1)
        for widget in (self.interpret_button, self.undo_button, self.redo_button, self.clear_button,
                       self.save_button, self.save_as_button, self.open_button, self.export_button, self.delete_button, self.sample_button, self.engine_combo):
            toolbar.addWidget(widget)
        toolbar.addStretch(1)
        self.review_button = QPushButton("0 to review")
        self.review_button.setToolTip("Select the next component that has an uncertain interpretation.")
        toolbar.addWidget(self.review_button)
        return toolbar

    def _build_canvas_panel(self) -> QFrame:
        # No margins around the canvas: a stroke can't start outside the widget.
        self.canvas = DrawingCanvas()
        canvas_frame = QFrame()
        canvas_frame.setFrameShape(QFrame.Shape.StyledPanel)
        canvas_layout = QVBoxLayout(canvas_frame)
        canvas_layout.setContentsMargins(0, 0, 0, 0)
        canvas_layout.setSpacing(0)
        tool_row = QHBoxLayout()
        tool_label = QLabel("Tool:")
        self.drawing_tool_combo = QComboBox()
        tool_label.setBuddy(self.drawing_tool_combo)
        tool_row.addWidget(tool_label)
        for key, label in DRAW_TOOL_NAMES.items():
            self.drawing_tool_combo.addItem(label, key)
        self.drawing_tool_combo.setToolTip("Freehand preserves your drawing. Choose a component tool, then drag on the canvas to create a clean component directly.")
        tool_row.addWidget(self.drawing_tool_combo, 1)
        canvas_layout.addLayout(tool_row)
        edit_row = QHBoxLayout()
        self.snap_checkbox = QCheckBox("Snap 10 px")
        self.snap_checkbox.setChecked(True)
        self.duplicate_button = QPushButton("Duplicate")
        self.align_combo = QComboBox()
        for label, key in (("Left", "left"), ("Center X", "center_x"), ("Right", "right"), ("Top", "top"), ("Center Y", "center_y"), ("Bottom", "bottom")):
            self.align_combo.addItem(label, key)
        self.align_button = QPushButton("Align")
        self.tidy_button = QPushButton("Tidy up")
        self.tidy_button.setToolTip("Line up components that are nearly in line and center them in their panel.")
        edit_row.addWidget(self.snap_checkbox)
        edit_row.addWidget(self.duplicate_button)
        edit_row.addWidget(self.align_combo, 1)
        edit_row.addWidget(self.align_button)
        edit_row.addWidget(self.tidy_button)
        canvas_layout.addLayout(edit_row)
        canvas_layout.addWidget(self.canvas, 1)
        return canvas_frame

    def _build_preview_panel(self) -> QFrame:
        preview_frame = QFrame()
        preview_frame.setFrameShape(QFrame.Shape.StyledPanel)
        preview_layout = QVBoxLayout(preview_frame)
        preview_layout.setContentsMargins(8, 8, 8, 8)
        preview_layout.addWidget(self._section_label("2 · Interpreted GUI preview"))
        self.preview = PreviewSurface()
        preview_scroll = QScrollArea()
        preview_scroll.setWidgetResizable(True)
        preview_scroll.setFrameShape(QFrame.Shape.NoFrame)
        preview_scroll.setWidget(self.preview)
        preview_layout.addWidget(preview_scroll, 1)
        return preview_frame

    def _build_code_panel(self) -> QFrame:
        code_frame = QFrame()
        code_frame.setFrameShape(QFrame.Shape.StyledPanel)
        code_layout = QVBoxLayout(code_frame)
        code_layout.setContentsMargins(8, 8, 8, 8)
        code_layout.addWidget(self._section_label("3 · Generated PySide6 code"))
        self.code_editor = CodeView()
        code_layout.addWidget(self.code_editor, 1)
        return code_frame

    def _connect_signals(self) -> None:
        self.interpret_button.clicked.connect(self.interpret_sketch)
        self.undo_button.clicked.connect(self.undo)
        self.redo_button.clicked.connect(self.redo)
        self.clear_button.clicked.connect(self.clear_drawing)
        self.save_button.clicked.connect(self.save_project)
        self.save_as_button.clicked.connect(self.save_project_as)
        self.open_button.clicked.connect(self.open_project)
        self.export_button.clicked.connect(self.export_python)
        self.delete_button.clicked.connect(self.delete_selected_element)
        self.sample_button.clicked.connect(self.save_ocr_sample)
        self.review_button.clicked.connect(self.select_next_uncertain)
        self.canvas.stroke_added.connect(self.add_stroke)
        self.canvas.element_added.connect(self.add_created_element)
        self.canvas.element_geometry_changed.connect(self.commit_element_geometry)
        self.canvas.selection_moved.connect(self.move_selection)
        self.canvas.selection_toggled.connect(self.toggle_selected_element)
        self.snap_checkbox.toggled.connect(lambda checked: setattr(self.canvas, "snap_enabled", bool(checked)))
        self.duplicate_button.clicked.connect(self.duplicate_selected_elements)
        self.align_button.clicked.connect(self.align_selected_elements)
        self.tidy_button.clicked.connect(self.tidy_layout)
        self.preview.table_cells_changed.connect(self.update_table_cells)
        self.preview.selection_toggled.connect(self.toggle_selected_element)
        self.drawing_tool_combo.currentIndexChanged.connect(
            lambda _index: self.canvas.set_tool(str(self.drawing_tool_combo.currentData()))
        )
        self.canvas.set_tool(str(self.drawing_tool_combo.currentData()))
        self.canvas.element_selected.connect(self.select_element)
        self.preview.element_selected.connect(self.select_element)
        self.preview.text_edit_finished.connect(self.update_preview_text)
        self.properties.change_requested.connect(self.change_element_property)

    @staticmethod
    def _section_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet("font-weight:600;font-size:13px;padding-bottom:3px;")
        return label

    def _build_actions(self):
        undo_action = QAction("Undo", self)
        undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        undo_action.triggered.connect(self.undo)
        self.addAction(undo_action)
        redo_action = QAction("Redo", self)
        redo_action.setShortcut(QKeySequence.StandardKey.Redo)
        redo_action.triggered.connect(self.redo)
        self.addAction(redo_action)
        self.save_action = QAction("Save project", self)
        self.save_action.setShortcut(QKeySequence.StandardKey.Save)
        self.save_action.triggered.connect(self.save_project)
        self.addAction(self.save_action)
        self.save_as_action = QAction("Save project as", self)
        self.save_as_action.setShortcut(QKeySequence.StandardKey.SaveAs)
        self.save_as_action.triggered.connect(self.save_project_as)
        self.addAction(self.save_as_action)
        open_action = QAction("Open project", self)
        open_action.setShortcut(QKeySequence.StandardKey.Open)
        open_action.triggered.connect(self.open_project)
        self.addAction(open_action)
        delete_action = QAction("Delete selected component", self)
        delete_action.setShortcut(QKeySequence.StandardKey.Delete)
        delete_action.triggered.connect(self.delete_selected_element)
        self.addAction(delete_action)

    def _commit_typing(self) -> None:
        """Fields report their text when they lose focus, which shortcuts and closing don't cause."""
        focused = self.focusWidget()
        if focused is not None:
            focused.clearFocus()

    def _has_unsaved_changes(self) -> bool:
        return self.document != self._saved_state

    def _update_title(self):
        name = self._current_file.name if self._current_file else "Untitled"
        self.setWindowTitle(f"{name}[*] - Sketch2GUI")
        self.setWindowModified(self._has_unsaved_changes())

    def _confirm_save_changes(self, action: str) -> bool:
        """Ask before discarding edits; return False when the action is cancelled."""
        if not self._has_unsaved_changes():
            return True
        answer = QMessageBox.warning(
            self,
            "Unsaved changes",
            f"Save changes before {action}?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save_project()
        return answer == QMessageBox.StandardButton.Discard

    def _snapshot(self):
        if not self._undo_stack or self._undo_stack[-1] != self.document:
            self._undo_stack.append(self.document.snapshot())
            self._undo_stack = self._undo_stack[-self._history_limit:]
        self._redo_stack.clear()

    def undo(self):
        if not self._undo_stack or self._busy:
            return
        self._redo_stack.append(self.document)
        self.document = self._undo_stack.pop()
        self.selected_id = None
        self.selected_ids.clear()
        self._refresh_all()
        self.statusBar().showMessage("Undid the previous design change.", 2500)

    def redo(self):
        if not self._redo_stack or self._busy:
            return
        self._undo_stack.append(self.document)
        self.document = self._redo_stack.pop()
        self.selected_id = None
        self.selected_ids.clear()
        self._refresh_all()
        self.statusBar().showMessage("Redid the design change.", 2500)

    def add_stroke(self, stroke: Stroke):
        if self._busy:
            return
        existing_points = sum(len(item.points) for item in self.document.strokes)
        if (
            len(self.document.strokes) >= MAX_PROJECT_STROKES
            or len(stroke.points) > MAX_STROKE_POINTS
            or existing_points + len(stroke.points) > MAX_PROJECT_POINTS
        ):
            self.statusBar().showMessage(
                "Sketch size limit reached. Save this design and continue in a new project.", 5000
            )
            return
        self._snapshot()
        self.document.strokes.append(stroke)
        self.canvas.set_document(self.document)
        self.preview.update_strokes()
        self._refresh_code()
        self._refresh_edit_controls()
        self.statusBar().showMessage(
            f"Captured stroke · {len(self.document.strokes)} total. Interpret when you're ready.", 2500
        )

    def _refresh_selection_ui(self):
        valid_ids = {element.element_id for element in self.document.elements}
        self.selected_ids.intersection_update(valid_ids)
        if self.selected_id not in self.selected_ids:
            self.selected_id = next(
                (element.element_id for element in self.document.elements if element.element_id in self.selected_ids),
                None,
            )
        primary = self.document.element(self.selected_id)
        self.canvas.set_selected_many(self.selected_ids, self.selected_id)
        self.preview.set_selected_many(self.selected_ids, self.selected_id)
        self.properties.set_element(primary)
        self.delete_button.setEnabled(bool(self.selected_ids) and not self._busy)
        self.duplicate_button.setEnabled(bool(self.selected_ids) and not self._busy)
        self.align_button.setEnabled(len(self.selected_ids) >= 2 and not self._busy)
        self.tidy_button.setEnabled(len(self.document.elements) >= 2 and not self._busy)

    def toggle_selected_element(self, element_id):
        if element_id is None:
            return
        if self.document.element(element_id) is None:
            return
        if element_id in self.selected_ids:
            self.selected_ids.remove(element_id)
        else:
            self.selected_ids.add(element_id)
            self.selected_id = element_id
        if self.selected_id not in self.selected_ids:
            self.selected_id = next(
                (element.element_id for element in self.document.elements if element.element_id in self.selected_ids),
                None,
            )
        self._refresh_selection_ui()

    def commit_element_geometry(self, element_id: str, x: float, y: float, width: float, height: float):
        element = self.document.element(element_id)
        if element is None or self._busy:
            return
        # Cut off what's past the page, so the edges that weren't dragged stay where they are.
        right, bottom = x + width, y + height
        x = clamp(x, 0.0, self.document.width - 8.0)
        y = clamp(y, 0.0, self.document.height - 8.0)
        width = clamp(right - x, 8.0, self.document.width - x)
        height = clamp(bottom - y, 8.0, self.document.height - y)
        if (element.x, element.y, element.width, element.height) == (x, y, width, height):
            return
        self._snapshot()
        self.document.place(element, x, y, width, height)
        element.confirm()
        self.preview.update_geometry()
        self._refresh_all(rebuild_preview=False)
        self.statusBar().showMessage("Component size updated.", 2200)

    def move_selection(self, dx: float, dy: float):
        """Move the selected components and what's inside selected panels, stopping at the page edge."""
        moving = self.document.with_contents(self.selected_ids)
        if not moving or self._busy:
            return
        dx = clamp(dx, -min(e.x for e in moving), self.document.width - max(e.x + e.width for e in moving))
        dy = clamp(dy, -min(e.y for e in moving), self.document.height - max(e.y + e.height for e in moving))
        if dx == dy == 0:
            return
        self._snapshot()
        for element in moving:
            self.document.place(element, element.x + dx, element.y + dy, element.width, element.height)
            if element.element_id in self.selected_ids:
                element.confirm()
        self.preview.update_geometry()
        self._refresh_all(rebuild_preview=False)
        self.statusBar().showMessage(f"Moved {len(moving)} component(s).", 2200)

    def duplicate_selected_elements(self):
        if self._busy or not self.selected_ids:
            return
        selected = [e for e in self.document.elements if e.element_id in self.selected_ids]
        if not selected:
            return
        if len(self.document.elements) + len(selected) > MAX_PROJECT_ELEMENTS:
            self.statusBar().showMessage("Duplicating these components would exceed the project component limit.", 4000)
            return
        self._snapshot()
        created = self.document.duplicates(selected)
        self.document.elements.extend(created)
        self.selected_ids = {e.element_id for e in created}
        self.selected_id = created[-1].element_id
        self._refresh_all()
        self.statusBar().showMessage(f"Duplicated {len(created)} component(s).", 2200)

    def align_selected_elements(self):
        if self._busy or len(self.selected_ids) < 2:
            self.statusBar().showMessage("Hold Shift and select at least two components, then choose Align.", 3000)
            return

        chosen = [element for element in self.document.elements if element.element_id in self.selected_ids]
        if len(chosen) < 2:
            return
        anchor = next((element for element in chosen if element.element_id == self.selected_id), chosen[0])
        positions = self.document.aligned_positions(chosen, anchor, str(self.align_combo.currentData()))
        if positions is None:
            self.statusBar().showMessage(
                "The selection does not fit at that alignment. Move the anchor inward and try again.", 5000
            )
            return
        changes = [(element, x, y) for element, x, y in positions if (x, y) != (element.x, element.y)]
        if not changes:
            return

        self._snapshot()
        for element, x, y in changes:
            self.document.place(element, x, y, element.width, element.height)
            element.confirm()
        self.preview.update_geometry()
        self._refresh_all(rebuild_preview=False)
        self.statusBar().showMessage("Selected components aligned.", 2200)

    def tidy_layout(self):
        if self._busy:
            return
        bounds = tidy(self.document.elements)
        changes = [(element, *bounds[element.element_id]) for element in self.document.elements
                   if bounds[element.element_id] != (element.x, element.y, element.width, element.height)]
        if not changes:
            self.statusBar().showMessage("Everything already lines up.", 2200)
            return

        self._snapshot()
        for element, x, y, width, height in changes:
            x = clamp(x, 0, self.document.width - width)
            y = clamp(y, 0, self.document.height - height)
            self.document.place(element, x, y, width, height)
        self.preview.update_geometry()
        self._refresh_all(rebuild_preview=False)
        self.statusBar().showMessage("Layout tidied. Undo brings the old positions back.", 5000)

    def update_table_cells(self, element_id: str, cells: list[tuple[int, int]], value: str):
        element = self.document.element(element_id)
        if element is None or element.element_type != "table" or self._busy:
            return
        value = str(value)[:MAX_CELL_CHARS]
        changed = [(row, column) for row, column in cells
                   if 0 <= row < element.table_rows and 0 <= column < element.table_columns
                   and element.table_cells[row][column] != value]
        if not changed:
            return
        self._snapshot()
        for row, column in changed:
            element.table_cells[row][column] = value
        element.confirm()
        self._refresh_code()
        self.canvas.update()
        self._refresh_selection_ui()
        self._refresh_edit_controls()

    def add_created_element(self, element: UIElement):
        if self._busy:
            return
        if len(self.document.elements) >= MAX_PROJECT_ELEMENTS:
            self.statusBar().showMessage("Component limit reached for this project.", 4000)
            return
        self._snapshot()
        self.document.keep_on_canvas(element)
        self.document.elements.append(element)
        self.selected_id = element.element_id
        self.selected_ids = {element.element_id}
        self._refresh_all()
        self.statusBar().showMessage(f"Added {element.element_type.replace('_', ' ')}.", 2200)

    def _set_recognition_busy(self, busy: bool) -> None:
        """Keep all controls consistent while the background OCR worker is active."""
        self._busy = busy
        self.canvas.drawing_enabled = not busy
        for control in (
            self.canvas, self.preview, self.properties, self.interpret_button,
            self.clear_button, self.save_button, self.save_as_button, self.save_action, self.save_as_action,
            self.open_button, self.export_button, self.delete_button, self.sample_button,
            self.engine_combo, self.drawing_tool_combo, self.snap_checkbox,
            self.duplicate_button, self.align_combo, self.align_button, self.tidy_button,
        ):
            control.setEnabled(not busy)
        self._refresh_edit_controls()

    def interpret_sketch(self):
        if self._busy:
            return
        if not self.document.strokes:
            QMessageBox.information(
                self, "Nothing to interpret", "Draw a few shapes or labels on the left canvas first."
            )
            return

        engine = str(self.engine_combo.currentData())
        self._pending_before = self.document.snapshot()
        self._pending_engine = engine
        worker = InterpretWorker(self._pending_before, engine)
        worker.signals.finished.connect(self._interpret_finished)
        self._worker = worker
        self._set_recognition_busy(True)
        if engine == "off":
            self.statusBar().showMessage("Interpreting sketch geometry…")
        else:
            self.statusBar().showMessage(
                "Loading OCR model and interpreting sketch. First use may download model files…"
            )
        self._pool.start(worker)

    def _interpret_finished(self, result, error, grouping_skipped):
        engine = self._pending_engine or "off"
        before = self._pending_before
        self._worker = None
        self._pending_engine = None
        self._pending_before = None
        self._set_recognition_busy(False)
        if result is None:
            self._refresh_all()
            suggestion = (
                "Switch OCR off to try geometry-only recognition."
                if engine != "off"
                else "Your sketch is unchanged. You can try again with a simpler drawing."
            )
            QMessageBox.warning(self, "Sketch interpretation failed", f"{error}\n\n{suggestion}")
            self.statusBar().showMessage("Recognition failed; your sketch has been kept.", 5000)
            return

        assert before is not None
        merged_elements = preserve_manual_edits(before.elements, result)
        if len(merged_elements) > MAX_PROJECT_ELEMENTS:
            self._refresh_all()
            QMessageBox.warning(
                self, "Too many components",
                "This interpretation would exceed the project component limit. "
                "Your previous components and original sketch have been kept.",
            )
            return
        # Every detection gets a new id, so compare the rest.
        if [replace(e, element_id="") for e in merged_elements] != [replace(e, element_id="") for e in before.elements]:
            self._snapshot()
            self.document.elements = merged_elements
            self.selected_id = None
            self.selected_ids.clear()
        self._refresh_all()
        count = sum(element.needs_review for element in self.document.elements)
        self.statusBar().showMessage(
            f"Interpreted sketch · {len(self.document.elements)} components, {count} to review.", 5000
        )
        if grouping_skipped:
            self.statusBar().showMessage("Too many lines to group them into boxes or tables.", 10000)
        if error:
            QMessageBox.warning(
                self, "OCR failed",
                f"{error}\n\nGeometry suggestions are available. Some labels may be missing.",
            )

    def update_preview_text(self, element_id: str, value: str):
        element = self.document.element(element_id)
        if element is None or element.text == value or self._busy:
            return
        self._snapshot()
        element.text = value
        element.confirm()
        # The field already shows the new text. Rebuilding the preview here would
        # drop its focus or lose the click on the next field.
        self._refresh_code()
        self.canvas.set_document(self.document)
        self._refresh_selection_ui()
        self._refresh_edit_controls()
        self.statusBar().showMessage("Text field updated.", 2200)

    def select_element(self, element_id):
        self.selected_id = element_id
        self.selected_ids = {element_id} if element_id else set()
        self._refresh_selection_ui()

    def change_element_property(self, field: str, value):
        """Validate one property edit before recording it in undo history."""
        if self._busy:
            return
        element = self.document.element(self.selected_id)
        if element is None:
            return

        if field == "element_type":
            if value not in COMPONENT_NAMES or value == element.element_type:
                return
            self._snapshot()
            element.set_type(value)
        else:
            try:
                updates = self.document.edited_values(element, field, value)
            except (TypeError, ValueError, OverflowError):
                return
            if all(getattr(element, name) == new_value for name, new_value in updates.items()):
                self.properties.set_element(element)
                return
            self._snapshot()
            if field in ("x", "y", "width", "height"):
                self.document.place(element, **updates)
            else:
                for name, new_value in updates.items():
                    setattr(element, name, new_value)
            element.confirm()
        if field == "element_type":
            self._refresh_all()
        else:
            # A click that ends the typing lands after this, so its widget has to stay.
            if field in ("x", "y", "width", "height"):
                self.preview.update_geometry()
            else:
                self.preview.update_element(element)
            self._refresh_all(rebuild_preview=False)
        self.statusBar().showMessage("Component updated · preview and code synchronized.", 2200)

    def select_next_uncertain(self):
        uncertain = [e for e in self.document.elements if e.needs_review]
        if not uncertain:
            self.statusBar().showMessage("No components currently need review.", 2500)
            return
        current_index = next((i for i, e in enumerate(uncertain) if e.element_id == self.selected_id), -1)
        next_element = uncertain[(current_index + 1) % len(uncertain)]
        self.select_element(next_element.element_id)
        self.statusBar().showMessage("Check this component. Choose Looks right in the Properties panel, or change its type.", 3000)

    def delete_selected_element(self):
        if self._busy or not self.selected_ids:
            return
        removed = [element for element in self.document.elements if element.element_id in self.selected_ids]
        if not removed:
            return
        kept = [element for element in self.document.elements if element.element_id not in self.selected_ids]
        kept_ids = {stroke_id for element in kept for stroke_id in element.source_stroke_ids}
        source_ids = {stroke_id for element in removed for stroke_id in element.source_stroke_ids} - kept_ids
        remove_strokes = False
        if source_ids:
            answer = QMessageBox.question(
                self, "Delete components",
                "Delete the original strokes too? Choose No to keep them as freehand drawing.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer == QMessageBox.StandardButton.Cancel:
                return
            remove_strokes = answer == QMessageBox.StandardButton.Yes
        self._snapshot()
        self.document.elements = kept
        if remove_strokes:
            self.document.strokes = [
                stroke for stroke in self.document.strokes if stroke.stroke_id not in source_ids
            ]
        self.selected_ids.clear()
        self.selected_id = None
        self._refresh_all()
        self.statusBar().showMessage(f"Deleted {len(removed)} component(s). Undo restores them.", 2500)

    def clear_drawing(self):
        if self._busy:
            return
        if not self.document.strokes and not self.document.elements:
            return
        answer = QMessageBox.question(self, "Clear current design", "Remove all strokes and detected components from this design?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._snapshot()
        self.document.strokes.clear()
        self.document.elements.clear()
        self.selected_id = None
        self._refresh_all()
        self.statusBar().showMessage("Drawing cleared.", 2500)

    def save_project(self):
        self._commit_typing()
        if self._current_file is None:
            return self.save_project_as()
        return self._write_project(self._current_file)

    def save_project_as(self):
        self._commit_typing()
        default = str(self._current_file or (Path.home() / "Sketch2GUI-project.json"))
        path, _ = QFileDialog.getSaveFileName(self, "Save Sketch2GUI project", default, "Sketch2GUI project (*.json)")
        if not path:
            return False
        if not path.lower().endswith(".json"):
            path += ".json"
        return self._write_project(Path(path))

    def _write_project(self, target: Path) -> bool:
        previous_name = self.document.name
        self.document.name = target.stem
        try:
            write_project(target, self.document)
        except (OSError, TypeError, ValueError) as exc:
            self.document.name = previous_name
            QMessageBox.critical(self, "Could not save project", str(exc))
            return False
        self._current_file = target
        # The name follows the file, so undo and redo mustn't bring back an old one.
        for state in (*self._undo_stack, *self._redo_stack):
            state.name = target.stem
        self._refresh_code()
        self._saved_state = self.document.snapshot()
        self._update_title()
        self.statusBar().showMessage(f"Saved project to {target}", 4000)
        return True

    def open_project(self):
        if self._busy:
            return
        self._commit_typing()
        path, _ = QFileDialog.getOpenFileName(self, "Open Sketch2GUI project", str(Path.home()), "Sketch2GUI project (*.json)")
        if not path:
            return
        if not self._confirm_save_changes("opening another project"):
            return
        try:
            new_document = read_project(Path(path))
        except (OSError, ValueError, TypeError, OverflowError, RecursionError) as exc:
            QMessageBox.critical(self, "Could not open project", str(exc))
            return
        self._undo_stack.clear()
        self._redo_stack.clear()
        self.document = new_document
        self._saved_state = self.document.snapshot()
        self._current_file = Path(path)
        self.selected_id = None
        self.selected_ids.clear()
        self._refresh_all()
        self.statusBar().showMessage(f"Opened {Path(path).name}", 3000)

    def export_python(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export generated Python", str(Path.home() / "generated_gui.py"), "Python source (*.py)")
        if not path:
            return
        if not path.lower().endswith(".py"):
            path += ".py"
        try:
            write_text(Path(path), generate_python(self.document))
            self.statusBar().showMessage(f"Exported Python source to {path}", 4000)
        except (OSError, TypeError, ValueError) as exc:
            QMessageBox.critical(self, "Could not export Python", str(exc))

    def save_ocr_sample(self):
        """Save the current canvas strokes as a labeled OCR benchmark sample."""
        if not self.document.strokes:
            QMessageBox.information(self, "No handwriting", "Draw one word or short phrase on an otherwise empty canvas first.")
            return
        truth, ok = QInputDialog.getText(self, "Label OCR sample", "What text did you draw? (ground truth)")
        if not ok or not truth.strip():
            return
        folder = Path.cwd() / "benchmark" / "samples"
        if not folder.is_dir():
            # The packaged app has no benchmark folder, and a new build replaces its own folder.
            folder = Path.home()
        suggested = folder / f"sample_{time.time_ns()}.png"
        path, _ = QFileDialog.getSaveFileName(self, "Save labeled OCR sample", str(suggested), "PNG image (*.png)")
        if not path:
            return
        if not path.lower().endswith(".png"):
            path += ".png"
        try:
            image = render_strokes(self.document.strokes)
            target = Path(path)
            write_labeled_sample(image, target, truth.strip())
            QMessageBox.information(self, "Sample saved", f"Saved image and expected text:\n{target}\n{target.with_suffix('.txt')}\n\nCollect the same set of samples before comparing OCR engines.")
        except FileExistsError:
            QMessageBox.critical(self, "Could not save sample", "The image or label already exists. Choose a new filename.")
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "Could not save sample", str(exc))

    def _refresh_all(self, *, rebuild_preview: bool = True):
        """Refresh the document views, then update shared selection state once."""
        self.canvas.set_document(self.document)
        if rebuild_preview:
            self.preview.set_design(self.document, self.selected_id)
        self._refresh_code()
        self._refresh_edit_controls()
        self._refresh_selection_ui()

    def _refresh_edit_controls(self):
        self.undo_button.setEnabled(bool(self._undo_stack) and not self._busy)
        self.redo_button.setEnabled(bool(self._redo_stack) and not self._busy)
        uncertain_count = sum(element.needs_review for element in self.document.elements)
        self.review_button.setText(f"{uncertain_count} to review")
        self.review_button.setEnabled(uncertain_count > 0 and not self._busy)

    def _refresh_code(self):
        self._update_title()
        if sum(len(stroke.points) for stroke in self.document.strokes) >= CODE_REFRESH_POINT_LIMIT:
            self._code_timer.start()
            return
        self._code_timer.stop()
        self._update_code_editor()

    def _update_code_editor(self):
        self.code_editor.show_code(generate_python(self.document))

    def closeEvent(self, event):
        self._commit_typing()
        if self._busy:
            answer = QMessageBox.question(self, "Recognition in progress", "OCR is still running. Close the app anyway?")
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        if not self._confirm_save_changes("closing Sketch2GUI"):
            event.ignore()
            return
        event.accept()
