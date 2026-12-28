import git
import pytest

import notegit
from conftest import make_vault, wait_until


@pytest.fixture
def note(app, tmp_path):
    make_vault(tmp_path / "vault", {"a.adoc": "one\n"})
    wrapper = notegit.NoteGit(str(tmp_path / "vault"))
    yield wrapper
    wrapper.cleanup()


def test_remote_management(note):
    assert note.get_remotes() == []
    assert note.add_remote("origin", "/tmp/x.git")
    assert not note.add_remote("origin", "/tmp/y.git")
    assert note.update_remote_url("origin", "/tmp/z.git")
    assert note.get_remotes() == [{"name": "origin", "url": "/tmp/z.git"}]
    assert note.remove_remote("origin")
    assert not note.remove_remote("origin")
    assert not note.update_remote_url("origin", "/tmp/z.git")


def test_user_config_is_written_to_repo_only(note, isolated_home):
    before = (isolated_home / ".gitconfig").read_text()
    assert note.get_git_config() == {"user.name": "Test", "user.email": "test@example.com"}
    assert note.set_git_config("Neu", "neu@example.com")
    assert note.get_git_config()["user.name"] == "Neu"
    assert (isolated_home / ".gitconfig").read_text() == before


def test_history_content_and_diff(note, tmp_path):
    (tmp_path / "vault/a.adoc").write_text("two\n")
    note.update_file("a.adoc")
    history = note.get_file_history("a.adoc")
    assert [c["message"] for c in history] == ["Update file a.adoc", "init"]
    assert history[0]["full_hash"].startswith(history[0]["hash"])
    assert history[0]["author"] == "Test"
    assert note.get_file_at_commit("a.adoc", history[1]["full_hash"]) == "one"
    assert note.get_file_at_commit("missing.adoc", history[1]["full_hash"]) is None
    diff = note.get_file_diff("a.adoc", history[1]["full_hash"], history[0]["full_hash"])
    assert "-one" in diff and "+two" in diff
    (tmp_path / "vault/a.adoc").write_text("three\n")
    assert "+three" in note.get_file_diff("a.adoc", history[0]["full_hash"], None)
    assert len(note.get_file_history("a.adoc", max_count=1)) == 1


def test_push_to_remote_added_without_upstream(note, tmp_path):
    bare = git.Repo.init(tmp_path / "bare.git", bare=True)
    assert note.add_remote("origin", str(tmp_path / "bare.git"))
    (tmp_path / "vault/a.adoc").write_text("two\n")
    note.update_file("a.adoc")
    assert wait_until(lambda: bare.heads and bare.heads[0].commit == note.repo.head.commit)


def test_pull_conflict_never_commits_markers(app, tmp_path):
    origin = make_vault(tmp_path / "origin", {"a.adoc": "one\n"})
    clone = origin.clone(str(tmp_path / "vault"))
    (tmp_path / "origin/a.adoc").write_text("remote\n")
    origin.git.commit("-am", "remote")
    (tmp_path / "vault/a.adoc").write_text("local\n")
    clone.git.commit("-am", "local")
    head = clone.head.commit.hexsha

    note = notegit.NoteGit(str(tmp_path / "vault"))
    try:
        messages = []
        note.sync_failed.connect(messages.append)
        assert wait_until(lambda: messages)
        assert wait_until(lambda: False, 200) is False
        assert (tmp_path / "vault/a.adoc").read_text() == "local\n"
        assert clone.head.commit.hexsha == head
        assert not (tmp_path / "vault/.git/MERGE_HEAD").exists()
    finally:
        note.cleanup()
