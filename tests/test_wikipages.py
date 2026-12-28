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
