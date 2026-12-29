# Copyright 2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Renaming, moving and deleting pages together with the links to them."""

import contextlib
import dataclasses
import logging
import os
import pathlib
import re

from vaultnotebook import links, safewrite

logger = logging.getLogger(__name__)

PAGE_SUFFIXES = (".adoc", ".asciidoc")
# Windows does not allow them, so the project could not be opened there
FORBIDDEN = re.compile(r'[<>:"|?*\\\x00-\x1f]')


@dataclasses.dataclass
class Change:
    """Everything that has to be changed in the project, paths are relative to it."""

    old: str
    # None if the page is deleted
    new: str | None
    # New texts of pages. The renamed page has its new path here
    texts: dict[str, str] = dataclasses.field(default_factory=dict)
    # Pages that could not be read, so their links are unknown
    unreadable: list[str] = dataclasses.field(default_factory=list)

    @property
    def files(self) -> list[str]:
        """All files that are changed, created or removed."""
        return list(dict.fromkeys([self.old, *([self.new] if self.new else []), *self.texts]))

    def apply(self, project: pathlib.Path) -> None:
        """Change the files. After an error everything is as it was before.

        Raises:
            OSError: If a file could not be changed
        """
        old = project / self.old
        new = project / self.new if self.new else None
        originals: dict[pathlib.Path, bytes] = {}
        renamed = False
        try:
            if new:
                new.parent.mkdir(parents=True, exist_ok=True)
                old.rename(new)
                renamed = True
            for name, text in self.texts.items():
                path = project / name
                originals[path] = path.read_bytes()
                safewrite.write_text(path, text)
            if not new:
                old.unlink()
        except OSError:
            for path, content in originals.items():
                with contextlib.suppress(OSError):
                    path.write_bytes(content)
            if new and renamed:
                new.rename(old)
            if new:
                _remove_empty_folders(new.parent, project)
            raise
        _remove_empty_folders(old.parent, project)


def _remove_empty_folders(folder: pathlib.Path, project: pathlib.Path) -> None:
    """Remove a folder and its parents if they are empty. Git does not know them either."""
    with contextlib.suppress(OSError):
        while folder != project:
            folder.rmdir()
            folder = folder.parent


def check_new_path(project: pathlib.Path, old: str, new: str) -> str:
    """Check the path a user wants to give to a page.

    Args:
        project: Folder of the project
        old: Current path of the page
        new: Input of the user. A folder with '/' at the end keeps the name of the page, and
            the file type can be left out

    Returns:
        New path relative to the project, with '/'

    Raises:
        ValueError: If this is not possible, with an explanation
    """
    new = new.strip()
    if not new:
        raise ValueError("Please enter a name.")
    if FORBIDDEN.search(new):
        raise ValueError('These characters are not possible in a name: < > : " | ? * \\')
    if new.endswith("/"):
        new += pathlib.PurePath(old).name
    if not new.lower().endswith(PAGE_SUFFIXES):
        new += pathlib.PurePath(old).suffix
    if pathlib.PurePath(new).stem.startswith("."):
        raise ValueError("Please enter a name that does not start with a dot.")
    outside = ValueError("The page has to stay inside the project.")
    if new.startswith("/"):
        raise outside
    new = os.path.normpath(new).replace(os.path.sep, "/")
    parts = pathlib.PurePath(new).parts
    if parts[0] in ("..", ".git"):
        raise outside
    path = project / new
    # Git does not follow links to other folders
    if path.parent.resolve() != project.resolve() / pathlib.PurePath(new).parent:
        raise outside
    if os.path.lexists(path):
        raise ValueError(f"There is already a file {new}.")
    return new


def _read_pages(project: pathlib.Path, files: list[str], change: Change) -> dict[str, str]:
    """Read all pages of the project."""
    texts = {}
    for file in files:
        path = project / file
        if not file.lower().endswith(PAGE_SUFFIXES) or path.is_symlink() or not path.is_file():
            continue
        try:
            texts[file] = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            logger.warning(f"Could not read {file}, its links are not changed: {e}")
            change.unreadable.append(file)
    return texts


def rename_page(project: pathlib.Path, files: list[str], old: str, new: str) -> Change:
    """Prepare renaming or moving a page. All links from and to it are adapted.

    Args:
        project: Folder of the project
        files: All files of the project, relative to it, with '/'
        old: Current path of the page
        new: New path, from check_new_path()
    """
    change = Change(old, new)
    known = {*files, old}
    renamed = {old: new}
    for file, text in _read_pages(project, sorted(known), change).items():
        new_text = links.update_links(text, file, known, renamed)
        if new_text != text:
            change.texts[renamed.get(file, file)] = new_text
    return change


def delete_page(project: pathlib.Path, files: list[str], page: str, unlink: bool) -> Change:
    """Prepare deleting a page.

    Args:
        project: Folder of the project
        files: All files of the project, relative to it, with '/'
        page: Path of the page
        unlink: Replace the links to the page by their text
    """
    change = Change(page, None)
    if unlink:
        known = {*files, page}
        for file, text in _read_pages(project, files, change).items():
            new_text = links.remove_links(text, file, page, known)
            if file != page and new_text != text:
                change.texts[file] = new_text
    return change
