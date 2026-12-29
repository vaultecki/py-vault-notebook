# Copyright 2026 ecki
# SPDX-License-Identifier: Apache-2.0

# ruff: noqa: UP031 - the texts are full of braces

"""Showing a page must not run programs or read other files."""

import html
import re
import shutil
import sys

import pytest

from vaultnotebook import converter, safeasciidoc

RUN = "touch {folder}/executed"
PYTHON = "__import__('os').system('touch {folder}/executed')"
ATTACKS = {
    "sys": "x {{sys:%s}} y" % RUN,
    "sys2": "x {{sys2:%s}} y" % RUN,
    "sys3": "x {{sys3:%s}} y" % RUN,
    "sys block": "sys::[%s]" % RUN,
    "eval": "x {{eval:%s}} y" % PYTHON,
    "eval3": "x {{eval3:%s}} y" % PYTHON,
    "eval block": "eval::[%s]" % PYTHON,
    "ifeval": "ifeval::[%s]\nx\nendif::[]" % PYTHON,
    "attribute": ":a: {{sys:%s}}\n\n{{a}}" % RUN,
    "set": "{{set:a:{{sys:%s}}}}{{a}}" % RUN,
    "filter": '[filter="%s"]\n----\nx\n----' % RUN,
    "filter paragraph": '[filter="%s"]\nx' % RUN,
    "filter table": '[filter="%s"]\n|===\n|x\n|===' % RUN,
    "language": '[source,"python; %s"]\n----\nx\n----' % RUN,
    "source option": '[source,python,args="; %s"]\n----\nx\n----' % RUN,
    "graphviz": '["graphviz","x.png; %s"]\n----\ndigraph{{a}}\n----' % RUN,
    "template": '= T\n:source-highlighter: "+%s+"\n:footer-style: "+%s+"\n\nx' % (PYTHON, PYTHON),
    "cell": "|===\na|sys::[%s]\n\n{{sys:%s}}\n|===" % (RUN, RUN),
    "data uri": ':data-uri:\n\nimage::x"; %s; "[]' % RUN,
    "include": "include::{folder}/secret.txt[]",
    "include1": "include1::{folder}/secret.txt[]",
    "include lines": 'include::{folder}/secret.txt[lines="1..2"]',
    "include attribute": "{{include:{folder}/secret.txt}}",
    "include cell": "|===\na|include::{folder}/secret.txt[]\n|===",
    "stylesheet": "= T\n:stylesheet: {folder}/secret.txt\n\nx",
    "docinfo": "= T\n:docinfo1:\n:docdir: {folder}\n\nx",
    "theme": "= T\n:themedir: {folder}\n:theme: secret\n\nx",
    "conf": "= T\n:conf-files: {folder}/evil.conf\n\nx",
}


@pytest.mark.parametrize("name", ATTACKS)
def test_nothing_is_executed_or_read(name, tmp_path):
    for file in ("secret.txt", "secret.css", "docinfo.html"):
        (tmp_path / file).write_text("TOP-SECRET")
    (tmp_path / "evil.conf").write_text("[attributes]\nx=TOP-SECRET\n[footer]\nTOP-SECRET\n")
    page = converter.text_2_html(ATTACKS[name].format(folder=tmp_path.as_posix()))
    assert "<body" in page
    assert not (tmp_path / "executed").exists()
    assert "TOP-SECRET" not in page


def body(text):
    page = converter.text_2_html(text)
    return re.sub(r"<[^>]+>", "", page[page.index("<body") :])


def test_harmless_features_still_work():
    assert "1 2 x y" in body("{counter:a} {counter:a} {counter:b:x} {counter:b}")
    text = 'ifeval::[{level} > 2]\nshown\nendif::[]\nifeval::["a" == "b"]\nhidden\nendif::[]'
    assert "shown" in body(":level: 3\n\n" + text)
    assert "hidden" not in body(":level: 3\n\n" + text)


def test_cells_in_asciidoc_format():
    page = converter.text_2_html("|===\na|* one\n* zwö\n|===")
    assert page.count("<li>") == 2
    assert "zwö" in page


@pytest.mark.parametrize("installed", [True, False])
def test_source_code_is_shown(monkeypatch, installed):
    if not installed:
        monkeypatch.setattr(shutil, "which", lambda name: None)
    assert "if a &lt; b:" in body("[source,python]\n----\nif a < b:\n----")


def test_page_starts_with_the_policy():
    page = converter.text_2_html('= T\n:lang: x"><script>1</script>\n\nx')
    nonce = re.search(r"script-src 'nonce-([\w-]+)'", page)[1]
    assert page.index("Content-Security-Policy") < page.index("<html")
    assert page.count(nonce) == 2
    assert nonce not in converter.text_2_html("x")


def test_only_simple_expressions_are_evaluated():
    assert safeasciidoc._evaluate("'a' == 'a' and not 1 > 2") is True
    for expression in ("open('/etc/passwd')", "[].__class__", "9**9**9", "(", "x"):
        assert safeasciidoc._evaluate(expression) is False


def test_error_is_explained_every_time():
    for _ in range(2):
        with pytest.raises(ValueError, match="missing closing delimiter"):
            safeasciidoc.convert("== Page\n\n----\ncode\n")


@pytest.mark.parametrize("fence", ["----", "....", "++++", "====", "|===", ""])
def test_blocked_filters_leave_the_page_intact(fence):
    """The text is shown as it is, and the rest of the page is not affected."""
    cell = "|" if fence == "|===" else ""
    text = f"{cell}a < b && </div></pre></table><h1>x</h1> <!--"
    block = f"{fence}\n{text}\n{fence}" if fence else text
    page = converter.text_2_html(f'[filter="x"]\n{block}\n\nThe *end*')
    page = page[page.index("<body") :]
    for tag in ("div", "pre", "table", "p"):
        assert len(re.findall(rf"<{tag}\b", page)) == page.count(f"</{tag}>")
    assert "<h1>x" not in page
    assert "<!--" not in page
    assert html.unescape(re.sub(r"<[^>]+>", "", page)).count(text.removeprefix("|")) == 1
    assert "<p>The <strong>end</strong></p>" in page


def test_programs_do_not_see_the_environment(monkeypatch):
    monkeypatch.setenv("SECRET_TOKEN", "x")
    code = "import os; print(sorted(os.environ))"
    output = safeasciidoc._run([sys.executable, "-c", code], "")
    assert "PATH" in output
    assert "SECRET_TOKEN" not in output


def test_windows_paths_in_attributes():
    assert r"C:\Users\x" in body('[quote,"C:\\Users\\x"]\nText')
    # Not valid in any way, but it must not make the page unusable
    assert "Text" in body('[quote,"C:\\Users \\" x"]\nText')


# Only the last one cannot be read in any way
@pytest.mark.parametrize("text", [" ", ",", 'quote,"C:\\Users\0"'])
def test_attributes_that_cannot_be_read_leave_nothing_behind(text):
    attributes = {"style": "quote"}
    safeasciidoc._asciidoc.parse_attributes(text, attributes)
    assert attributes == {"style": "quote", "0": text}


def test_empty_brackets_do_not_break_a_page():
    page = converter.text_2_html("[,]\nText link:a.adoc[ ] image:b.png[ ] link:c.adoc[,] *end*")
    assert '<a href="a.adoc">' in page
    assert '<img src="b.png"' in page
    assert "<strong>end</strong>" in page


def test_language_is_not_used_as_a_path(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: name)
    monkeypatch.setattr(safeasciidoc, "_run", lambda *a: pytest.fail("started a program"))
    page = safeasciidoc._highlight("a < b", {"language": "../../etc/passwd"})
    assert page == "<pre><tt>a &lt; b</tt></pre>"


def test_failed_conversion_of_a_cell_shows_its_text(monkeypatch):
    monkeypatch.setattr(safeasciidoc, "_run", lambda *a: None)
    page = converter.text_2_html("|===\na|*x* <script>1</script>\n|===")
    assert "*x* &lt;script&gt;1&lt;/script&gt;" in page


def test_broken_request_for_a_cell_is_an_error():
    command = [sys.executable, "-m", "vaultnotebook.safeasciidoc"]
    assert safeasciidoc._run(command, "{broken") is None
    request = '{"text": "*x*", "attributes": {}}'
    assert "<strong>x</strong>" in safeasciidoc._run(command, request)
