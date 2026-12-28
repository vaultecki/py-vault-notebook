# Copyright 2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Saving the settings without the risk of a half-written file."""

import json
import os
import pathlib
import shutil
import tempfile
from typing import Any


def write_json(path: pathlib.Path, data: dict[str, Any]) -> None:
    """Replace a JSON file in one step.

    After a crash or power failure there is either the old or the new file.

    Raises:
        OSError: If writing fails. The old file is unchanged then
        TypeError: If the data cannot be stored as JSON. The old file is unchanged then
    """
    # The file may be a link, for example into a folder with dotfiles
    path = path.resolve()
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    temporary = pathlib.Path(name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(data, file, indent=4)
            file.flush()
            os.fsync(file.fileno())
        if path.exists():
            shutil.copymode(path, temporary)
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
