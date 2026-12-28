# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

import json
import os
import pathlib
import re
import time

import pytest
from conftest import make_vault

from vaultnotebook import graphview, notehelper, templates


@pytest.mark.parametrize("template", ["empty", "meeting", "project", "person", "howto"])
def test_templates_convert(template):
    text = templates.get_template(template, "Titel")
    assert "Titel" in notehelper.text_2_html(text)


def test_search_ranks_filename_and_content(tmp_path):
    (tmp_path / "foo.adoc").write_text("== foo\n")
    (tmp_path / "bar.adoc").write_text("foo\n")
    (tmp_path / "baz.adoc").write_text("nothing\n")
    result = notehelper.search_files("foo", ["bar.adoc", "foo.adoc", "baz.adoc"], str(tmp_path))
    assert result.index("foo.adoc") < result.index("bar.adoc")
    assert "baz.adoc" not in result


FILES = {
    "index.asciidoc": "link:sub/a.adoc#sec[A] link:https://x.org/y.adoc[ext]",
    "sub/a.adoc": "link:b.adoc[B] link:sub/c.adoc[root style] link:gone.adoc[x]",
    "sub/b.adoc": "",
    "sub/c.adoc": "",
    "lonely.adoc": "",
}


def test_structure_resolves_links_like_the_viewer(tmp_path):
    make_vault(tmp_path / "v", FILES)
    result = notehelper.analyze_wiki_structure(list(FILES), str(tmp_path / "v"))
    assert result["orphaned"] == ["lonely.adoc"]
    assert [w["target"] for w in result["wanted"]] == ["sub/gone.adoc"]


def test_graph_data(tmp_path):
    make_vault(tmp_path / "v", FILES)
    _, links = graphview._analyze_wiki_links(list(FILES), str(tmp_path / "v"))
    assert {(link["source"], link["target"]) for link in links} == {
        ("index.asciidoc", "sub/a.adoc"),
        ("sub/a.adoc", "sub/b.adoc"),
        ("sub/a.adoc", "sub/c.adoc"),
    }


def test_graph_escapes_file_names(tmp_path):
    name = "</script><b>.adoc"
    html = graphview.generate_graph_html([name], str(tmp_path))
    data = re.search(r"const nodes = (.*);", html).group(1)
    assert "</script>" not in data
    assert json.loads(data)[0]["id"] == name


def test_search_finds_page_name_despite_typo(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub/anschaffungen.adoc").write_text("")
    result = notehelper.search_files("anschafungen", ["sub/anschaffungen.adoc"], str(tmp_path))
    assert "sub/anschaffungen.adoc" in result


# Every text is also rendered, so the tests cannot differ from what AsciiDoc does
LINK_SAMPLES = {
    "plain": ("See link:a.adoc[A] and link:sub/b.adoc[B].", ["a.adoc", "sub/b.adoc"]),
    "anchor": ("link:a.adoc#sec[A]", ["a.adoc#sec"]),
    "escaped name": ("link:my%20page.adoc[A]", ["my%20page.adoc"]),
    "umlaut": ("link:Küche.adoc[Küche]", ["Küche.adoc"]),
    "empty text": ("link:a.adoc[]", ["a.adoc"]),
    "attributes": ('link:a.adoc[A,window="_blank",role="x"]', ["a.adoc"]),
    "list": ("* link:a.adoc[A]\n** link:b.adoc[B]\n", ["a.adoc", "b.adoc"]),
    "table": ("|===\n|link:a.adoc[A] |link:b.adoc[B]\n|===\n", ["a.adoc", "b.adoc"]),
    "bold": ("*link:a.adoc[A]*", ["a.adoc"]),
    "comment line": ("Text\n\n// link:a.adoc[A]\n\nlink:b.adoc[B]", ["b.adoc"]),
    "comment block": ("////\nlink:a.adoc[A]\n////\n\nlink:b.adoc[B]", ["b.adoc"]),
    "code block": ("----\nlink:a.adoc[A]\n----\n\nlink:b.adoc[B]", ["b.adoc"]),
    "literal block": ("....\nlink:a.adoc[A]\n....\n\nlink:b.adoc[B]", ["b.adoc"]),
    "literal text": ("Write `link:a.adoc[A]` for link:b.adoc[B]", ["b.adoc"]),
    "escaped": ("\\link:a.adoc[A] link:b.adoc[B]", ["b.adoc"]),
    "no link": ("The link: see below\n\nlist[0]", []),
    "attribute": (":dir: sub\n\nlink:{dir}/a.adoc[A]", ["sub/a.adoc"]),
    "example block": ("====\nlink:a.adoc[A]\n====\n", ["a.adoc"]),
    "line break in text": ("link:a.adoc[two\nlines]", ["a.adoc"]),
}


@pytest.mark.parametrize("name", LINK_SAMPLES)
def test_find_links_agrees_with_asciidoc(name):
    text, expected = LINK_SAMPLES[name]
    page = notehelper.text_2_html("= Title\n\n" + text if name != "attribute" else text)
    rendered = re.findall(r'<a href="([^"]+)"', page)
    assert rendered == expected
    assert notehelper.find_links(text) == expected


def test_find_images():
    text = "image::a.png[A,width=100]\n\nText image:b.png[] end\n\n// image::c.png[]\n"
    page = notehelper.text_2_html(text)
    assert re.findall(r'<img src="([^"]+)"', page) == ["a.png", "b.png"]
    assert notehelper.find_images(text) == ["a.png", "b.png"]


def set_age(path, seconds):
    os.utime(path, (time.time() - seconds,) * 2)


def test_cache_is_used_and_notices_changes(tmp_path, monkeypatch):
    index = notehelper.SearchIndex()
    page = tmp_path / "a.adoc"
    page.write_text("one")
    set_age(page, 60)
    assert index.get_file_content(page) == "one"
    with monkeypatch.context() as patch:
        patch.setattr(pathlib.Path, "read_text", lambda *a, **k: pytest.fail("not cached"))
        assert index.get_file_content(page) == "one"

    page.write_text("two")
    assert index.get_file_content(page) == "two"
    # Replaced by an older file, for example from a backup
    page.write_text("old")
    set_age(page, 3600)
    assert index.get_file_content(page) == "old"
    page.unlink()
    assert index.get_file_content(page) is None


def test_cache_notices_changes_within_the_same_moment(tmp_path):
    index = notehelper.SearchIndex()
    page = tmp_path / "a.adoc"
    now = time.time()
    for text in ("one", "two", "six"):
        page.write_text(text)
        os.utime(page, (now, now))
        assert index.get_file_content(page) == text


def test_cache_entries_expire(tmp_path):
    index = notehelper.SearchIndex(expiry_seconds=0)
    page = tmp_path / "a.adoc"
    page.write_text("one")
    set_age(page, 60)
    index.get_file_content(page)
    assert index.cache
    index.remove_expired()
    assert not index.cache
