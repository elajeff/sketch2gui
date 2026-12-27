from __future__ import annotations

from PySide6.QtCore import QEvent
from PySide6.QtGui import QFont, QKeySequence, QTextCursor
from PySide6.QtWidgets import QPlainTextEdit


class CodeView(QPlainTextEdit):
    """Read-only generated source that keeps its place when the code changes."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setFont(QFont("Consolas", 9))
        self.setStyleSheet("QPlainTextEdit { background:#151A23; color:#D8E1F0; border:0; selection-background-color:#284E8C; }")

    def event(self, event: QEvent) -> bool:
        # Claim Delete before the window shortcut removes the selected component.
        if event.type() == QEvent.Type.ShortcutOverride and event.matches(QKeySequence.StandardKey.Delete):
            event.accept()
            return True
        return super().event(event)

    def show_code(self, code: str) -> None:
        if self.toPlainText() == code:
            return

        vertical_position = self.verticalScrollBar().value()
        horizontal_position = self.horizontalScrollBar().value()
        old_cursor = self.textCursor()
        cursor_position = old_cursor.position()
        cursor_anchor = old_cursor.anchor()

        self.setPlainText(code)

        # Keep the caret/selection near the same source location after undo/redo.
        restored_cursor = self.textCursor()
        restored_cursor.setPosition(min(cursor_anchor, len(code)))
        restored_cursor.setPosition(
            min(cursor_position, len(code)),
            QTextCursor.MoveMode.KeepAnchor,
        )
        self.setTextCursor(restored_cursor)

        # Restore scrolling last because setting the cursor can auto-scroll the editor.
        self.verticalScrollBar().setValue(
            min(vertical_position, self.verticalScrollBar().maximum())
        )
        self.horizontalScrollBar().setValue(
            min(horizontal_position, self.horizontalScrollBar().maximum())
        )
