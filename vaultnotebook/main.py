# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Main application file for Notebook application.

Handles project management, file viewing, and Git integration.
"""

import datetime
import html
import json
import logging
import os
import pathlib
import shutil
import sys
import time
from typing import Any

from PySide6 import QtCore, QtGui, QtWebEngineCore, QtWebEngineWidgets, QtWidgets

from vaultnotebook import (
    commitbrowser,
    configfile,
    converter,
    editpage,
    gitconfig,
    graphview,
    historyviewer,
    notegit,
    search,
    templates,
    wikipages,
)

logger = logging.getLogger(__name__)

DATA_DIR = pathlib.Path(__file__).resolve().parent / "data"
LOGO_FILE = DATA_DIR / "logo.svg"
MANUAL_FILE = DATA_DIR / "manual" / "manual.adoc"


class NotebookPage(QtWebEngineCore.QWebEnginePage):
    """Custom WebEnginePage to customize link navigation handling.

    Signals:
        nav_link_clicked_internal_signal: Emitted for internal file links
        nav_link_clicked_external_signal: Emitted for external URLs
    """

    nav_link_clicked_internal_signal = QtCore.Signal(QtCore.QUrl)
    nav_link_clicked_external_signal = QtCore.Signal(QtCore.QUrl)

    def acceptNavigationRequest(
        self,
        url: QtCore.QUrl | str,
        _type: QtWebEngineCore.QWebEnginePage.NavigationType,
        isMainFrame: bool,
    ) -> bool:
        """Handle navigation requests and emit appropriate signals.

        Args:
            url: Target URL
            _type: Type of navigation
            isMainFrame: Whether this is the main frame

        Returns:
            True to allow navigation, False to block it
        """
        url = QtCore.QUrl(url)
        if _type == QtWebEngineCore.QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
            logger.debug(f"URL clicked: {url.toString()}")

            if not url.isValid() or url.isEmpty():
                logger.warning("Invalid URL")
                return False

            no_fragment = QtCore.QUrl.UrlFormattingOption.RemoveFragment
            if url.hasFragment() and url.matches(self.url(), no_fragment):  # type: ignore[arg-type]
                return True  # Jump within the current page

            if url.isLocalFile():
                logger.debug("Emitting signal to handle local file")
                self.nav_link_clicked_internal_signal.emit(url)
                return False

            logger.debug("Emitting signal for external URL")
            self.nav_link_clicked_external_signal.emit(url)
            return False

        return super().acceptNavigationRequest(url, _type, isMainFrame)


class Notebook(QtWidgets.QMainWindow):
    """Main notebook application window.

    Manages projects, files, and provides AsciiDoc viewing and editing.
    """

    def __init__(self) -> None:
        super().__init__()

        # Initialize variables
        self.config_filename: pathlib.Path | None = None
        self.data: dict[str, Any] = {}
        self._closed = False
        self._commit_warning_shown = False
        self.current_file_name: str | None = None
        self.commit_browser: commitbrowser.CommitBrowserDialog | None = None
        self.repo: notegit.NoteGit | None = None

        # Initialize UI elements
        self.project_drop_down = QtWidgets.QComboBox()
        self.search_box = QtWidgets.QComboBox()
        self.breadcrumb = QtWidgets.QLabel()
        self.breadcrumb.linkActivated.connect(self.on_breadcrumb_clicked)
        self.sync_button = QtWidgets.QToolButton()
        self.sync_button.setAutoRaise(True)
        self.sync_button.clicked.connect(self.on_sync_clicked)
        self.statusBar().addPermanentWidget(self.sync_button)
        self.setWindowTitle("Notebook")

        # Read configuration
        self.read_config()

        # Initialize web view
        self.web_engine_view = QtWebEngineWidgets.QWebEngineView()
        self.web_page = NotebookPage(self)
        # Queued: starting a navigation or a dialog from within
        # acceptNavigationRequest crashes newer Qt WebEngine versions
        queued = QtCore.Qt.ConnectionType.QueuedConnection
        self.web_page.nav_link_clicked_internal_signal.connect(self.on_internal_url, queued)
        self.web_page.nav_link_clicked_external_signal.connect(self.on_external_url, queued)
        self.web_engine_view.setPage(self.web_page)

        # Connect to URL change events to track current file
        self.web_page.urlChanged.connect(self.on_url_changed)

        # Initialize UI
        self.init_ui()

        # Initialize repository
        self._initialize_repository()

        # Initialize edit window
        self.edit_page_window = editpage.EditPage()
        self._connect_edit_window_signals()

        # Load start page
        project_name = self.data.get("last_project", self.project_drop_down.currentText())
        last_file = self.data.get("projects", {}).get(project_name, {}).get("last_ascii_file", "")
        self.load_page(last_file)

    def _initialize_repository(self) -> None:
        """Initialize Git repository for current project."""
        while True:
            projects = self.data.setdefault("projects", {})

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
                if self.repo:
                    return
                continue

            project_name: str = self.data.get("last_project", "")
            if project_name not in projects:
                project_name = next(iter(projects))
                self.data["last_project"] = project_name

            try:
                self._open_repository(projects[project_name]["path"])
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
                projects.pop(project_name)
                self._remove_from_drop_down(project_name)
                self.write_config()

    def _open_repository(self, project_path: str) -> notegit.NoteGit:
        """Open the repository of a project and shut down the previous one.

        The old git thread has to be stopped first: Qt aborts the application
        when a running QThread is garbage collected.
        """
        self._close_repository()
        self.repo = notegit.NoteGit(project_path)
        self.repo.status_changed.connect(self.on_sync_status)
        self.repo.notes_updated.connect(self.on_notes_updated)
        self.on_sync_status(self.repo.status)
        return self.repo

    def _close_repository(self) -> None:
        """Stop the git thread of the current repository."""
        if self.repo:
            self.repo.cleanup()
            self.repo = None

    def on_sync_status(self, status: notegit.SyncStatus) -> None:
        """Show the state of the synchronisation in the status bar."""
        warning = "⚠ " if status.state.is_problem else ""
        self.sync_button.setText(f"{warning}{status.state.value}")
        self.sync_button.setEnabled(status.state is not notegit.SyncState.RUNNING)
        if status.state is notegit.SyncState.NO_REMOTE:
            self.sync_button.setToolTip("No remote is set up. Click to add one.")
        elif status.state.is_problem:
            self.sync_button.setToolTip("Click for details")
        else:
            self.sync_button.setToolTip("Click to sync now")

    def on_notes_updated(self) -> None:
        """Tell the user that the shown page may be outdated."""
        self.statusBar().showMessage("New changes were loaded from the server", 15000)

    def on_sync_clicked(self) -> None:
        """Sync now. Problems are explained first."""
        if not self.repo:
            return
        status = self.repo.status
        if status.state is notegit.SyncState.NO_REMOTE:
            self.on_show_git_config()
            return
        if status.state.is_problem:
            box = QtWidgets.QMessageBox(self)
            box.setIcon(QtWidgets.QMessageBox.Icon.Warning)
            box.setWindowTitle("Sync")
            box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            box.setText(status.state.value)
            box.setInformativeText(status.detail)
            sync_button = box.addButton("Sync now", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
            box.addButton(QtWidgets.QMessageBox.StandardButton.Close)
            box.exec()
            if box.clickedButton() is not sync_button:
                return
        self.repo.sync()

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
        self.edit_page_window.ascii_file_changed.connect(self.load_page)
        self.edit_page_window.ascii_file_changed.connect(self.on_file_edited)
        self.edit_page_window.project_new_file.connect(self.on_upload_file)
        self.edit_page_window.geometry_update.connect(self.edit_page_window_geometry)
        self.edit_page_window.project_data_changed.connect(self.project_data_update)
        self.edit_page_window.show_commits_requested.connect(self.on_show_commits)
        self.edit_page_window.show_history_requested.connect(self.on_show_file_history)

    def on_external_url(self, url: QtCore.QUrl) -> None:
        """Handle external URL click with user confirmation.

        Args:
            url: External URL to open
        """
        reply = QtWidgets.QMessageBox.question(
            self,
            "Open external link",
            f"Are you sure you want to open the URL '{url.toString()}' in an external browser?",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )

        if reply == QtWidgets.QMessageBox.StandardButton.Yes:
            logger.debug(f"Opening link {url.toString()} in external browser")
            QtGui.QDesktopServices.openUrl(url)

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
            if not self.repo:
                raise ValueError("No repository initialized")

            file_list = self.repo.list_all_files()

            self.edit_page_window.load_document(
                project_data=project_data,
                project_name=project_name,
                file_name=file_name,
                file_list=file_list,
            )

            geometry = self.data.get("edit_window_geometry", [300, 300, 600, 600])
            self.edit_page_window.set_geometry(geometry)
            self.edit_page_window.show()

        except Exception as e:
            logger.error(f"Failed to load document into editor: {e}")
            QtWidgets.QMessageBox.warning(self, "Error", f"Could not open the editor:\n{e}")

    def read_config(self) -> None:
        """Read configuration from JSON file."""
        home_dir = pathlib.Path.home()

        if os.name in ["nt", "windows"]:
            config_dir = home_dir / "AppData" / "Local" / "ThaNote"
        else:
            config_dir = home_dir / ".config" / "ThaNote"

        # Create config directory if it doesn't exist
        config_dir.mkdir(parents=True, exist_ok=True)

        self.config_filename = config_dir / "config.json"
        logger.debug(f"Reading config from {self.config_filename}")

        try:
            if self.config_filename.exists():
                data = json.loads(self.config_filename.read_text(encoding="utf-8"))
            else:
                logger.info("Config file doesn't exist, creating new one")
                data = {}
        except json.JSONDecodeError as e:
            # The next write replaces the file, so keep what is left of it
            backup = self.config_filename.with_name("config.json.broken")
            shutil.copy(self.config_filename, backup)
            logger.error(f"Config file corrupted, copied to {backup}: {e}")
            data = {}
        except Exception as e:
            logger.warning(f"Error reading config: {e}")
            data = {}

        self.data = data

    def write_config(self) -> None:
        """Write configuration to JSON file."""
        logger.info("Writing config")

        if not self.config_filename:
            logger.error("No config filename set")
            return

        try:
            configfile.write_json(self.config_filename, self.data)
            logger.debug("Config written successfully")
        except Exception as e:
            logger.error(f"Error writing config: {e}")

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
        if self.data.get("projects", {}).get(project_name, False):
            QtWidgets.QMessageBox.information(
                self, "Add Project", "The project is already in the list"
            )
            logger.error("Project already in list")
            return

        index_file = self.data.get("index_file", "index.asciidoc")
        self.data.update({"index_file": index_file})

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
                filepath.write_text(text_str, encoding="utf-8")
                logger.info(f"New index file created: {filepath}")
            except OSError as e:
                logger.error(f"Could not write index file {filepath}: {e}")
                QtWidgets.QMessageBox.critical(
                    self, "Error", f"Could not create the index file:\n{e}"
                )
                return
        else:
            logger.info(f"Index file {filepath} already exists")

        # Add project to config
        projects = self.data.get("projects", {})
        projects.update(
            {
                project_name: {
                    "path": project_path_str,
                    "create_date": time.time(),
                    "last_ascii_file": index_file,
                }
            }
        )
        self.data.update({"projects": projects})
        self.data.update({"last_project": project_name})

        self.write_config()

        # Update UI
        self._select_project(project_name)

        # Initialize repository
        try:
            self._open_repository(project_path_str).add_file(index_file)
        except Exception as e:
            logger.error(f"Failed to initialize git: {e}")
            QtWidgets.QMessageBox.warning(
                self, "Warning", f"Could not initialize the git repository:\n{e}"
            )

        self.load_page()

    def on_project_change(self) -> None:
        """Handle project dropdown change."""
        new_project_name = self.project_drop_down.currentText()
        logger.info(f"Project changed to {new_project_name}")

        self.data.update({"last_project": new_project_name})

        project_path = self.data.get("projects", {}).get(new_project_name, {}).get("path")
        if not project_path:
            logger.error(f"No path found for project {new_project_name}")
            return

        # Initialize new repository
        try:
            self._open_repository(project_path)
        except Exception as e:
            logger.error(f"Failed to load project: {e}")
            QtWidgets.QMessageBox.critical(self, "Error", f"Could not load the project:\n{e}")
            return

        self.load_page()

    def init_ui(self) -> None:
        """Initialize the user interface."""
        vbox = QtWidgets.QVBoxLayout()
        hbox = QtWidgets.QHBoxLayout()
        hbox2 = QtWidgets.QHBoxLayout()

        # Project dropdown
        self.project_drop_down.setMinimumWidth(130)
        hbox.addWidget(self.project_drop_down)

        project_highlight = self.data.get("last_project", "")
        for project_name in list(self.data.get("projects", {}).keys()):
            if not project_highlight:
                project_highlight = project_name
            self.project_drop_down.addItem(project_name)

        if project_highlight:
            self.project_drop_down.setCurrentText(project_highlight)

        self.project_drop_down.currentTextChanged.connect(self.on_project_change)

        # Search box
        self.search_box.setEditable(True)
        self.search_box.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
        hbox.addWidget(self.search_box)
        self.search_box.currentTextChanged.connect(self.on_search_local)

        # Search button
        search_button = QtWidgets.QPushButton("🔎")
        hbox.addWidget(search_button)
        search_button.clicked.connect(self.on_click_search)

        # Commits button
        open_git_button = QtWidgets.QPushButton("Commits")
        hbox.addWidget(open_git_button)
        open_git_button.clicked.connect(self.on_show_commits)

        # Git config button
        git_config_button = QtWidgets.QPushButton("⚙️")
        git_config_button.setToolTip("Git configuration - remotes and user")
        hbox.addWidget(git_config_button)
        git_config_button.clicked.connect(self.on_show_git_config)

        # Special page button
        special_button = QtWidgets.QPushButton("🔧")
        special_button.setToolTip("Wiki maintenance - orphaned and wanted pages")
        hbox.addWidget(special_button)
        special_button.clicked.connect(self.on_show_special_page)

        # Graph view button
        graph_button = QtWidgets.QPushButton("📊")
        graph_button.setToolTip("Graph view - visualize the wiki structure")
        hbox.addWidget(graph_button)
        graph_button.clicked.connect(self.on_show_graph_view)

        # Add/New project button
        add_project_button = QtWidgets.QPushButton("Add / New Project", self)
        hbox2.addWidget(add_project_button)
        add_project_button.clicked.connect(self.create_new_project)

        # Export button
        export_button = QtWidgets.QPushButton("Export", self)
        hbox2.addWidget(export_button)
        export_button.clicked.connect(self.on_export_pdf)

        # Edit button
        edit_page_button = QtWidgets.QPushButton("Edit Page", self)
        hbox2.addWidget(edit_page_button)
        edit_page_button.clicked.connect(self.on_click_edit_page)

        # Back button
        page_back_btn = QtWidgets.QPushButton("Back", self)
        hbox2.addWidget(page_back_btn)
        page_back_btn.clicked.connect(self.on_back_btn)

        # Help button
        help_button = QtWidgets.QPushButton("Help", self)
        help_button.setToolTip("Open the manual")
        hbox2.addWidget(help_button)
        help_button.clicked.connect(self.on_show_manual)

        # Layout assembly
        vbox.addLayout(hbox)
        vbox.addLayout(hbox2)
        vbox.addWidget(self.breadcrumb)
        vbox.addWidget(self.web_engine_view, 1)

        main_widget = QtWidgets.QWidget()
        main_widget.setLayout(vbox)
        self.setCentralWidget(main_widget)

        # Set window geometry
        geometry = self.data.get("geometry", [300, 250, 900, 600])
        self.setGeometry(geometry[0], geometry[1], geometry[2], geometry[3])

        logger.info("Main window widgets created")

    def on_show_commits(self) -> None:
        """Show git commit browser dialog."""
        logger.info("Showing commit browser")

        # Prevent multiple windows
        if self.commit_browser is not None and self.commit_browser.isVisible():
            self.commit_browser.activateWindow()
            return

        if not self.repo:
            QtWidgets.QMessageBox.warning(self, "Error", "No repository loaded")
            return

        try:
            log_text = self.repo.get_commit_log()
        except Exception as e:
            logger.error(f"Could not get git log: {e}")
            QtWidgets.QMessageBox.warning(self, "Error", f"Could not read the git log:\n{e}")
            return

        # Create and show dialog (non-modal with .show())
        self.commit_browser = commitbrowser.CommitBrowserDialog(log_text, self._dialog_parent())
        # The dialog deletes itself when closed, so drop the reference as well
        self.commit_browser.finished.connect(self._on_commit_browser_closed)
        self.commit_browser.show()

    def _on_commit_browser_closed(self) -> None:
        """Forget the commit browser after it was closed."""
        self.commit_browser = None

    def _dialog_parent(self) -> QtWidgets.QWidget:
        """The editor is modal, dialogs opened from it must be its children."""
        if self.edit_page_window.isVisible():
            return self.edit_page_window
        return self

    def on_show_git_config(self) -> None:
        """Show Git configuration dialog."""
        logger.info("Showing Git configuration dialog")

        if not self.repo:
            QtWidgets.QMessageBox.warning(self, "Error", "No repository loaded")
            return

        try:
            remotes = self.repo.get_remotes()
            dialog = gitconfig.GitConfigDialog(self.repo, self)
            dialog.exec()
            if self.repo.get_remotes() != remotes:
                self.repo.sync()
        except Exception as e:
            logger.error(f"Error opening Git config dialog: {e}")
            QtWidgets.QMessageBox.critical(
                self, "Error", f"Could not open the git configuration:\n{e}"
            )

    def on_show_file_history(self, file_name: str) -> None:
        """Show file history dialog.

        Args:
            file_name: Relative path to file
        """
        logger.info(f"Showing file history for: {file_name}")

        if not self.repo:
            QtWidgets.QMessageBox.warning(self, "Error", "No repository loaded")
            return

        try:
            dialog = historyviewer.HistoryViewerDialog(self.repo, file_name, self._dialog_parent())
            dialog.exec()
        except Exception as e:
            logger.error(f"Error opening history viewer: {e}")
            QtWidgets.QMessageBox.critical(
                self, "Error", f"Could not open the version history:\n{e}"
            )

    def on_show_special_page(self) -> None:
        """Show special maintenance page with orphaned and wanted pages."""
        logger.info("Generating special maintenance page")

        if not self.repo:
            QtWidgets.QMessageBox.warning(self, "Error", "No repository loaded")
            return

        project_name = self.project_drop_down.currentText()
        project_path = self.data.get("projects", {}).get(project_name, {}).get("path", "")

        if not project_path:
            logger.warning("No project path found")
            return

        try:
            # Get all files
            file_list = self.repo.list_all_files()

            # Generate special page content
            special_content = wikipages.generate_special_page(file_list, project_path)

            # Convert to HTML
            html_text = converter.text_2_html(special_content)

            # Display in web view
            base_url = QtCore.QUrl.fromLocalFile(project_path + os.path.sep)
            self.web_page.setHtml(html_text, base_url)

            logger.info("Special page generated successfully")

        except Exception as e:
            logger.error(f"Error generating special page: {e}")
            QtWidgets.QMessageBox.critical(
                self, "Error", f"Could not generate the maintenance page:\n{e}"
            )

    def on_show_graph_view(self) -> None:
        """Show interactive graph visualization of wiki structure."""
        logger.info("Generating graph visualization")

        if not self.repo:
            QtWidgets.QMessageBox.warning(self, "Error", "No repository loaded")
            return

        project_name = self.project_drop_down.currentText()
        project_path = self.data.get("projects", {}).get(project_name, {}).get("path", "")

        if not project_path:
            logger.warning("No project path found")
            return

        try:
            # Get all files
            file_list = self.repo.list_all_files()

            # Generate graph HTML
            graph_html = graphview.generate_graph_html(file_list, project_path)

            # Display in web view
            base_url = QtCore.QUrl.fromLocalFile(project_path + os.path.sep)
            self.web_page.setHtml(graph_html, base_url)

            logger.info("Graph view generated successfully")

        except Exception as e:
            logger.error(f"Error generating graph view: {e}")
            QtWidgets.QMessageBox.critical(
                self, "Error", f"Could not generate the graph view:\n{e}"
            )

    def on_show_manual(self) -> None:
        """Show the manual that comes with the application."""
        logger.info("Showing the manual")
        html_text = converter.text_2_html(MANUAL_FILE.read_text(encoding="utf-8"))
        self.web_page.setHtml(html_text, QtCore.QUrl.fromLocalFile(str(MANUAL_FILE)))

    def on_search_local(self) -> None:
        """Search in current page."""
        search_text = self.search_box.currentText()
        self.web_page.findText(search_text)

    def on_click_search(self) -> None:
        """Search all files."""
        search_text = self.search_box.currentText().lower()
        logger.info(f"Search clicked for text: {search_text}")

        if not search_text:
            return

        project_name = self.project_drop_down.currentText()
        project_path = self.data.get("projects", {}).get(project_name, {}).get("path", "")

        if not project_path:
            logger.warning("No project path found")
            return

        if not self.repo:
            logger.warning("No repository initialized")
            return

        base_url = QtCore.QUrl.fromLocalFile(project_path + os.path.sep)

        # Add to search history
        if self.search_box.findText(search_text) < 0:
            self.search_box.addItem(search_text)

        # Perform search
        try:
            file_list = self.repo.list_all_files()
            search_result = search.search_files(search_text, file_list, project_path)
            html_text = converter.text_2_html(search_result)
            self.web_page.setHtml(html_text, base_url)
        except Exception as e:
            logger.error(f"Search error: {e}")
            QtWidgets.QMessageBox.warning(self, "Error", f"Search failed:\n{e}")

    def load_page(self, file_name: str | None = None) -> None:
        """Load and display a page.

        Args:
            file_name: Relative path to file, or None for index file
        """
        if not file_name:
            file_name = self.data.get("index_file", "index.asciidoc")

        project_name = self.project_drop_down.currentText()
        logger.info(f"Loading page {file_name} from project {project_name}")

        project = self.data.get("projects", {}).get(project_name)
        if not project:
            logger.error(f"Project {project_name} not found")
            return

        project_path = project.get("path")
        if not project_path:
            logger.error(f"No path for project {project_name}")
            return

        full_file_path = pathlib.Path(os.path.normpath(pathlib.Path(project_path) / file_name))
        # Links are relative to the document. The URL also tells on_url_changed
        # which file is shown.
        base_url = QtCore.QUrl.fromLocalFile(str(full_file_path))

        # Security check: ensure file is within project
        try:
            full_file_path_resolved = full_file_path.resolve()
            project_path_resolved = pathlib.Path(project_path).resolve()
            full_file_path_resolved.relative_to(project_path_resolved)
        except ValueError:
            logger.error(f"Security: File {full_file_path} outside project path")
            QtWidgets.QMessageBox.warning(
                self, "Security error", "The file is outside the project directory"
            )
            return

        file_extension = file_name.split(".")[-1].lower()

        # Handle different file types
        if file_extension in [
            "htm",
            "html",
            "txt",
            "md",
            "jpg",
            "png",
            "jpeg",
            "gif",
            "svg",
            "bmp",
        ]:
            logger.info(f"Opening file in webview: {full_file_path}")
            self.web_page.load(base_url)
            return

        if file_extension in ["pdf", "ppt", "doc", "docx"]:
            logger.info(f"Opening file externally: {full_file_path}")
            self.on_external_url(base_url)
            return

        # Handle AsciiDoc files
        if file_extension in ["adoc", "asciidoc"]:
            logger.info(f"Loading asciidoc page {full_file_path}")
            self.current_file_name = file_name

            try:
                text_in = full_file_path.read_text(encoding="utf-8")
            except FileNotFoundError:
                logger.warning(f"File {full_file_path} not found, creating new")
                text_in = "== Empty page\n"

                try:
                    full_file_path.parent.mkdir(parents=True, exist_ok=True)
                    full_file_path.write_text(text_in, encoding="utf-8")
                    if self.repo:
                        self._report_commit(self.repo.add_file(file_name))
                except OSError as e:
                    logger.error(f"Problem writing new file {full_file_path}: {e}")
                    QtWidgets.QMessageBox.critical(
                        self, "Error", f"Could not create the file:\n{e}"
                    )
                    return
            except Exception as e:
                logger.error(f"Error reading file {full_file_path}: {e}")
                QtWidgets.QMessageBox.critical(self, "Error", f"Could not read the file:\n{e}")
                return

            try:
                html_text = converter.text_2_html(text_in)
                self.web_page.setHtml(html_text, base_url)
            except Exception as e:
                logger.error(f"Error converting to HTML: {e}")
                error_html = f"<h1>Conversion Error</h1><pre>{html.escape(str(e))}</pre>"
                self.web_page.setHtml(error_html, base_url)

    def _report_commit(self, committed: bool) -> None:
        """Warn when a saved change did not become a version.

        Once is enough: until a commit works again, the status bar shows it.
        """
        if not committed and not self._commit_warning_shown and self.repo:
            self._commit_warning_shown = True
            QtWidgets.QMessageBox.warning(
                self._dialog_parent(),
                "No version saved",
                "The file is saved, but no version of it could be stored in the history.\n\n"
                f"{self.repo.status.detail}",
            )
        elif committed:
            self._commit_warning_shown = False

    def on_file_edited(self, file_name: str) -> None:
        """Handle file edit event.

        Args:
            file_name: Relative path to edited file
        """
        logger.info(f"Git update {file_name}")
        if self.repo:
            self._report_commit(self.repo.update_file(file_name))

    def on_upload_file(self, file_name: str) -> None:
        """Handle file upload event.

        Args:
            file_name: Relative path to uploaded file
        """
        logger.info(f"Adding uploaded file {file_name} to git")
        if self.repo:
            self._report_commit(self.repo.add_file(file_name))

    def on_click_edit_page(self) -> None:
        """Open editor for current page."""
        logger.info("Edit clicked")

        project_name = self.project_drop_down.currentText()
        project = self.data.get("projects", {}).get(project_name)

        if not project:
            logger.error(f"Project '{project_name}' not found")
            return

        if not self.current_file_name:
            logger.warning("No file currently loaded to edit")
            QtWidgets.QMessageBox.warning(self, "Error", "No file loaded to edit")
            return

        file_name = self.current_file_name
        file_extension = file_name.split(".")[-1].lower()

        if file_extension in ["adoc", "asciidoc"]:
            logger.info(f"Editing page {file_name}")
            self.open_editor_window(project, project_name, file_name)
        else:
            logger.warning(f"Cannot edit file type: {file_extension}")
            QtWidgets.QMessageBox.information(
                self, "Note", f"Files of type '{file_extension}' cannot be edited"
            )

    def edit_page_window_geometry(self, geometry: tuple[int, int, int, int]) -> None:
        """Save editor window geometry.

        Args:
            geometry: Tuple of (x, y, width, height)
        """
        self.data.update({"edit_window_geometry": geometry})

    def project_data_update(self, project_data: dict[str, Any]) -> None:
        """Update project data.

        Args:
            project_data: Updated project data
        """
        project_name = self.project_drop_down.currentText()
        logger.info(f"Updating project data for {project_name}")
        self.data.get("projects", {}).update({project_name: project_data})

    def on_internal_url(self, url: QtCore.QUrl) -> None:
        """Handle internal file URL click.

        Args:
            url: Internal URL to open
        """
        logger.info(f"Opening internal URL: {url.toString()}")

        try:
            project_name = self.project_drop_down.currentText()
            project_path_str = self.data.get("projects", {}).get(project_name, {}).get("path", "")

            if not project_path_str:
                logger.error("No project path configured")
                return

            project_path = pathlib.Path(project_path_str).resolve()
            url_path = pathlib.Path(url.toLocalFile()).resolve()

            # Security check
            try:
                relative_path = url_path.relative_to(project_path)
            except ValueError:
                logger.error(f"Security: Path {url_path} outside project {project_path}")
                QtWidgets.QMessageBox.warning(
                    self, "Security error", "The file is outside the project directory"
                )
                return

            if not url_path.exists() and self.current_file_name:
                # Accept links that are written relative to the project root
                document_dir = (project_path / self.current_file_name).parent
                from_root = (project_path / os.path.relpath(url_path, document_dir)).resolve()
                if from_root.is_relative_to(project_path) and from_root.is_file():
                    url_path = from_root
                    relative_path = from_root.relative_to(project_path)

            if url_path.is_dir():
                self.show_folder(relative_path.as_posix())
                return

            if not url_path.is_file():
                logger.warning(f"File does not exist: {url_path}")
                file_name = str(relative_path)

                # Ask user if they want to create the file with template selection
                dialog = NewFileDialog(file_name, self)

                if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
                    template_name = dialog.get_selected_template()

                    # Create the new file
                    try:
                        # Create directory if needed
                        url_path.parent.mkdir(parents=True, exist_ok=True)

                        # Get template content
                        initial_content = templates.get_template(template_name, url_path.stem)

                        # Write file
                        url_path.write_text(initial_content, encoding="utf-8")
                        logger.info(f"Created new file from template '{template_name}': {url_path}")

                        # Add to git
                        if self.repo:
                            self._report_commit(self.repo.add_file(file_name))

                        # Load the newly created page
                        self.load_page(file_name)

                    except Exception as e:
                        logger.error(f"Failed to create file: {e}")
                        QtWidgets.QMessageBox.critical(
                            self, "Error", f"Could not create the file:\n{e}"
                        )
                else:
                    logger.info("User cancelled file creation")
                return

            file_name = str(relative_path)
            logger.info(f"Loading relative page: {file_name}")
            self.load_page(file_name)

        except Exception as e:
            logger.error(f"Error in on_internal_url: {e}")
            QtWidgets.QMessageBox.critical(self, "Error", f"Could not open the file:\n{e}")

    def on_back_btn(self) -> None:
        """Navigate back in browser history."""
        logger.info("Back button clicked")
        self.web_page.triggerAction(QtWebEngineCore.QWebEnginePage.WebAction.Back)

    def on_url_changed(self, url: QtCore.QUrl) -> None:
        """Handle URL change events to keep track of current file.

        Args:
            url: New URL
        """
        if not url.isLocalFile():
            return

        project_name = self.project_drop_down.currentText()
        project_path = self.data.get("projects", {}).get(project_name, {}).get("path", "")

        if not project_path:
            return

        try:
            url_path = pathlib.Path(url.toLocalFile()).resolve()
            project_path_resolved = pathlib.Path(project_path).resolve()

            if not url_path.is_relative_to(project_path_resolved):
                self._update_breadcrumb(".")  # The manual
                return

            file_name = str(url_path.relative_to(project_path_resolved))
            self._update_breadcrumb(file_name)

            # Only update if it's an editable file
            if file_name.endswith((".adoc", ".asciidoc")):
                self.current_file_name = file_name
                logger.debug(f"Current file updated to: {file_name}")

        except Exception as e:
            logger.error(f"Could not update current file from URL: {e}")

    def _update_breadcrumb(self, file_name: str) -> None:
        """Show the position of a file as "project › folder › file".

        The project and all folders are clickable.

        Args:
            file_name: Relative path to file, "." for generated pages
        """
        project_name = self.project_drop_down.currentText()

        def link(target: str, text: str) -> str:
            return f'<a href="{html.escape(target)}">{html.escape(text)}</a>'

        crumbs = [link(".", project_name)]
        parts = pathlib.PurePath(file_name).parts
        for depth, part in enumerate(parts, start=1):
            if depth < len(parts):
                crumbs.append(link(pathlib.PurePath(*parts[:depth]).as_posix(), part))
            else:
                crumbs.append(html.escape(part))
        self.breadcrumb.setText(" › ".join(crumbs))

    def on_breadcrumb_clicked(self, target: str) -> None:
        """Open the folder of a clicked breadcrumb."""
        self.show_folder(target)

    def show_folder(self, folder: str) -> None:
        """Show the index page of a folder, or an overview if there is none.

        Args:
            folder: Path relative to the project with '/', "." for the project
        """
        if folder == ".":
            self.load_page()
            return

        project_name = self.project_drop_down.currentText()
        folder_path = pathlib.Path(self.data["projects"][project_name]["path"]) / folder
        for index_file in (self.data.get("index_file", "index.asciidoc"), "index.adoc"):
            if (folder_path / index_file).is_file():
                self.load_page(f"{folder}/{index_file}")
                return

        files = self.repo.list_all_files() if self.repo else []
        html_text = converter.text_2_html(wikipages.generate_folder_page(folder, files))
        base_url = QtCore.QUrl.fromLocalFile(str(folder_path) + "/")
        self.web_page.setHtml(html_text, base_url)

    def on_export_pdf(self) -> None:
        """Export current page to PDF."""
        logger.info("Export clicked")

        try:
            export_dir = pathlib.Path.home() / "Downloads"
            if not export_dir.exists():
                export_dir = pathlib.Path.home()
        except Exception:
            export_dir = pathlib.Path.home()

        export_dir_str = self.data.get("export_dir", str(export_dir))
        export_dir = pathlib.Path(export_dir_str)

        current_page_name = pathlib.Path(self.web_page.url().fileName())
        date_str = datetime.datetime.now().strftime("%Y-%m-%d")

        file_name = f"{date_str}_{current_page_name.stem}.pdf"
        default_pdf_path = export_dir / file_name

        pdf_file_dialog = QtWidgets.QFileDialog.getSaveFileName(
            self, "Save PDF file", str(default_pdf_path), "PDF (*.pdf)"
        )

        if pdf_file_dialog and pdf_file_dialog[0]:
            pdf_file_path_str = pdf_file_dialog[0]
            export_parent_dir = str(pathlib.Path(pdf_file_path_str).parent)
            self.data.update({"export_dir": export_parent_dir})

            try:
                self.web_engine_view.page().printToPdf(pdf_file_path_str)
                logger.info(f"Page exported to {pdf_file_path_str}")
            except Exception as e:
                logger.error(f"PDF export failed: {e}")
                QtWidgets.QMessageBox.critical(self, "Error", f"PDF export failed:\n{e}")
        else:
            logger.warning("PDF export cancelled")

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
        self.data.update({"geometry": geometry})

        # Write config
        self.write_config()

        # Waiting for git may take a moment, do not show a frozen window
        self.hide()

        # Cleanup repository
        self._close_repository()

        # Cleanup web view
        self.web_engine_view.setPage(None)  # type: ignore[arg-type]
        self.web_engine_view.deleteLater()
        self.web_page.deleteLater()

        # Cleanup commit browser
        if self.commit_browser:
            self.commit_browser.close()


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
    logger.info("Starting Notebook application")
    NotebookApp().run()
