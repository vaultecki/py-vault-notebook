# Copyright 2026 ecki
# SPDX-License-Identifier: Apache-2.0

import json
import os

import pytest

from vaultnotebook import configfile


def test_failed_write_keeps_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    configfile.write_json(path, {"a": 1})
    with pytest.raises(TypeError):
        configfile.write_json(path, {"a": 2, "b": object()})

    def full_disk(_):
        raise OSError("No space left on device")

    monkeypatch.setattr(os, "fsync", full_disk)
    with pytest.raises(OSError, match="No space"):
        configfile.write_json(path, {"a": 3})
    assert json.loads(path.read_text()) == {"a": 1}
    assert list(tmp_path.glob("*config*")) == [path]


@pytest.mark.skipif(os.name == "nt", reason="needs POSIX permissions and links")
def test_link_and_permissions_are_kept(tmp_path):
    target = tmp_path / "dotfiles.json"
    target.write_text("{}")
    target.chmod(0o640)
    link = tmp_path / "config.json"
    link.symlink_to(target)
    configfile.write_json(link, {"a": "ä"})
    assert link.is_symlink()
    assert json.loads(target.read_text()) == {"a": "ä"}
    assert target.stat().st_mode & 0o777 == 0o640
