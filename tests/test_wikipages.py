# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

import json
import re

import pytest
from conftest import make_vault

from vaultnotebook import converter, graphview, templates, wikipages


@pytest.mark.parametrize("template", ["empty", "meeting", "project", "person", "howto"])
def test_templates_convert(template):
    text = templates.get_template(template, "Titel")
    assert "Titel" in converter.text_2_html(text)


FILES = {
    "index.asciidoc": "link:sub/a.adoc#sec[A] link:https://x.org/y.adoc[ext]",
    "sub/a.adoc": "link:b.adoc[B] link:sub/c.adoc[root style] link:gone.adoc[x]",
    "sub/b.adoc": "",
    "sub/c.adoc": "",
    "lonely.adoc": "",
}


def test_structure_resolves_links_like_the_viewer(tmp_path):
    make_vault(tmp_path / "v", FILES)
    result = wikipages.analyze_wiki_structure(list(FILES), str(tmp_path / "v"))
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


def test_backlinks(tmp_path):
    files = {
        "index.adoc": "link:sub/a.adoc[A] link:sub/a.adoc#x[again]",
        "sub/a.adoc": "link:a.adoc#top[self]",
        "sub/b & c.adoc": "link:a.adoc[A]",
        "sub/code.adoc": "----\nlink:a.adoc[A]\n----",
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(text)
    names = list(files)
    path = str(tmp_path)
    assert wikipages.find_backlinks("sub/a.adoc", names, path) == ["index.adoc", "sub/b & c.adoc"]
    page = wikipages.generate_backlinks_page("sub/a.adoc", names, path)
    assert '<a href="./sub/b%20%26%20c.adoc">sub/b &amp; c.adoc</a>' in page
    assert "No page links" in wikipages.generate_backlinks_page("index.adoc", names, path)
