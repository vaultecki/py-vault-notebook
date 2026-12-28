# Copyright 2026 ecki
# SPDX-License-Identifier: Apache-2.0

import os

import pytest

from vaultnotebook import safewrite

posix_only = pytest.mark.skipif(os.name == "nt", reason="needs POSIX permissions and links")


def test_failed_write_keeps_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "vault/a.adoc"
    path.parent.mkdir()
    safewrite.write_text(path, "old ä\n")

    def full_disk(_):
        raise OSError("No space left on device")

    monkeypatch.setattr(os, "fsync", full_disk)
    with pytest.raises(OSError, match="No space"):
        safewrite.write_text(path, "new")
    assert path.read_text(encoding="utf-8") == "old ä\n"
    assert list(path.parent.iterdir()) == [path]


@posix_only
def test_link_and_permissions_are_kept(tmp_path):
    target = tmp_path / "dotfiles.json"
    target.write_text("{}")
    target.chmod(0o640)
    link = tmp_path / "config.json"
    link.symlink_to(target)
    safewrite.write_text(link, "new")
    assert link.is_symlink()
    assert target.read_text() == "new"
    assert target.stat().st_mode & 0o777 == 0o640


@posix_only
def test_new_file_has_normal_permissions(tmp_path):
    normal = tmp_path / "normal"
    normal.write_text("")
    safewrite.write_text(tmp_path / "new", "")
    assert (tmp_path / "new").stat().st_mode == normal.stat().st_mode


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="root may write everything")
def test_write_protected_file_is_not_replaced(tmp_path):
    path = tmp_path / "a.adoc"
    path.write_text("old")
    path.chmod(0o444)
    with pytest.raises(PermissionError):
        safewrite.write_text(path, "new")
    assert path.read_text() == "old"
