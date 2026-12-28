# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Projects and settings of the application."""

import json
import logging
import os
import pathlib
import shutil
import time
from typing import Any

from vaultnotebook import safewrite

logger = logging.getLogger(__name__)


class ProjectManager:
    """Knows all projects and the current one, and stores the settings."""

    def __init__(self) -> None:
        self.config_filename: pathlib.Path | None = None
        self.data: dict[str, Any] = {}

    def read_config(self) -> None:
        """Read configuration from JSON file."""
        home_dir = pathlib.Path.home()

        if os.name in ["nt", "windows"]:
            config_dir = home_dir / "AppData" / "Local" / "ThaNote"
        else:
            config_dir = home_dir / ".config" / "ThaNote"

        # Create config directory if it doesn't exist
        config_dir.mkdir(parents=True, exist_ok=True)

        self.config_filename = config_dir / "config.json"
        logger.debug(f"Reading config from {self.config_filename}")

        try:
            if self.config_filename.exists():
                data = json.loads(self.config_filename.read_text(encoding="utf-8"))
            else:
                logger.info("Config file doesn't exist, creating new one")
                data = {}
        except json.JSONDecodeError as e:
            # The next write replaces the file, so keep what is left of it
            backup = self.config_filename.with_name("config.json.broken")
            shutil.copy(self.config_filename, backup)
            logger.error(f"Config file corrupted, copied to {backup}: {e}")
            data = {}
        except Exception as e:
            logger.warning(f"Error reading config: {e}")
            data = {}

        self.data = data

    def write_config(self) -> None:
        """Write configuration to JSON file."""
        logger.info("Writing config")

        if not self.config_filename:
            logger.error("No config filename set")
            return

        try:
            safewrite.write_text(self.config_filename, json.dumps(self.data, indent=4))
            logger.debug("Config written successfully")
        except Exception as e:
            logger.error(f"Error writing config: {e}")

    @property
    def projects(self) -> dict[str, dict[str, Any]]:
        """All projects by name."""
        projects: dict[str, dict[str, Any]] = self.data.setdefault("projects", {})
        return projects

    @property
    def current_name(self) -> str:
        """Name of the current project, empty if there is none."""
        return str(self.data.get("last_project", ""))

    @property
    def current(self) -> dict[str, Any] | None:
        """Settings of the current project."""
        return self.projects.get(self.current_name)

    @property
    def path(self) -> str:
        """Folder of the current project, empty if there is none."""
        return str((self.current or {}).get("path", ""))

    @property
    def index_file(self) -> str:
        """Name of the start page of a project or folder."""
        return str(self.data.get("index_file", "index.asciidoc"))

    def select(self, name: str) -> None:
        """Make a project the current one."""
        self.data["last_project"] = name

    def add(self, name: str, path: str) -> None:
        """Add a project and make it the current one."""
        self.projects[name] = {
            "path": path,
            "create_date": time.time(),
            "last_ascii_file": self.index_file,
        }
        self.data["index_file"] = self.index_file
        self.select(name)
        self.write_config()

    def remove(self, name: str) -> None:
        """Remove a project from the settings. Its files are kept."""
        self.projects.pop(name)
        self.write_config()

    def update_current(self, project_data: dict[str, Any]) -> None:
        """Replace the settings of the current project."""
        logger.info(f"Updating project data for {self.current_name}")
        self.projects[self.current_name] = project_data
