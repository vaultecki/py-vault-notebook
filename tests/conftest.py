# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Shared fixtures: every test runs offscreen with its own HOME and vault."""

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")

import git
import pytest
from PySide6 import (
    QtCore,
    QtWidgets,
)  # WebEngine must be imported before QApplication exists


@pytest.fixture(scope="session")
def app():
    yield QtWidgets.QApplication.instance() or QtWidgets.QApplication(["test"])


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Never touch the real config or the real git identity."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))  # The same on Windows
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    # If this is set, git ignores the HOME above
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / ".gitconfig"))
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.delenv(f"GIT_{role}_NAME", raising=False)
        monkeypatch.delenv(f"GIT_{role}_EMAIL", raising=False)
    (home / ".gitconfig").write_text(
        "[user]\n\tname = Test\n\temail = test@example.com\n"
        "[init]\n\tdefaultBranch = main\n[pull]\n\trebase = false\n"
    )
    return home


def wait_until(condition, timeout_ms=8000):
    """Spin the event loop until condition() is truthy."""
    timer = QtCore.QElapsedTimer()
    timer.start()
    while timer.elapsed() < timeout_ms:
        if condition():
            return True
        loop = QtCore.QEventLoop()
        QtCore.QTimer.singleShot(20, loop.quit)
        loop.exec()
    return False


def make_vault(path, files):
    path.mkdir(parents=True)
    repo = git.Repo.init(path, initial_branch="main")
    for name, text in files.items():
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    repo.git.add("-A")
    repo.git.commit("-m", "init")
    return repo


def config_folder(home):
    folder = "AppData/Local" if os.name == "nt" else ".config"
    return home / folder / "ThaNote"


def write_config(home, projects, last_project):
    config = config_folder(home)
    config.mkdir(parents=True)
    (config / "config.json").write_text(
        json.dumps(
            {
                "projects": {
                    name: {"path": str(path), "last_ascii_file": "index.asciidoc"}
                    for name, path in projects.items()
                },
                "last_project": last_project,
            }
        )
    )
