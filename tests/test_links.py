# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

import re

import pytest

from vaultnotebook import converter, links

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
    page = converter.text_2_html("= Title\n\n" + text if name != "attribute" else text)
    rendered = re.findall(r'<a href="([^"]+)"', page)
    assert rendered == expected
    assert links.find_links(text) == expected


def test_find_images():
    text = "image::a.png[A,width=100]\n\nText image:b.png[] end\n\n// image::c.png[]\n"
    page = converter.text_2_html(text)
    assert re.findall(r'<img src="([^"]+)"', page) == ["a.png", "b.png"]
    assert links.find_images(text) == ["a.png", "b.png"]
