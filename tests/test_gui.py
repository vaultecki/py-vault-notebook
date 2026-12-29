# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

import json
import os
import threading
import urllib.parse

import pytest
from conftest import config_folder, make_vault, wait_until, write_config
from PySide6 import QtCore, QtGui, QtTest, QtWebEngineCore, QtWidgets

from vaultnotebook import (
    converter,
    gitconfig,
    historyviewer,
    main,
    newfiledialog,
    notegit,
    pagecontroller,
    safeasciidoc,
)

QMessageBox = QtWidgets.QMessageBox
FILES = {
    "index.asciidoc": "== Index\n\nlink:sub/a.adoc[A]\n\n<<sec,jump>>\n\n[[sec]]\n=== Sec\n",
    "sub/a.adoc": "== PageA\n\nlink:b.adoc[B]\n\nlink:sub/c.adoc[C]\n",
    "sub/b.adoc": "== PageB\n",
    "sub/c.adoc": "== PageC\n",
}


@pytest.fixture
def window(app, tmp_path, isolated_home):
    make_vault(tmp_path / "vault", FILES)
    make_vault(tmp_path / "other", {"index.asciidoc": "== Other\n"})
    write_config(isolated_home, {"vault": tmp_path / "vault", "other": tmp_path / "other"}, "vault")
    notebook = main.Notebook()
    notebook.show()
    assert wait_until(lambda: heading(notebook) == "Index")
    yield notebook
    if not notebook._closed:
        notebook.edit_page_window.changed = False
        notebook.close()


def js(notebook, code):
    result = []
    notebook.pages.web_page.runJavaScript(code, result.append)
    wait_until(lambda: result, 2000)
    return result[0] if result else None


def heading(notebook):
    return js(notebook, "(document.querySelector('h1,h2')||{}).innerText")


def click(notebook, text):
    js(notebook, f"[...document.links].find(a => a.innerText == '{text}').click()")


def test_navigation_subfolder_back_and_edit(window):
    click(window, "A")
    assert wait_until(lambda: heading(window) == "PageA")
    click(window, "B")
    assert wait_until(lambda: heading(window) == "PageB")
    assert window.pages.current_file_name == "sub/b.adoc"
    window.pages.go_back()
    assert wait_until(lambda: heading(window) == "PageA")
    assert wait_until(lambda: window.pages.current_file_name == "sub/a.adoc", 2000)
    assert "a.adoc" in window.pages.breadcrumb.text()


def test_root_relative_link_still_works(window):
    window.pages.load_page("sub/a.adoc")
    assert wait_until(lambda: heading(window) == "PageA")
    click(window, "C")
    assert wait_until(lambda: heading(window) == "PageC")


def test_anchor_stays_on_page(window, monkeypatch):
    monkeypatch.setattr(
        newfiledialog.NewFileDialog, "exec", lambda self: pytest.fail("dialog opened")
    )
    click(window, "jump")
    assert wait_until(lambda: js(window, "location.hash") == "#sec", 2000)
    assert heading(window) == "Index"


def test_back_after_edit_shows_current_text(window, tmp_path):
    window.on_click_edit_page()
    window.edit_page_window.text_field.setPlainText("== Edited\n")
    window.edit_page_window.on_save_changes()
    window.edit_page_window.finish_saving()
    window.edit_page_window.close()
    assert wait_until(lambda: heading(window) == "Edited")
    window.pages.load_page("sub/a.adoc")
    assert wait_until(lambda: heading(window) == "PageA")
    window.pages.go_back()
    assert wait_until(lambda: heading(window) == "Edited")
    assert window.git.repo.repo.head.commit.summary == "Update file index.asciidoc"


def test_graph_renders_and_navigates(window):
    window.pages.show_graph()
    assert wait_until(lambda: js(window, "document.querySelectorAll('circle').length") == 4)
    js(window, "openPage('sub/b.adoc')")
    assert wait_until(lambda: heading(window) == "PageB")


def test_commit_browser_can_be_reopened(window, app):
    window.git.show_commits()
    window.git.commit_browser.close()
    app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
    window.git.show_commits()
    assert window.git.commit_browser.isVisible()


def test_history_signal_opens_dialog(window, monkeypatch):
    opened = []
    monkeypatch.setattr(
        historyviewer.HistoryViewerDialog,
        "exec",
        lambda self: opened.append((self.file_path, len(self.commits))),
    )
    window.on_click_edit_page()
    window.edit_page_window.on_show_history()
    assert opened == [("index.asciidoc", 1)]


def test_git_config_dialog_loads(window, monkeypatch):
    names = []
    monkeypatch.setattr(
        gitconfig.GitConfigDialog,
        "exec",
        lambda self: names.append(self.user_name_edit.text()),
    )
    monkeypatch.setattr(QMessageBox, "critical", lambda *a: pytest.fail(a[-1]))
    window.git.show_config()
    assert names == ["Test"]


def test_switch_project(window):
    window.project_drop_down.setCurrentText("other")
    assert wait_until(lambda: heading(window) == "Other")
    assert window.git.repo.project_path.endswith("other")


def test_create_project_switches_to_it(window, tmp_path, monkeypatch, isolated_home):
    (tmp_path / "fresh").mkdir()
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getExistingDirectory", lambda *a, **k: str(tmp_path / "fresh")
    )
    window.create_new_project()
    assert window.project_drop_down.currentText() == "fresh"
    assert window.git.repo.project_path == str(tmp_path / "fresh")
    assert window.git.repo.list_all_files() == [".gitignore", "index.asciidoc"]
    assert wait_until(lambda: heading(window) == "New project fresh")
    saved = json.loads((config_folder(isolated_home) / "config.json").read_text())
    assert "fresh" in saved["projects"]


def test_first_start_creates_project(app, tmp_path, monkeypatch):
    (tmp_path / "fresh").mkdir()
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getExistingDirectory", lambda *a, **k: str(tmp_path / "fresh")
    )
    notebook = main.Notebook()
    assert wait_until(lambda: heading(notebook) == "New project fresh")
    notebook.close()


def test_missing_project_falls_back_to_next(app, tmp_path, isolated_home, monkeypatch):
    make_vault(tmp_path / "other", {"index.asciidoc": "== Other\n"})
    write_config(isolated_home, {"gone": tmp_path / "gone", "other": tmp_path / "other"}, "gone")
    monkeypatch.setattr(QMessageBox, "critical", lambda *a: None)
    notebook = main.Notebook()
    assert notebook.project_drop_down.currentText() == "other"
    assert wait_until(lambda: heading(notebook) == "Other")
    notebook.close()


def test_failed_save_keeps_editor_open(window, monkeypatch):
    window.on_click_edit_page()
    editor = window.edit_page_window
    editor.text_field.setPlainText("unsaved")
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: None)

    def broken(_text):
        raise ValueError("syntax")

    monkeypatch.setattr(converter, "text_2_html", broken)
    assert not editor.close()
    assert editor.isVisible()
    assert editor.text_field.toPlainText() == "unsaved"


def test_cancel_keeps_editor_open(window, monkeypatch):
    window.on_click_edit_page()
    editor = window.edit_page_window
    editor.text_field.setPlainText("unsaved")
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Cancel)
    assert not editor.close()


def test_dropped_image_link_is_relative_to_document(window, tmp_path, monkeypatch):
    window.pages.load_page("sub/a.adoc")
    window.on_click_edit_page()
    source = tmp_path / "pic.png"
    source.write_bytes(b"x")
    monkeypatch.setattr(
        QtWidgets.QFileDialog,
        "getSaveFileName",
        lambda *a: (str(tmp_path / "vault/img/pic.png"), ""),
    )
    window.edit_page_window._handle_image_drop(str(source))
    assert "image:../img/pic.png[]" in window.edit_page_window.text_field.toPlainText()
    assert "img/pic.png" in window.git.repo.list_all_files()


def test_text_can_still_be_dropped(window):
    window.on_click_edit_page()
    field = window.edit_page_window.text_field
    mime = QtCore.QMimeData()
    mime.setText("dropped")
    event = QtGui.QDropEvent(
        QtCore.QPointF(5, 5),
        QtCore.Qt.DropAction.CopyAction,
        mime,
        QtCore.Qt.MouseButton.LeftButton,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    field.dropEvent(event)
    assert "dropped" in field.toPlainText()


def test_unused_editor_keeps_saved_geometry(window, isolated_home):
    window.projects.data["edit_window_geometry"] = [10, 20, 640, 480]
    window.close()
    saved = json.loads((config_folder(isolated_home) / "config.json").read_text())
    assert saved["edit_window_geometry"] == [10, 20, 640, 480]


def test_pdf_export(window, tmp_path, monkeypatch):
    target = tmp_path / "out.pdf"
    suggested = []

    def choose(_parent, _title, path, _filter):
        suggested.append(path)
        return str(target), ""

    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", choose)
    window.pages.export_pdf()
    assert suggested[0].endswith("_index.pdf")
    # No waiting: the export is complete, so closing the window now loses nothing
    assert target.read_bytes().startswith(b"%PDF")
    assert str(target) in window.statusBar().currentMessage()


@pytest.mark.parametrize("problem", ["folder", "page changes", "crash", "timeout", "no data"])
def test_failed_pdf_export_is_reported(window, tmp_path, monkeypatch, problem):
    target = tmp_path / ("missing/out.pdf" if problem == "folder" else "out.pdf")
    if problem != "folder":
        target.write_text("old")
    errors = []
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a: (str(target), ""))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a: errors.append(a[-1]))
    page = window.pages.web_page
    status = QtWebEngineCore.QWebEnginePage.RenderProcessTerminationStatus
    actions = {
        "page changes": lambda _: page.setHtml("new"),
        # Two signals at once, only the first one counts
        "crash": lambda callback: [
            page.renderProcessTerminated.emit(status.CrashedTerminationStatus, 1),
            callback(QtCore.QByteArray(b"%PDF late")),
        ],
        "timeout": lambda _: None,
        "no data": lambda callback: callback(QtCore.QByteArray()),
    }
    if problem in actions:
        monkeypatch.setattr(page, "printToPdf", actions[problem])
        monkeypatch.setattr(pagecontroller, "PRINT_TIMEOUT_MS", 200)
    window.pages.export_pdf()
    assert str(target) in errors[0]
    if problem == "folder":
        assert not target.exists()
    else:
        assert target.read_text() == "old"


def test_pdf_export_cannot_be_interrupted(window, tmp_path, monkeypatch):
    """Qt would not create any PDF file after that."""
    target = tmp_path / "out.pdf"
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a: (str(target), ""))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a: pytest.fail(a[-1]))
    page = window.pages.web_page
    print_to_pdf = page.printToPdf

    def disturb(callback):
        print_to_pdf(callback)
        dialog = QtWidgets.QApplication.activeModalWidget()
        QtTest.QTest.keyClick(dialog, QtCore.Qt.Key.Key_Escape)
        dialog.close()
        assert dialog.isVisible()
        window.pages.load_page("sub/a.adoc")

    monkeypatch.setattr(page, "printToPdf", disturb)
    window.pages.export_pdf()
    assert target.read_bytes().startswith(b"%PDF")
    # The other page comes after the export
    assert wait_until(lambda: heading(window) == "PageA")
    target.unlink()
    monkeypatch.setattr(page, "printToPdf", print_to_pdf)
    window.pages.export_pdf()
    assert target.read_bytes().startswith(b"%PDF")


def test_pdf_export_waits_for_the_page(window, tmp_path, monkeypatch):
    suggested = []
    target = tmp_path / "out.pdf"
    monkeypatch.setattr(
        QtWidgets.QFileDialog,
        "getSaveFileName",
        lambda *a: suggested.append(a[2]) or (str(target), ""),
    )
    monkeypatch.setattr(QMessageBox, "critical", lambda *a: pytest.fail(a[-1]))
    page = window.pages.web_page
    printed = []
    print_to_pdf = page.printToPdf
    monkeypatch.setattr(
        page, "printToPdf", lambda f: printed.append(page.url().fileName()) or print_to_pdf(f)
    )
    window.pages.load_page("sub/a.adoc")
    window.pages.export_pdf()
    assert printed == ["a.adoc"]
    assert target.read_bytes().startswith(b"%PDF")
    # A generated page has no name, and the folder of the last export may be gone
    window.projects.data["export_dir"] = str(tmp_path / "gone")
    window.pages.show_graph()
    assert wait_until(lambda: not page.url().fileName())
    window.pages.show_graph()  # Still loading
    window.pages.export_pdf()
    assert suggested[1].endswith("_vault.pdf")
    assert "gone" not in suggested[1]


@pytest.mark.parametrize("action", ["close", "load", "discard"])
def test_leaving_a_page_while_it_is_checked_saves_it(window, tmp_path, monkeypatch, action):
    go = threading.Event()
    convert = converter.text_2_html

    def slow(text):
        assert go.wait(10)
        return convert(text)

    monkeypatch.setattr(converter, "text_2_html", slow)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: pytest.fail("asked"))
    monkeypatch.setattr(QMessageBox, "question", lambda *a: pytest.fail("asked"))
    window.on_click_edit_page()
    editor = window.edit_page_window
    saved = []
    editor.ascii_file_changed.connect(saved.append)
    editor.text_field.setPlainText("== New\n")
    editor.on_save_changes()
    timer = threading.Timer(0.2, go.set)
    timer.start()
    if action == "close":
        assert editor.close()
    elif action == "load":
        editor.load_document(window.projects.current, "vault", "sub/b.adoc", [])
        assert editor.text_field.toPlainText() == FILES["sub/b.adoc"]
    else:
        editor.on_discard_changes()
    assert (tmp_path / "vault/index.asciidoc").read_text() == "== New\n"
    # The late signal of the check changes nothing
    wait_until(lambda: False, 300)
    assert saved == ["index.asciidoc"]
    assert not editor.changed


@pytest.mark.parametrize("answer", ["Yes", "No"])
def test_targets_of_links_are_only_copied_after_a_question(window, tmp_path, monkeypatch, answer):
    (tmp_path / "secret").write_text("x")
    (tmp_path / "pic.png").symlink_to(tmp_path / "secret")
    target = tmp_path / "vault/pic.png"
    questions = []
    reply = QMessageBox.StandardButton[answer]
    monkeypatch.setattr(QMessageBox, "question", lambda *a: questions.append(a[2]) or reply)
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a: (str(target), ""))
    source = str(tmp_path / "pic.png")
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *a: (source, ""))
    window.on_click_edit_page()
    for copy in (
        lambda: window.edit_page_window.on_images_dropped([source]),
        window.edit_page_window.on_upload,
    ):
        copy()
        assert str(tmp_path / "secret") in questions.pop()
        assert target.exists() == (answer == "Yes")
        assert not target.is_symlink()
        target.unlink(missing_ok=True)


def test_loading_a_document_is_not_a_change(window):
    window.on_click_edit_page()
    editor = window.edit_page_window
    assert not editor.changed
    editor.text_field.insertPlainText("x")
    assert editor.changed


def test_content_gets_the_space_in_large_windows(window):
    window.resize(1330, 1370)
    history = historyviewer.HistoryViewerDialog(window.git.repo, "index.asciidoc", window)
    history.resize(1330, 970)
    history.show()
    assert wait_until(lambda: window.pages.web_engine_view.height() > 1100, 2000)
    assert wait_until(lambda: history.tab_widget.height() > 800, 2000)
    history.close()


def test_breadcrumb_opens_folder_overview(window, tmp_path):
    folder = tmp_path / "vault/sub/Tür & Raum"
    folder.mkdir()
    (folder / "Maße 1.adoc").write_text("== Dims\n")
    window.git.repo.add_file("sub/Tür & Raum/Maße 1.adoc")
    window.pages.load_page("sub/a.adoc")
    assert wait_until(lambda: heading(window) == "PageA")

    window.pages.breadcrumb.linkActivated.emit("sub")
    assert wait_until(lambda: heading(window) == "sub")
    click(window, "Tür & Raum/")
    assert wait_until(lambda: heading(window) == "Tür & Raum")
    assert 'href="sub"' in window.pages.breadcrumb.text()
    click(window, "Maße 1.adoc")
    assert wait_until(lambda: heading(window) == "Dims")
    window.pages.breadcrumb.linkActivated.emit(".")
    assert wait_until(lambda: heading(window) == "Index")


def test_breadcrumb_prefers_index_page(window, tmp_path):
    (tmp_path / "vault/sub/index.adoc").write_text("== SubIndex\n")
    window.pages.breadcrumb.linkActivated.emit("sub")
    assert wait_until(lambda: heading(window) == "SubIndex")


def test_edit_and_remove_remote(window, monkeypatch):
    window.git.repo.add_remote("origin", "/tmp/a.git")
    dialog = gitconfig.GitConfigDialog(window.git.repo, window)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
    monkeypatch.setattr(QMessageBox, "information", lambda *a: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    dialog.on_remove_remote()
    assert warnings == ["Please select a remote."]

    def edit(remote_dialog):
        remote_dialog.url_edit.setText("/tmp/b.git")
        return QtWidgets.QDialog.DialogCode.Accepted

    monkeypatch.setattr(gitconfig.RemoteEditDialog, "exec", edit)
    dialog.remotes_table.selectRow(0)
    dialog.on_edit_remote()
    assert window.git.repo.get_remotes() == [{"name": "origin", "url": "/tmp/b.git"}]
    dialog.remotes_table.selectRow(0)
    dialog.on_remove_remote()
    assert window.git.repo.get_remotes() == []


def test_sync_status_is_shown_and_explained(window, monkeypatch):
    state = notegit.SyncState
    assert wait_until(lambda: window.git.sync_button.text() == state.NO_REMOTE.value)
    window.git.repo._set_status(notegit.SyncStatus(state.OFFLINE, "origin: <b>timeout"))
    assert window.git.sync_button.text() == "⚠ Server not reachable"
    shown = []
    synced = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: shown.append(box.informativeText()))
    monkeypatch.setattr(window.git.repo, "sync", lambda: synced.append(1))
    window.git.sync_button.click()
    assert shown == ["origin: <b>timeout"]
    assert not synced
    window.git.repo._set_status(notegit.SyncStatus(state.SYNCED))
    window.git.sync_button.click()
    assert synced
    window.git.repo._set_status(notegit.SyncStatus(state.RUNNING))
    assert not window.git.sync_button.isEnabled()


def test_failed_commit_is_reported_on_save(window, tmp_path, monkeypatch):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
    lock = tmp_path / "vault/.git/index.lock"
    editor = window.edit_page_window

    def save(text):
        editor.text_field.setPlainText(text)
        editor.on_save_changes()
        editor.finish_saving()

    window.on_click_edit_page()
    lock.touch()
    save("== One\n")
    save("== Two\n")
    assert len(warnings) == 1
    assert "index.asciidoc" in warnings[0]
    assert window.git.sync_button.text() == "⚠ Changes not committed"

    lock.unlink()
    save("== Three\n")
    assert wait_until(lambda: window.git.repo.status.state is notegit.SyncState.NO_REMOTE)
    assert not window.git.repo.repo.is_dirty()
    lock.touch()
    save("== Four\n")
    assert len(warnings) == 2
    lock.unlink()


def test_logo_is_a_valid_icon(app):
    assert not QtGui.QIcon(str(main.LOGO_FILE)).pixmap(32, 32).isNull()


def test_manual_is_complete(window):
    window.pages.show_manual()
    assert wait_until(lambda: heading(window) == "VaultNotebook manual")
    images = "[...document.images].filter(i => i.complete && i.naturalWidth).length"
    assert wait_until(lambda: js(window, images) == 4)
    broken = (
        "[...document.links].filter(a => a.hash && a.protocol == 'file:' && "
        "!document.getElementById(a.hash.slice(1))).length"
    )
    assert js(window, broken) == 0
    window.pages.go_back()
    assert wait_until(lambda: heading(window) == "Index")


def test_manual_fits_the_window(window):
    window.pages.show_manual()
    assert wait_until(lambda: heading(window) == "VaultNotebook manual")
    root = "document.documentElement"
    assert wait_until(lambda: js(window, f"{root}.scrollWidth <= {root}.clientWidth"), 2000)


def test_broken_config_is_kept(window, isolated_home):
    folder = config_folder(isolated_home)
    (folder / "config.json").write_text('{"projects": {"va')
    window.projects.read_config()
    window.projects.write_config()
    assert (folder / "config.json.broken").read_text() == '{"projects": {"va'
    assert json.loads((folder / "config.json").read_text()) == {}


MENU = {
    "Maintenance": "Orphaned files",
    "Graph of all pages": "index",
    "Help": "VaultNotebook manual",
}


def menu_action(window, text):
    menu = next(b.menu() for b in window.findChildren(QtWidgets.QPushButton) if b.menu())
    return next(action for action in menu.actions() if action.text() == text)


@pytest.mark.parametrize("label", MENU)
def test_menu_shows_pages(window, label):
    menu_action(window, label).trigger()
    assert wait_until(lambda: MENU[label] in (js(window, "document.body.textContent") or ""))


def test_menu_opens_dialogs(window, monkeypatch):
    menu_action(window, "Commits").trigger()
    assert window.git.commit_browser.isVisible()
    opened = []
    monkeypatch.setattr(gitconfig.GitConfigDialog, "exec", lambda self: opened.append("git"))
    dialogs = QtWidgets.QFileDialog
    monkeypatch.setattr(dialogs, "getSaveFileName", lambda *a: opened.append("pdf"))
    monkeypatch.setattr(dialogs, "getExistingDirectory", lambda *a: opened.append("project"))
    for text in ("Git settings …", "Export page as PDF …", "Add / New Project …"):
        menu_action(window, text).trigger()
    assert opened == ["git", "pdf", "project"]


def test_shortcuts(window):
    window.activateWindow()
    QtTest.QTest.keyClick(window, QtCore.Qt.Key.Key_F, QtCore.Qt.KeyboardModifier.ControlModifier)
    line_edit = window.search.search_box.lineEdit()
    assert wait_until(line_edit.hasFocus, 2000)
    QtTest.QTest.keyClicks(line_edit, "PageC")
    QtTest.QTest.keyClick(line_edit, QtCore.Qt.Key.Key_Return)
    assert wait_until(lambda: "sub/c.adoc" in (js(window, "document.body.textContent") or ""))
    # The search moved the focus to the results, so Backspace goes back
    view = window.pages.web_engine_view
    QtTest.QTest.keyClick(view.focusProxy() or view, QtCore.Qt.Key.Key_Backspace)
    assert wait_until(lambda: heading(window) == "Index")
    assert line_edit.text() == "pagec"
    window.search.focus()
    line_edit.end(False)
    QtTest.QTest.keyClick(line_edit, QtCore.Qt.Key.Key_Backspace)
    assert line_edit.text() == "page"
    window.pages.load_page("sub/a.adoc")
    assert wait_until(lambda: heading(window) == "PageA")
    QtTest.QTest.keyClick(window, QtCore.Qt.Key.Key_Left, QtCore.Qt.KeyboardModifier.AltModifier)
    assert wait_until(lambda: heading(window) == "Index")
    QtTest.QTest.keyClick(window, QtCore.Qt.Key.Key_F1)
    assert wait_until(lambda: heading(window) == "VaultNotebook manual")
    QtTest.QTest.keyClick(window, QtCore.Qt.Key.Key_E, QtCore.Qt.KeyboardModifier.ControlModifier)
    # The button is shown pressed for a moment first
    assert wait_until(window.edit_page_window.isVisible, 2000)


def test_all_windows_use_the_same_name(window):
    window.on_click_edit_page()
    assert window.windowTitle() == "VaultNotebook"
    assert window.edit_page_window.windowTitle() == "index.asciidoc - VaultNotebook editor"


def test_search_result_opens_the_page(window):
    window.search.search_box.setCurrentText("PageC")
    window.search.search_all()
    assert wait_until(lambda: heading(window).startswith("Results"))
    click(window, "sub/c.adoc")
    assert wait_until(lambda: heading(window) == "PageC")


def test_editor_asks_before_replacing_a_newer_version(window, tmp_path, monkeypatch):
    page = tmp_path / "vault/index.asciidoc"
    boxes = []
    answer = "Cancel"

    def click_button(box):
        boxes.append(box.detailedText())
        next(b for b in box.buttons() if b.text().replace("&", "") == answer).click()

    monkeypatch.setattr(QMessageBox, "exec", click_button)
    window.on_click_edit_page()
    editor = window.edit_page_window
    editor.text_field.setPlainText("== Mine\n")
    page.write_text("== Other computer\n")
    editor.on_save_changes()
    editor.finish_saving()
    assert "-== Other computer" in boxes[0]
    assert "+== Mine" in boxes[0]
    assert page.read_text() == "== Other computer\n"
    assert editor.changed
    assert editor.text_field.toPlainText() == "== Mine\n"

    answer = "Save my text"
    editor.on_save_changes()
    editor.finish_saving()
    assert page.read_text() == "== Mine\n"
    assert not editor.changed

    # Nobody else changed the page now, so there is no question
    editor.text_field.setPlainText("== Again\n")
    editor.on_save_changes()
    editor.finish_saving()
    assert page.read_text() == "== Again\n"
    assert len(boxes) == 2


EVIL = "<script>document.title = 'evil'</script><img src=x onerror=\"document.title = 'evil'\">"


def test_scripts_in_notes_do_not_run(window, tmp_path):
    (tmp_path / "vault/evil.adoc").write_text(
        f"= Evil\n:toc:\n:description: \"><script>document.title = 'evil'</script>\n\n"
        f"++++\n{EVIL}\n++++\n\n== One\n\nText footnote:[Note]\n"
    )
    window.pages.load_page("evil.adoc")
    assert wait_until(lambda: heading(window) == "Evil")
    # The scripts of the app run: table of contents and footnotes
    entries = "document.querySelectorAll('#toc a').length"
    assert wait_until(lambda: js(window, entries) == 1)
    assert wait_until(
        lambda: "Note" in js(window, "document.querySelector('#footnotes').innerText")
    )
    wait_until(lambda: False, 300)
    assert js(window, "document.title") != "evil"


@pytest.mark.parametrize("name", ["evil.html", "evil.svg", "EVIL.SVG"])
def test_scripts_in_project_files_do_not_run(window, tmp_path, monkeypatch, name):
    # Qt switches off JavaScript with a delay, so the protection must work without it
    settings = QtWebEngineCore.QWebEngineSettings
    original = settings.setAttribute
    monkeypatch.setattr(settings, "setAttribute", lambda s, name, _on: original(s, name, True))

    run = "document.documentElement.setAttribute('class', 'evil')"
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="90" height="50" onload="{run}">'
    svg += f"<script>{run}</script></svg>"
    html = f'<body onload="{run}"><h1>x</h1><script>{run}</script><img src="no" onerror="{run}">'
    (tmp_path / "vault" / name).write_text(html + svg if name.endswith("html") else svg)
    page = window.pages.web_page

    def check():
        assert wait_until(lambda: page.url().fileName() == name)
        assert wait_until(lambda: js(window, "document.readyState") == "complete")
        wait_until(lambda: False, 200)
        assert js(window, "document.documentElement.className") == ""

    window.pages.load_page(name)
    check()
    window.pages.load_page("sub/a.adoc")
    assert wait_until(lambda: heading(window) == "PageA")
    window.pages.go_back()
    check()


def test_svg_files_are_shown(window, tmp_path):
    name = "a #1 100% & 'ü'.svg"
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="90" height="50"><rect/></svg>'
    (tmp_path / "vault" / name).write_text(svg)
    window.pages.load_page(name)
    assert wait_until(lambda: js(window, "(document.images[0]||{}).naturalWidth") == 90)
    assert "a #1 100%" in window.pages.breadcrumb.text()


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "latin-1"])
def test_html_files_are_shown(window, tmp_path, encoding):
    charset = f'<meta charset="{encoding}">' if encoding in ("utf-8", "latin-1") else ""
    text = f"<!DOCTYPE html>{charset}<style>h1 {{width: 77px}}</style><h1>Übung</h1>"
    text += '<a href="sub/a.adoc">A</a>'
    (tmp_path / "vault/page.html").write_bytes(text.encode(encoding))
    window.pages.load_page("page.html")
    assert wait_until(lambda: heading(window) == "Übung")
    assert js(window, "document.querySelector('h1').offsetWidth") == 77
    assert js(window, "document.compatMode") == "CSS1Compat"
    click(window, "A")
    assert wait_until(lambda: heading(window) == "PageA")


def test_long_html_files_open_in_the_browser(window, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(window.pages, "on_external_url", opened.append)
    (tmp_path / "vault/long.html").write_text("<p>" + "x" * 2_100_000)
    window.pages.load_page("long.html")
    assert opened[0].fileName() == "long.html"


def test_notes_cannot_open_other_pages_on_their_own(window, tmp_path):
    (tmp_path / "vault/target.html").write_text("<title>target</title>")
    refresh = f'<meta http-equiv="refresh" content="0;url=file://{tmp_path}/vault/target.html">'
    (tmp_path / "vault/evil.adoc").write_text(f"== Evil\n\n++++\n{refresh}\n++++\n")
    window.pages.load_page("evil.adoc")
    assert wait_until(lambda: heading(window) == "Evil")
    assert not wait_until(lambda: window.pages.web_page.url().fileName() != "evil.adoc", 1500)


def test_graph_still_works_after_a_click(window, monkeypatch):
    window.pages.show_graph()
    circles = "document.querySelectorAll('circle').length"
    assert wait_until(lambda: js(window, circles) == 4)
    clicked = []
    monkeypatch.setattr(window.pages, "load_page", clicked.append)
    js(window, "openPage('sub/b.adoc')")
    assert wait_until(lambda: clicked)
    assert js(window, circles) == 4


def test_windows_respond_while_a_page_is_converted(window, tmp_path, monkeypatch):
    go = threading.Event()
    convert = converter.text_2_html

    def slow(text):
        assert go.wait(10)
        return convert(text)

    monkeypatch.setattr(converter, "text_2_html", slow)
    window.pages.load_page("sub/a.adoc")
    window.pages.load_page("sub/b.adoc")
    assert heading(window) == "Index"

    window.on_click_edit_page()
    editor = window.edit_page_window
    editor.text_field.setPlainText("== New\n")
    editor.on_save_changes()
    editor.text_field.appendPlainText("typed while saving")
    go.set()
    page = tmp_path / "vault/sub/b.adoc"
    assert wait_until(lambda: page.read_text() == "== New\n")
    assert editor.changed  # The rest is not saved yet
    assert wait_until(lambda: heading(window) == "New")


def test_going_back_cancels_the_conversion(window, monkeypatch):
    window.pages.load_page("sub/a.adoc")
    assert wait_until(lambda: heading(window) == "PageA")
    window.pages.load_page("sub/b.adoc")
    window.pages.go_back()
    assert wait_until(lambda: heading(window) == "Index")
    assert not wait_until(lambda: heading(window) == "PageB", 300)


def test_saving_converts_a_page_only_once(window, monkeypatch):
    calls = []
    convert = safeasciidoc.convert
    monkeypatch.setattr(safeasciidoc, "convert", lambda t: calls.append(t) or convert(t))
    window.on_click_edit_page()
    window.edit_page_window.text_field.setPlainText("== Once\n")
    window.edit_page_window.on_save_changes()
    assert wait_until(lambda: heading(window) == "Once")
    assert calls == ["== Once\n"]


def test_switch_project_during_sync(window, tmp_path, monkeypatch):
    monkeypatch.setattr(notegit, "SHUTDOWN_GRACE_MS", 100)
    script = tmp_path / "ssh"
    started = tmp_path / "started"
    script.write_text(f'#!/bin/sh\ntouch "{started.as_posix()}"\nexec sleep 30\n')
    script.chmod(0o755)
    monkeypatch.setenv("GIT_SSH_COMMAND", script.as_posix())
    old = window.git.repo
    old.add_remote("origin", "ssh://example.invalid/x.git")
    head = old.repo.head.commit
    old.sync()
    assert wait_until(started.exists)

    window.project_drop_down.setCurrentText("other")
    assert wait_until(lambda: heading(window) == "Other")
    new = window.git.repo
    assert new.project_path == str(tmp_path / "other")
    assert old.git_thread.isFinished()
    # A late message of the old project
    old._set_status(notegit.SyncStatus(notegit.SyncState.CONFLICT))
    old.notes_updated.emit()
    assert window.git.sync_button.text() == "Not synced"
    assert "New changes" not in window.statusBar().currentMessage()

    (tmp_path / "other/index.asciidoc").write_text("== Changed\n")
    window.git.update_file("index.asciidoc")
    assert new.repo.head.commit.summary == "Update file index.asciidoc"
    assert old.repo.head.commit == head
    assert not new.repo.remotes


def test_deleted_page_is_not_created_again(window, isolated_home, tmp_path):
    window.close()
    config = config_folder(isolated_home) / "config.json"
    data = json.loads(config.read_text())
    data["projects"]["vault"]["last_ascii_file"] = "sub/deleted.adoc"
    config.write_text(json.dumps(data))
    notebook = main.Notebook()
    try:
        head = notebook.git.repo.repo.head.commit
        assert wait_until(lambda: heading(notebook) == "Index")
        assert "sub/deleted.adoc" in notebook.statusBar().currentMessage()
        assert notebook.pages.current_file_name == "index.asciidoc"
        assert not (tmp_path / "vault/sub/deleted.adoc").exists()
        assert notebook.git.repo.repo.head.commit == head
    finally:
        notebook.close()


def test_missing_start_page_is_created(window, tmp_path):
    (tmp_path / "vault/index.asciidoc").unlink()
    window.pages.load_page()
    assert wait_until(lambda: heading(window) == "Empty page")
    assert (tmp_path / "vault/index.asciidoc").read_bytes() == b"== Empty page\n"


@pytest.mark.parametrize("name", ["a.xlsx", "a.odt", "a.PPTX", "a.zip", "a.pdf", "README"])
def test_other_files_open_externally(window, tmp_path, monkeypatch, name):
    questions, opened = [], []
    yes = QMessageBox.StandardButton.Yes
    monkeypatch.setattr(QMessageBox, "question", lambda *a: questions.append(a[2]) or yes)
    monkeypatch.setattr(QtGui.QDesktopServices, "openUrl", opened.append)
    (tmp_path / "vault" / name).write_text("x")
    window.pages.on_internal_url(QtCore.QUrl.fromLocalFile(str(tmp_path / "vault" / name)))
    assert name in questions[0]
    assert [url.fileName() for url in opened] == [name]


@pytest.mark.parametrize("name", ["a.exe", "a.Desktop", "sub/a.sh"])
def test_programs_are_not_opened(window, tmp_path, monkeypatch, name):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a: pytest.fail("asked"))
    (tmp_path / "vault" / name).write_text("x")
    window.pages.load_page(name)
    assert name in warnings[0]


def answer(monkeypatch, text):
    """Press a button in every message box. Returns the texts of the boxes."""
    shown = []

    def click_button(box):
        shown.append(box.informativeText())
        next(b for b in box.buttons() if b.text().replace("&", "") == text).click()

    monkeypatch.setattr(QMessageBox, "exec", click_button)
    return shown


def test_backlinks_are_shown(window):
    window.pages.load_page("sub/a.adoc")
    assert wait_until(lambda: heading(window) == "PageA")
    menu_action(window, "Pages that link here").trigger()
    assert wait_until(lambda: heading(window) == "Pages that link here")
    click(window, "index.asciidoc")
    assert wait_until(lambda: heading(window) == "Index")


def test_rename_page(window, tmp_path, monkeypatch):
    inputs = ["sub/b.adoc", "New folder/Ä"]
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[-1]))

    def enter(dialog):
        dialog.setTextValue(inputs.pop(0))
        return QtWidgets.QDialog.DialogCode.Accepted

    monkeypatch.setattr(QtWidgets.QInputDialog, "exec", enter)
    window.projects.current["last_ascii_file"] = "sub/a.adoc"
    window.pages.load_page("sub/a.adoc")
    assert wait_until(lambda: heading(window) == "PageA")
    menu_action(window, "Rename or move page …").trigger()
    assert warnings == ["There is already a file sub/b.adoc."]
    assert wait_until(lambda: "Ä.adoc" in window.pages.breadcrumb.text())
    assert window.statusBar().currentMessage() == (
        "Renamed to New folder/Ä.adoc, links adapted in 1 other page"
    )
    assert window.projects.current["last_ascii_file"] == "New folder/Ä.adoc"
    click(window, "B")
    assert wait_until(lambda: heading(window) == "PageB")
    window.pages.load_page()
    assert wait_until(lambda: heading(window) == "Index")
    click(window, "A")
    assert wait_until(lambda: heading(window) == "PageA")


def test_delete_page(window, tmp_path, monkeypatch):
    page = tmp_path / "vault/sub/a.adoc"
    window.pages.load_page("sub/a.adoc")
    assert wait_until(lambda: heading(window) == "PageA")
    shown = answer(monkeypatch, "Cancel")
    menu_action(window, "Delete page …").trigger()
    assert page.exists()
    assert "index.asciidoc" in shown[0]

    answer(monkeypatch, "Delete")
    menu_action(window, "Delete page …").trigger()
    assert not page.exists()
    assert wait_until(lambda: heading(window) == "Index")
    assert "link:" not in (tmp_path / "vault/index.asciidoc").read_text()

    # The old page is still in the history of the viewer
    window.pages.go_back()
    assert wait_until(lambda: heading(window) == "PageA")
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
    assert wait_until(lambda: window.pages.current_file_name == "sub/a.adoc")
    window.on_click_edit_page()
    window.actions_for_page.rename_page()
    assert len(warnings) == 2
    assert not window.edit_page_window.isVisible()


def test_start_page_cannot_be_renamed(window, monkeypatch):
    messages = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: messages.append(a[-1]))
    window.actions_for_page.rename_page()
    window.actions_for_page.delete_page()
    assert len(messages) == 2


def test_pdf_export_leaves_no_connections(window, tmp_path, monkeypatch):
    targets = [tmp_path / "1.pdf", tmp_path / "2.pdf"]
    names = iter(targets)
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a: (str(next(names)), ""))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a: pytest.fail(a[-1]))
    page = window.pages.web_page
    signals = ("loadStarted()", "renderProcessTerminated(RenderProcessTerminationStatus,int)")

    def connections():
        return [page.receivers(QtCore.SIGNAL(signal)) for signal in signals]

    before = connections()
    window.pages.export_pdf()
    assert connections() == before
    # Loading a page after an export is no failed export
    window.pages.load_page("sub/a.adoc")
    assert wait_until(lambda: heading(window) == "PageA")
    window.pages.export_pdf()
    assert connections() == before
    assert all(target.read_bytes().startswith(b"%PDF") for target in targets)


def copy_functions(window, source, monkeypatch):
    """Dropping an image and uploading a file."""
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *a: (str(source), ""))
    editor = window.edit_page_window
    return [lambda: editor.on_images_dropped([str(source)]), editor.on_upload]


def test_the_file_in_the_question_is_copied(window, tmp_path, monkeypatch):
    shown, other = tmp_path / "shown.txt", tmp_path / "other.txt"
    shown.write_text("shown")
    other.write_text("other")
    link, target = tmp_path / "pic.png", tmp_path / "vault/pic.png"

    def change_link(*_):
        link.unlink()
        link.symlink_to(other)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", change_link)
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a: (str(target), ""))
    window.on_click_edit_page()
    for copy in copy_functions(window, link, monkeypatch):
        link.unlink(missing_ok=True)
        link.symlink_to(shown)
        copy()
        assert target.read_text() == "shown"
        target.unlink()


@pytest.mark.parametrize("kind", ["missing", "folder", "broken link", "link to folder", "pipe"])
def test_only_normal_files_are_copied(window, tmp_path, monkeypatch, kind):
    source = tmp_path / "pic.png"
    if kind == "folder":
        source.mkdir()
    elif kind == "broken link":
        source.symlink_to(tmp_path / "gone")
    elif kind == "link to folder":
        source.symlink_to(tmp_path / "vault")
    elif kind == "pipe":
        if not hasattr(os, "mkfifo"):
            pytest.skip("needs pipes")
        os.mkfifo(source)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a: pytest.fail("asked"))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a: pytest.fail("asked"))
    window.on_click_edit_page()
    for copy in copy_functions(window, source, monkeypatch):
        copy()
        assert "pic.png" in warnings.pop()
    assert "image:" not in window.edit_page_window.text_field.toPlainText()


def test_image_that_is_already_in_the_project(window, tmp_path, monkeypatch):
    """It is not copied, but it gets into the history if it is not there yet."""
    image = tmp_path / "vault/pic.png"
    image.write_text("x")
    link = tmp_path / "vault/link.png"
    link.symlink_to(image)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a: (str(image), ""))
    window.on_click_edit_page()
    repo = window.git.repo.repo
    for source in (image, link):
        window.edit_page_window.on_images_dropped([str(source)])
        assert image.read_text() == "x"
        assert repo.head.commit.summary == "Add file pic.png"
    # The second time there was nothing new, so there is no second commit
    assert len(list(repo.iter_commits())) == 2


def test_page_in_an_old_encoding_becomes_utf8(window, tmp_path, monkeypatch):
    page = tmp_path / "vault/old.adoc"
    page.write_bytes("== Größe\n".encode("latin-1"))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: pytest.fail("asked"))
    editor = window.edit_page_window
    editor.load_document(window.projects.current, "vault", "old.adoc", [])
    assert editor.text_field.toPlainText() == "== Größe\n"
    editor.text_field.setPlainText("== Größe 2\n")
    editor.on_save_changes()
    editor.finish_saving()
    assert page.read_bytes() == "== Größe 2\n".encode()


@pytest.mark.parametrize("character", ["x", "ü", "<"])
def test_longest_html_file_that_qt_can_show(window, tmp_path, monkeypatch, character):
    """The limit counts the encoded characters, so it is not the same as the file size."""
    opened = []
    monkeypatch.setattr(window.pages, "on_external_url", opened.append)
    start = f'<meta http-equiv="Content-Security-Policy" content="{pagecontroller.FILE_POLICY}">\n'
    text = "<h1>Long</h1><!--{}-->"
    size = len(urllib.parse.quote(character, safe=""))
    room = pagecontroller.MAX_CONTENT_LENGTH - len(
        urllib.parse.quote_from_bytes((start + text.format("")).encode())
    )
    page = tmp_path / "vault/long.html"
    page.write_text(text.format(character * (room // size)), encoding="utf-8")
    window.pages.load_page("long.html")
    assert wait_until(lambda: heading(window) == "Long")
    assert not opened
    page.write_text(text.format(character * (room // size + 1)), encoding="utf-8")
    window.pages.load_page("long.html")
    assert [url.fileName() for url in opened] == ["long.html"]
