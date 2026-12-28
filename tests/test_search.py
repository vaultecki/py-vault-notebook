# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

import os
import pathlib
import time

import pytest

from vaultnotebook import search, textcache


def test_search_ranks_filename_and_content(tmp_path):
    (tmp_path / "foo.adoc").write_text("== foo\n")
    (tmp_path / "bar.adoc").write_text("foo\n")
    (tmp_path / "baz.adoc").write_text("nothing\n")
    result = search.search_files("foo", ["bar.adoc", "foo.adoc", "baz.adoc"], str(tmp_path))
    assert result.index("foo.adoc") < result.index("bar.adoc")
    assert "baz.adoc" not in result


def test_search_finds_page_name_despite_typo(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub/anschaffungen.adoc").write_text("")
    result = search.search_files("anschafungen", ["sub/anschaffungen.adoc"], str(tmp_path))
    assert "sub/anschaffungen.adoc" in result


def set_age(path, seconds):
    os.utime(path, (time.time() - seconds,) * 2)


def test_cache_is_used_and_notices_changes(tmp_path, monkeypatch):
    index = textcache.TextCache()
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
    index = textcache.TextCache()
    page = tmp_path / "a.adoc"
    now = time.time()
    for text in ("one", "two", "six"):
        page.write_text(text)
        os.utime(page, (now, now))
        assert index.get_file_content(page) == text


def test_cache_entries_expire(tmp_path):
    index = textcache.TextCache(expiry_seconds=0)
    page = tmp_path / "a.adoc"
    page.write_text("one")
    set_age(page, 60)
    index.get_file_content(page)
    assert index.cache
    index.remove_expired()
    assert not index.cache
