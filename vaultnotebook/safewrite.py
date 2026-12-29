# Copyright 2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Saving files without the risk of a half-written file."""

import contextlib
import os
import pathlib
import shutil
import uuid


def write_text(path: pathlib.Path, text: str) -> None:
    """Replace the content of a text file in one step, see write_bytes().

    Lines end the same way on all systems. Otherwise a page edited on Windows and Linux
    would change completely every time.

    Raises:
        OSError: If writing fails. The old file is unchanged then
    """
    write_bytes(path, text.encode())


def write_bytes(path: pathlib.Path, content: bytes) -> None:
    """Replace the content of a file in one step.

    After a crash or power failure there is either the old or the new file.

    Raises:
        OSError: If writing fails. The old file is unchanged then
    """
    # The file may be a link, for example into a folder with dotfiles
    path = path.resolve()
    exists = path.exists()
    if exists and not os.access(path, os.W_OK):
        # Replacing would work, but the file is protected on purpose
        raise PermissionError(f"The file is write-protected: {path}")

    temporary = path.with_name(f".{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        if exists:
            shutil.copymode(path, temporary)
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    _sync_folder(path.parent)


def _sync_folder(folder: pathlib.Path) -> None:
    """Write the new name of a file to the disk. Otherwise a power failure may undo it.

    Not every system supports this. The file is saved anyway, so errors do not count.
    """
    if os.name == "nt":
        return
    with contextlib.suppress(OSError):
        descriptor = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
