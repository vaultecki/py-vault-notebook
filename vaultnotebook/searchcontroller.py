# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Search box: searching the shown page and all pages."""

import logging

from PySide6 import QtCore, QtWidgets

from vaultnotebook import search
from vaultnotebook.gitcontroller import GitController
from vaultnotebook.pagecontroller import PageController
from vaultnotebook.projects import ProjectManager

logger = logging.getLogger(__name__)


class SearchController(QtCore.QObject):
    """Runs searches and shows the results as a page."""

    def __init__(
        self,
        window: QtWidgets.QWidget,
        projects: ProjectManager,
        git: GitController,
        pages: PageController,
    ) -> None:
        super().__init__(window)
        self._window = window
        self.projects = projects
        self.git = git
        self.pages = pages

        self.search_box = QtWidgets.QComboBox()
        self.search_box.setEditable(True)
        self.search_box.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
        self.search_box.currentTextChanged.connect(self.search_page)
        line_edit = self.search_box.lineEdit()
        if line_edit:
            line_edit.setPlaceholderText("Search …")
            line_edit.returnPressed.connect(self.search_all)

    def focus(self) -> None:
        """Let the user type a new search text."""
        self.search_box.setFocus()
        if line_edit := self.search_box.lineEdit():
            line_edit.selectAll()

    def search_page(self) -> None:
        """Search in current page."""
        self.pages.web_page.findText(self.search_box.currentText())

    def search_all(self) -> None:
        """Search all files."""
        search_text = self.search_box.currentText().lower()
        logger.info(f"Search clicked for text: {search_text}")
        if not search_text:
            return

        project_path = self.projects.path
        if not project_path or not self.git.repo:
            logger.warning("No project loaded")
            return

        # Add to search history
        if self.search_box.findText(search_text) < 0:
            self.search_box.addItem(search_text)

        try:
            result = search.search_files(search_text, self.git.list_files(), project_path)
            self.pages.show_asciidoc(result, project_path)
            # The keys belong to the results now, for example Backspace to go back
            self.pages.web_engine_view.setFocus()
        except Exception as e:
            logger.error(f"Search error: {e}")
            QtWidgets.QMessageBox.warning(self._window, "Error", f"Search failed:\n{e}")
