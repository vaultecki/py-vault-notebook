# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Main window and start of the application."""

import logging
import os
import pathlib
import sys
from collections.abc import Callable
from typing import Any

from PySide6 import QtCore, QtGui, QtWidgets

from vaultnotebook import editpage, safewrite
from vaultnotebook.gitcontroller import GitController
from vaultnotebook.pageactions import PageActions
from vaultnotebook.pagecontroller import PageController
from vaultnotebook.projects import ProjectManager
from vaultnotebook.searchcontroller import SearchController

logger = logging.getLogger(__name__)

APP_NAME = "VaultNotebook"
LOGO_FILE = pathlib.Path(__file__).resolve().parent / "data" / "logo.svg"

# Colors of the desktop, so it fits light and dark themes
MAIN_BUTTON_STYLE = (
    "QPushButton { background: palette(highlight); color: palette(highlighted-text); "
    "font-weight: bold; border: none; border-radius: 4px; padding: 5px 16px; }"
    "QPushButton:focus { border: 1px solid palette(window-text); }"
)


class Notebook(QtWidgets.QMainWindow):
    """Main window: builds the user interface and coordinates its parts."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self._closed = False

        self.projects = ProjectManager()
        self.projects.read_config()

        self.edit_page_window = editpage.EditPage()
        self.git = GitController(self, self._dialog_parent)
        self.pages = PageController(self, self.projects, self.git)
        self.actions_for_page = PageActions(self, self.projects, self.git, self.pages)
        self.search = SearchController(self, self.projects, self.git, self.pages)

        self.project_drop_down = QtWidgets.QComboBox()
        self.statusBar().addPermanentWidget(self.git.sync_button)
        self.git.message.connect(lambda text: self.statusBar().showMessage(text, 15000))
        self.pages.message.connect(lambda text: self.statusBar().showMessage(text, 15000))
        self.actions_for_page.message.connect(
            lambda text: self.statusBar().showMessage(text, 15000)
        )
        self.init_ui()

        self._initialize_repository()
        self._connect_edit_window_signals()

        # Load start page
        self.pages.load_page((self.projects.current or {}).get("last_ascii_file"))

    def _initialize_repository(self) -> None:
        """Initialize Git repository for current project."""
        while True:
            projects = self.projects.projects

            if not projects:
                result = QtWidgets.QMessageBox.question(
                    self,
                    "No project",
                    "No project found. Do you want to create a new one?",
                    QtWidgets.QMessageBox.StandardButton.Yes
                    | QtWidgets.QMessageBox.StandardButton.No,
                )
                if result != QtWidgets.QMessageBox.StandardButton.Yes:
                    logger.error("No projects available, exiting")
                    sys.exit(1)
                self.create_new_project()
                if self.git.repo:
                    return
                continue

            project_name = self.projects.current_name
            if project_name not in projects:
                project_name = next(iter(projects))
                self.projects.select(project_name)

            try:
                self.git.open(projects[project_name]["path"])
                self._select_project(project_name)
                return
            except Exception as e:
                logger.error(f"Failed to initialize repository: {e}")
                QtWidgets.QMessageBox.critical(
                    self,
                    "Error",
                    f"Project {project_name} could not be loaded:\n{e}\n\n"
                    "The project will be removed from the configuration. Its files are kept.",
                )
                self.projects.remove(project_name)
                self._remove_from_drop_down(project_name)

    def _select_project(self, project_name: str) -> None:
        """Select a project in the drop down without triggering a reload."""
        blocker = QtCore.QSignalBlocker(self.project_drop_down)
        if self.project_drop_down.findText(project_name) < 0:
            self.project_drop_down.addItem(project_name)
        self.project_drop_down.setCurrentText(project_name)
        blocker.unblock()

    def _remove_from_drop_down(self, project_name: str) -> None:
        """Remove a project from the drop down without triggering a reload."""
        blocker = QtCore.QSignalBlocker(self.project_drop_down)
        self.project_drop_down.removeItem(self.project_drop_down.findText(project_name))
        blocker.unblock()

    def _connect_edit_window_signals(self) -> None:
        """Connect edit window signals to main window handlers."""
        self.edit_page_window.ascii_file_changed.connect(self.pages.load_page)
        self.edit_page_window.ascii_file_changed.connect(self.git.update_file)
        self.edit_page_window.project_new_file.connect(self.git.add_file)
        self.edit_page_window.geometry_update.connect(self.edit_page_window_geometry)
        self.edit_page_window.project_data_changed.connect(self.projects.update_current)
        self.edit_page_window.show_commits_requested.connect(self.git.show_commits)
        self.edit_page_window.show_history_requested.connect(self.git.show_file_history)

    def _dialog_parent(self) -> QtWidgets.QWidget:
        """The editor is modal, dialogs opened from it must be its children."""
        if self.edit_page_window.isVisible():
            return self.edit_page_window
        return self

    def init_ui(self) -> None:
        """Initialize the user interface."""
        vbox = QtWidgets.QVBoxLayout()
        hbox = QtWidgets.QHBoxLayout()

        # Project dropdown
        self.project_drop_down.setMinimumWidth(130)
        hbox.addWidget(self.project_drop_down)

        project_highlight = self.projects.current_name
        for project_name in self.projects.projects:
            if not project_highlight:
                project_highlight = project_name
            self.project_drop_down.addItem(project_name)

        if project_highlight:
            self.project_drop_down.setCurrentText(project_highlight)

        self.project_drop_down.currentTextChanged.connect(self.on_project_change)

        # Back button
        back_button = QtWidgets.QPushButton("← Back")
        back_button.setToolTip("Go back to the previous page (Backspace)")
        for keys in ("Backspace", "Alt+Left"):
            # In a text field, Backspace still deletes text
            back_shortcut = QtGui.QShortcut(QtGui.QKeySequence(keys), self)
            back_shortcut.activated.connect(self.pages.go_back)
        back_button.clicked.connect(self.pages.go_back)
        hbox.addWidget(back_button)

        # Search
        hbox.addWidget(self.search.search_box, 1)
        search_button = QtWidgets.QPushButton("Search")
        search_button.setToolTip("Search all pages (Enter)")
        search_button.clicked.connect(self.search.search_all)
        hbox.addWidget(search_button)
        search_shortcut = QtGui.QShortcut(QtGui.QKeySequence("Ctrl+F"), self)
        search_shortcut.activated.connect(self.search.focus)

        # Edit button, the most important one
        edit_page_button = QtWidgets.QPushButton("Edit Page")
        edit_page_button.setToolTip("Open the current page in the editor (Ctrl+E)")
        edit_page_button.setShortcut(QtGui.QKeySequence("Ctrl+E"))
        edit_page_button.setStyleSheet(MAIN_BUTTON_STYLE)
        edit_page_button.clicked.connect(self.on_click_edit_page)
        hbox.addWidget(edit_page_button)

        # Everything that is needed less often
        menu_button = QtWidgets.QPushButton("Menu")
        menu_button.setMenu(self._create_menu(menu_button))
        hbox.addWidget(menu_button)

        # Layout assembly
        vbox.addLayout(hbox)
        vbox.addWidget(self.pages.breadcrumb)
        vbox.addWidget(self.pages.web_engine_view, 1)

        main_widget = QtWidgets.QWidget()
        main_widget.setLayout(vbox)
        self.setCentralWidget(main_widget)

        # Set window geometry
        geometry = self.projects.data.get("geometry", [300, 250, 900, 600])
        self.setGeometry(geometry[0], geometry[1], geometry[2], geometry[3])

        logger.info("Main window widgets created")

    def _create_menu(self, parent: QtWidgets.QWidget) -> QtWidgets.QMenu:
        """Create the menu of the main window.

        Args:
            parent: Button the menu belongs to
        """
        groups: list[list[tuple[str, str, Callable[[], None]]]] = [
            [
                ("Pages that link here", "", self.actions_for_page.show_backlinks),
                ("Rename or move page …", "F2", self.actions_for_page.rename_page),
                ("Delete page …", "", self.actions_for_page.delete_page),
                ("Export page as PDF …", "", self.pages.export_pdf),
            ],
            [
                ("Graph of all pages", "", self.pages.show_graph),
                ("Maintenance", "", self.pages.show_maintenance_page),
                ("Commits", "", self.git.show_commits),
            ],
            [
                ("Add / New Project …", "", self.create_new_project),
                ("Git settings …", "", self.git.show_config),
            ],
            [("Help", "F1", self.pages.show_manual)],
        ]
        menu = QtWidgets.QMenu(parent)
        for group in groups:
            menu.addSeparator()
            for text, shortcut, function in group:
                action = menu.addAction(text)
                action.setShortcut(QtGui.QKeySequence(shortcut))
                # The signal passes on an argument that the functions do not expect
                action.triggered.connect(lambda _checked=False, function=function: function())
                # Shortcuts only work in a visible widget, and the menu is closed
                self.addAction(action)
        return menu

    def create_new_project(self) -> None:
        """Create or add a new project."""
        logger.debug("Creating new project")

        project_path_str = QtWidgets.QFileDialog.getExistingDirectory(self, "Select Directory")

        if not project_path_str:
            logger.warning("No directory selected")
            return

        project_path = pathlib.Path(project_path_str)
        project_name = project_path.name

        # Check if project already exists
        if project_name in self.projects.projects:
            QtWidgets.QMessageBox.information(
                self, "Add Project", "The project is already in the list"
            )
            logger.error("Project already in list")
            return

        index_file = self.projects.index_file
        filepath = project_path / index_file

        # Create index file if it doesn't exist
        if not filepath.exists():
            text_str = (
                f"== New project {project_name}\n\n"
                "AsciiDoc format\n\n"
                "link:https://docs.asciidoctor.org/asciidoc/latest/"
                "syntax-quick-reference/[Link to Quick Reference Guide]\n"
            )

            try:
                safewrite.write_text(filepath, text_str)
                logger.info(f"New index file created: {filepath}")
            except OSError as e:
                logger.error(f"Could not write index file {filepath}: {e}")
                QtWidgets.QMessageBox.critical(
                    self, "Error", f"Could not create the index file:\n{e}"
                )
                return
        else:
            logger.info(f"Index file {filepath} already exists")

        self.projects.add(project_name, project_path_str)

        # Update UI
        self._select_project(project_name)

        # Initialize repository
        try:
            self.git.open(project_path_str)
            self.git.add_file(index_file)
        except Exception as e:
            logger.error(f"Failed to initialize git: {e}")
            QtWidgets.QMessageBox.warning(
                self, "Warning", f"Could not initialize the git repository:\n{e}"
            )

        self.pages.load_page()

    def on_project_change(self) -> None:
        """Handle project dropdown change."""
        new_project_name = self.project_drop_down.currentText()
        logger.info(f"Project changed to {new_project_name}")

        self.projects.select(new_project_name)

        project_path = self.projects.path
        if not project_path:
            logger.error(f"No path found for project {new_project_name}")
            return

        # Initialize new repository
        try:
            self.git.open(project_path)
        except Exception as e:
            logger.error(f"Failed to load project: {e}")
            QtWidgets.QMessageBox.critical(self, "Error", f"Could not load the project:\n{e}")
            return

        self.pages.load_page()

    def on_click_edit_page(self) -> None:
        """Open editor for current page."""
        logger.info("Edit clicked")
        if self._closed:
            return  # The button reacts to its shortcut with a delay

        project_name = self.projects.current_name
        project = self.projects.current

        if not project:
            logger.error(f"Project '{project_name}' not found")
            return

        if not self.pages.current_file_name:
            logger.warning("No file currently loaded to edit")
            QtWidgets.QMessageBox.warning(self, "Error", "No file loaded to edit")
            return

        file_name = self.pages.current_file_name
        if not (pathlib.Path(self.projects.path) / file_name).is_file():
            # For example after going back to it
            QtWidgets.QMessageBox.warning(
                self, "Error", f"The page {file_name} does not exist any more"
            )
            return
        file_extension = file_name.split(".")[-1].lower()

        if file_extension in ["adoc", "asciidoc"]:
            logger.info(f"Editing page {file_name}")
            self.open_editor_window(project, project_name, file_name)
        else:
            logger.warning(f"Cannot edit file type: {file_extension}")
            QtWidgets.QMessageBox.information(
                self, "Note", f"Files of type '{file_extension}' cannot be edited"
            )

    def open_editor_window(
        self, project_data: dict[str, Any], project_name: str, file_name: str
    ) -> None:
        """Load data into editor window and show it.

        Args:
            project_data: Project configuration
            project_name: Name of the project
            file_name: Relative path to file
        """
        try:
            if not self.git.repo:
                raise ValueError("No repository initialized")

            file_list = self.git.list_files()

            self.edit_page_window.load_document(
                project_data=project_data,
                project_name=project_name,
                file_name=file_name,
                file_list=file_list,
            )

            geometry = self.projects.data.get("edit_window_geometry", [300, 300, 600, 600])
            self.edit_page_window.set_geometry(geometry)
            self.edit_page_window.show()

        except Exception as e:
            logger.error(f"Failed to load document into editor: {e}")
            QtWidgets.QMessageBox.warning(self, "Error", f"Could not open the editor:\n{e}")

    def edit_page_window_geometry(self, geometry: tuple[int, int, int, int]) -> None:
        """Save editor window geometry.

        Args:
            geometry: Tuple of (x, y, width, height)
        """
        self.projects.data.update({"edit_window_geometry": geometry})

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        """Handle application close event.

        Args:
            event: Close event
        """
        if self._closed:
            return
        logger.info("Closing the notebook window")

        # Editor first: it may still save, which needs repository and web view
        if self.edit_page_window.isVisible() and not self.edit_page_window.close():
            event.ignore()
            return
        self._closed = True
        self.edit_page_window.deleteLater()

        # Save geometry
        geometry = self.geometry().getRect()
        self.projects.data.update({"geometry": geometry})

        # Write config
        self.projects.write_config()

        # Waiting for git may take a moment, do not show a frozen window
        self.hide()

        # Cleanup repository
        self.git.close()

        # Cleanup web view
        self.pages.cleanup()

        # Cleanup commit browser
        if self.git.commit_browser:
            self.git.commit_browser.close()


class NotebookApp:
    """Main application class."""

    def __init__(self) -> None:
        self.app = QtWidgets.QApplication(sys.argv)
        self.app.setWindowIcon(QtGui.QIcon(str(LOGO_FILE)))
        # Wayland finds the icon through the desktop file of this name
        self.app.setDesktopFileName(os.environ.get("FLATPAK_ID", "vaultnotebook"))
        self.notes = Notebook()

    def run(self) -> None:
        """Run the application."""
        self.notes.show()
        self.app.exec()


def run() -> None:
    """Start the application."""
    logging.basicConfig(
        level=logging.DEBUG, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )
    logger.info(f"Starting {APP_NAME}")
    NotebookApp().run()
