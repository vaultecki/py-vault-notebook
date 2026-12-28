# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Weighted full-text search."""

import difflib
import logging
import pathlib
import re

from vaultnotebook.textcache import text_cache

logger = logging.getLogger(__name__)

MAX_FILE_KB = 300
FILE_MATCH_WEIGHT = 1.5
MIN_NAME_SIMILARITY = 0.85


def search_files(
    search_text: str,
    files: list[str],
    project_path: str,
    max_results: int = 50,
) -> str:
    """Weighted full-text search: matches in names and headings count more.

    Args:
        search_text: Text to search for
        files: List of file paths to search in
        project_path: Base path of the project
        max_results: Maximum number of results to return

    Returns:
        AsciiDoc formatted search results
    """
    logger.info(f"Searching for: {search_text}")
    search_l = search_text.lower()
    results: list[tuple[str, float]] = []

    # Clean expired cache entries
    text_cache.remove_expired()

    for file in files:
        file_path = pathlib.Path(project_path) / file

        # Skip large/binary files - only check filename
        if not file.endswith((".adoc", ".asciidoc", ".txt", ".md")):
            score = _compute_filename_score(search_l, file)
            if score > 0:
                results.append((file, score))
            continue

        try:
            # Check file size
            if file_path.stat().st_size > MAX_FILE_KB * 1024:
                logger.debug(f"Skipping large file: {file}")
                score = _compute_filename_score(search_l, file)
                if score > 0:
                    results.append((file, score))
                continue

            # Get content from cache
            text = text_cache.get_file_content(file_path)
            if text is None:
                continue

            score = compute_relevance_score(search_l, file, text)

            if score > 0:
                results.append((file, score))

        except Exception as e:
            logger.error(f"Error searching {file}: {e}")

    # Sort by descending score
    results.sort(key=lambda x: x[1], reverse=True)

    # Limit results
    results = results[:max_results]

    # Create result page
    return _format_search_results(search_text, results)


def _compute_filename_score(search: str, filename: str) -> float:
    """Compute relevance score based only on filename.

    Args:
        search: Search term (lowercase)
        filename: Filename to check

    Returns:
        Relevance score
    """
    fname = filename.lower()
    score = 0.0

    # Exact substring match
    if search in fname:
        score += 3.0 * FILE_MATCH_WEIGHT

    # Similarity-based match, finds the page despite typos
    stem = pathlib.PurePath(fname).stem
    sim = difflib.SequenceMatcher(None, stem, search).ratio()
    if sim > MIN_NAME_SIMILARITY:
        score += sim * 2.0 * FILE_MATCH_WEIGHT

    return score


def compute_relevance_score(search: str, filename: str, text: str) -> float:
    """Compute relevance score for a file based on search term.

    Args:
        search: Search term (lowercase)
        filename: Filename
        text: File content

    Returns:
        Relevance score (higher is better)
    """
    score = 0.0

    # -------------------------------
    # 1) Filename matches
    # -------------------------------
    score += _compute_filename_score(search, filename)

    # -------------------------------
    # 2) Headings (AsciiDoc)
    # -------------------------------
    headings = re.findall(r"(?m)^(={1,6})\s+(.+)$", text)
    for level, title in headings:
        title_l = title.lower()
        if search in title_l:
            # Higher level headings (fewer =) are more important
            score += 4.0 + (1.0 / len(level))

    # -------------------------------
    # 3) Emphasis or bold *text* or _text_
    # -------------------------------
    for emp in re.findall(r"[*_](.+?)[*_]", text):
        if search in emp.lower():
            score += 2.5

    # -------------------------------
    # 4) Link texts link:target[TEXT]
    # -------------------------------
    for link_text in re.findall(r"link:[^\[]+\[([^\]]+)\]", text):
        if search in link_text.lower():
            score += 2.0

    # -------------------------------
    # 5) Word-boundary matches (whole word)
    # -------------------------------
    if re.search(rf"\b{re.escape(search)}\b", text.lower()):
        score += 2.0

    # -------------------------------
    # 6) Keyword frequency (TF-like)
    # -------------------------------
    freq = text.lower().count(search)
    if freq > 0:
        # Cap at 5 to prevent single-word spam
        score += 1.0 * min(freq, 5)

    return score


def _format_search_results(search_text: str, results: list[tuple[str, float]]) -> str:
    """Format search results as AsciiDoc.

    Args:
        search_text: Original search query
        results: List of (filename, score) tuples

    Returns:
        AsciiDoc formatted results
    """
    result_text = f'== Results for "{search_text}"\n\n'

    if not results:
        return result_text + "_No results found._\n"

    result_text += f"=== Found {len(results)} results (ranked by relevance)\n\n"

    for fname, score in results:
        result_text += f"* link:{fname}[{fname}] — score {score:.2f}\n"

    return result_text
