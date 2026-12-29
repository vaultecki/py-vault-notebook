# Copyright 2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""AsciiDoc without the features that run programs or read other files.

asciidoc-py was made for trusted documents: a text can run shell commands (sys, filter),
Python code (eval, ifeval) and include any file. Notes may come from other people, for
example through a shared repository, so showing them must not do any of that.

The option --safe of asciidoc-py is no solution. It does not cover filters and includes,
and its own HTML template does not work with it. The functions behind these features are
replaced instead, for the whole process.
"""

import ast
import contextlib
import html
import io
import json
import logging
import os
import pathlib
import re
import shutil
import subprocess
import sys
from typing import Any, TextIO

import asciidoc as _package
from asciidoc import asciidoc as _asciidoc

logger = logging.getLogger(__name__)

RESOURCES = pathlib.Path(_asciidoc.CONF_DIR).resolve()
FILTER_TIMEOUT_SECONDS = 10
# Attributes a table cell in AsciiDoc format takes over from the document
CELL_ATTRIBUTES = ("blockname", "icons", "iconsdir", "imagesdir", "lang")
# What the programs below may know about the environment, nothing else. It can contain
# passwords, for example
ENVIRONMENT = (
    *("HOME", "LANG", "LC_ALL", "LC_CTYPE", "LD_LIBRARY_PATH", "PATH", "TMPDIR"),
    *("SYSTEMROOT", "TEMP", "TMP", "USERPROFILE"),  # Windows
)


def _evaluate(expression: str) -> Any:  # noqa: ANN401 - like eval()
    """Replace eval(): only comparisons of texts and numbers, False for anything else."""

    def value(node: ast.expr) -> Any:  # noqa: ANN401
        match node:
            case ast.Constant():
                return node.value
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                return not value(operand)
            case ast.BoolOp(op=ast.And(), values=values):
                return all(value(v) for v in values)
            case ast.BoolOp(op=ast.Or(), values=values):
                return any(value(v) for v in values)
            case ast.Compare(left=left, ops=[operator], comparators=[right]):
                a, b = value(left), value(right)
                match operator:
                    case ast.Eq():
                        return a == b
                    case ast.NotEq():
                        return a != b
                    case ast.Lt():
                        return a < b
                    case ast.LtE():
                        return a <= b
                    case ast.Gt():
                        return a > b
                    case ast.GtE():
                        return a >= b
        raise ValueError("not allowed")

    # The two expressions with which asciidoc-py increases a counter
    if number := re.fullmatch(r"(\d{1,18})\+1", expression):
        return int(number[1]) + 1
    if letter := re.fullmatch(r'chr\(ord\("([^"\\])"\)\+1\)', expression):
        return chr(ord(letter[1]) + 1)
    try:
        return value(ast.parse(expression.strip(), mode="eval").body)
    except (SyntaxError, TypeError, ValueError, RecursionError, MemoryError):
        logger.warning("Blocked an expression in a page")
        return False


def _is_own_file(file_name: str) -> bool:
    """Return True only for files of asciidoc-py and the user's settings for it."""
    path = pathlib.Path(file_name).resolve()
    if path.is_relative_to(RESOURCES):
        return True
    return bool(_asciidoc.USER_DIR) and path.is_relative_to(
        pathlib.Path(_asciidoc.USER_DIR).resolve()
    )


def _open(file_name: str, mode: str = "r", **kwargs: object) -> TextIO:
    """Replace open(): a page cannot include other files, and nothing is written."""
    if mode == "r" and _is_own_file(file_name):
        return pathlib.Path(file_name).open(encoding="utf-8")
    logger.warning("Blocked a file access of a page")
    return io.StringIO("_Including files is not supported._\n")


def _filter_lines(command: str, lines: list[str], attrs: dict[str, Any] | None = None) -> list[str]:
    """Replace filter_lines(): never use the command, it can come from the page.

    Two filters are important enough to offer them without a shell: highlighting source
    code, and table cells in AsciiDoc format.
    """
    attrs = attrs or {}
    if not command or not command.strip():
        return lines
    text = "\n".join(lines)
    if command.startswith("source-highlight ") or attrs.get("style") == "source":
        return _highlight(text, attrs).split("\n")
    if "{asciidoc-module}" in command:
        return _convert_cell(text).split("\n")
    if command.strip() == "unwraplatex.py":
        return re.sub(r"(?s)\A(?:\\\[\s*)?(.*?)(?:\\\])?\Z", r"\1", text.rstrip()).split("\n")
    logger.warning("Blocked a filter in a page")
    # Most blocks are escaped already, so replacing & as well would show "&lt;" to the user
    return [line.replace("<", "&lt;") for line in lines]


def _run(command: list[str], text: str) -> str | None:
    """Run a program without a shell. Returns None if it fails."""
    environment = {name: os.environ[name] for name in ENVIRONMENT if name in os.environ}
    environment["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p)
    try:
        result = subprocess.run(  # noqa: S603 - fixed programs, no shell
            command,
            input=text.encode(),
            capture_output=True,
            timeout=FILTER_TIMEOUT_SECONDS,
            env=environment,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.warning(f"{command[0]} failed: {e}")
        return None
    return result.stdout.decode("utf-8", "replace") if result.returncode == 0 else None


def _highlight(text: str, attrs: dict[str, Any]) -> str:
    """Highlight source code if the program source-highlight is installed."""
    program = shutil.which("source-highlight")
    language = str(attrs.get("language") or "")
    if program and re.fullmatch(r"[A-Za-z0-9_+#]+", language):
        command = [program, "--gen-version", "-f", "xhtml", "-s", language]
        if attrs.get("src_numbered"):
            command.append("--line-number= ")
        output = _run(command, text)
        if output and output.strip():
            return output.rstrip()
    return f"<pre><tt>{html.escape(text, quote=False)}</tt></pre>"


def _convert_cell(text: str) -> str:
    """Convert a table cell in its own process, asciidoc-py cannot run inside itself."""
    values = _asciidoc.document.attributes
    attributes = {name: values.get(name) for name in CELL_ATTRIBUTES if values.get(name)}
    request = json.dumps({"text": text, "attributes": attributes})
    output = _run([sys.executable, "-m", "vaultnotebook.safeasciidoc"], request)
    return html.escape(text) if output is None else output.rstrip()


def _install() -> None:
    """Replace the dangerous functions of asciidoc-py."""
    original_system = _asciidoc.system
    original_parse_attributes = _asciidoc.parse_attributes
    # Better no pages than unprotected ones, if a new version is built differently
    for name in ("filter_lines", "parse_attributes", "subprocess"):
        if not hasattr(_asciidoc, name):
            raise RuntimeError(f"Unknown version of asciidoc-py: {name} is missing")

    def system(name: str, args: str, is_macro: bool = False, attrs: object = None) -> object:
        if name.startswith("sys"):
            logger.warning("Blocked a command in a page")
            return None
        return original_system(name, args, is_macro, attrs)

    def parse_attributes(attrs: str, output_dict: dict[str, Any]) -> None:
        """Fix an error of asciidoc-py: some texts in [...] made a page unusable."""
        try:
            original_parse_attributes(attrs, output_dict)
        except (AssertionError, TypeError):
            # There is nothing but spaces or commas, or a Windows path: it reads the texts
            # like Python code, in which \U starts a special character
            with contextlib.suppress(AssertionError, TypeError):
                original_parse_attributes(attrs.replace("\\", "\\\\"), output_dict)
            output_dict["0"] = attrs

    _asciidoc.eval = _evaluate
    _asciidoc.parse_attributes = parse_attributes
    _asciidoc.system = system
    _asciidoc.filter_lines = _filter_lines
    _asciidoc.open = _open
    # Nothing is left that needs it
    _asciidoc.subprocess = None


_install()


def convert(
    text: str, attributes: dict[str, str] | None = None, fragment: bool = False
) -> tuple[str, dict[str, Any]]:
    """Convert AsciiDoc to HTML.

    Args:
        text: AsciiDoc formatted text
        attributes: Attributes for the document
        fragment: Only the content, without head and footer

    Returns:
        HTML and the attributes of the document
    """
    output = io.StringIO()
    api = _package.AsciiDocAPI()
    # data-uri would need commands, conf-files loads other files. Pages cannot set them
    api.attributes = {**(attributes or {}), "data-uri": None, "conf-files": ""}
    if fragment:
        api.options("--no-header-footer")
    # Otherwise it leaves out an error that is the same as the last one
    _asciidoc.message.prev_msg = ""
    try:
        api.execute(io.StringIO(text), output, backend="html5")
    except IndexError as e:
        # The API looks for the message of the error in the wrong place
        messages = _asciidoc.message.messages
        if not messages:
            raise
        raise ValueError(messages[-1].replace("<stdin>: ", "")) from e
    return output.getvalue(), dict(_asciidoc.document.attributes)


if __name__ == "__main__":
    # Used by _convert_cell
    data = json.loads(sys.stdin.buffer.read())
    sys.stdout.buffer.write(convert(data["text"], data["attributes"], fragment=True)[0].encode())
