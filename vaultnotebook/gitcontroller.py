# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Repository of the current project: lifecycle, sync state and git dialogs."""

import logging
from collections.abc import Callable

from PySide6 import QtCore, QtWidgets

from vaultnotebook import commitbrowser, gitconfig, historyviewer, notegit
from vaultnotebook.pagechanges import Change

logger = logging.getLogger(__name__)


class GitController(QtCore.QObject):
    """Opens the repository and connects it with the user interface.

    Signals:
        message: Something the user should know (str)
    """

    message = QtCore.Signal(str)

    def __init__(
        self, window: QtWidgets.QWidget, dialog_parent: Callable[[], QtWidgets.QWidget]
    ) -> None:
        """Initialize without a repository.

        Args:
            window: The main window
            dialog_parent: Returns the window that dialogs belong to
        """
        super().__init__(window)
        self._window = window
        self._dialog_parent = dialog_parent
        self._commit_warning_shown = False
        self.repo: notegit.NoteGit | None = None
        self.commit_browser: commitbrowser.CommitBrowserDialog | None = None

        self.sync_button = QtWidgets.QToolButton()
        self.sync_button.setAutoRaise(True)
        self.sync_button.clicked.connect(self.on_sync_clicked)

    def open(self, project_path: str) -> notegit.NoteGit:
        """Open the repository of a project and shut down the previous one.

        The old git thread has to be stopped first: Qt aborts the application
        when a running QThread is garbage collected.
        """
        self.close()
        self.repo = notegit.NoteGit(project_path)
        self.repo.status_changed.connect(self.on_sync_status)
        self.repo.notes_updated.connect(self.on_notes_updated)
        self.on_sync_status(self.repo.status)
        return self.repo

    def close(self) -> None:
        """Stop the git thread of the current repository."""
        if self.repo:
            # Late messages must not appear in the next project
            self.repo.status_changed.disconnect(self.on_sync_status)
            self.repo.notes_updated.disconnect(self.on_notes_updated)
            self.repo.cleanup()
            self.repo = None

    def list_files(self) -> list[str]:
        """List all files of the project."""
        return self.repo.list_all_files() if self.repo else []

    def add_file(self, file_name: str) -> None:
        """Commit a new file.

        Args:
            file_name: Relative path of the file
        """
        if self.repo:
            self._report_commit(self.repo.add_file(file_name))

    def update_file(self, file_name: str) -> None:
        """Commit a changed file.

        Args:
            file_name: Relative path of the file
        """
        if self.repo:
            self._report_commit(self.repo.update_file(file_name))

    def change_files(self, prepare: Callable[[list[str]], Change], message: str) -> Change:
        """Change several files and commit them together, see NoteGit.change_files()."""
        if not self.repo:
            raise ValueError("No repository loaded")
        change, committed = self.repo.change_files(prepare, message)
        self._report_commit(committed)
        return change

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
        self.message.emit("New changes were loaded from the server")

    def on_sync_clicked(self) -> None:
        """Sync now. Problems are explained first."""
        if not self.repo:
            return
        status = self.repo.status
        if status.state is notegit.SyncState.NO_REMOTE:
            self.show_config()
            return
        if status.state.is_problem:
            box = QtWidgets.QMessageBox(self._window)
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

    def show_commits(self) -> None:
        """Show git commit browser dialog."""
        logger.info("Showing commit browser")

        # Prevent multiple windows
        if self.commit_browser is not None and self.commit_browser.isVisible():
            self.commit_browser.activateWindow()
            return

        if not self.repo:
            QtWidgets.QMessageBox.warning(self._window, "Error", "No repository loaded")
            return

        try:
            log_text = self.repo.get_commit_log()
        except Exception as e:
            logger.error(f"Could not get git log: {e}")
            QtWidgets.QMessageBox.warning(
                self._window, "Error", f"Could not read the git log:\n{e}"
            )
            return

        # Create and show dialog (non-modal with .show())
        self.commit_browser = commitbrowser.CommitBrowserDialog(log_text, self._dialog_parent())
        # The dialog deletes itself when closed, so drop the reference as well
        self.commit_browser.finished.connect(self._on_commit_browser_closed)
        self.commit_browser.show()

    def _on_commit_browser_closed(self) -> None:
        """Forget the commit browser after it was closed."""
        self.commit_browser = None

    def show_config(self) -> None:
        """Show Git configuration dialog."""
        logger.info("Showing Git configuration dialog")

        if not self.repo:
            QtWidgets.QMessageBox.warning(self._window, "Error", "No repository loaded")
            return

        try:
            remotes = self.repo.get_remotes()
            dialog = gitconfig.GitConfigDialog(self.repo, self._window)
            dialog.exec()
            if self.repo.get_remotes() != remotes:
                self.repo.sync()
        except Exception as e:
            logger.error(f"Error opening Git config dialog: {e}")
            QtWidgets.QMessageBox.critical(
                self._window, "Error", f"Could not open the git configuration:\n{e}"
            )

    def show_file_history(self, file_name: str) -> None:
        """Show file history dialog.

        Args:
            file_name: Relative path to file
        """
        logger.info(f"Showing file history for: {file_name}")

        if not self.repo:
            QtWidgets.QMessageBox.warning(self._window, "Error", "No repository loaded")
            return

        try:
            dialog = historyviewer.HistoryViewerDialog(self.repo, file_name, self._dialog_parent())
            dialog.exec()
        except Exception as e:
            logger.error(f"Error opening history viewer: {e}")
            QtWidgets.QMessageBox.critical(
                self._window, "Error", f"Could not open the version history:\n{e}"
            )
