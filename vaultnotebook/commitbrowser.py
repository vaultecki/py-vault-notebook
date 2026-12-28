# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""
Commit browser dialog for displaying Git commit history.
"""
from PySide6 import QtCore, QtGui, QtWidgets


class CommitBrowserDialog(QtWidgets.QDialog):
    """
    Simple non-modal dialog that displays Git commit log.
    """

    def __init__(self, log_text: str, parent=None):
        """
        Initialize commit browser dialog.

        Args:
            log_text: Formatted commit log text
            parent: Parent widget
        """
        super().__init__(parent)
        self.setWindowTitle("Commit History (Last 50)")
        self.setMinimumSize(600, 400)

        main_layout = QtWidgets.QVBoxLayout(self)

        # Text field for commit log
        text_field = QtWidgets.QPlainTextEdit()
        text_field.setReadOnly(True)

        # Use monospace font for clean alignment
        font = QtGui.QFontDatabase.systemFont(
            QtGui.QFontDatabase.SystemFont.FixedFont
        )
        text_field.setFont(font)
        text_field.setPlainText(log_text)

        main_layout.addWidget(text_field)

        # Close button
        close_button = QtWidgets.QPushButton("Close")
        close_button.clicked.connect(self.accept)

        button_layout = QtWidgets.QHBoxLayout()
        button_layout.addStretch()
        button_layout.addWidget(close_button)
        main_layout.addLayout(button_layout)

        # Important: Delete dialog instance when closed
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
