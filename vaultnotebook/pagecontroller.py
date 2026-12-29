# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Showing pages: loading, links, breadcrumb and generated pages."""

import codecs
import datetime
import html
import logging
import os
import pathlib
import urllib.parse
from collections.abc import Callable

from PySide6 import QtCore, QtGui, QtWebEngineCore, QtWebEngineWidgets, QtWidgets

from vaultnotebook import background, converter, graphview, safewrite, templates, wikipages
from vaultnotebook.gitcontroller import GitController
from vaultnotebook.newfiledialog import NewFileDialog
from vaultnotebook.projects import ProjectManager

logger = logging.getLogger(__name__)

# For HTML and SVG files of a project. Without "script-src" no script runs
FILE_POLICY = (
    "default-src 'none'; style-src 'unsafe-inline' file: https: http:; "
    "img-src file: data: https: http:; media-src file: https: http:; "
    "font-src file: data: https: http:; base-uri 'none'; form-action 'none'"
)
# Qt cannot show longer pages. It counts them as a URL, in which most characters that are
# no letters take three, so this is about 1.2 MB of normal HTML
MAX_CONTENT_LENGTH = 2_000_000

# Longer than any normal export takes
PRINT_TIMEOUT_MS = 60_000

# Files that run something when they are opened
PROGRAMS = (
    *(".appimage", ".bat", ".cmd", ".com", ".cpl", ".desktop", ".exe", ".hta", ".jar", ".js"),
    *(".jse", ".lnk", ".msc", ".msi", ".pif", ".ps1", ".py", ".pyw", ".reg", ".run", ".scr"),
    *(".sh", ".url", ".vbe", ".vbs", ".wsf", ".wsh"),
)

MANUAL_FILE = pathlib.Path(__file__).resolve().parent / "data" / "manual" / "manual.adoc"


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
        types = QtWebEngineCore.QWebEnginePage.NavigationType
        if _type == types.NavigationTypeLinkClicked:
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

        allowed = (
            types.NavigationTypeTyped,
            types.NavigationTypeBackForward,
            types.NavigationTypeReload,
        )
        if _type not in allowed:
            logger.warning(f"Blocked a page from opening {url.scheme()} on its own")
            return False
        if isMainFrame:
            # Pages made by the app (setHtml) have a data URL and protect themselves, see
            # converter.py and _show_without_scripts. Nothing else needs scripts.
            self.settings().setAttribute(
                QtWebEngineCore.QWebEngineSettings.WebAttribute.JavascriptEnabled,
                url.scheme() == "data",
            )
        return super().acceptNavigationRequest(url, _type, isMainFrame)


class BusyDialog(QtWidgets.QDialog):
    """Shows that the user has to wait. Escape and the close button do nothing."""

    def __init__(self, title: str, text: str, parent: QtWidgets.QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel(text))
        progress = QtWidgets.QProgressBar()
        progress.setRange(0, 0)
        layout.addWidget(progress)

    def reject(self) -> None:
        """Called for Escape."""

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        """Stay open."""
        event.ignore()


class PageController(QtCore.QObject):
    """Loads pages of the current project into the web view and follows links.

    Signals:
        message: Something the user should know (str)
    """

    message = QtCore.Signal(str)

    def __init__(
        self, window: QtWidgets.QWidget, projects: ProjectManager, git: GitController
    ) -> None:
        super().__init__(window)
        self._window = window
        self.projects = projects
        self.git = git
        self.current_file_name: str | None = None
        # Page that is being converted, and its URL
        self._task: background.Task | None = None
        self._task_url = QtCore.QUrl()
        # No other page may be loaded while a page is printed
        self._printing = False
        self._loading = False

        self.breadcrumb = QtWidgets.QLabel()
        self.breadcrumb.linkActivated.connect(self.show_folder)

        self.web_engine_view = QtWebEngineWidgets.QWebEngineView()
        self.web_page = NotebookPage(window)
        # Queued: starting a navigation or a dialog from within
        # acceptNavigationRequest crashes newer Qt WebEngine versions
        queued = QtCore.Qt.ConnectionType.QueuedConnection
        self.web_page.nav_link_clicked_internal_signal.connect(self.on_internal_url, queued)
        self.web_page.nav_link_clicked_external_signal.connect(self.on_external_url, queued)
        self.web_engine_view.setPage(self.web_page)

        self.web_page.loadStarted.connect(self._on_load_started)
        self.web_page.loadFinished.connect(self._on_load_finished)

        # Connect to URL change events to track current file
        self.web_page.urlChanged.connect(self.on_url_changed)

    def cleanup(self) -> None:
        """Delete the web view before its page, as Qt requires."""
        self._cancel_conversion()
        self.web_engine_view.setPage(None)  # type: ignore[arg-type]
        self.web_engine_view.deleteLater()
        self.web_page.deleteLater()

    def load_page(self, file_name: str | None = None) -> None:
        """Load and display a page.

        Args:
            file_name: Relative path to file, or None for index file
        """
        if not file_name:
            file_name = self.projects.index_file

        project_name = self.projects.current_name
        logger.info(f"Loading page {file_name} from project {project_name}")

        project_path = self.projects.path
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
                self._window, "Security error", "The file is outside the project directory"
            )
            return

        file_extension = file_name.split(".")[-1].lower()

        # Handle different file types
        if file_extension in ["htm", "html", "svg"]:
            logger.info(f"Showing file without scripts: {full_file_path}")
            self._show_without_scripts(full_file_path, base_url)
            return

        if file_extension in [
            "txt",
            "md",
            "jpg",
            "png",
            "jpeg",
            "gif",
            "bmp",
            "webp",
        ]:
            logger.info(f"Opening file in webview: {full_file_path}")
            self._cancel_conversion()
            self._loading = True
            self.web_page.load(base_url)
            return

        # Handle AsciiDoc files
        if file_extension in ["adoc", "asciidoc"]:
            logger.info(f"Loading asciidoc page {full_file_path}")

            try:
                text_in = full_file_path.read_text(encoding="utf-8")
            except FileNotFoundError:
                if file_name != self.projects.index_file:
                    # Creating it again would undo that it was deleted on another computer
                    logger.warning(f"File {full_file_path} not found, showing the start page")
                    self.message.emit(f"The page {file_name} does not exist any more")
                    self.load_page()
                    return

                logger.warning(f"Start page {full_file_path} not found, creating new")
                text_in = "== Empty page\n"

                try:
                    safewrite.write_text(full_file_path, text_in)
                    self.git.add_file(file_name)
                except OSError as e:
                    logger.error(f"Problem writing new file {full_file_path}: {e}")
                    QtWidgets.QMessageBox.critical(
                        self._window, "Error", f"Could not create the file:\n{e}"
                    )
                    return
            except Exception as e:
                logger.error(f"Error reading file {full_file_path}: {e}")
                QtWidgets.QMessageBox.critical(
                    self._window, "Error", f"Could not read the file:\n{e}"
                )
                return

            self.current_file_name = file_name
            self._show_converted(text_in, base_url)
            return

        if full_file_path.suffix.lower() in PROGRAMS:
            # A project may come from somebody else, and one click would start it
            logger.warning(f"Not opening a program: {full_file_path}")
            QtWidgets.QMessageBox.warning(
                self._window,
                "File not opened",
                f"'{file_name}' may be a program. For your safety it is not opened from here.",
            )
            return

        logger.info(f"Opening file externally: {full_file_path}")
        self.on_external_url(base_url)

    def _show_without_scripts(self, path: pathlib.Path, url: QtCore.QUrl) -> None:
        """Show an HTML or SVG file. Its scripts could read other local files.

        Switching off JavaScript is not enough: Qt passes on this setting with a delay, so
        a file may be faster. This protection is part of the page instead.

        Args:
            path: File
            url: URL of the file
        """
        self._cancel_conversion()
        start = f'<meta http-equiv="Content-Security-Policy" content="{FILE_POLICY}">\n'.encode()
        if path.suffix.lower() == ".svg":
            # Scripts never run in an <img>
            name = url.fileName(QtCore.QUrl.ComponentFormattingOption.FullyEncoded)
            image = f'<img src="./{html.escape(name)}" style="max-width: 100%">'
            self._loading = True
            self.web_page.setContent(
                b"<!DOCTYPE html>\n" + start + image.encode(), "text/html", url
            )
            return

        try:
            content = path.read_bytes()
        except OSError as e:
            logger.error(f"Error reading file {path}: {e}")
            QtWidgets.QMessageBox.critical(self._window, "Error", f"Could not read the file:\n{e}")
            return
        for bom, encoding in ((codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16")):
            if content.startswith(bom):
                content = codecs.BOM_UTF8 + content.decode(encoding, "replace").encode()
        if content.startswith(codecs.BOM_UTF8):
            content = content.removeprefix(codecs.BOM_UTF8)
            start += b'<meta charset="utf-8">\n'
        if b"<!doctype" in content[:1024].lower():
            start = b"<!DOCTYPE html>\n" + start
        content = start + content
        if len(urllib.parse.quote_from_bytes(content)) > MAX_CONTENT_LENGTH:
            self.on_external_url(url)
            return
        self._loading = True
        self.web_page.setContent(content, "text/html", url)

    def _show_converted(self, text: str, url: QtCore.QUrl) -> None:
        """Convert a page in the background and show it. The last call wins.

        Args:
            text: AsciiDoc
            url: Links are relative to it
        """
        self._cancel_conversion()
        self._task_url = url
        self._task = background.Task(lambda: converter.text_2_html(text))
        self._task.start(self._on_converted)

    def _on_converted(self) -> None:
        """Show the page if it is still wanted."""
        task = self._task
        if task is None or not task.done():
            return  # From an older page
        if self._printing:
            return  # _print() calls this again
        self._task = None
        try:
            page = task.result()
        except Exception as e:
            page = f"<h1>Conversion Error</h1><pre>{html.escape(str(e))}</pre>"
        self._loading = True
        self.web_page.setHtml(page, self._task_url)

    def _on_load_started(self) -> None:
        # Qt sends this with a delay, so the methods that load a page set it as well
        self._loading = True

    def _on_load_finished(self) -> None:
        self._loading = False

    def _cancel_conversion(self) -> None:
        """Do not show the page that is being converted."""
        if self._task:
            self._task.cancel()
            self._task = None

    def show_asciidoc(self, text: str, folder: str) -> None:
        """Show a generated page.

        Args:
            text: AsciiDoc
            folder: Links are relative to this folder
        """
        self._show_converted(text, QtCore.QUrl.fromLocalFile(folder + "/"))

    def show_html(self, text: str, folder: str) -> None:
        """Show a generated page.

        Args:
            text: HTML
            folder: Links are relative to this folder
        """
        self._cancel_conversion()
        self._loading = True
        self.web_page.setHtml(text, QtCore.QUrl.fromLocalFile(folder + "/"))

    def show_folder(self, folder: str) -> None:
        """Show the index page of a folder, or an overview if there is none.

        Args:
            folder: Path relative to the project with '/', "." for the project
        """
        if folder == ".":
            self.load_page()
            return

        folder_path = pathlib.Path(self.projects.path) / folder
        for index_file in (self.projects.index_file, "index.adoc"):
            if (folder_path / index_file).is_file():
                self.load_page(f"{folder}/{index_file}")
                return

        page = wikipages.generate_folder_page(folder, self.git.list_files())
        self.show_asciidoc(page, str(folder_path))

    def show_maintenance_page(self) -> None:
        """Show orphaned and wanted pages."""
        self._show_generated_page(
            "maintenance page", wikipages.generate_special_page, self.show_asciidoc
        )

    def show_graph(self) -> None:
        """Show interactive graph visualization of wiki structure."""
        self._show_generated_page("graph view", graphview.generate_graph_html, self.show_html)

    def _show_generated_page(
        self,
        name: str,
        create: Callable[[list[str], str], str],
        show: Callable[[str, str], None],
    ) -> None:
        """Create a page from all files of the project and show it.

        Args:
            name: Name of the page for messages
            create: Returns the page for a list of files and the project folder
            show: Shows this page, show_html or show_asciidoc
        """
        logger.info(f"Generating {name}")
        if not self.git.repo or not self.projects.path:
            QtWidgets.QMessageBox.warning(self._window, "Error", "No repository loaded")
            return
        try:
            show(create(self.git.list_files(), self.projects.path), self.projects.path)
        except Exception as e:
            logger.error(f"Error generating {name}: {e}")
            QtWidgets.QMessageBox.critical(
                self._window, "Error", f"Could not generate the {name}:\n{e}"
            )

    def show_manual(self) -> None:
        """Show the manual that comes with the application."""
        logger.info("Showing the manual")
        text = MANUAL_FILE.read_text(encoding="utf-8")
        self._show_converted(text, QtCore.QUrl.fromLocalFile(str(MANUAL_FILE)))

    def on_external_url(self, url: QtCore.QUrl) -> None:
        """Handle external URL click with user confirmation.

        Args:
            url: External URL to open
        """
        question = (
            f"Are you sure you want to open the URL '{url.toString()}' in an external browser?"
        )
        if url.isLocalFile():
            question = f"Do you want to open the file '{url.fileName()}' in another program?"
        reply = QtWidgets.QMessageBox.question(
            self._window,
            "Open external link",
            question,
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )

        if reply == QtWidgets.QMessageBox.StandardButton.Yes:
            logger.debug(f"Opening link {url.toString()} in external browser")
            QtGui.QDesktopServices.openUrl(url)

    def on_internal_url(self, url: QtCore.QUrl) -> None:
        """Handle internal file URL click.

        Args:
            url: Internal URL to open
        """
        logger.info(f"Opening internal URL: {url.toString()}")

        try:
            project_path_str = self.projects.path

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
                    self._window, "Security error", "The file is outside the project directory"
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
                file_name = relative_path.as_posix()

                # Ask user if they want to create the file with template selection
                dialog = NewFileDialog(file_name, self._window)

                if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
                    template_name = dialog.get_selected_template()

                    # Create the new file
                    try:
                        # Create directory if needed
                        url_path.parent.mkdir(parents=True, exist_ok=True)

                        # Get template content
                        initial_content = templates.get_template(template_name, url_path.stem)

                        # Write file
                        safewrite.write_text(url_path, initial_content)
                        logger.info(f"Created new file from template '{template_name}': {url_path}")

                        # Add to git
                        self.git.add_file(file_name)

                        # Load the newly created page
                        self.load_page(file_name)

                    except Exception as e:
                        logger.error(f"Failed to create file: {e}")
                        QtWidgets.QMessageBox.critical(
                            self._window, "Error", f"Could not create the file:\n{e}"
                        )
                else:
                    logger.info("User cancelled file creation")
                return

            file_name = relative_path.as_posix()
            logger.info(f"Loading relative page: {file_name}")
            self.load_page(file_name)

        except Exception as e:
            logger.error(f"Error in on_internal_url: {e}")
            QtWidgets.QMessageBox.critical(self._window, "Error", f"Could not open the file:\n{e}")

    def go_back(self) -> None:
        """Navigate back in browser history."""
        logger.info("Back button clicked")
        self._cancel_conversion()
        self.web_page.triggerAction(QtWebEngineCore.QWebEnginePage.WebAction.Back)

    def on_url_changed(self, url: QtCore.QUrl) -> None:
        """Handle URL change events to keep track of current file.

        Args:
            url: New URL
        """
        if not url.isLocalFile():
            return

        project_path = self.projects.path

        if not project_path:
            return

        try:
            url_path = pathlib.Path(url.toLocalFile()).resolve()
            project_path_resolved = pathlib.Path(project_path).resolve()

            if not url_path.is_relative_to(project_path_resolved):
                self._update_breadcrumb(".")  # The manual
                return

            file_name = url_path.relative_to(project_path_resolved).as_posix()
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
        project_name = self.projects.current_name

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

    def export_pdf(self) -> None:
        """Export current page to PDF."""
        logger.info("Export clicked")

        try:
            export_dir = pathlib.Path.home() / "Downloads"
            if not export_dir.exists():
                export_dir = pathlib.Path.home()
        except Exception:
            export_dir = pathlib.Path.home()

        export_dir_str = self.projects.data.get("export_dir", str(export_dir))
        if pathlib.Path(export_dir_str).is_dir():
            export_dir = pathlib.Path(export_dir_str)

        # Generated pages, for example the graph, have no name
        page_name = pathlib.Path(self.web_page.url().fileName()).stem or self.projects.current_name
        date_str = datetime.datetime.now().strftime("%Y-%m-%d")

        file_name = f"{date_str}_{page_name}.pdf"
        default_pdf_path = export_dir / file_name

        pdf_file_dialog = QtWidgets.QFileDialog.getSaveFileName(
            self._window, "Save PDF file", str(default_pdf_path), "PDF (*.pdf)"
        )

        if pdf_file_dialog and pdf_file_dialog[0]:
            pdf_file_path_str = pdf_file_dialog[0]
            export_parent_dir = str(pathlib.Path(pdf_file_path_str).parent)
            self.projects.data.update({"export_dir": export_parent_dir})

            try:
                data = self._print()
                if not data:
                    raise OSError("The PDF file could not be created.")
                safewrite.write_bytes(pathlib.Path(pdf_file_path_str), data)
            except OSError as e:
                logger.error(f"PDF export to {pdf_file_path_str} failed: {e}")
                QtWidgets.QMessageBox.critical(
                    self._window,
                    "Error",
                    f"The page could not be saved as\n{pdf_file_path_str}\n\n{e}",
                )
                return
            logger.info(f"Page exported to {pdf_file_path_str}")
            self.message.emit(f"Saved {pdf_file_path_str}")
        else:
            logger.warning("PDF export cancelled")

    def _print(self) -> bytes:
        """Convert the shown page to PDF and wait for it.

        The window is blocked meanwhile, and the user cannot cancel: if the page changes, Qt
        gives up without a message, and all later exports fail as well.

        Returns:
            Content of the file, empty after an error
        """
        result: list[bytes] = []
        page = self.web_page
        dialog = BusyDialog("Export", "Creating the PDF file …", self._window)

        def finish(data: bytes) -> None:
            if not result:  # The first one counts
                result.append(data)
                dialog.accept()

        def start() -> None:
            # First the page that is still being converted or loaded
            if self._task or self._loading:
                return
            timer.stop()
            self._printing = True
            page.loadStarted.connect(give_up)
            page.printToPdf(lambda data: finish(bytes(data.data())))

        def give_up() -> None:
            finish(b"")

        page.renderProcessTerminated.connect(give_up)
        timer = QtCore.QTimer(dialog, interval=20)
        timer.timeout.connect(start)
        timer.start()
        QtCore.QTimer.singleShot(PRINT_TIMEOUT_MS, dialog, give_up)
        dialog.exec()

        page.renderProcessTerminated.disconnect(give_up)
        if self._printing:
            page.loadStarted.disconnect(give_up)
        self._printing = False
        dialog.deleteLater()
        self._on_converted()
        return result[0] if result else b""
