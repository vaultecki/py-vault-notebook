# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Conversion of AsciiDoc to HTML."""

import io
import logging

import asciidoc

logger = logging.getLogger(__name__)


def text_2_html(text_in: str) -> str:
    """Convert AsciiDoc text to HTML.

    Args:
        text_in: AsciiDoc formatted text

    Returns:
        HTML formatted text

    Raises:
        Exception: If AsciiDoc conversion fails
    """
    try:
        text_out = io.StringIO()
        asciidoc_api = asciidoc.AsciiDocAPI()
        asciidoc_api.execute(io.StringIO(text_in), text_out, backend="html5")
        return text_out.getvalue()
    except Exception as e:
        logger.error(f"AsciiDoc conversion error: {e}")
        raise
