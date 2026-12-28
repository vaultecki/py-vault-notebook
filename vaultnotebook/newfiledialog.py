# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Dialog for creating a page from a template."""

from PySide6 import QtWidgets


class NewFileDialog(QtWidgets.QDialog):
    """Dialog for creating a new file with template selection."""

    def __init__(self, file_name: str, parent: QtWidgets.QWidget | None = None) -> None:
        """Initialize new file dialog.

        Args:
            file_name: Suggested filename
            parent: Parent widget
        """
        super().__init__(parent)
        self.setWindowTitle("Create new file")
        self.setMinimumWidth(500)

        layout = QtWidgets.QVBoxLayout(self)

        # File info
        info_label = QtWidgets.QLabel(f"File: <b>{file_name}</b>")
        layout.addWidget(info_label)

        layout.addWidget(QtWidgets.QLabel(""))  # Spacer

        # Template selection
        template_label = QtWidgets.QLabel("Choose a template:")
        layout.addWidget(template_label)

        self.template_group = QtWidgets.QButtonGroup()

        templates = [
            ("empty", "Empty (title only)", "Empty page with a title"),
            ("meeting", "Meeting notes", "Agenda, discussion, decisions, next steps"),
            ("project", "Project", "Overview, goals, schedule, resources"),
            ("person", "Person", "Contact details, notes, meetings, projects"),
            ("howto", "How-to / tutorial", "Step-by-step guide with code examples"),
        ]

        for i, (template_id, name, description) in enumerate(templates):
            radio = QtWidgets.QRadioButton(name)
            radio.setProperty("template_id", template_id)

            # Add description as tooltip
            radio.setToolTip(description)

            self.template_group.addButton(radio, i)
            layout.addWidget(radio)

            # Add description label
            desc_label = QtWidgets.QLabel(f"    → {description}")
            desc_label.setEnabled(False)  # dimmed in light and dark themes
            layout.addWidget(desc_label)

        # Set first option as default
        self.template_group.button(0).setChecked(True)

        layout.addStretch()

        # Buttons
        button_layout = QtWidgets.QHBoxLayout()
        button_layout.addStretch()

        cancel_btn = QtWidgets.QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        button_layout.addWidget(cancel_btn)

        create_btn = QtWidgets.QPushButton("Create")
        create_btn.clicked.connect(self.accept)
        create_btn.setDefault(True)
        button_layout.addWidget(create_btn)

        layout.addLayout(button_layout)

    def get_selected_template(self) -> str:
        """Get the selected template ID.

        Returns:
            Template ID string
        """
        checked_button = self.template_group.checkedButton()
        if checked_button:
            return str(checked_button.property("template_id"))
        return "empty"
