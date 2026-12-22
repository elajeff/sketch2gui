"""Qt style sheets shared by the preview and the exported window."""

FIELD_STYLE = """
QLineEdit {
    border: 1px solid #B8C1CF; border-radius: 5px; padding: 4px 8px;
    background: white; color: #172033;
}
"""

WIDGET_STYLES = {
    "button": """
QPushButton {
    background: #2563EB; color: white;
    border: 0; border-radius: 5px; padding: 4px 9px;
}
QPushButton:pressed { background: #1D4ED8; }
""",
    "text_field": FIELD_STYLE,
    "search_field": FIELD_STYLE,
    "label": """
QLabel { color: #172033; background: transparent; }
""",
    "table": """
QTableWidget { gridline-color: #D7DDE5; background: white; color: #1F2933; }
QHeaderView::section {
    background: #F2F4F7; color: #344054; padding: 2px 4px;
    border: none; border-right: 1px solid #D7DDE5; border-bottom: 1px solid #D7DDE5;
}
""",
    "panel": """
QFrame { border: 1px solid #B8C1CF; border-radius: 4px; background: rgba(242, 245, 249, 90); }
""",
    "line": """
QFrame { color: #9AA5B5; }
""",
}
