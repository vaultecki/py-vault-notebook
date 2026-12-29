# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Conversion of AsciiDoc to HTML that is safe to show."""

import datetime
import functools
import logging
import re
import secrets
import threading
from typing import Any

from vaultnotebook import safeasciidoc

logger = logging.getLogger(__name__)

# Pages can contain HTML. Only scripts with the nonce run, which is different every time,
# so a page cannot bring its own.
POLICY = (
    "default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline' file:; "
    "img-src file: data: https: http:; media-src file: https: http:; font-src file: data:; "
    "base-uri 'none'; form-action 'none'"
)

# In a PDF nobody can scroll to the side
PRINT_STYLE = (
    "@media print { td, th, pre { overflow-wrap: anywhere !important; } "
    "img { max-width: 100% !important; object-fit: contain; } }"
)

# asciidoc-py keeps its state in global variables
_lock = threading.Lock()


@functools.lru_cache(maxsize=16)
def _convert(text: str, _today: datetime.date) -> tuple[str, dict[str, Any]]:
    """Convert a page, or return the last result. Pages can contain the current date."""
    return safeasciidoc.convert(text)


def text_2_html(text_in: str) -> str:
    """Convert AsciiDoc text to HTML.

    Nothing in the text is executed, neither while converting nor while showing it.
    This can take a second for a long page. It can be called from every thread.

    Args:
        text_in: AsciiDoc formatted text

    Returns:
        HTML formatted text

    Raises:
        Exception: If AsciiDoc conversion fails
    """
    try:
        with _lock:
            page, attributes = _convert(text_in, datetime.date.today())
    except Exception as e:
        logger.error(f"AsciiDoc conversion error: {e}")
        raise

    # asciidoc-py adds these scripts itself, but without the nonce
    scripts = safeasciidoc.RESOURCES / "javascripts"
    script = (scripts / "asciidoc.js").read_text(encoding="utf-8")
    has_toc = attributes.get("toc") is not None or attributes.get("toc2") is not None
    levels = str(attributes.get("toclevels") or "")
    script += f"\nasciidoc.install({levels if has_toc and re.fullmatch('[0-9]', levels) else ''});"
    if attributes.get("asciimath") is not None:
        script += "\n" + (scripts / "ASCIIMathML.js").read_text(encoding="utf-8")

    # The policy has to come before everything that the page can influence
    nonce = secrets.token_urlsafe(16)
    policy = POLICY.format(nonce=nonce)
    return (
        f'<!DOCTYPE html>\n<meta http-equiv="Content-Security-Policy" content="{policy}">\n'
        f"<style>{PRINT_STYLE}</style>\n"
        f'<script nonce="{nonce}">\n{script}\n</script>\n' + page.removeprefix("<!DOCTYPE html>\n")
    )
