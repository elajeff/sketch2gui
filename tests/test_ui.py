import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QCloseEvent, QColor, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QMessageBox, QPushButton, QTableWidget

from sketch2gui.codegen import generate_python
from sketch2gui.geometry import recognize_sketch, stroke_bounds
from sketch2gui.models import MAX_CELL_CHARS, DesignDocument, Stroke, UIElement, preserve_manual_edits
from sketch2gui.ui.main_window import MainWindow
from tests.helpers import rectangle


class MainWindowEditingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = MainWindow()
        self.element = UIElement("panel", 20, 30, 180, 90, confidence=0.3,
                                 alternatives=["button", "search_field"])
        self.show_elements(self.element)

    def tearDown(self):
        # Explicitly destroy each top-level Qt window before the shared
        # QApplication is torn down at interpreter exit. close() alone
        # only hides a QWidget unless WA_DeleteOnClose is enabled.
        window = self.window
        # Tests may intentionally leave edits unsaved; don't open a modal dialog in teardown.
        window._saved_state = window.document.snapshot()
        window.close()
        window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.window = None

    def show_elements(self, *elements):
        self.window.document.elements = list(elements)
        self.window._refresh_all()

    def test_dropdown_shows_its_word_and_the_choices_typed_in_properties(self):
        dropdown = UIElement("button", 20, 30, 180, 40, text="Size")
        self.show_elements(dropdown)
        self.window.select_element(dropdown.element_id)
        properties = self.window.properties
        properties.type_combo.setCurrentIndex(properties.type_combo.findData("dropdown"))
        properties.options_edit.setText("Small, Large,")
        properties.options_edit.editingFinished.emit()

        preview_dropdown = self.window.preview._widgets[0]
        self.assertIsInstance(preview_dropdown, QComboBox)
        self.assertEqual(
            [preview_dropdown.itemText(index) for index in range(preview_dropdown.count())],
            ["Size", "Small", "Large"],
        )
        self.assertIn("addItems(['Size', 'Small', 'Large'])", self.window.code_editor.toPlainText())
        reopened = DesignDocument.from_dict(self.window.document.to_dict())
        self.assertEqual(reopened.elements[0].options, ["Small", "Large"])

    def test_component_text_is_shown_as_typed(self):
        self.show_elements(UIElement("button", 20, 20, 160, 40, text="Q&A"),
                           UIElement("label", 20, 80, 160, 30, text="<b>Name</b>"))
        button, label = self.window.preview._widgets

        # A single "&" would be taken as a keyboard shortcut and left out.
        self.assertTrue(button.shortcut().isEmpty())
        self.assertEqual(label.textFormat(), Qt.TextFormat.PlainText)
        source = generate_python(self.window.document)
        self.assertIn("QPushButton('Q&&A', self)", source)
        self.assertIn("widget_2.setTextFormat(Qt.TextFormat.PlainText)", source)

    def test_component_type_edit_updates_review_preview_and_code(self):
        self.window.select_element(self.element.element_id)
        self.assertEqual(self.window.review_button.text(), "1 to review")

        index = self.window.properties.type_combo.findData("search_field")
        self.window.properties.type_combo.setCurrentIndex(index)

        updated = self.window.document.elements[0]
        self.assertEqual(updated.element_type, "search_field")
        self.assertTrue(updated.confirmed)
        self.assertEqual(self.window.review_button.text(), "0 to review")
        self.assertIsInstance(self.window.preview._widgets[0], QLineEdit)
        self.assertIn("QLineEdit", self.window.code_editor.toPlainText())

    def test_preview_text_stays_dark_under_a_dark_system_palette(self):
        light = self.app.palette()
        dark = QPalette(light)
        for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text):
            dark.setColor(role, QColor("white"))
        self.app.setPalette(dark)
        self.addCleanup(self.app.setPalette, light)
        self.show_elements(UIElement("checkbox", 20, 30, 300, 60, text="Remember me"))
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()

        image = self.window.preview._widgets[0].grab().toImage()
        # Skip the tick box on the left and look only at the text.
        darkest = min(image.pixelColor(x, y).lightness()
                      for x in range(30, image.width()) for y in range(image.height()))

        self.assertLess(darkest, 150)

    def test_ticking_a_checkbox_in_properties_shows_in_the_preview(self):
        checkbox = UIElement("checkbox", 20, 30, 300, 60, text="Remember me")
        self.show_elements(checkbox)
        self.window.select_element(checkbox.element_id)
        before = self.window.preview._widgets[0].grab().toImage()

        self.window.properties.checked_box.click()

        self.assertTrue(self.window.document.elements[0].checked)
        self.assertNotEqual(self.window.preview._widgets[0].grab().toImage(), before)
        self.window.undo()
        self.assertFalse(self.window.document.elements[0].checked)

    def test_preview_click_selects_component_without_activating_it(self):
        button = UIElement("button", 20, 30, 180, 45, text="Run")
        self.show_elements(button)
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()
        preview_button = self.window.preview._widgets[0]
        activations = []
        preview_button.clicked.connect(lambda: activations.append(True))

        QTest.mouseClick(preview_button, Qt.MouseButton.LeftButton)

        self.assertEqual(self.window.selected_id, button.element_id)
        self.assertEqual(activations, [])

    def test_delete_after_shift_click_in_the_preview_removes_the_selection(self):
        for kind in ("text_field", "table"):
            with self.subTest(kind=kind):
                self.show_elements(UIElement("text_field", 20, 20, 300, 40, text="First"),
                                   UIElement(kind, 20, 100, 300, 200))
                self.window.show()
                self.window.activateWindow()
                self.app.processEvents()
                first, second = self.window.preview._widgets
                second = second.viewport() if kind == "table" else second
                QTest.mouseClick(first, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
                QTest.mouseClick(second, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, QPoint(10, 10))

                QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Delete)

                self.assertEqual(self.window.document.elements, [])

    def test_review_button_cycles_through_uncertain_components(self):
        second = UIElement("button", 240, 30, 130, 42, confidence=0.4)
        self.window.document.elements.append(second)
        self.window._refresh_all()

        self.window.review_button.click()
        self.assertEqual(self.window.selected_id, self.element.element_id)
        self.window.review_button.click()
        self.assertEqual(self.window.selected_id, second.element_id)

    def test_accepting_a_guess_confirms_it_without_changing_it(self):
        self.window.select_element(self.element.element_id)
        self.window.properties.accept_button.click()

        self.assertTrue(self.element.confirmed)
        self.assertEqual(self.element.element_type, "panel")
        self.assertEqual(self.window.review_button.text(), "0 to review")
        self.assertTrue(self.window.properties.accept_button.isHidden())

        self.window.undo()
        self.assertEqual(self.window.review_button.text(), "1 to review")

    def test_paddle_is_default_when_both_optional_packages_are_available(self):
        from sketch2gui.ui import main_window

        with patch.object(main_window.importlib.util, "find_spec", return_value=object()):
            window = MainWindow()
        try:
            self.assertEqual(window.engine_combo.currentData(), "paddle")
        finally:
            window.close()
            window.deleteLater()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

    def test_text_and_placeholder_edits_update_the_preview_and_generated_source(self):
        button = UIElement("button", 20, 30, 180, 45, text="Submit")
        self.show_elements(button)
        self.window.select_element(button.element_id)
        self.window.properties.text_edit.setText("Continue")
        self.window.properties.text_edit.editingFinished.emit()

        self.assertEqual(self.window.document.elements[0].text, "Continue")
        self.assertEqual(self.window.preview._widgets[0].text(), "Continue")
        self.assertIn("Continue", self.window.code_editor.toPlainText())

        search = UIElement("search_field", 20, 90, 180, 36, placeholder="Search")
        self.show_elements(search)
        self.window.select_element(search.element_id)
        self.window.properties.placeholder_edit.setText("Find accounts")
        self.window.properties.placeholder_edit.editingFinished.emit()
        self.assertEqual(self.window.preview._widgets[0].placeholderText(), "Find accounts")
        self.assertIn("Find accounts", self.window.code_editor.toPlainText())

    def test_password_placeholder_hides_the_typed_text(self):
        field = UIElement("text_field", 20, 90, 180, 36, placeholder="Email")
        self.show_elements(field)
        self.window.select_element(field.element_id)
        for placeholder, mode in (("Confirm Password", QLineEdit.EchoMode.Password), ("Name", QLineEdit.EchoMode.Normal)):
            with self.subTest(placeholder=placeholder):
                self.window.properties.placeholder_edit.setText(placeholder)
                self.window.properties.placeholder_edit.editingFinished.emit()

                self.assertEqual(self.window.preview._widgets[0].echoMode(), mode)
                namespace = {"__name__": "generated"}
                exec(generate_python(self.window.document), namespace)
                generated = namespace["GeneratedWindow"]()
                self.addCleanup(generated.deleteLater)
                self.assertEqual(generated.findChild(QLineEdit).echoMode(), mode)

    def test_delete_button_removes_selected_component_and_undo_restores_it(self):
        self.window.select_element(self.element.element_id)
        self.assertTrue(self.window.delete_button.isEnabled())

        self.window.delete_button.click()
        self.assertEqual(self.window.document.elements, [])
        self.assertTrue(self.window.undo_button.isEnabled())

        self.window.undo_button.click()
        self.assertEqual(len(self.window.document.elements), 1)
        self.assertEqual(self.window.document.elements[0].element_id, self.element.element_id)
        self.assertTrue(self.window.redo_button.isEnabled())
        self.window.redo_button.click()
        self.assertEqual(self.window.document.elements, [])
        self.window.undo_button.click()
        self.assertEqual(len(self.window.document.elements), 1)

    def test_delete_in_the_code_panel_keeps_the_selected_component(self):
        self.window.show()
        self.window.activateWindow()
        self.app.processEvents()
        self.window.select_element(self.element.element_id)
        self.window.code_editor.setFocus()

        QTest.keyClick(self.window.code_editor, Qt.Key.Key_Delete)

        self.assertEqual(self.window.document.elements, [self.element])

    def test_recognized_component_can_be_deleted_with_its_strokes(self):
        stroke = Stroke([(20, 30), (180, 30)])
        self.window.document.strokes = [stroke]
        self.element.source_stroke_ids = [stroke.stroke_id]
        self.window.select_element(self.element.element_id)

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            self.window.delete_button.click()
        self.assertEqual(self.window.document.strokes, [stroke])
        self.window.undo()
        self.window.select_element(self.element.element_id)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            self.window.delete_button.click()
        self.assertEqual(self.window.document.elements, [])
        self.assertEqual(self.window.document.strokes, [])
        self.assertNotIn("_sketch_strokes", self.window.code_editor.toPlainText())
        self.window.undo()
        self.assertEqual(self.window.document.strokes, [stroke])
        self.assertEqual(len(self.window.document.elements), 1)

    def test_save_open_and_export_file_actions_preserve_the_design(self):
        self.window.document.strokes = [Stroke([(10, 15), (25, 30)], stroke_id="original-stroke")]
        self.window.document.elements = [UIElement(
            "button", 40, 50, 140, 42, text="Open project", confirmed=True, source_stroke_ids=["original-stroke"],
        )]
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
            project_path = Path(folder) / "smoke-project.json"
            with patch("sketch2gui.ui.main_window.QFileDialog.getSaveFileName",
                       return_value=(str(project_path), "")):
                self.window.save_project()
            saved = json.loads(project_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["strokes"][0]["id"], "original-stroke")
            self.assertTrue(saved["elements"][0]["confirmed"])

            self.window.document.elements.clear()
            self.window._refresh_all()
            with patch("sketch2gui.ui.main_window.QMessageBox.warning",
                       return_value=QMessageBox.StandardButton.Discard):
                with patch("sketch2gui.ui.main_window.QFileDialog.getOpenFileName",
                           return_value=(str(project_path), "")):
                    self.window.open_project()
            self.assertEqual(len(self.window.document.elements), 1)
            self.assertEqual(self.window.document.strokes[0].stroke_id, "original-stroke")

            python_path = Path(folder) / "generated_gui.py"
            with patch("sketch2gui.ui.main_window.QFileDialog.getSaveFileName",
                       return_value=(str(python_path), "")):
                self.window.export_python()
            exported = python_path.read_text(encoding="utf-8")
            compile(exported, str(python_path), "exec")
            self.assertIn("Open project", exported)

    def test_save_writes_to_the_current_file_and_title_marks_unsaved_changes(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
            project_path = Path(folder) / "titled.json"
            with patch("sketch2gui.ui.main_window.QFileDialog.getSaveFileName",
                       return_value=(str(project_path), "")):
                self.window.save_project()
            self.assertIn("titled.json", self.window.windowTitle())
            self.assertFalse(self.window.isWindowModified())

            self.window.add_stroke(Stroke([(10, 15), (25, 30)], stroke_id="later-stroke"))
            self.assertTrue(self.window.isWindowModified())

            with patch("sketch2gui.ui.main_window.QFileDialog.getSaveFileName") as dialog:
                self.window.save_project()
            dialog.assert_not_called()
            saved = json.loads(project_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["strokes"][0]["id"], "later-stroke")
            self.assertFalse(self.window.isWindowModified())

    def test_undo_after_saving_keeps_the_project_name(self):
        with tempfile.TemporaryDirectory() as folder:
            self.window.add_stroke(Stroke([(10, 15), (25, 30)]))
            with patch("sketch2gui.ui.main_window.QFileDialog.getSaveFileName",
                       return_value=(str(Path(folder) / "login.json"), "")):
                self.window.save_project()

        self.window.undo()

        self.assertEqual(self.window.document.name, "login")
        self.assertIn("setWindowTitle('login')", self.window.code_editor.toPlainText())

    def type_label(self, text):
        """Type into the Text field and leave the cursor there."""
        self.window.show()
        self.window.activateWindow()
        self.app.processEvents()
        self.window.select_element(self.element.element_id)
        field = self.window.properties.text_edit
        field.setFocus()
        QTest.keyClicks(field, text)

    def test_clicking_the_canvas_keeps_the_typed_label(self):
        self.type_label("Login")
        QTest.mouseClick(self.window.canvas, Qt.MouseButton.LeftButton, pos=self.window.canvas.rect().center())
        self.assertEqual(self.element.text, "Login")

    def test_saving_includes_the_label_being_typed(self):
        with tempfile.TemporaryDirectory() as folder:
            self.window._current_file = Path(folder) / "design.json"
            self.type_label("Login")
            self.window.save_action.trigger()
            saved = json.loads(self.window._current_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["elements"][0]["text"], "Login")

    def test_closing_asks_about_the_label_being_typed(self):
        self.window._saved_state = self.window.document.snapshot()
        self.type_label("Login")
        with patch("sketch2gui.ui.main_window.QMessageBox.warning",
                   return_value=QMessageBox.StandardButton.Cancel) as warning:
            self.window.close()
        warning.assert_called_once()

    def test_open_project_cancel_preserves_unsaved_changes(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
            project_path = Path(folder) / "replacement.json"
            replacement = DesignDocument(elements=[UIElement("button", 10, 20, 120, 36, text="Replacement")])
            project_path.write_text(json.dumps(replacement.to_dict()), encoding="utf-8")

            with patch("sketch2gui.ui.main_window.QFileDialog.getOpenFileName",
                       return_value=(str(project_path), "")):
                with patch("sketch2gui.ui.main_window.QMessageBox.warning",
                           return_value=QMessageBox.StandardButton.Cancel):
                    self.window.open_project()

        self.assertEqual([item.element_id for item in self.window.document.elements], [self.element.element_id])
        self.assertTrue(self.window._has_unsaved_changes())

    def test_open_project_discard_replaces_unsaved_changes(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
            project_path = Path(folder) / "replacement.json"
            replacement = DesignDocument(elements=[UIElement("button", 10, 20, 120, 36, text="Replacement")])
            project_path.write_text(json.dumps(replacement.to_dict()), encoding="utf-8")

            with patch("sketch2gui.ui.main_window.QFileDialog.getOpenFileName",
                       return_value=(str(project_path), "")):
                with patch("sketch2gui.ui.main_window.QMessageBox.warning",
                           return_value=QMessageBox.StandardButton.Discard):
                    self.window.open_project()

        self.assertEqual(len(self.window.document.elements), 1)
        self.assertEqual(self.window.document.elements[0].text, "Replacement")
        self.assertFalse(self.window._has_unsaved_changes())
        self.assertFalse(self.window.undo_button.isEnabled())

    def test_saving_while_reopening_the_current_file_loads_the_saved_work(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
            project_path = Path(folder) / "same.json"
            self.assertTrue(self.window._write_project(project_path))
            self.element.text = "Changed"
            with patch("sketch2gui.ui.main_window.QFileDialog.getOpenFileName",
                       return_value=(str(project_path), "")), \
                 patch("sketch2gui.ui.main_window.QMessageBox.warning",
                       return_value=QMessageBox.StandardButton.Save):
                self.window.open_project()

            self.assertEqual(self.window.document.elements[0].text, "Changed")

    def test_close_can_be_cancelled_when_changes_are_unsaved(self):
        event = QCloseEvent()
        with patch("sketch2gui.ui.main_window.QMessageBox.warning",
                   return_value=QMessageBox.StandardButton.Cancel):
            self.window.closeEvent(event)

        self.assertFalse(event.isAccepted())
        self.assertTrue(self.window._has_unsaved_changes())

    def test_close_can_save_unsaved_changes_before_exiting(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
            project_path = Path(folder) / "save-before-close.json"
            event = QCloseEvent()
            with patch("sketch2gui.ui.main_window.QMessageBox.warning",
                       return_value=QMessageBox.StandardButton.Save):
                with patch("sketch2gui.ui.main_window.QFileDialog.getSaveFileName",
                           return_value=(str(project_path), "")):
                    self.window.closeEvent(event)

            self.assertTrue(event.isAccepted())
            self.assertTrue(project_path.is_file())
            self.assertFalse(self.window._has_unsaved_changes())

    def test_oversized_save_preserves_existing_file_and_unsaved_design(self):
        with tempfile.TemporaryDirectory() as folder:
            project_path = Path(folder) / "existing.json"
            project_path.write_text("original", encoding="utf-8")
            previous_name = self.window.document.name
            with patch("sketch2gui.project_file.MAX_PROJECT_FILE_BYTES", 1), \
                 patch("sketch2gui.ui.main_window.QFileDialog.getSaveFileName",
                       return_value=(str(project_path), "")), \
                 patch("sketch2gui.ui.main_window.QMessageBox.critical") as error:
                self.assertFalse(self.window.save_project())
            self.assertEqual(project_path.read_text(encoding="utf-8"), "original")
            self.assertEqual(self.window.document.name, previous_name)
            self.assertTrue(self.window._has_unsaved_changes())
            error.assert_called_once()

    def test_malformed_project_does_not_replace_the_current_design(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
            project_path = Path(folder) / "malformed.json"
            project_path.write_text('{"format":"sketch2gui","elements":{}}', encoding="utf-8")
            with patch("sketch2gui.ui.main_window.QFileDialog.getOpenFileName",
                       return_value=(str(project_path), "")), \
                 patch("sketch2gui.ui.main_window.QMessageBox.warning",
                       return_value=QMessageBox.StandardButton.Discard), \
                 patch("sketch2gui.ui.main_window.QMessageBox.critical") as show_error:
                self.window.open_project()

            show_error.assert_called_once()
            self.assertEqual(len(self.window.document.elements), 1)
            self.assertEqual(self.window.document.elements[0].element_id, self.element.element_id)

    def test_sample_capture_does_not_overwrite_existing_image_or_truth(self):
        self.window.document.strokes = [Stroke([(10, 10), (50, 40)])]
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
            image_path = Path(folder) / "existing.png"
            truth_path = image_path.with_suffix(".txt")
            Image.new("RGB", (8, 8), "white").save(image_path)
            original_image = image_path.read_bytes()
            truth_path.write_text("Original label", encoding="utf-8")
            with patch("sketch2gui.ui.main_window.QInputDialog.getText",
                       return_value=("Replacement label", True)), \
                 patch("sketch2gui.ui.main_window.QFileDialog.getSaveFileName",
                       return_value=(str(image_path), "")), \
                 patch("sketch2gui.ui.main_window.QMessageBox.critical") as show_error:
                self.window.save_ocr_sample()

            show_error.assert_called_once()
            self.assertEqual(image_path.read_bytes(), original_image)
            self.assertEqual(truth_path.read_text(encoding="utf-8"), "Original label")

    def test_samples_go_to_the_home_folder_without_a_benchmark_folder(self):
        self.window.document.strokes = [Stroke([(10, 10), (50, 40)])]
        with tempfile.TemporaryDirectory() as folder:
            samples = Path(folder) / "benchmark" / "samples"
            for expected in (Path.home(), samples):
                with patch("sketch2gui.ui.main_window.Path.cwd", return_value=Path(folder)), \
                     patch("sketch2gui.ui.main_window.QInputDialog.getText", return_value=("Name", True)), \
                     patch("sketch2gui.ui.main_window.QFileDialog.getSaveFileName", return_value=("", "")) as dialog:
                    self.window.save_ocr_sample()
                self.assertEqual(Path(dialog.call_args.args[2]).parent, expected)
                samples.mkdir(parents=True, exist_ok=True)

    def test_new_freehand_stroke_updates_preview_without_interpretation(self):
        self.show_elements()
        stroke = Stroke([(80, 100), (180, 100)], width=3.0)
        self.window.add_stroke(stroke)
        self.assertEqual(self.window.preview.document.strokes, [stroke])
        self.assertIn("self._sketch_strokes", self.window.code_editor.toPlainText())
        self.assertTrue(self.window.undo_button.isEnabled())
        self.window.undo_button.click()
        self.assertTrue(self.window.redo_button.isEnabled())
        self.window.add_stroke(stroke)
        self.assertFalse(self.window.redo_button.isEnabled())

    def test_freehand_release_without_intermediate_mouse_move_updates_generated_code(self):
        self.show_elements()
        code_before = self.window.code_editor.toPlainText()
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()

        scale, ox, oy = self.window.canvas._canvas_transform()
        # Deliberately send press/release only, without a mouse-move event.
        QTest.mousePress(self.window.canvas, Qt.MouseButton.LeftButton, pos=QPoint(round(45 * scale + ox), round(45 * scale + oy)))
        QTest.mouseRelease(self.window.canvas, Qt.MouseButton.LeftButton, pos=QPoint(round(170 * scale + ox), round(130 * scale + oy)))
        self.app.processEvents()

        self.assertEqual(len(self.window.document.strokes), 1)
        generated = self.window.code_editor.toPlainText()
        self.assertNotEqual(generated, code_before)
        self.assertIn("self._sketch_strokes = [", generated)

    def test_canvas_keeps_the_design_proportions(self):
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()
        canvas = self.window.canvas
        left, top = canvas._widget_to_document(QPoint(100, 200))
        right, bottom = canvas._widget_to_document(QPoint(200, 300))
        self.assertAlmostEqual(right - left, bottom - top)

    def test_adding_a_stroke_preserves_existing_preview_controls(self):
        button = UIElement("button", 30, 40, 140, 42, text="Keep me")
        self.show_elements(button)
        original_widget = self.window.preview._widgets[0]

        self.window.add_stroke(Stroke([(80, 100), (180, 100)]))

        self.assertIs(self.window.preview._widgets[0], original_widget)
        self.assertEqual(self.window.preview.document.strokes, self.window.document.strokes)
        self.assertEqual(self.window.preview._widgets[0].text(), "Keep me")

    def test_failed_ocr_sample_write_leaves_no_partial_files(self):
        self.window.document.strokes = [Stroke([(10, 10), (50, 40)])]
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
            image_path = Path(folder) / "failed-sample.png"
            broken_image = Mock()
            broken_image.save.side_effect = OSError("disk full")
            with patch("sketch2gui.ui.main_window.QInputDialog.getText",
                       return_value=("Sample label", True)), \
                 patch("sketch2gui.ui.main_window.QFileDialog.getSaveFileName",
                       return_value=(str(image_path), "")), \
                 patch("sketch2gui.ui.main_window.render_strokes", return_value=broken_image), \
                 patch("sketch2gui.ui.main_window.QMessageBox.critical") as show_error:
                self.window.save_ocr_sample()

            show_error.assert_called_once()
            self.assertFalse(image_path.exists())
            self.assertFalse(image_path.with_suffix(".txt").exists())

    def test_recognition_disables_review_and_save_controls(self):
        self.window.document.elements = [
            UIElement("button", 20, 30, 120, 40, confidence=0.4)
        ]
        self.window._refresh_all()
        self.assertTrue(self.window.review_button.isEnabled())

        self.window._set_recognition_busy(True)
        self.assertFalse(self.window.review_button.isEnabled())
        self.assertFalse(self.window.save_as_button.isEnabled())
        self.assertFalse(self.window.save_action.isEnabled())
        self.assertFalse(self.window.save_as_action.isEnabled())

        self.window._set_recognition_busy(False)
        self.window._refresh_all()
        self.assertTrue(self.window.review_button.isEnabled())
        self.assertTrue(self.window.save_as_action.isEnabled())

    def test_freehand_art_is_visible_in_preview(self):
        self.window.document.elements = []
        self.window.document.strokes = [Stroke([(80, 100), (180, 100)], width=3.0)]
        self.window._refresh_all()
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()

        preview = self.window.preview
        image = preview.grab().toImage()
        scale = min(
            image.width() / max(self.window.document.width, 1),
            image.height() / max(self.window.document.height, 1),
        )
        offset_x = max(0, round((image.width() - self.window.document.width * scale) / 2))
        offset_y = max(0, round((image.height() - self.window.document.height * scale) / 2))
        pixel = image.pixelColor(round(offset_x + 130 * scale), round(offset_y + 100 * scale))
        self.assertLess(max(pixel.red(), pixel.green(), pixel.blue()), 150)

    def test_shape_tool_creates_a_button_without_recognition(self):
        self.show_elements()
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()
        index = self.window.drawing_tool_combo.findData("button")
        self.window.drawing_tool_combo.setCurrentIndex(index)
        canvas = self.window.canvas
        scale, offset_x, offset_y = canvas._canvas_transform()
        start = QPoint(round(offset_x + 40 * scale), round(offset_y + 50 * scale))
        end = QPoint(round(offset_x + 180 * scale), round(offset_y + 95 * scale))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(canvas, QPoint(start.x() + 35, start.y() + 12), 1)
        QTest.mouseMove(canvas, end, 1)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
        self.app.processEvents()

        self.assertEqual(len(self.window.document.elements), 1)
        self.assertEqual(self.window.document.elements[0].element_type, "button")
        self.assertTrue(self.window.document.elements[0].confirmed)
        self.assertIn("Button", self.window.code_editor.toPlainText())
        self.assertIsInstance(self.window.preview._widgets[0], QPushButton)

    def test_shape_tool_uses_release_position_without_intermediate_mouse_move(self):
        self.show_elements()
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()
        self.window.drawing_tool_combo.setCurrentIndex(
            self.window.drawing_tool_combo.findData("button")
        )
        canvas = self.window.canvas
        scale, offset_x, offset_y = canvas._canvas_transform()
        start = QPoint(round(offset_x + 40 * scale), round(offset_y + 50 * scale))
        end = QPoint(round(offset_x + 180 * scale), round(offset_y + 95 * scale))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
        self.app.processEvents()

        self.assertEqual(len(self.window.document.elements), 1)
        element = self.window.document.elements[0]
        self.assertEqual(element.element_type, "button")
        self.assertGreater(element.width, 100)
        self.assertGreater(element.height, 30)
        self.assertIn("QPushButton('Button'", self.window.code_editor.toPlainText())

    def test_component_move_uses_release_position_without_intermediate_mouse_move(self):
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()
        self.window.drawing_tool_combo.setCurrentIndex(
            self.window.drawing_tool_combo.findData("select")
        )
        canvas = self.window.canvas
        scale, ox, oy = canvas._canvas_transform()
        start = QPoint(round(80 * scale + ox), round(70 * scale + oy))
        end = QPoint(round(130 * scale + ox), round(100 * scale + oy))
        old_x, old_y = self.element.x, self.element.y
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
        self.app.processEvents()

        self.assertGreater(self.element.x, old_x)
        self.assertGreater(self.element.y, old_y)

    def test_component_resize_uses_release_position_without_intermediate_mouse_move(self):
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()
        self.window.drawing_tool_combo.setCurrentIndex(
            self.window.drawing_tool_combo.findData("select")
        )
        canvas = self.window.canvas
        scale, ox, oy = canvas._canvas_transform()
        start = QPoint(round((self.element.x + self.element.width) * scale + ox),
                       round((self.element.y + self.element.height) * scale + oy))
        end = QPoint(round(240 * scale + ox), round(150 * scale + oy))
        old_width, old_height = self.element.width, self.element.height
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
        self.app.processEvents()

        self.assertGreater(self.element.width, old_width)
        self.assertGreater(self.element.height, old_height)

    def test_snap_only_moves_the_edges_being_dragged(self):
        button = UIElement("button", 43, 47, 123, 37)
        self.show_elements(button)
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()
        self.window.drawing_tool_combo.setCurrentIndex(self.window.drawing_tool_combo.findData("select"))
        canvas = self.window.canvas
        scale, ox, oy = canvas._canvas_transform()
        to_canvas = lambda x, y: QPoint(round(x * scale + ox), round(y * scale + oy))

        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=to_canvas(90, 65))
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=to_canvas(150, 125))
        self.assertEqual((button.width, button.height), (123, 37))
        self.assertEqual((button.x % 10, button.y % 10), (0, 0))

        left, top = button.x, button.y
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=to_canvas(left + 123, top + 37))
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=to_canvas(left + 162, top + 68))
        self.assertEqual((button.x, button.y), (left, top))
        self.assertEqual(((left + button.width) % 10, (top + button.height) % 10), (0, 0))

    def drag(self, start, end):
        """Drag on the canvas with the select tool, in page coordinates."""
        canvas = self.window.canvas
        canvas.set_tool("select")
        scale, ox, oy = canvas._canvas_transform()
        start, end = (QPoint(round(x * scale + ox), round(y * scale + oy)) for x, y in (start, end))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(canvas, end)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)

    def test_resizing_past_the_page_edge_keeps_the_opposite_edge(self):
        for start, press, release, expected in (
            ((600, 200, 160, 100), (752, 292), (799, 599), (600, 200, 200, 400)),
            ((40, 100, 160, 100), (48, 108), (1, 1), (0, 0, 200, 200)),
        ):
            with self.subTest(start=start):
                panel = UIElement("panel", *start)
                self.show_elements(panel)

                self.drag(press, release)

                self.assertEqual((panel.x, panel.y, panel.width, panel.height), expected)

    def test_dragging_a_panel_takes_its_contents_along(self):
        ink = Stroke([(140, 140), (180, 160)])
        panel = UIElement("panel", 100, 100, 200, 200)
        inside = UIElement("label", 140, 140, 40, 20, confidence=0.5, source_stroke_ids=[ink.stroke_id])
        outside = UIElement("button", 280, 320, 100, 40)
        self.window.document.strokes = [ink]
        self.show_elements(panel, inside, outside)
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()

        self.drag((200, 250), (240, 280))

        self.assertEqual([(e.x, e.y) for e in (panel, inside, outside)], [(140, 130), (180, 170), (280, 320)])
        self.assertEqual(self.window.document.strokes[0].points[0], (180, 170))
        self.assertTrue(inside.needs_review)
        self.window.undo()
        self.assertEqual([(e.x, e.y) for e in self.window.document.elements], [(100, 100), (140, 140), (280, 320)])

    def test_dragging_one_selected_component_moves_the_selection(self):
        first, second = UIElement("button", 60, 100, 100, 40), UIElement("button", 200, 105, 100, 40)
        self.show_elements(first, second)
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()
        self.window.select_element(first.element_id)
        self.window.toggle_selected_element(second.element_id)

        self.drag((250, 125), (290, 125))
        self.assertEqual([(e.x, e.y) for e in (first, second)], [(100, 95), (240, 100)])
        # The selection stops at the edge as one block.
        self.drag((290, 120), (90, 120))
        self.assertEqual([e.x for e in (first, second)], [0, 140])

        self.drag((190, 120), (190, 120))
        self.assertEqual(self.window.selected_ids, {second.element_id})

    def test_line_tool_creates_horizontal_and_vertical_components(self):
        self.show_elements()
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()
        self.window.drawing_tool_combo.setCurrentIndex(
            self.window.drawing_tool_combo.findData("line")
        )
        canvas = self.window.canvas
        scale, ox, oy = canvas._canvas_transform()
        to_canvas = lambda x, y: QPoint(round(x * scale + ox), round(y * scale + oy))

        for start_point, end_point in (((40, 50), (160, 50)), ((220, 60), (220, 180))):
            QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=to_canvas(*start_point))
            QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=to_canvas(*end_point))
        self.app.processEvents()

        lines = self.window.document.elements
        self.assertEqual(len(lines), 2)
        self.assertTrue(all(element.element_type == "line" for element in lines))
        self.assertGreater(lines[0].width, lines[0].height)
        self.assertGreater(lines[1].height, lines[1].width)
        source = self.window.code_editor.toPlainText()
        self.assertIn("QFrame.Shape.HLine", source)
        self.assertIn("QFrame.Shape.VLine", source)

    def test_line_drawn_at_the_edge_stays_on_the_canvas(self):
        self.show_elements()
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()
        self.window.drawing_tool_combo.setCurrentIndex(self.window.drawing_tool_combo.findData("line"))
        canvas = self.window.canvas
        scale, ox, oy = canvas._canvas_transform()
        to_canvas = lambda x, y: QPoint(round(x * scale + ox), round(y * scale + oy))

        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=to_canvas(798, 50))
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=to_canvas(798, 300))

        line = self.window.document.elements[0]
        self.assertEqual(line.x + line.width, self.window.document.width)

    def test_converting_component_to_table_keeps_cell_edits_safe(self):
        self.window.select_element(self.element.element_id)
        self.window.change_element_property("element_type", "table")
        table = self.window.document.elements[0]
        self.assertEqual(table.element_type, "table")
        self.assertEqual(len(table.table_cells), table.table_rows)
        self.assertEqual(len(table.table_cells[0]), table.table_columns)
        self.assertIsInstance(self.window.preview._widgets[0], QTableWidget)

        self.window.update_table_cells(table.element_id, [(0, 0)], "Name")
        self.assertEqual(table.table_cells[0][0], "Name")
        self.assertIn("QTableWidgetItem('Name')", self.window.code_editor.toPlainText())

    def test_inline_text_field_edit_updates_model_preview_and_code(self):
        field = UIElement("text_field", 30, 40, 180, 38, placeholder="Enter text...")
        self.show_elements(field)
        widget = self.window.preview._widgets[0]
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
        self.assertFalse(widget.isReadOnly())
        QTest.keyClicks(widget, "Search records")
        QTest.keyClick(widget, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(self.window.document.elements[0].text, "Search records")
        self.assertIn("setText('Search records')", self.window.code_editor.toPlainText())
        self.assertEqual(self.window.preview._widgets[0].text(), "Search records")

    def test_canvas_shows_the_text_typed_into_a_field(self):
        field = UIElement("text_field", 40, 40, 300, 40, placeholder="Name")
        self.show_elements(field)
        showing_placeholder = self.window.canvas.grab().toImage()

        field.text = "Ada Lovelace"
        self.window.canvas.update()

        self.assertNotEqual(self.window.canvas.grab().toImage(), showing_placeholder)

    def test_canvas_shows_the_default_label_of_a_checkbox_without_text(self):
        for element_type in ("checkbox", "radio_button"):
            with self.subTest(element_type):
                element = UIElement(element_type, 20, 30, 180, 40)
                self.show_elements(element)
                without_text = self.window.canvas.grab().toImage()
                element.text = "Option"
                self.assertEqual(self.window.canvas.grab().toImage(), without_text)

    def test_chart_values_edit_drives_preview_and_generated_code(self):
        chart = UIElement("chart", 30, 40, 300, 180)
        self.show_elements(chart)
        self.window.select_element(chart.element_id)
        editor = self.window.properties.chart_values_edit
        editor.setText("2, 9, 4")
        editor.editingFinished.emit()
        self.assertEqual(self.window.document.elements[0].chart_values, [2.0, 9.0, 4.0])
        self.assertEqual(self.window.preview._widgets[0].values, [2.0, 9.0, 4.0])
        self.assertIn("ChartWidget([2.0, 9.0, 4.0], self)", self.window.code_editor.toPlainText())

        editor.setText("1e308, -1e308, 0")
        editor.editingFinished.emit()
        self.app.processEvents()
        self.window.preview._widgets[0].grab()
        self.window.canvas.grab()
        self.assertEqual(
            self.window.document.elements[0].chart_values, [1e308, -1e308, 0.0]
        )

    def test_chart_value_error_goes_away_with_the_selection(self):
        first = UIElement("chart", 10, 10, 220, 120, chart_values=[1, 2])
        second = UIElement("chart", 250, 10, 220, 120, chart_values=[3, 4])
        self.show_elements(first, second)
        editor = self.window.properties.chart_values_edit
        self.window.select_element(first.element_id)
        tooltip = editor.toolTip()
        editor.setText("a, b")
        editor.editingFinished.emit()
        self.assertIn("border", editor.styleSheet())

        self.window.select_element(second.element_id)

        self.assertEqual(editor.styleSheet(), "")
        self.assertEqual(editor.toolTip(), tooltip)

    def test_leaving_the_chart_values_box_keeps_the_numbers_exact(self):
        chart = UIElement("chart", 10, 10, 220, 120, chart_values=[1234567, 2.5])
        self.show_elements(chart)
        self.window.select_element(chart.element_id)
        self.assertEqual(self.window.properties.chart_values_edit.text(), "1234567, 2.5")

        self.window.properties.chart_values_edit.editingFinished.emit()

        self.assertEqual(chart.chart_values, [1234567.0, 2.5])

    def test_clicking_a_preview_button_after_typing_selects_it(self):
        chart = UIElement("chart", 50, 50, 200, 150, chart_values=[1, 2])
        table = UIElement("table", 50, 250, 200, 150)
        button = UIElement("button", 400, 300, 200, 40, text="Next")
        self.show_elements(chart, table, button)
        self.window.show()
        self.app.processEvents()
        properties = self.window.properties
        for element, field, typed in ((chart, properties.chart_values_edit, "5, 9"),
                                      (table, properties.table_rows_spin.lineEdit(), "5")):
            with self.subTest(element.element_type):
                self.window.select_element(element.element_id)
                field.setFocus()
                field.selectAll()
                QTest.keyClicks(field, typed)

                spot = self.window.preview.findChild(QPushButton).mapTo(self.window, QPoint(20, 10))
                QTest.mouseClick(self.window.windowHandle(), Qt.MouseButton.LeftButton, pos=spot)

                self.assertEqual(self.window.selected_id, button.element_id)
        self.assertEqual(chart.chart_values, [5, 9])
        self.assertEqual(self.window.preview.findChild(QTableWidget).rowCount(), 5)

    def test_canvas_select_tool_moves_and_resizes_component(self):
        component = UIElement("button", 40, 40, 100, 50, text="Move me", confirmed=True)
        self.show_elements(component)
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()
        self.window.drawing_tool_combo.setCurrentIndex(self.window.drawing_tool_combo.findData("select"))
        self.app.processEvents()
        canvas = self.window.canvas
        scale, ox, oy = canvas._canvas_transform()
        point = lambda x, y: QPoint(round(ox + x * scale), round(oy + y * scale))
        start = point(80, 60)
        end = point(115, 83)
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(canvas, end, 10)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
        self.app.processEvents()
        self.assertEqual((component.x, component.y), (80.0, 60.0))

        start = point(component.x + component.width, component.y + component.height)
        end = point(component.x + component.width + 27, component.y + component.height + 21)
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(canvas, end, 10)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
        self.app.processEvents()
        self.assertGreaterEqual(component.width, 120.0)
        self.assertGreaterEqual(component.height, 60.0)

    def test_undo_preserves_code_editor_scroll_and_cursor(self):
        self.window.document.elements = [
            UIElement("button", 10, 10 + index * 6, 150, 30, text=f"Button {index}")
            for index in range(70)
        ]
        self.window.resize(1280, 800)
        self.window.show()
        self.window._refresh_all()
        self.app.processEvents()
        editor = self.window.code_editor
        self.assertGreater(editor.verticalScrollBar().maximum(), 15)

        # Capture a useful place in the generated source, then make an undoable edit.
        editor.verticalScrollBar().setValue(15)
        cursor = editor.textCursor()
        cursor.setPosition(min(120, len(editor.toPlainText())))
        editor.setTextCursor(cursor)
        editor.verticalScrollBar().setValue(15)
        expected_position = editor.textCursor().position()
        expected_scroll = editor.verticalScrollBar().value()

        self.window._snapshot()
        self.window.document.elements.append(UIElement("button", 10, 500, 150, 30, text="Added later"))
        self.window._refresh_all()
        self.app.processEvents()
        editor.verticalScrollBar().setValue(expected_scroll)

        self.window.undo()
        self.app.processEvents()
        self.assertEqual(editor.verticalScrollBar().value(), expected_scroll)
        self.assertEqual(editor.textCursor().position(), expected_position)
        self.assertNotIn("Added later", editor.toPlainText())

    def test_property_edits_stay_inside_canvas_and_confirm_component(self):
        component = UIElement("button", 770, 580, 20, 20, confidence=0.3, alternatives=["panel"])
        self.window.document.elements = [component]
        self.window.selected_id = component.element_id
        self.window.selected_ids = {component.element_id}
        self.window._refresh_all()

        self.window.change_element_property("width", 5000)
        self.assertLessEqual(component.x + component.width, self.window.document.width)
        self.assertLessEqual(component.y + component.height, self.window.document.height)
        self.assertEqual(component.width, 30)
        self.assertFalse(component.needs_review)

        self.window.change_element_property("x", 5000)
        self.window.change_element_property("y", 5000)
        self.assertLessEqual(component.x + component.width, self.window.document.width)
        self.assertLessEqual(component.y + component.height, self.window.document.height)

    def test_duplicate_places_a_copy_with_a_new_id(self):
        original = UIElement("button", 20, 30, 100, 40, text="One", confirmed=True)
        self.show_elements(original)
        self.window.select_element(original.element_id)
        self.window.duplicate_selected_elements()
        original, duplicate = self.window.document.elements
        self.assertNotEqual(duplicate.element_id, original.element_id)
        self.assertEqual(duplicate.text, original.text)
        self.assertGreater(duplicate.x, original.x)

    def test_duplicate_at_the_edge_moves_the_copies_inwards(self):
        corner = UIElement("button", 680, 560, 120, 40)
        other = UIElement("button", 600, 500, 100, 40)
        self.show_elements(corner, other)
        self.window.select_element(corner.element_id)
        self.window.toggle_selected_element(other.element_id)

        self.window.duplicate_selected_elements()

        copies = self.window.document.elements[2:]
        self.assertEqual([(item.x, item.y) for item in copies], [(660, 540), (580, 480)])

    def test_center_alignment_makes_no_edits_when_a_component_does_not_fit(self):
        anchor = UIElement("button", 0, 0, 30, 30)
        wide = UIElement("button", 100, 100, 200, 150)
        small = UIElement("button", 60, 60, 20, 20)
        self.window.document.elements = [small, wide, anchor]
        self.window.select_element(small.element_id)
        self.window.toggle_selected_element(wide.element_id)
        self.window.toggle_selected_element(anchor.element_id)
        for mode in ("center_x", "center_y"):
            with self.subTest(mode=mode):
                self.window.align_combo.setCurrentIndex(self.window.align_combo.findData(mode))
                self.window.align_selected_elements()
                self.assertEqual((small.x, small.y, wide.x, wide.y), (60, 60, 100, 100))
                self.assertFalse(self.window._undo_stack)
                self.assertIn("does not fit", self.window.statusBar().currentMessage())

    def test_tidy_up_is_one_undo_step_and_moves_the_strokes(self):
        stroke = Stroke([(138, 203), (510, 203), (510, 267), (138, 267), (138, 203)])
        email = UIElement("text_field", 143, 127, 371, 63)
        password = UIElement("text_field", 138, 203, 372, 64, confidence=0.5, source_stroke_ids=[stroke.stroke_id])
        self.window.document.strokes = [stroke]
        self.show_elements(email, password)

        self.window.tidy_button.click()

        self.assertEqual((email.x, email.width), (password.x, password.width))
        self.assertEqual(stroke_bounds(self.window.document.strokes[0])[0], password.x)
        self.assertTrue(password.needs_review)
        self.window.undo()
        self.assertEqual([element.x for element in self.window.document.elements], [143, 138])
        self.window.redo()
        self.window.tidy_button.click()
        self.assertIn("already lines up", self.window.statusBar().currentMessage())

    def test_typing_a_number_is_one_undo_step(self):
        self.window.select_element(self.element.element_id)
        spin = self.window.properties.x_spin
        spin.selectAll()
        QTest.keyClicks(spin, "250")
        QTest.keyClick(spin, Qt.Key.Key_Return)

        self.assertEqual(self.element.x, 250)
        self.window.undo()
        self.assertEqual(self.window.document.elements[0].x, 20)

    def test_clamped_property_displays_the_actual_position(self):
        button = UIElement("button", 700, 10, 100, 40)
        self.window.add_created_element(button)
        self.window.properties.x_spin.setValue(900)
        self.assertEqual(button.x, 700)
        self.assertEqual(self.window.properties.x_spin.value(), 700)

    def test_no_op_alignment_preserves_redo_history(self):
        first = UIElement("button", 20, 30, 100, 40, text="One", confirmed=True)
        second = UIElement("button", 20, 100, 100, 40, text="Two", confirmed=True)
        self.window.document.elements = [first, second]
        self.window._refresh_all()
        self.window.select_element(first.element_id)
        self.window.toggle_selected_element(second.element_id)
        self.window.align_combo.setCurrentIndex(self.window.align_combo.findData("left"))
        self.window._snapshot()
        second.x = 30
        self.window._refresh_all()
        self.window.undo()
        self.window.select_element(first.element_id)
        self.window.toggle_selected_element(second.element_id)
        redo_before = list(self.window._redo_stack)

        self.window.align_selected_elements()

        self.assertEqual(self.window._redo_stack, redo_before)
        self.assertEqual([element.x for element in self.window.document.elements], [20.0, 20.0])

    def test_large_sketch_exports_latest_edit_while_source_update_is_pending(self):
        self.window.document.strokes = [Stroke([(10, 10), (20, 20)] * 5_000)]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "export.py"
            self.window.add_created_element(UIElement("button", 10, 20, 100, 40, text="Latest edit"))
            self.assertNotIn("Latest edit", self.window.code_editor.toPlainText())
            with patch("sketch2gui.ui.main_window.QFileDialog.getSaveFileName", return_value=(str(path), "")):
                self.window.export_python()
            self.assertIn("Latest edit", path.read_text(encoding="utf-8"))
        self.window.undo()
        self.assertEqual(len(self.window.document.strokes[0].points), 10_000)
        self.assertFalse(any(element.text == "Latest edit" for element in self.window.document.elements))

    def test_text_and_geometry_edits_keep_other_preview_widgets(self):
        field = UIElement("text_field", 20, 20, 140, 30)
        button = UIElement("button", 20, 80, 100, 30, text="Before")
        self.show_elements(field, button)
        self.window.select_element(button.element_id)
        input_widget = self.window.preview.findChild(QLineEdit)
        button_widget = self.window.preview.findChild(QPushButton)

        self.window.change_element_property("text", "After")
        self.assertEqual(button_widget.text(), "After")
        self.assertIs(self.window.preview.findChild(QLineEdit), input_widget)
        before = button_widget.x()
        self.window.commit_element_geometry(button.element_id, 160, 80, 100, 30)
        self.assertGreater(button_widget.x(), before)
        self.assertIs(self.window.preview.findChild(QLineEdit), input_widget)
        self.window.select_element(field.element_id)
        self.window.toggle_selected_element(button.element_id)
        self.window.align_selected_elements()
        self.assertEqual(input_widget.x(), button_widget.x())

    def test_table_configuration_and_cell_edits_update_model_and_code(self):
        table = UIElement("table", 10, 10, 220, 120)
        self.show_elements(table)
        self.window.show()
        self.window.select_element(table.element_id)
        self.window.change_element_property("table_rows", 2)
        self.window.change_element_property("table_columns", 2)
        self.window.update_table_cells(table.element_id, [(0, 0)], "Name")
        self.assertEqual((table.table_rows, table.table_columns), (2, 2))
        self.assertEqual(table.table_cells[0][0], "Name")
        self.assertIn("QTableWidget(2, 2, self)", self.window.code_editor.toPlainText())
        self.assertIn("QTableWidgetItem('Name')", self.window.code_editor.toPlainText())
        self.app.processEvents()
        preview = self.window.preview.findChild(QTableWidget)
        self.assertEqual(preview.horizontalHeader().length(), preview.viewport().width())

    def test_property_edits_follow_the_model_limits(self):
        table = UIElement("table", 10, 10, 220, 120, table_cells=[["Keep me"]])
        self.window.add_created_element(table)
        history_length = len(self.window._undo_stack)
        self.window.change_element_property("unknown_field", "no edit")
        self.assertEqual(len(self.window._undo_stack), history_length)

        self.window.change_element_property("table_rows", 0)
        reopened = DesignDocument.from_dict(self.window.document.to_dict())
        self.assertEqual(table.table_cells, [["Keep me", "", ""]])
        self.assertEqual(reopened.element(table.element_id), table)

    def test_long_table_edit_matches_the_saved_cell(self):
        table = UIElement("table", 10, 10, 220, 120)
        self.window.add_created_element(table)
        preview = self.window.preview.findChild(QTableWidget)
        item = preview.item(0, 0)
        preview.editItem(item)
        editor = preview.findChild(QLineEdit)
        text = "A" * MAX_CELL_CHARS
        editor.setText(text + "B")
        QTest.keyClick(editor, Qt.Key.Key_Return)
        QApplication.processEvents()
        self.assertEqual(item.text(), text)
        self.assertEqual(table.table_cells[0][0], text)
        self.assertIn(f"QTableWidgetItem({text!r})", self.window.code_editor.toPlainText())

    def test_table_cell_edit_updates_review_controls(self):
        table = UIElement("table", 10, 10, 220, 120, confidence=0.4)
        self.show_elements(table)
        self.window.select_element(table.element_id)
        self.window.preview.findChild(QTableWidget).item(0, 0).setText("Name")

        self.assertFalse(self.window.review_button.isEnabled())
        self.assertEqual(self.window.review_button.text(), "0 to review")
        self.assertEqual(self.window.properties.confidence_label.text(), "Confirmed by you")

    def test_delete_in_a_preview_table_clears_the_cell_and_keeps_the_table(self):
        table = UIElement("table", 10, 10, 320, 200, table_cells=[["Name"]])
        self.show_elements(table)
        self.window.show()
        self.window.activateWindow()
        self.app.processEvents()
        widget = self.window.preview.findChild(QTableWidget)
        cell = widget.visualItemRect(widget.item(0, 0)).center()
        QTest.mouseClick(widget.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, cell)

        QTest.keyClick(widget, Qt.Key.Key_Delete)

        self.assertEqual(self.window.document.elements, [table])
        self.assertEqual(table.table_cells[0][0], "")

    def test_clearing_a_block_of_cells_is_one_undo_step(self):
        cells = [["a", "b"], ["c", "d"]]
        self.show_elements(UIElement("table", 10, 10, 320, 200, table_rows=2, table_columns=2, table_cells=cells))
        widget = self.window.preview.findChild(QTableWidget)
        widget.selectAll()

        QTest.keyClick(widget, Qt.Key.Key_Delete)

        self.assertEqual(self.window.document.elements[0].table_cells, [["", ""], ["", ""]])
        self.window.undo()
        self.assertEqual(self.window.document.elements[0].table_cells, cells)

    def test_interpret_button_turns_canvas_strokes_into_reviewable_suggestions(self):
        self.show_elements()
        # Force geometry-only mode to keep the test deterministic and avoid
        # downloading OCR models. Interpretation uses the same background worker.
        self.window.engine_combo.setCurrentIndex(0)
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()
        canvas = self.window.canvas
        scale, offset_x, offset_y = canvas._canvas_transform()
        design_points = [
            (40, 40), (90, 40), (140, 40), (180, 40),
            (180, 60), (180, 90), (180, 110),
            (140, 110), (90, 110), (40, 110),
            (40, 90), (40, 60), (40, 40),
        ]
        canvas_points = [QPoint(round(offset_x + x * scale), round(offset_y + y * scale))
                         for x, y in design_points]
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=canvas_points[0])
        for point in canvas_points[1:-1]:
            QTest.mouseMove(canvas, point, 1)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=canvas_points[-1])
        self.app.processEvents()

        self.assertEqual(len(self.window.document.strokes), 1)
        self.window.engine_combo.setCurrentIndex(self.window.engine_combo.findData("off"))
        self.window.interpret_button.click()

        # Interpretation runs in a worker. Process Qt events until its completion
        # callback has updated the document, rather than asserting before it returns.
        for _ in range(500):
            self.app.processEvents()
            if self.window.document.elements and not self.window._busy:
                break
            QTest.qWait(10)
        self.app.processEvents()
        self.assertFalse(self.window._busy, "Interpretation did not finish within 5 seconds")
        self.assertEqual(len(self.window.document.elements), 1)
        self.assertTrue(self.window.document.elements[0].needs_review)
        self.assertEqual(self.window.review_button.text(), "1 to review")

    def test_interpreting_again_without_changes_keeps_redo(self):
        self.window.document.strokes = [rectangle(100, 100, 240, 150)]
        self.show_elements(*recognize_sketch(self.window.document))
        self.window.add_created_element(UIElement("button", 500, 400, 100, 40, text="Send"))
        self.window.undo()
        self.window._pending_before = self.window.document.snapshot()

        self.window._interpret_finished(recognize_sketch(self.window.document), None, False)

        self.assertEqual(self.window._undo_stack, [])
        self.window.redo()
        self.assertEqual(len(self.window.document.elements), 2)

    def test_interpreting_after_a_move_keeps_one_component(self):
        self.window.document.strokes = [rectangle(100, 100, 240, 150)]
        self.show_elements(*recognize_sketch(self.window.document))
        box = self.window.document.elements[0]
        self.window.commit_element_geometry(box.element_id, 400, 400, 140, 50)
        x, y, _, _ = stroke_bounds(self.window.document.strokes[0])
        self.window.document.strokes.append(Stroke([(x+55, y+15), (x+75, y+15), (x+55, y+35), (x+75, y+35)]))

        merged = preserve_manual_edits(self.window.document.elements, recognize_sketch(self.window.document))

        self.assertEqual([(element.x, element.y) for element in merged], [(400, 400)])

    def test_ocr_inference_failure_keeps_geometry_and_warns(self):
        strokes = [rectangle(20, 20, 320, 80), Stroke([(45, 41), (50, 47), (56, 41)])]
        self.window.document = DesignDocument(strokes=strokes)
        self.window.engine_combo.addItem("Test OCR", "test")
        self.window.engine_combo.setCurrentIndex(self.window.engine_combo.findData("test"))
        engine = Mock()
        engine.recognize.side_effect = RuntimeError("model inference failed")
        with (
            patch("sketch2gui.ui.interpret.load_backend", return_value=engine),
            patch.object(QMessageBox, "warning") as warning,
        ):
            self.window.interpret_button.click()
            for _ in range(500):
                if not self.window._busy:
                    break
                QTest.qWait(10)
            warning.assert_called_once()
            self.assertEqual(warning.call_args.args[1], "OCR failed")
        self.assertEqual(self.window.document.strokes, strokes)
        self.assertEqual(len(self.window.document.elements), 1)

    def test_canvas_selects_button_in_front_of_later_panel(self):
        button = UIElement("button", 40, 40, 100, 40)
        panel = UIElement("panel", 20, 20, 200, 160)
        self.show_elements(button, panel)
        self.window.show()
        self.app.processEvents()
        canvas = self.window.canvas
        canvas.set_tool("select")
        scale, x, y = canvas._canvas_transform()
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton,
                         pos=QPoint(round(x + 90 * scale), round(y + 60 * scale)))
        self.assertEqual(self.window.selected_id, button.element_id)

    def test_canvas_click_selects_but_drag_inside_component_draws(self):
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()
        canvas = self.window.canvas
        scale, offset_x, offset_y = canvas._canvas_transform()
        to_canvas = lambda x, y: QPoint(round(offset_x + x * scale), round(offset_y + y * scale))

        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=to_canvas(80, 75))
        self.assertEqual(self.window.selected_id, self.element.element_id)
        self.assertEqual(self.window.document.strokes, [])

        start = to_canvas(60, 60)
        middle = to_canvas(85, 65)
        end = to_canvas(110, 70)
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(canvas, middle, 1)
        QTest.mouseMove(canvas, end, 1)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
        self.app.processEvents()
        self.assertEqual(len(self.window.document.strokes), 1)

        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=to_canvas(300, 300))
        self.assertIsNone(self.window.selected_id)
        self.assertEqual(len(self.window.document.strokes), 1)


if __name__ == "__main__":
    unittest.main()
