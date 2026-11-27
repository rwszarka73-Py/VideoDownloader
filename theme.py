"""Dark theme: Fusion style + a dark palette for the whole app.

The look of the form's controls (buttons, boxes, lists, tabs) is the form's StyleSheet
property in form1.ui, so it shows in PyStudio's designer too. This file covers what a
form style sheet can't reach: tooltips, menus, file dialogs and message boxes.
"""
from PySide6.QtGui import QColor, QPalette

BACK = "#16181d"        # window background
PANEL = "#1f2229"       # boxes, lists
TEXT = "#e7e9ee"
MUTED = "#8b919e"
ACCENT = "#e5484d"      # Download / Convert buttons, progress
OK = "#46c078"          # finished rows
WARN = "#f2b84b"
ERROR = "#ff6b6b"


def apply(app):
    app.setStyle("Fusion")
    p = QPalette()
    for role, color in ((QPalette.Window, BACK), (QPalette.WindowText, TEXT), (QPalette.Base, PANEL),
                        (QPalette.AlternateBase, "#252932"), (QPalette.ToolTipBase, "#2a2e37"),
                        (QPalette.ToolTipText, TEXT), (QPalette.Text, TEXT), (QPalette.Button, "#2a2e37"),
                        (QPalette.ButtonText, TEXT), (QPalette.BrightText, "#ffffff"),
                        (QPalette.Highlight, ACCENT), (QPalette.HighlightedText, "#ffffff"),
                        (QPalette.Link, "#7aa2ff"), (QPalette.PlaceholderText, MUTED)):
        p.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor("#5d626d"))
    app.setPalette(p)
    app.setStyleSheet("QToolTip { color: #e7e9ee; background: #2a2e37; border: 1px solid #3a3f4b; padding: 4px; }"
                      "QMenu { background: #1f2229; color: #e7e9ee; border: 1px solid #3a3f4b; }"
                      "QMenu::item:selected { background: #e5484d; }")
