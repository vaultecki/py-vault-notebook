# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Finding and resolving links in AsciiDoc texts."""

import dataclasses
import os
import pathlib
import re
import urllib.parse
from collections.abc import Collection, Mapping

# Parts of a document in which AsciiDoc does not look for links
BLOCKS_WITHOUT_LINKS = re.compile(
    r"^(/{4,}|-{4,}|\.{4,}|\+{4,})[ \t]*\n.*?(?:^\1[ \t]*$|\Z)", re.MULTILINE | re.DOTALL
)
COMMENT_LINES = re.compile(r"^//(?!/).*$", re.MULTILINE)
LITERAL_TEXT = re.compile(r"(?<!\w)`[^`\n]+`(?!\w)")
ATTRIBUTES = re.compile(r"^:([\w-]+):[ \t]+(.+?)[ \t]*$", re.MULTILINE)
LINKS = re.compile(r"(?<![\\\w-])link:([^\s\[]+)\[")
IMAGES = re.compile(r"(?<![\\\w-])image::?([^\s\[:][^\s\[]*)\[")


# An image can be a link as well: image::plan.png[link="garden.adoc"]
IMAGE_LINKS = re.compile(
    r'(?<![\\\w-])image::?[^\s\[:][^\s\[]*\[[^\]]*?\blink="([^"\n]+)"',
)
# The text of a link, after its target
LINK_TEXT = re.compile(r"\[(.*?)(?<!\\)\]", re.DOTALL)
# At least two letters, so that a drive (C:) is none
SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]+:")


@dataclasses.dataclass(frozen=True)
class Link:
    """A link or an image in a text."""

    pattern: re.Pattern[str]
    # Position of the target in the text
    start: int
    end: int
    # With the values of attributes
    target: str
    # Images are relative to this folder, which is relative to the page
    folder: str = ""

    @property
    def path(self) -> str:
        """Target relative to the page."""
        if not self.folder or SCHEME.match(self.target):
            return self.target
        return f"{self.folder.rstrip('/')}/{self.target}"


def _blank(match: re.Match[str]) -> str:
    """Replace a text by spaces, so that the positions of everything else stay the same."""
    return re.sub(r"[^\n]", " ", match[0])


def _find(text: str) -> list[Link]:
    """Find all links and images, without comments, code and unknown attributes."""
    attributes = dict(ATTRIBUTES.findall(text))
    for ignored in (BLOCKS_WITHOUT_LINKS, COMMENT_LINES, LITERAL_TEXT):
        text = ignored.sub(_blank, text)
    result = []
    for pattern in (LINKS, IMAGES, IMAGE_LINKS):
        for match in pattern.finditer(text):
            target = re.sub(r"\{([\w-]+)\}", lambda m: attributes.get(m[1], m[0]), match[1])
            if "{" not in target:
                folder = attributes.get("imagesdir", "") if pattern is IMAGES else ""
                result.append(Link(pattern, match.start(1), match.end(1), target, folder))
    return sorted(result, key=lambda link: link.start)


def find_links(text: str) -> list[str]:
    """List the targets of all links (link:target[text]) in an AsciiDoc text."""
    return [link.path for link in _find(text) if link.pattern is not IMAGES]


def find_images(text: str) -> list[str]:
    """List the targets of all images (image:target[], image::target[]) in an AsciiDoc text."""
    return [link.path for link in _find(text) if link.pattern is IMAGES]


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
    if SCHEME.match(link):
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


def quote_target(path: str) -> str:
    """Write a path so that AsciiDoc and the viewer understand it as the target of a link.

    Letters stay readable. A few characters have a meaning in AsciiDoc or in a URL.
    """
    path = re.sub(r"[^\w./-]", lambda m: urllib.parse.quote(m[0], safe=""), path)
    # _italic_, but not snake_case
    path = re.sub(r"(?<![^\W_])_|_(?![^\W_])", "%5F", path)
    return path.replace("--", "-%2D").replace("...", "..%2E")


def update_links(
    text: str,
    source: str,
    known_files: Collection[str],
    renamed: Mapping[str, str],
) -> str:
    """Adapt the links of a page after files were renamed or moved.

    Only links that would lead somewhere else are changed.

    Args:
        text: AsciiDoc
        source: Path of the page before the change. It may be one of the renamed files
        known_files: All files before the change, relative to the project root, with '/'
        renamed: Old and new paths

    Returns:
        New text
    """
    new_source = renamed.get(source, source)
    new_files = {renamed.get(file, file) for file in known_files}
    for link in reversed(_find(text)):
        old_target = resolve_link(source, link.path, known_files)
        if old_target is None:
            continue
        target = renamed.get(old_target, old_target)
        if resolve_link(new_source, link.path, new_files) == target:
            continue
        folder = os.path.normpath(pathlib.PurePath(new_source).parent / link.folder)
        path = os.path.relpath(target, folder).replace(os.path.sep, "/")
        _, separator, anchor = link.target.partition("#")
        text = text[: link.start] + quote_target(path) + separator + anchor + text[link.end :]
    return text


def remove_links(text: str, source: str, target: str, known_files: Collection[str]) -> str:
    """Replace all links to a file by their text. Images with a link are not changed.

    Args:
        text: AsciiDoc
        source: Path of the page
        target: File the links lead to, relative to the project root, with '/'
        known_files: All files, relative to the project root, with '/'

    Returns:
        New text
    """
    for link in reversed(_find(text)):
        label = LINK_TEXT.match(text, link.end)
        if (
            link.pattern is not LINKS
            or not label
            or resolve_link(source, link.path, known_files) != target
        ):
            continue
        # link:garden.adoc[Garden,window="_blank"]
        words = re.sub(r",\s*\w+=.*\Z", "", label[1], flags=re.DOTALL).strip()
        if len(words) > 1 and words[0] == words[-1] == '"':
            words = words[1:-1]
        words = words.replace("\\]", "]") or pathlib.PurePath(target).stem
        text = text[: link.start - len("link:")] + words + text[label.end() :]
    return text
