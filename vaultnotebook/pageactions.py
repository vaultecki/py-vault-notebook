# Copyright 2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""What a user can do with the current page: backlinks, renaming, moving and deleting."""

import logging
import pathlib

from PySide6 import QtCore, QtWidgets

from vaultnotebook import pagechanges, wikipages
from vaultnotebook.gitcontroller import GitController
from vaultnotebook.pagecontroller import PageController
from vaultnotebook.projects import ProjectManager

logger = logging.getLogger(__name__)

# More would not fit into the question
MAX_SHOWN_PAGES = 10


class PageActions(QtCore.QObject):
    """Asks the user and changes the pages.

    Signals:
        message: Something the user should know (str)
    """

    message = QtCore.Signal(str)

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

    def _current_page(self) -> str | None:
        """Path of the current page with '/'. Tells the user if there is none."""
        name = self.pages.current_file_name
        if self.git.repo and name and (pathlib.Path(self.projects.path) / name).is_file():
            return pathlib.PurePath(name).as_posix()
        QtWidgets.QMessageBox.warning(self._window, "Error", "This page does not exist any more")
        return None

    def _may_change(self, page: str) -> bool:
        """The start page has a fixed name, and it would be created again."""
        if page != self.projects.index_file:
            return True
        QtWidgets.QMessageBox.information(
            self._window,
            "Start page",
            "The start page of a project cannot be renamed, moved or deleted.",
        )
        return False

    def show_backlinks(self) -> None:
        """Show the pages that link to the current page."""
        page = self._current_page()
        if page:
            path = self.projects.path
            text = wikipages.generate_backlinks_page(page, self.git.list_files(), path)
            self.pages.show_asciidoc(text, path)

    def rename_page(self) -> None:
        """Rename or move the current page and adapt all links."""
        page = self._current_page()
        if not page or not self._may_change(page):
            return
        project = pathlib.Path(self.projects.path)
        dialog = QtWidgets.QInputDialog(self._window)
        dialog.setWindowTitle("Rename or move page")
        dialog.setLabelText(
            "New path in the project, for example projects/garden.adoc.\n"
            "Links from and to this page are adapted."
        )
        dialog.setTextValue(page)
        dialog.setOkButtonText("Rename")
        dialog.resize(480, dialog.sizeHint().height())
        while dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            text = dialog.textValue().strip()
            if text == page:
                return
            try:
                new = pagechanges.check_new_path(project, page, text)
            except ValueError as e:
                QtWidgets.QMessageBox.warning(self._window, "Rename or move page", str(e))
                continue
            self._change(page, new)
            return

    def delete_page(self) -> None:
        """Delete the current page after a question."""
        page = self._current_page()
        if not page or not self._may_change(page):
            return
        backlinks = wikipages.find_backlinks(page, self.git.list_files(), self.projects.path)
        box = QtWidgets.QMessageBox(self._window)
        box.setIcon(QtWidgets.QMessageBox.Icon.Warning)
        box.setWindowTitle("Delete page")
        box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        box.setText(f"Do you want to delete the page {page}?")
        information = "Its versions stay in the history, so it can be brought back with git."
        unlink = QtWidgets.QCheckBox("Turn the links to this page into normal text")
        if backlinks:
            shown = [*backlinks[:MAX_SHOWN_PAGES], *(["…"] if backlinks[MAX_SHOWN_PAGES:] else [])]
            information += "\n\nThese pages link to it:\n" + "\n".join(shown)
            unlink.setChecked(True)
            box.setCheckBox(unlink)
        box.setInformativeText(information)
        delete = box.addButton("Delete", QtWidgets.QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() is delete:
            self._change(page, None, unlink.isChecked())

    def _change(self, page: str, new: str | None, unlink: bool = False) -> None:
        """Rename or delete a page and show the result.

        Args:
            page: Path of the page
            new: New path, None to delete it
            unlink: Replace the links to a deleted page by their text
        """
        project = pathlib.Path(self.projects.path)

        def prepare(files: list[str]) -> pagechanges.Change:
            if new:
                return pagechanges.rename_page(project, files, page, new)
            return pagechanges.delete_page(project, files, page, unlink)

        action = f"Rename {page} to {new}" if new else f"Delete {page}"
        try:
            change = self.git.change_files(prepare, action)
        except (OSError, ValueError) as e:
            logger.error(f"{action} failed: {e}")
            QtWidgets.QMessageBox.critical(self._window, "Error", f"The page was not changed:\n{e}")
            return

        settings = self.projects.current
        if settings and settings.get("last_ascii_file") == page:
            settings["last_ascii_file"] = new or self.projects.index_file
        self.pages.load_page(new)
        text = f"Renamed to {new}" if new else f"Deleted {page}"
        others = len(set(change.texts) - {new})
        if others:
            text += f", links adapted in {others} other page{'s' if others > 1 else ''}"
        self.message.emit(text)
        if change.unreadable:
            QtWidgets.QMessageBox.warning(
                self._window,
                "Links not checked",
                "The links in these pages were not checked, because the files could not be "
                "read:\n" + "\n".join(change.unreadable),
            )
