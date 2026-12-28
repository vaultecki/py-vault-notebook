# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

import json
import re

import pytest

from vaultnotebook import graphview
from vaultnotebook import main
from vaultnotebook import notehelper
from conftest import make_vault


@pytest.mark.parametrize("template", ["empty", "meeting", "project", "person", "howto"])
def test_templates_convert(template):
    text = main.Notebook._get_template_content(None, template, "Titel")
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
    assert {(l["source"], l["target"]) for l in links} == {
        ("index.asciidoc", "sub/a.adoc"), ("sub/a.adoc", "sub/b.adoc"), ("sub/a.adoc", "sub/c.adoc")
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
