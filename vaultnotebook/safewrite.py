# Copyright 2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Saving files without the risk of a half-written file."""

import os
import pathlib
import shutil
import uuid


def write_text(path: pathlib.Path, text: str) -> None:
    """Replace the content of a text file in one step.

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
        with temporary.open("x", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        if exists:
            shutil.copymode(path, temporary)
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
