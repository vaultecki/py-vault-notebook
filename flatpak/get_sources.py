# Copyright 2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Download the source code of the GPL programs and libraries in the Flatpak.

It has to be offered together with the package. The manifests in the package list
the exact version of every component, also of those from the base apps.

Usage: python3 get_sources.py TARGET_FOLDER MANIFEST...
"""

import hashlib
import json
import pathlib
import sys
import urllib.request
from collections.abc import Iterator
from typing import Any

COMPONENTS = {"git", "pciutils"}


def find_archives(manifest: dict[str, Any]) -> Iterator[tuple[str, str, str]]:
    """Yield name, address and checksum of the needed components."""
    for module in manifest.get("modules", []):
        if not isinstance(module, dict):
            continue
        if module.get("name") in COMPONENTS:
            for source in module.get("sources", []):
                if source.get("type") == "archive":
                    yield module["name"], source["url"], source["sha256"]
        yield from find_archives(module)


def main() -> None:
    """Download all archives and check them."""
    target = pathlib.Path(sys.argv[1])
    target.mkdir(parents=True, exist_ok=True)
    found = set()
    for file_name in sys.argv[2:]:
        manifest = json.loads(pathlib.Path(file_name).read_text(encoding="utf-8"))
        for name, url, checksum in find_archives(manifest):
            if not url.startswith("https://"):
                sys.exit(f"Not a secure address: {url}")
            print(f"{name}: {url}")
            with urllib.request.urlopen(url, timeout=120) as response:  # noqa: S310 - checked above
                content = response.read()
            if hashlib.sha256(content).hexdigest() != checksum:
                sys.exit(f"Wrong checksum: {url}")
            (target / url.rsplit("/", 1)[1]).write_bytes(content)
            found.add(name)
    if found != COMPONENTS:
        sys.exit(f"Not found in the manifests: {', '.join(sorted(COMPONENTS - found))}")


if __name__ == "__main__":
    main()
