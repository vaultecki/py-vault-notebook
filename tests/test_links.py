# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

import re
import urllib.parse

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
    "other schemes": ("link:tel:123[A] link:b.adoc[B]", ["tel:123", "b.adoc"]),
    "image with a link": ('image:a.png["A",link="b.adoc"]', ["b.adoc"]),
    "line break in text": ("link:a.adoc[two\nlines]", ["a.adoc"]),
}


@pytest.mark.parametrize("name", LINK_SAMPLES)
def test_find_links_agrees_with_asciidoc(name):
    text, expected = LINK_SAMPLES[name]
    page = converter.text_2_html("= Title\n\n" + text if name != "attribute" else text)
    rendered = re.findall(r'<a (?:class="image" )?href="([^"]+)"', page)
    assert rendered == expected
    assert links.find_links(text) == expected


def test_find_images():
    text = "image::a.png[A,width=100]\n\nText image:b.png[] end\n\n// image::c.png[]\n"
    page = converter.text_2_html(text)
    assert re.findall(r'<img src="([^"]+)"', page) == ["a.png", "b.png"]
    assert links.find_images(text) == ["a.png", "b.png"]


def test_images_are_relative_to_their_folder():
    text = ":imagesdir: img\n\nimage::a.png[]\n\nimage:https://example.org/b.png[]\n"
    assert links.find_images(text) == ["img/a.png", "https://example.org/b.png"]


@pytest.mark.parametrize(
    "name",
    ["a b.adoc", "_x_/__y__.adoc", "a--b...c.adoc", "100% [#1] {x}.adoc", "Größe's (C).adoc"],
)
def test_quoted_targets_are_understood(name):
    target = links.quote_target(name)
    text = f"See link:{target}[one] and _this_ link:{target}#sec[two]."
    hrefs = re.findall(r'<a href="([^"]+)">(?:one|two)</a>', converter.text_2_html(text))
    assert [urllib.parse.unquote(href) for href in hrefs] == [name, f"{name}#sec"]
    assert [links.resolve_link("x.adoc", link, {name}) for link in links.find_links(text)] == [
        name,
        name,
    ]


def test_links_become_text():
    text = (
        'A link:b.adoc[Bee], link:b.adoc#x[], link:b.adoc["Big, bee",window="_blank"], '
        "link:b.adoc[a\\]b], link:c.adoc[C]\n\n----\nlink:b.adoc[code]\n----\n"
    )
    assert links.remove_links(text, "a.adoc", "b.adoc", {"a.adoc", "b.adoc", "c.adoc"}) == (
        "A Bee, b, Big, bee, a]b, link:c.adoc[C]\n\n----\nlink:b.adoc[code]\n----\n"
    )
