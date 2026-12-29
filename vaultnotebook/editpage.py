# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Edit page for AsciiDoc documents with syntax checking and file management."""

import difflib
import logging
import os
import pathlib
import shutil
from typing import Any

from PySide6 import QtCore, QtGui, QtWidgets

from vaultnotebook import background, converter, docbrowser, safewrite

logger = logging.getLogger(__name__)

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".svg")


class AsciiDocTextEdit(QtWidgets.QPlainTextEdit):
    """Text field that reports dropped image files and handles all other drops as text.

    Signals:
        images_dropped: Emitted with the list of local image paths
    """

    images_dropped = QtCore.Signal(list)

    @staticmethod
    def _image_paths(mime_data: QtCore.QMimeData) -> list[str]:
        paths = [url.toLocalFile() for url in mime_data.urls()]
        return [path for path in paths if path.lower().endswith(IMAGE_SUFFIXES)]

    def canInsertFromMimeData(self, source: QtCore.QMimeData) -> bool:
        """Accept images in addition to text."""
        return bool(self._image_paths(source)) or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source: QtCore.QMimeData) -> None:
        """Called by Qt for drops and for pasting."""
        images = self._image_paths(source)
        if images:
            self.images_dropped.emit(images)
        else:
            super().insertFromMimeData(source)


class EditPage(QtWidgets.QWidget):
    """Editor widget for AsciiDoc files with integrated Git support.

    Signals:
        ascii_file_changed: Emitted when file is saved (str: filename)
        project_data_changed: Emitted when project data changes (dict)
        project_new_file: Emitted when new file is added (str: filename)
        geometry_update: Emitted when window geometry changes (tuple)
        show_commits_requested: Emitted when user wants to see commits
        show_history_requested: Emitted when user wants the file history (str: filename)
    """

    ascii_file_changed = QtCore.Signal(str)
    project_data_changed = QtCore.Signal(dict)
    project_new_file = QtCore.Signal(str)
    geometry_update = QtCore.Signal(tuple)
    show_commits_requested = QtCore.Signal()
    show_history_requested = QtCore.Signal(str)

    def __init__(self) -> None:
        super().__init__()

        # Data
        self.project_data: dict[str, Any] = {}
        self.project_name = ""
        self.file_name = ""
        self.file_list: list[str] = []
        self.changed = False
        # Text of the file when it was loaded or saved, None if it could not be read
        self._text_on_disk: str | None = None
        # Check of the text that is being saved, the text and its file
        self._check: background.Task | None = None
        self._checked_text = ""
        self._checked_path = pathlib.Path()

        # UI
        main_layout = QtWidgets.QVBoxLayout()
        self.text_field = AsciiDocTextEdit()
        self.text_field.images_dropped.connect(self.on_images_dropped)
        main_layout.addWidget(self.text_field)
        main_layout.addWidget(self._init_format_field())

        # Settings
        self.setLayout(main_layout)
        self.text_field.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        self.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)

        # Signals
        self.text_field.textChanged.connect(self.on_text_changed)

        # Shortcuts
        QtGui.QShortcut(QtGui.QKeySequence("Ctrl+S"), self).activated.connect(self.on_save_changes)
        QtGui.QShortcut(QtGui.QKeySequence("ESC"), self).activated.connect(self.close)

    def set_geometry(self, geometry: tuple[int, int, int, int]) -> None:
        """Set window geometry.

        Args:
            geometry: Tuple of (x, y, width, height)
        """
        logger.info("Setting window size")
        self.setGeometry(geometry[0], geometry[1], geometry[2], geometry[3])

    def _init_format_field(self) -> QtWidgets.QWidget:
        """Initialize the toolbar with format and action buttons.

        Returns:
            Widget containing the toolbar
        """
        format_container = QtWidgets.QWidget(self)
        format_layout = QtWidgets.QGridLayout()
        format_container.setLayout(format_layout)

        # Internal link button
        show_docs_btn = QtWidgets.QPushButton("Show Docs")
        show_docs_btn.setToolTip("<b>Show all linkable internal documents</b>")
        format_layout.addWidget(show_docs_btn, 0, 0)
        show_docs_btn.clicked.connect(self.on_show_docs)

        # Open git button
        open_git_btn = QtWidgets.QPushButton("Commits")
        format_layout.addWidget(open_git_btn, 0, 1)
        open_git_btn.clicked.connect(self.on_open_git)

        # History button
        history_btn = QtWidgets.QPushButton("📜")
        history_btn.setToolTip("<b>Show the version history of this file</b>")
        format_layout.addWidget(history_btn, 0, 2)
        history_btn.clicked.connect(self.on_show_history)

        # Save button
        save_btn = QtWidgets.QPushButton("Save")
        format_layout.addWidget(save_btn, 1, 0)
        save_btn.clicked.connect(self.on_save_changes)

        # Discard changes button
        discard_btn = QtWidgets.QPushButton("Discard")
        format_layout.addWidget(discard_btn, 1, 1)
        discard_btn.clicked.connect(self.on_discard_changes)

        # Upload button
        upload_file_btn = QtWidgets.QPushButton("Upload File")
        upload_file_btn.setToolTip("<b>Add files (img, pdf, ..) to project</b>")
        format_layout.addWidget(upload_file_btn, 0, 3)
        upload_file_btn.clicked.connect(self.on_upload)

        # Info button
        info_button = QtWidgets.QPushButton("ℹ️")
        format_layout.addWidget(info_button, 1, 3)
        info_button.clicked.connect(self.on_click_info)

        return format_container

    def on_discard_changes(self) -> None:
        """Discard unsaved changes and reload original content."""
        self.finish_saving()
        if not self.changed:
            return

        reply = QtWidgets.QMessageBox.question(
            self,
            "Discard changes",
            "Do you really want to discard your changes?",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )

        if reply == QtWidgets.QMessageBox.StandardButton.Yes:
            logger.info("Discarding changes")
            self.text_field.clear()
            self.load_content()

        self.text_field.setFocus()

    def on_show_docs(self) -> None:
        """Show dialog to select and insert link to internal document."""
        logger.info("Show docs clicked")

        selected_file = docbrowser.DocBrowserDialog.get_selected_file(self.file_list, self)

        if not selected_file:
            return

        try:
            # Calculate relative path from current file to selected file
            current_dir = str(pathlib.Path(self.file_name).parent)
        except Exception as e:
            logger.error(f"Could not find parent directory of {self.file_name}: {e}")
            current_dir = "."

        relative_link_path = os.path.relpath(selected_file, current_dir)
        relative_link_path = relative_link_path.replace(os.path.sep, "/")

        link_text = f"link:{relative_link_path}[]"
        self.text_field.insertPlainText(link_text)
        self.text_field.setFocus()

    def on_open_git(self) -> None:
        """Open git commit browser."""
        logger.info("Open git clicked")
        self.show_commits_requested.emit()

    def on_show_history(self) -> None:
        """Open file history viewer."""
        logger.info("Show history clicked")
        if self.file_name:
            self.show_history_requested.emit(self.file_name)
        else:
            QtWidgets.QMessageBox.warning(self, "Error", "No file loaded")

    def _file_to_copy(self, file: pathlib.Path) -> pathlib.Path | None:
        """Find the file to copy into the project, and ask first if it is a symbolic link.

        The project may be synced with a server, and the name of a link does not show what
        the file really is. The link itself would not work on other computers.

        Args:
            file: File the user has chosen

        Returns:
            The file without links, so that exactly the file in the question is copied, even
            if the link is changed meanwhile. None if nothing should be copied
        """
        source = file.resolve()
        if not source.is_file():
            # Missing, a folder or something like a pipe
            logger.warning(f"{file} is no file: {source}")
            QtWidgets.QMessageBox.warning(
                self, "Copy file", f"'{file.name}' does not exist or is not a normal file."
            )
            return None
        if not file.is_symlink():
            return source
        reply = QtWidgets.QMessageBox.question(
            self,
            "Copy file",
            f"'{file.name}' is a link to this file:\n{source}\n\n"
            "Do you want to copy this file into the project?",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )
        return source if reply == QtWidgets.QMessageBox.StandardButton.Yes else None

    def on_upload(self) -> None:
        """Upload a file to the project directory."""
        logger.info("Upload clicked")

        # Determine import directory
        import_dir = self.project_data.get("import_dir", str(pathlib.Path.home() / "Downloads"))

        # Select file to upload
        import_file_tuple = QtWidgets.QFileDialog.getOpenFileName(
            self, "Import file", import_dir, "*"
        )

        if not import_file_tuple or not import_file_tuple[0]:
            logger.warning("No file selected for upload")
            return

        import_file = pathlib.Path(import_file_tuple[0])

        # Update import directory in project data
        self.project_data.update({"import_dir": str(import_file.parent)})
        self.project_data_changed.emit(self.project_data)

        source = self._file_to_copy(import_file)
        if not source:
            return

        # Get project path
        copy_dir = self.project_data.get("path")
        if not copy_dir:
            logger.error("No project path set")
            QtWidgets.QMessageBox.critical(self, "Error", "No project path set")
            return

        # Select target location
        default_target = str(pathlib.Path(copy_dir) / import_file.name)
        copy_file_tuple = QtWidgets.QFileDialog.getSaveFileName(
            self, "Save file to project path", default_target, "*"
        )

        if not copy_file_tuple or not copy_file_tuple[0]:
            logger.warning("No target location selected")
            return

        copy_file = copy_file_tuple[0]

        try:
            target_path = pathlib.Path(copy_file).resolve()
            project_path = pathlib.Path(copy_dir).resolve()

            # Ensure target is within project directory
            relative_path = target_path.relative_to(project_path)
            file_name_for_git = relative_path.as_posix()

            # Create target directory if needed
            target_path.parent.mkdir(parents=True, exist_ok=True)

            # Copy file
            if source != target_path:
                shutil.copy(source, target_path)
            logger.info(f"File {source} copied to {target_path}")

            # Notify about new file
            self.project_new_file.emit(file_name_for_git)

        except ValueError:
            logger.error(f"Error: Target file {copy_file} not in project path {copy_dir}")
            QtWidgets.QMessageBox.warning(
                self, "Invalid path", "The file must be saved inside the project directory."
            )
        except Exception as e:
            logger.error(f"Error during file upload: {e}")
            QtWidgets.QMessageBox.critical(self, "Error", f"File upload failed: {e}")

    def on_click_info(self) -> None:
        """Open AsciiDoc syntax reference in browser."""
        logger.info("Info clicked")

        url = QtCore.QUrl("https://docs.asciidoctor.org/asciidoc/latest/syntax-quick-reference/")

        reply = QtWidgets.QMessageBox.question(
            self,
            "Syntax Information",
            f"Open AsciiDoc Quick Reference {url.toString()}",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )

        if reply == QtWidgets.QMessageBox.StandardButton.Yes:
            logger.debug("Opening link in external browser")
            QtGui.QDesktopServices.openUrl(url)

    def on_text_changed(self) -> None:
        """Called when text is modified."""
        logger.debug("Text changed")
        self.changed = True

    def on_save_changes(self) -> None:
        """Check the AsciiDoc syntax in the background, then save.

        finish_saving() does the second part. Call it to wait until the text is saved.
        """
        self.finish_saving()
        if not self.changed:
            return

        if not self.project_data or not self.file_name:
            logger.error("Cannot save: missing project data or filename")
            QtWidgets.QMessageBox.warning(self, "Error", "No project data or file name available")
            return

        text_file_path = pathlib.Path(self.project_data.get("path", "")) / self.file_name
        logger.debug(f"Saving changes to {text_file_path}")

        text = self.text_field.toPlainText()
        self._checked_text = text
        self._checked_path = text_file_path
        self._check = background.Task(lambda: converter.text_2_html(text))
        self._check.start(self._on_checked)

    def _on_checked(self) -> None:
        """Save, unless a newer text is being checked."""
        if self._check and self._check.done():
            self.finish_saving()

    def finish_saving(self) -> None:
        """Save the text that is being checked. Waits for the check."""
        check = self._check
        if not check:
            return
        self._check = None
        text = self._checked_text
        text_file_path = self._checked_path

        try:
            check.result()
            logger.debug("AsciiDoc syntax validation successful")
        except Exception as e:
            logger.error(f"AsciiDoc syntax error: {e}")
            QtWidgets.QMessageBox.warning(self, "AsciiDoc error", f"AsciiDoc syntax error:\n\n{e}")
            return

        if not self._confirm_overwrite(text_file_path, text):
            return

        # Write file
        try:
            safewrite.write_text(text_file_path, text)
            self._text_on_disk = self._read_file_safely(text_file_path)
            logger.info(f"File saved: {text_file_path}")
        except Exception as e:
            logger.error(f"Error writing file: {e}")
            QtWidgets.QMessageBox.critical(self, "Error", f"Could not save:\n\n{e}")
            return

        # The user may have continued to write during the check
        self.changed = self.text_field.toPlainText() != text
        self.ascii_file_changed.emit(self.file_name)

    def _confirm_overwrite(self, path: pathlib.Path, text: str) -> bool:
        """Ask before replacing a version of the file that the user has not seen.

        A sync or another program may have changed the file since it was loaded.

        Args:
            path: File to save
            text: Text in the editor

        Returns:
            True if the file can be written
        """
        try:
            current = self._read_file_safely(path)
        except OSError:
            current = None
        if current is None or current in (self._text_on_disk, text):
            return True

        logger.warning(f"{path} was changed since it was loaded")
        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Icon.Warning)
        box.setWindowTitle("Page was changed")
        box.setText("This page was changed since you opened it, for example on another computer.")
        box.setInformativeText(
            "If you save, your text replaces the other version. It stays in the history.\n\n"
            "If you cancel, your text stays in the editor. The details show the differences: "
            "lines with - are in the other version, lines with + in yours."
        )
        diff = difflib.unified_diff(
            current.splitlines(), text.splitlines(), "other version", "your text", lineterm=""
        )
        box.setDetailedText("\n".join(diff))
        save_button = box.addButton("Save my text", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        cancel_button = box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel_button)
        box.exec()
        return box.clickedButton() is save_button

    def load_document(
        self,
        project_data: dict[str, Any],
        project_name: str,
        file_name: str,
        file_list: list[str] | None = None,
    ) -> None:
        """Load a document into the editor.

        Args:
            project_data: Project configuration dict
            project_name: Name of the project
            file_name: Relative path to the file
            file_list: List of all files in project (for doc browser)

        Raises:
            TypeError: If required parameters are missing
        """
        if not project_data:
            raise TypeError("Missing project data")
        if not project_name:
            raise TypeError("Missing project name")
        if not file_name:
            raise TypeError("Missing file name")

        self.finish_saving()
        self.project_data = project_data
        self.project_name = project_name
        self.file_name = file_name
        self.file_list = file_list or []

        logger.info(f"Editing {file_name} from project {project_name}")
        self.setWindowTitle(f"{file_name} - VaultNotebook editor")

        self.load_content()
        logger.info("Edit window loaded document")

    def _read_file_safely(self, path: pathlib.Path) -> str:
        """Safely read a text file with encoding fallback.

        Args:
            path: Path to file

        Returns:
            File content as string

        Raises:
            FileNotFoundError: If file doesn't exist
        """
        if not path.exists():
            raise FileNotFoundError(f"File not found: {path}")

        # Try UTF-8 first, then fallback to latin-1
        try:
            with path.open("r", encoding="utf-8") as f:
                return f.read()
        except UnicodeDecodeError:
            logger.warning(f"UTF-8 decode failed for {path}, retrying with latin-1")
            with path.open("r", encoding="latin-1", errors="replace") as f:
                return f.read()

    def on_images_dropped(self, file_paths: list[str]) -> None:
        """Copy dropped images into the project and link them.

        Args:
            file_paths: Local paths of the images
        """
        if not self.project_data or not self.file_name:
            QtWidgets.QMessageBox.warning(
                self, "Error", "No project loaded. Please open a document first."
            )
            return

        for file_path in file_paths:
            try:
                self._handle_image_drop(file_path)
            except Exception as e:
                logger.error(f"Error handling dropped image: {e}")
                QtWidgets.QMessageBox.critical(self, "Error", f"Could not process the image:\n{e}")

    def _handle_image_drop(self, source_file_path: str) -> None:
        """Handle dropped image file.

        Args:
            source_file_path: Path to the dropped image file
        """
        import_file = pathlib.Path(source_file_path)
        file_name = import_file.name

        # Get project path
        project_path_str = self.project_data.get("path")
        if not project_path_str:
            logger.error("No project path set")
            return

        source = self._file_to_copy(import_file)
        if not source:
            return

        project_path = pathlib.Path(project_path_str)

        # Suggest saving in the same directory as the current file
        current_file_path = project_path / self.file_name
        current_file_dir = current_file_path.parent
        suggested_target = current_file_dir / file_name

        # Show save dialog
        target_file_tuple = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Save image",
            str(suggested_target),
            "Images (*.png *.jpg *.jpeg *.gif *.bmp *.svg);;All Files (*)",
        )

        if not target_file_tuple or not target_file_tuple[0]:
            logger.info("User cancelled image save")
            return

        target_file_path = pathlib.Path(target_file_tuple[0])

        try:
            # Resolve paths for security check
            target_resolved = target_file_path.resolve()
            project_resolved = project_path.resolve()

            # Ensure target is within project
            relative_path = target_resolved.relative_to(project_resolved)

            # Create target directory
            target_resolved.parent.mkdir(parents=True, exist_ok=True)

            # Copy the image
            if source != target_resolved:
                shutil.copy(source, target_resolved)
            logger.info(f"Image {source} copied to {target_resolved}")

            # Link is relative to the current document, always with forward slashes
            document_dir = (project_resolved / self.file_name).parent
            relative_image_path_str = os.path.relpath(target_resolved, document_dir).replace(
                os.path.sep, "/"
            )

            # Create AsciiDoc image link
            image_link = f"image:{relative_image_path_str}[]"

            # Insert at cursor position
            cursor = self.text_field.textCursor()
            cursor.insertText(image_link)
            self.text_field.setTextCursor(cursor)
            self.text_field.setFocus()

            # Notify about new file for git
            self.project_new_file.emit(relative_path.as_posix())

            logger.info(f"Inserted image link: {image_link}")

        except ValueError:
            logger.error(f"Target path {target_file_path} outside project")
            QtWidgets.QMessageBox.warning(
                self, "Invalid path", "The image must be saved inside the project directory."
            )
        except Exception as e:
            logger.error(f"Error copying image: {e}")
            raise

    def load_content(self) -> None:
        """Load file content into editor."""
        if not self.project_data or not self.file_name:
            logger.error("load_content called without valid project data or filename")
            self.text_field.setPlainText("== ERROR ==\nInvalid project data or file name.")
            return

        project_path = pathlib.Path(self.project_data.get("path", ""))
        file_path = project_path / self.file_name

        logger.info(f"Loading file content from {file_path}")

        try:
            self._text_on_disk = None
            text = self._read_file_safely(file_path)
            self._text_on_disk = text
            self.text_field.setPlainText(text)

        except Exception as e:
            logger.error(f"Error loading {file_path}: {e}")
            error_text = f"== ERROR ==\nCould not load file:\n{e}"
            self.text_field.setPlainText(error_text)

        finally:
            # Loading triggers textChanged, but is not a change by the user
            self.changed = False
            self.text_field.setFocus()

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        """Handle window close event.

        Args:
            event: Close event
        """
        logger.info("Trying to close window")

        # Save geometry
        geometry = self.geometry().getRect()
        self.geometry_update.emit(geometry)

        # Check for unsaved changes
        self.finish_saving()
        if self.changed:
            msg_box = QtWidgets.QMessageBox(self)
            msg_box.setText("Do you want to save your changes?")

            yes_btn = msg_box.addButton(QtWidgets.QMessageBox.StandardButton.Yes)
            yes_btn.setText("Save")

            no_btn = msg_box.addButton(QtWidgets.QMessageBox.StandardButton.No)
            no_btn.setText("Don't save")

            cancel_btn = msg_box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
            cancel_btn.setText("Cancel")

            msg_box.setDefaultButton(yes_btn)

            ret = msg_box.exec()
            if ret == QtWidgets.QMessageBox.StandardButton.Yes:
                logger.info("Close window - saving changes")
                self.on_save_changes()
                self.finish_saving()
                if self.changed:
                    # Saving failed, keep the text instead of losing it
                    event.ignore()
                    return
            elif ret == QtWidgets.QMessageBox.StandardButton.No:
                logger.info("Close window - changes not saved")
                self.changed = False
            else:
                event.ignore()
                return
        event.accept()
