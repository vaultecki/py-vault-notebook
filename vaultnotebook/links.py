# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Finding and resolving links in AsciiDoc texts."""

import os
import pathlib
import re
import urllib.parse
from collections.abc import Collection

# Parts of a document in which AsciiDoc does not look for links
BLOCKS_WITHOUT_LINKS = re.compile(
    r"^(/{4,}|-{4,}|\.{4,}|\+{4,})[ \t]*\n.*?(?:^\1[ \t]*$|\Z)", re.MULTILINE | re.DOTALL
)
COMMENT_LINES = re.compile(r"^//(?!/).*$", re.MULTILINE)
LITERAL_TEXT = re.compile(r"(?<!\w)`[^`\n]+`(?!\w)")
ATTRIBUTES = re.compile(r"^:([\w-]+):[ \t]+(.+?)[ \t]*$", re.MULTILINE)
LINKS = re.compile(r"(?<![\\\w-])link:([^\s\[]+)\[")
IMAGES = re.compile(r"(?<![\\\w-])image::?([^\s\[:][^\s\[]*)\[")


def _find_targets(pattern: re.Pattern[str], text: str) -> list[str]:
    """Find the targets of a macro, without comments, code and unknown attributes."""
    attributes = dict(ATTRIBUTES.findall(text))
    for ignored in (BLOCKS_WITHOUT_LINKS, COMMENT_LINES, LITERAL_TEXT):
        text = ignored.sub("", text)
    targets = [
        re.sub(r"\{([\w-]+)\}", lambda m: attributes.get(m[1], m[0]), target)
        for target in pattern.findall(text)
    ]
    return [target for target in targets if "{" not in target]


def find_links(text: str) -> list[str]:
    """List the targets of all links (link:target[text]) in an AsciiDoc text."""
    return _find_targets(LINKS, text)


def find_images(text: str) -> list[str]:
    """List the targets of all images (image:target[], image::target[]) in an AsciiDoc text."""
    return _find_targets(IMAGES, text)


def resolve_link(source: str, link: str, known_files: Collection[str]) -> str | None:
    """Resolve a link the way the viewer does.

    Links are relative to the document that contains them. If that target does
    not exist, a link relative to the project root is accepted as well.

    Args:
        source: Relative path of the document containing the link
        link: Link target as written in the document
        known_files: Existing files, relative to the project root, with '/'

    Returns:
        Target relative to the project root with '/', or None for external
        links and links within the same page
    """
    link = link.strip()
    if link.startswith(("http://", "https://", "ftp://", "mailto:")):
        return None
    link = urllib.parse.unquote(link.split("#", 1)[0])
    if not link:
        return None

    target = os.path.normpath(pathlib.PurePath(source).parent / link)
    target = target.replace(os.path.sep, "/")
    if target not in known_files:
        from_root = os.path.normpath(link).replace(os.path.sep, "/")
        if from_root in known_files:
            return from_root
    return target
