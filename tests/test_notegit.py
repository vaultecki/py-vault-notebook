# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

import os
import pathlib
import time

import git
import pytest
from conftest import make_vault, wait_until

from vaultnotebook import notegit
from vaultnotebook.notegit import SyncState


@pytest.fixture
def note(app, tmp_path):
    make_vault(tmp_path / "vault", {"a.adoc": "one\n"})
    wrapper = notegit.NoteGit(str(tmp_path / "vault"))
    yield wrapper
    wrapper.cleanup()


def is_pushed(repo, bare):
    # bare.heads would stumble over the lock files of a running push
    return repo.head.commit.hexsha in bare.git.for_each_ref("--format=%(objectname)")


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
    (tmp_path / "vault/a.adoc").write_text("two\n", newline="\n")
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
    bare = git.Repo.init(tmp_path / "bare.git", bare=True, initial_branch="main")
    assert note.add_remote("origin", str(tmp_path / "bare.git"))
    (tmp_path / "vault/a.adoc").write_text("two\n")
    note.update_file("a.adoc")
    assert wait_until(lambda: is_pushed(note.repo, bare))


@pytest.mark.parametrize("rebase", ["true", "false"])
def test_pull_conflict_never_commits_markers(app, tmp_path, rebase):
    origin = make_vault(tmp_path / "origin", {"a.adoc": "one\n"})
    clone = origin.clone(str(tmp_path / "vault"))
    (tmp_path / "origin/a.adoc").write_text("remote\n")
    origin.git.commit("-am", "remote")
    (tmp_path / "vault/a.adoc").write_text("local\n")
    clone.git.commit("-am", "local")
    clone.git.config("pull.rebase", rebase)

    note = notegit.NoteGit(str(tmp_path / "vault"))
    try:
        assert wait_until(lambda: note.status.state is SyncState.CONFLICT)
        assert "a.adoc" in note.status.detail
        # Saving goes on, and the conflict stays visible
        (tmp_path / "vault/b.adoc").write_text("new\n")
        note.add_file("b.adoc")
        head = clone.head.commit.hexsha
        assert note.status.state is SyncState.PENDING
        assert wait_until(lambda: note.status.state is SyncState.CONFLICT)
        assert wait_until(lambda: False, 200) is False
        assert (tmp_path / "vault/a.adoc").read_text() == "local\n"
        assert clone.head.commit.hexsha == head
        assert not (tmp_path / "vault/.git/MERGE_HEAD").exists()
    finally:
        note.cleanup()


def test_umlauts_in_file_names(note, tmp_path):
    (tmp_path / "vault/Küche.adoc").write_text("x")
    note.add_file("Küche.adoc")
    assert "Küche.adoc" in note.list_all_files()


def test_cleanup_aborts_hanging_sync(app, tmp_path, monkeypatch):
    repo = make_vault(tmp_path / "vault", {"a.adoc": "one\n"})
    repo.create_remote("origin", "ssh://git@example.invalid/x.git")
    # Like an unreachable server: ssh hangs and never answers
    monkeypatch.setenv("GIT_SSH_COMMAND", "sleep 20 #")
    monkeypatch.setattr(notegit, "SHUTDOWN_GRACE_MS", 100)
    note = notegit.NoteGit(str(tmp_path / "vault"))
    assert wait_until(lambda: note.git_worker._process is not None)
    start = time.monotonic()
    note.cleanup()
    assert time.monotonic() - start < 2
    assert note.git_thread.isFinished()


def test_leftover_commits_are_pushed_on_start(app, tmp_path):
    bare = git.Repo.init(tmp_path / "bare.git", bare=True, initial_branch="main")
    repo = make_vault(tmp_path / "vault", {"a.adoc": "one\n"})
    repo.create_remote("origin", str(tmp_path / "bare.git"))
    repo.git.push("-u", "origin", "main")
    (tmp_path / "vault/a.adoc").write_text("two\n")
    repo.git.commit("-am", "offline")
    note = notegit.NoteGit(str(tmp_path / "vault"))
    try:
        assert wait_until(lambda: is_pushed(repo, bare))
    finally:
        note.cleanup()


def test_new_project_keeps_existing_gitignore(app, tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / ".gitignore").write_text("secret\n")
    note = notegit.NoteGit(str(vault))
    note.cleanup()
    assert (vault / ".gitignore").read_text() == "secret\n"


@pytest.fixture
def synced(app, tmp_path):
    """A project and a second clone ("other computer") with the same server."""
    bare = git.Repo.init(tmp_path / "bare.git", bare=True, initial_branch="main")
    repo = make_vault(tmp_path / "vault", {"a.adoc": "one\n"})
    repo.create_remote("origin", str(tmp_path / "bare.git"))
    repo.git.push("-u", "origin", "main")
    other = bare.clone(str(tmp_path / "other"))
    note = notegit.NoteGit(str(tmp_path / "vault"))
    assert wait_until(lambda: note.status.state is SyncState.SYNCED)
    yield note, other, bare
    note.cleanup()


def commit_on(repo, name, text):
    (pathlib.Path(repo.working_dir) / name).write_text(text)
    repo.git.add(name)
    repo.git.commit("-m", f"other {name}")
    # The app may push in between
    for _ in range(20):
        repo.git.pull("--rebase")
        try:
            repo.git.push()
            return
        except git.GitCommandError:
            continue
    raise AssertionError("could not push")


@pytest.mark.parametrize("config", [None, "true", "false"])
def test_diverged_branches_are_combined(synced, isolated_home, config):
    note, other, bare = synced
    text = (isolated_home / ".gitconfig").read_text().replace("[pull]\n\trebase = false\n", "")
    (isolated_home / ".gitconfig").write_text(text)
    if config:
        note.repo.git.config("pull.rebase", config)
    commit_on(other, "b.adoc", "other\n")
    (pathlib.Path(note.project_path) / "a.adoc").write_text("mine\n")
    note.update_file("a.adoc")
    assert wait_until(lambda: note.status.state is SyncState.PUSH_FAILED)
    updates = []
    note.notes_updated.connect(lambda: updates.append(1))
    note.sync()
    assert wait_until(lambda: note.status.state is SyncState.SYNCED)
    assert updates
    assert bare.heads[0].commit == note.repo.head.commit
    assert {"a.adoc", "b.adoc"} <= set(note.list_all_files())


def test_commits_during_sync_are_never_lost(synced):
    note, other, bare = synced
    note.repo.git.config("pull.rebase", "true")
    names = [f"n{i}.adoc" for i in range(25)]
    for i, name in enumerate(names):
        if i % 5 == 0:
            commit_on(other, f"o{i}.adoc", "x")
            note.sync()
        (pathlib.Path(note.project_path) / name).write_text(name)
        note.add_file(name)
        wait_until(lambda: False, 15)
    note.sync()
    assert wait_until(lambda: note.status.state is SyncState.SYNCED)
    expected = {*names, *(f"o{i}.adoc" for i in range(0, 25, 5))}
    assert expected <= set(bare.git.ls_tree("--name-only", "main").split("\n"))
    assert not note.repo.is_dirty()


def test_saving_waits_for_a_running_merge(synced, tmp_path):
    note, other, bare = synced
    # Keeps git busy in the middle of the merge
    hook = tmp_path / "vault/.git/hooks/post-merge"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\ntouch '{tmp_path}/start'\nsleep 0.5\ntouch '{tmp_path}/end'\n")
    hook.chmod(0o755)
    commit_on(other, "b.adoc", "other\n")
    note.sync()
    deadline = time.monotonic() + 8
    while not (tmp_path / "start").exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not (tmp_path / "end").exists()

    (tmp_path / "vault/a.adoc").write_text("mine\n")
    note.update_file("a.adoc")
    assert (tmp_path / "end").exists()
    assert note.repo.head.commit.summary == "Update file a.adoc"
    assert {"a.adoc", "b.adoc"} <= set(note.list_all_files())
    assert wait_until(lambda: is_pushed(note.repo, bare))


def test_saving_does_not_wait_for_the_server(app, tmp_path, monkeypatch):
    repo = make_vault(tmp_path / "vault", {"a.adoc": "one\n"})
    repo.create_remote("origin", "ssh://git@example.invalid/x.git")
    monkeypatch.setenv("GIT_SSH_COMMAND", "sleep 20 #")
    monkeypatch.setattr(notegit, "SHUTDOWN_GRACE_MS", 100)
    note = notegit.NoteGit(str(tmp_path / "vault"))
    try:
        assert wait_until(lambda: note.git_worker._process is not None)
        start = time.monotonic()
        (tmp_path / "vault/a.adoc").write_text("two\n")
        note.update_file("a.adoc")
        assert time.monotonic() - start < 2
        assert repo.head.commit.summary == "Update file a.adoc"
    finally:
        note.cleanup()


def test_failed_commit_is_shown_and_repeated(note, tmp_path):
    lock = tmp_path / "vault/.git/index.lock"
    lock.touch()
    (tmp_path / "vault/new.adoc").write_text("x")
    assert not note.add_file("new.adoc")
    assert note.status.state is SyncState.UNCOMMITTED
    assert "index.lock" in note.status.detail
    assert "new.adoc" in note.status.detail
    lock.unlink()
    note.sync()
    assert wait_until(lambda: note.status.state is SyncState.NO_REMOTE)
    assert "new.adoc" in note.list_all_files()


def test_nothing_is_committed_during_a_foreign_merge(note, tmp_path):
    head = note.repo.head.commit.hexsha
    (tmp_path / "vault/.git/MERGE_HEAD").write_text(head + "\n")
    (tmp_path / "vault/a.adoc").write_text("two\n")
    assert not note.update_file("a.adoc")
    assert note.status.state is SyncState.CONFLICT
    assert note.repo.head.commit.hexsha == head


def test_files_deleted_outside_of_the_app_are_committed(note, tmp_path):
    (tmp_path / "vault/a.adoc").unlink()
    note.sync()
    assert wait_until(lambda: "a.adoc" not in note.list_all_files())
    assert wait_until(lambda: not note.repo.is_dirty())


def test_missing_server_is_offline(synced, tmp_path):
    note, _, bare = synced
    (tmp_path / "bare.git").rename(tmp_path / "gone.git")
    (tmp_path / "vault/a.adoc").write_text("two\n")
    note.update_file("a.adoc")
    assert wait_until(lambda: note.status.state is SyncState.OFFLINE)
    assert "1 commit(s)" in note.status.detail
    (tmp_path / "gone.git").rename(tmp_path / "bare.git")
    note.sync()
    assert wait_until(lambda: note.status.state is SyncState.SYNCED)
    assert bare.heads[0].commit == note.repo.head.commit


@pytest.mark.parametrize(
    ("output", "state"),
    [
        (
            "ssh: connect to host x port 22: Connection timed out\n"
            "fatal: Could not read from remote repository.",
            SyncState.OFFLINE,
        ),
        ("ssh: Could not resolve hostname x: Name or service not known", SyncState.OFFLINE),
        (
            "fatal: unable to access 'https://x/': Failed to connect to x port 443",
            SyncState.OFFLINE,
        ),
        (
            "git@x: Permission denied (publickey).\nfatal: Could not read from remote repository.",
            SyncState.AUTH_FAILED,
        ),
        (
            "fatal: could not read Username for 'https://x': terminal prompts disabled",
            SyncState.AUTH_FAILED,
        ),
        ("Host key verification failed.", SyncState.AUTH_FAILED),
        ("fatal: bad object", SyncState.FAILED),
    ],
)
def test_classify_error(output, state):
    assert notegit.classify_error(output, SyncState.FAILED) is state


def test_passwords_are_removed_from_output():
    assert notegit._clean_output(b"access 'https://me:secret@x/y'\n") == "access 'https://x/y'"


def files_in(commit):
    names = commit.repo.git.show("--pretty=", "--name-only", "-z", commit.hexsha)
    return sorted(name for name in names.split("\0") if name)


def test_foreign_staged_changes_are_not_committed(note, tmp_path):
    vault = tmp_path / "vault"
    (vault / "foreign.txt").write_text("not ready\n")
    note.repo.git.add("foreign.txt")
    (vault / "a.adoc").write_text("two\n")
    assert note.update_file("a.adoc")
    assert files_in(note.repo.head.commit) == ["a.adoc"]
    (vault / "b.adoc").write_text("new\n")
    assert note.add_file("b.adoc")
    assert files_in(note.repo.head.commit) == ["b.adoc"]
    (vault / "a.adoc").unlink()
    assert note.update_file("a.adoc")
    assert files_in(note.repo.head.commit) == ["a.adoc"]
    assert note.repo.git.status("--porcelain") == "A  foreign.txt"


def test_untracked_external_file_is_handled(note, tmp_path):
    """The app does not publish files it does not know, until they are edited in it."""
    page = tmp_path / "vault/external.adoc"
    page.write_text("== External\n")
    head = note.repo.head.commit
    note.sync()
    assert not wait_until(lambda: note.repo.head.commit != head, 500)
    assert note.repo.git.status("--porcelain") == "?? external.adoc"
    assert note.status.state is SyncState.NO_REMOTE
    page.write_text("== Edited\n")
    assert note.update_file("external.adoc")
    assert files_in(note.repo.head.commit) == ["external.adoc"]


def test_untracked_file_is_not_overwritten_by_a_sync(synced, tmp_path):
    note, origin, _ = synced
    (tmp_path / "vault/new.adoc").write_text("mine\n")
    commit_on(origin, "new.adoc", "theirs\n")
    note.sync()
    assert wait_until(lambda: note.status.state is SyncState.FAILED)
    assert "new.adoc" in note.status.detail
    assert (tmp_path / "vault/new.adoc").read_text() == "mine\n"


def test_staged_only_changes_are_preserved(app, tmp_path):
    vault = tmp_path / "vault"
    repo = make_vault(vault, {"a.adoc": "one\n", "b.adoc": "one\n"})
    # Completely staged, and staged with further changes
    (vault / "a.adoc").write_text("staged\n", newline="\n")
    (vault / "b.adoc").write_text("staged\n", newline="\n")
    repo.git.add("a.adoc", "b.adoc")
    (vault / "b.adoc").write_text("staged\nnot staged\n", newline="\n")
    head = repo.head.commit
    note = notegit.NoteGit(str(vault))
    try:
        assert wait_until(lambda: note.status.state is SyncState.UNCOMMITTED)
        assert repo.head.commit == head
        assert repo.git.status("--porcelain") == "M  a.adoc\nMM b.adoc"
        assert repo.git.show(":b.adoc") == "staged"
        assert "a.adoc\nb.adoc" in note.status.detail
    finally:
        note.cleanup()


def test_saving_an_unchanged_file_creates_no_commit(note):
    head = note.repo.head.commit
    assert note.add_file("a.adoc")
    assert note.repo.head.commit == head


def test_failed_commit_of_a_new_file_is_repeated_after_a_restart(note, tmp_path):
    vault = tmp_path / "vault"
    hook = vault / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    (vault / "new.adoc").write_text("new\n")
    assert not note.add_file("new.adoc")
    hook.unlink()
    again = notegit.NoteGit(str(vault))
    try:
        assert wait_until(lambda: files_in(again.repo.head.commit) == ["new.adoc"])
        assert not again.repo.is_dirty()
    finally:
        again.cleanup()


def test_commit_without_a_configured_name(note, tmp_path, isolated_home):
    # Not possible on Windows: *
    name = "ä [1].adoc" if os.name == "nt" else "ä [1]*.adoc"
    (isolated_home / ".gitconfig").write_text("[user]\n\tuseConfigOnly = true\n")
    (tmp_path / f"vault/{name}").write_text("new\n")
    assert note.add_file(name)
    assert files_in(note.repo.head.commit) == [name]


@pytest.mark.skipif(os.name == "nt", reason="needs process groups")
def test_child_process_is_stopped_on_cleanup(app, tmp_path, monkeypatch):
    """ssh is started by git and must not stay when git is stopped."""
    pid_file = tmp_path / "pid"
    ssh = tmp_path / "ssh"
    ssh.write_text(f'#!/bin/sh\necho $$ > "{pid_file}"\nexec sleep 30\n')
    ssh.chmod(0o755)
    monkeypatch.setenv("GIT_SSH_COMMAND", str(ssh))
    monkeypatch.setattr(notegit, "SHUTDOWN_GRACE_MS", 100)
    repo = make_vault(tmp_path / "vault", {"a.adoc": "one\n"})
    repo.create_remote("origin", "ssh://example.invalid/x.git")
    note = notegit.NoteGit(str(tmp_path / "vault"))
    assert wait_until(lambda: pid_file.exists() and pid_file.read_text().strip())
    pid = int(pid_file.read_text())
    note.cleanup()

    def is_running():
        try:
            os.kill(pid, 0)
            stat = pathlib.Path(f"/proc/{pid}/stat")
            # Without a parent that collects it, a finished process stays as a zombie
            return not (stat.exists() and ") Z " in stat.read_text())
        except (ProcessLookupError, FileNotFoundError):
            return False

    stopped = wait_until(lambda: not is_running(), 2000)
    if not stopped:
        os.kill(pid, 9)
    assert stopped


def test_branch_that_disappears_during_a_sync_is_explained(synced, monkeypatch):
    note, _other, _bare = synced
    run_git = note.git_worker._run_git

    def fetch_and_detach(repo, *args):
        run_git(repo, *args)
        repo.git.checkout("--detach")

    monkeypatch.setattr(note.git_worker, "_run_git", fetch_and_detach)
    note.sync()
    assert wait_until(lambda: note.status.state is SyncState.FAILED)
    assert "git switch" in note.status.detail


def test_late_message_of_a_sync_does_not_hide_a_failed_commit(note, tmp_path):
    (tmp_path / "vault/a.adoc").write_text("two\n")
    lock = tmp_path / "vault/.git/index.lock"
    lock.touch()
    assert not note.update_file("a.adoc")
    for state in (SyncState.NO_REMOTE, SyncState.SYNCED):
        note.git_worker.status_changed.emit(notegit.SyncStatus(state))
        assert wait_until(lambda: note.status.state is SyncState.UNCOMMITTED, 1000)
        assert "a.adoc" in note.status.detail
    lock.unlink()
    note.sync()
    assert wait_until(lambda: note.status.state is SyncState.NO_REMOTE)
    assert not note.repo.is_dirty()
