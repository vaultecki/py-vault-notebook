# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Generated pages: maintenance page and folder overview."""

import html
import logging
import os
import pathlib
import urllib.parse
from typing import Any

from vaultnotebook.links import find_images, find_links, resolve_link
from vaultnotebook.textcache import text_cache

logger = logging.getLogger(__name__)


def analyze_wiki_structure(files: list[str], project_path: str) -> dict[str, Any]:
    """Analyze wiki structure to find orphaned files and wanted files.

    Args:
        files: List of file paths in the project
        project_path: Base path of the project

    Returns:
        Dictionary with 'orphaned' and 'wanted' file lists
    """
    logger.info("Analyzing wiki structure...")

    # Filter for AsciiDoc files to scan for links
    adoc_files = [f for f in files if f.endswith((".adoc", ".asciidoc"))]

    # All files that could be referenced
    all_files = {f.replace(os.path.sep, "/") for f in files}

    # Track all links found
    all_links: dict[str, list[str]] = {}  # target -> [source files]

    # Analyze each AsciiDoc file for links
    for file in adoc_files:
        file_path = pathlib.Path(project_path) / file

        try:
            content = text_cache.get_file_content(file_path)
            if not content:
                continue

            for link in find_links(content) + find_images(content):
                target_path = resolve_link(file, link, all_files)
                if target_path is None:
                    continue

                # Add to tracking
                if target_path not in all_links:
                    all_links[target_path] = []
                all_links[target_path].append(file)

        except Exception as e:
            logger.error(f"Error analyzing file {file}: {e}")
            continue

    # Find orphaned files (files with no incoming links)
    orphaned = []
    for file in files:
        # Normalize file path
        normalized_file = file.replace(os.path.sep, "/")

        # Skip index files
        if file.endswith(("index.adoc", "index.asciidoc")):
            continue

        # Skip .gitignore and other git files
        if file.startswith(".git"):
            continue

        # Check if file has any incoming links
        if normalized_file not in all_links:
            orphaned.append(file)

    # Find wanted files (links to non-existent files)
    wanted: list[dict[str, Any]] = []
    for target_path, source_files in all_links.items():
        # Check if target exists
        if not (pathlib.Path(project_path) / target_path).exists():
            wanted.append({"target": target_path, "sources": source_files})

    # Categorize orphaned files by type
    orphaned_by_type: dict[str, list[str]] = {
        "documents": [],
        "images": [],
        "pdfs": [],
        "other": [],
    }

    for file in orphaned:
        ext = pathlib.PurePath(file).suffix.lower()
        if ext in [".adoc", ".asciidoc", ".txt", ".md"]:
            orphaned_by_type["documents"].append(file)
        elif ext in [".png", ".jpg", ".jpeg", ".gif", ".bmp", ".svg"]:
            orphaned_by_type["images"].append(file)
        elif ext in [".pdf"]:
            orphaned_by_type["pdfs"].append(file)
        else:
            orphaned_by_type["other"].append(file)

    # Sort results
    for category in orphaned_by_type.values():
        category.sort()
    wanted.sort(key=lambda x: x["target"])

    logger.info(f"Found {len(orphaned)} orphaned files and {len(wanted)} wanted files")

    return {"orphaned": orphaned, "orphaned_by_type": orphaned_by_type, "wanted": wanted}


def find_backlinks(page: str, files: list[str], project_path: str) -> list[str]:
    """List the pages that link to a page.

    Args:
        page: Path of the page, relative to the project root, with '/'
        files: List of file paths in the project
        project_path: Base path of the project

    Returns:
        Sorted paths, without the page itself
    """
    known_files = {*files, page}
    result = []
    for file in files:
        if file == page or not file.lower().endswith((".adoc", ".asciidoc")):
            continue
        text = text_cache.get_file_content(pathlib.Path(project_path) / file) or ""
        if any(resolve_link(file, link, known_files) == page for link in find_links(text)):
            result.append(file)
    return sorted(result, key=str.lower)


def generate_backlinks_page(page: str, files: list[str], project_path: str) -> str:
    """Generate a list of the pages that link to a page.

    Args:
        page: Path of the page, relative to the project root, with '/'
        files: List of file paths in the project
        project_path: Base path of the project

    Returns:
        AsciiDoc formatted page with links relative to the project
    """

    def link(file: str) -> str:
        return f'<a href="./{urllib.parse.quote(file)}">{html.escape(file)}</a>'

    # Plain HTML, since link: does not support every file name
    result = f"== Pages that link here\n\n++++\n<p>Links to {link(page)}:</p>\n"
    backlinks = find_backlinks(page, files, project_path)
    if backlinks:
        items = "".join(f"<li>{link(file)}</li>\n" for file in backlinks)
        result += f"<ul>\n{items}</ul>\n"
    else:
        result += "<p><em>No page links to this page.</em></p>\n"
    return result + "++++\n"


def generate_folder_page(folder: str, files: list[str]) -> str:
    """Generate an overview of a folder that has no index page.

    Args:
        folder: Folder relative to the project root, with '/'
        files: List of file paths in the project

    Returns:
        AsciiDoc formatted page with links relative to the folder
    """
    prefix = folder.rstrip("/") + "/"
    subfolders, documents = set(), []
    for file in files:
        if not file.startswith(prefix):
            continue
        name, _, rest = file[len(prefix) :].partition("/")
        if rest:
            subfolders.add(name + "/")
        else:
            documents.append(name)

    result = f"== {folder.rstrip('/').rsplit('/', 1)[-1]}\n\n"
    for title, names in (("Folders", subfolders), ("Files", documents)):
        if not names:
            continue
        result += f"=== {title}\n\n"
        # Plain HTML, since link: does not support every file name
        result += "++++\n<ul>\n"
        for name in sorted(names, key=str.lower):
            href = urllib.parse.quote(name)
            result += f'<li><a href="./{href}">{html.escape(name)}</a></li>\n'
        result += "</ul>\n++++\n\n"
    if not subfolders and not documents:
        result += "_No files in this folder._\n"
    return result


def generate_special_page(files: list[str], project_path: str) -> str:
    """Generate a special maintenance page with orphaned and wanted files.

    Args:
        files: List of file paths in the project
        project_path: Base path of the project

    Returns:
        AsciiDoc formatted special page
    """
    analysis = analyze_wiki_structure(files, project_path)

    result = "= Wiki maintenance\n\n"
    result += "This page helps to maintain the wiki.\n\n"

    # Orphaned files section
    result += "== Orphaned files\n\n"
    result += f"Files without incoming links: *{len(analysis['orphaned'])}*\n\n"

    orphaned_by_type = analysis["orphaned_by_type"]

    # Documents
    if orphaned_by_type["documents"]:
        result += "=== Documents\n\n"
        result += f"Orphaned documents: *{len(orphaned_by_type['documents'])}*\n\n"
        for page in orphaned_by_type["documents"]:
            result += f"* link:{page}[{page}]\n"
        result += "\n"

    # Images
    if orphaned_by_type["images"]:
        result += "=== Images\n\n"
        result += f"Orphaned images: *{len(orphaned_by_type['images'])}*\n\n"
        for img in orphaned_by_type["images"]:
            result += f"* link:{img}[{img}]\n"
        result += "\n"

    # PDFs
    if orphaned_by_type["pdfs"]:
        result += "=== PDF files\n\n"
        result += f"Orphaned PDFs: *{len(orphaned_by_type['pdfs'])}*\n\n"
        for pdf in orphaned_by_type["pdfs"]:
            result += f"* link:{pdf}[{pdf}]\n"
        result += "\n"

    # Other files
    if orphaned_by_type["other"]:
        result += "=== Other files\n\n"
        result += f"Other orphaned files: *{len(orphaned_by_type['other'])}*\n\n"
        for other in orphaned_by_type["other"]:
            result += f"* link:{other}[{other}]\n"
        result += "\n"

    if not analysis["orphaned"]:
        result += "_No orphaned files found._\n\n"

    # Wanted files section
    result += "== Wanted files\n\n"
    result += f"Links to missing files: *{len(analysis['wanted'])}*\n\n"

    if analysis["wanted"]:
        result += "These files are linked but do not exist:\n\n"
        for item in analysis["wanted"]:
            result += f"=== {item['target']}\n\n"
            result += "Linked from:\n\n"
            for source in item["sources"]:
                result += f"* link:{source}[{source}]\n"
            result += "\n"
    else:
        result += "_All linked files exist._\n"

    result += "\n"

    # Statistics
    result += "== Statistics\n\n"

    all_file_count = len(files)
    adoc_files = [f for f in files if f.endswith((".adoc", ".asciidoc"))]
    image_files = [
        f for f in files if f.endswith((".png", ".jpg", ".jpeg", ".gif", ".bmp", ".svg"))
    ]
    pdf_files = [f for f in files if f.endswith(".pdf")]

    result += f"* Total files: *{all_file_count}*\n"
    result += f"* Documents (.adoc): *{len(adoc_files)}*\n"
    result += f"* Images: *{len(image_files)}*\n"
    result += f"* PDF files: *{len(pdf_files)}*\n"
    result += (
        f"* Other files: *{all_file_count - len(adoc_files) - len(image_files) - len(pdf_files)}*\n"
    )
    result += "\n"
    result += f"* Orphaned files: *{len(analysis['orphaned'])}*\n"
    result += f"  ** Documents: *{len(orphaned_by_type['documents'])}*\n"
    result += f"  ** Images: *{len(orphaned_by_type['images'])}*\n"
    result += f"  ** PDFs: *{len(orphaned_by_type['pdfs'])}*\n"
    result += f"  ** Other: *{len(orphaned_by_type['other'])}*\n"
    result += "\n"
    result += f"* Wanted files: *{len(analysis['wanted'])}*\n"
    result += f"* Files with incoming links: *{all_file_count - len(analysis['orphaned'])}*\n"

    return result
