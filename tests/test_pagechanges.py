# Copyright 2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Renaming, moving and deleting pages."""

import itertools
import re
import threading
import urllib.parse

import pytest
from conftest import make_vault, wait_until

from vaultnotebook import converter, links, notegit, pagechanges, safewrite

FILES = {
    "index.asciidoc": "= Index\n\nlink:projects/garden.adoc[G] link:projects/shed.adoc#s[S]\n",
    "projects/garden.adoc": (
        "= Garden\n:dir: ../howto\n\n"
        "link:shed.adoc[S] link:{dir}/compost.adoc[C] link:../index.asciidoc[I]\n"
        "link:garden.adoc#beds[self] <<beds,here>> link:howto/compost.adoc[from the root]\n"
        "link:https://example.org/shed.adoc[web] link:missing.adoc[new] mailto:a@b.c[m]\n\n"
        'image::img/plan.png["Plan",link="shed.adoc"]\n\n'
        "// link:shed.adoc[comment]\n\n----\nlink:shed.adoc[code]\n----\n\n[[beds]]\n== Beds\n"
    ),
    "projects/shed.adoc": "= Shed\n\nlink:garden.adoc#beds[G] `link:garden.adoc[x]`\n",
    "projects/pictures.adoc": ":imagesdir: img\n\nimage::plan.png[] link:garden.adoc[G]\n",
    "projects/img/plan.png": "x",
    "howto/compost.adoc": "link:projects/garden.adoc[root] link:../projects/garden.adoc[G]\n",
    "unrelated.adoc": "Nothing   here \n",
}
OLD = "projects/garden.adoc"


@pytest.fixture
def project(tmp_path):
    make_vault(tmp_path / "vault", FILES)
    return tmp_path / "vault"


@pytest.fixture
def note(app, project):
    wrapper = notegit.NoteGit(str(project))
    yield wrapper
    wrapper.cleanup()


def files_of(project):
    return [
        path.relative_to(project).as_posix()
        for path in project.rglob("*")
        if path.is_file() and ".git" not in path.parts
    ]


def rendered_targets(project):
    """Where the links and images of all pages lead to, according to the converted pages."""
    files = files_of(project)
    result = {}
    for page in files:
        if page.endswith((".adoc", ".asciidoc")):
            text = converter.text_2_html((project / page).read_text(encoding="utf-8"))
            targets = re.findall(
                r'<(?:a href|a class="image" href|img src)="([^"]+)"', text[text.index("<body") :]
            )
            result[page] = [
                (links.resolve_link(page, target, files) or target, target.partition("#")[2])
                for target in targets
            ]
    return result


@pytest.mark.parametrize(
    "new",
    [
        "projects/yard.adoc",
        "garden.adoc",
        "a/b/c/garden.adoc",
        "howto/yard.adoc",
        "projects/img/garden.adoc",
        "Mein Garten/Beet #1 (süß) 100%.adoc",
        "_x_/a--b.adoc",
        # Now the links in howto/compost.adoc that start at the root would find another file
        "howto/projects/shed.adoc",
    ],
)
def test_links_lead_to_the_same_pages_after_renaming(project, new):
    before = rendered_targets(project)
    assert ("projects/shed.adoc", "") in before[OLD]
    texts = {file: (project / file).read_bytes() for file in files_of(project)}
    pagechanges.rename_page(project, files_of(project), OLD, new).apply(project)

    def renamed(file):
        return new if file == OLD else file

    # A link to a missing page still leads to the same place
    expected = {
        renamed(page): [(renamed(target), anchor) for target, anchor in targets]
        for page, targets in before.items()
    }
    assert rendered_targets(project) == expected
    assert not (project / OLD).exists()
    assert (project / "unrelated.adoc").read_bytes() == texts["unrelated.adoc"]
    text = (project / new).read_text(encoding="utf-8")
    for unchanged in ("// link:shed.adoc[comment]", "----\nlink:shed.adoc[code]", "<<beds,here>>"):
        assert unchanged in text
    assert "`link:garden.adoc[x]`" in (project / "projects/shed.adoc").read_text()


def test_renaming_there_and_back_restores_the_names(project):
    files = files_of(project)
    change = pagechanges.rename_page(project, files, OLD, "projects/yard.adoc")
    # Only the links that lead to the page
    assert "projects/yard.adoc" in change.texts
    assert change.texts["index.asciidoc"] == FILES["index.asciidoc"].replace("garden", "yard")
    change.apply(project)
    pagechanges.rename_page(project, files_of(project), "projects/yard.adoc", OLD).apply(project)
    assert (project / OLD).read_text() == FILES[OLD]


@pytest.mark.parametrize(
    ("text", "result"),
    [
        ("projects/yard.adoc", "projects/yard.adoc"),
        (" yard ", "yard.adoc"),
        ("v1.2", "v1.2.adoc"),
        ("howto/", "howto/garden.adoc"),
        ("./a/../b.asciidoc", "b.asciidoc"),
        ("", None),
        ("/tmp/x.adoc", None),
        ("../x.adoc", None),
        (".git/x.adoc", None),
        ("a/.adoc", None),
        ("a:b.adoc", None),
        ("a\\b.adoc", None),
        ("projects/shed.adoc", None),
        ("outside/x.adoc", None),
    ],
)
def test_new_path_is_checked(project, tmp_path, text, result):
    (tmp_path / "elsewhere").mkdir()
    (project / "outside").symlink_to(tmp_path / "elsewhere")
    if result:
        assert pagechanges.check_new_path(project, OLD, text) == result
    else:
        with pytest.raises(ValueError, match=r"\w"):
            pagechanges.check_new_path(project, OLD, text)


@pytest.mark.parametrize("new", ["new/yard.adoc", None])
def test_nothing_is_changed_after_an_error(project, monkeypatch, new):
    before = {file: (project / file).read_bytes() for file in files_of(project)}
    if new:
        change = pagechanges.rename_page(project, list(before), OLD, new)
    else:
        change = pagechanges.delete_page(project, list(before), OLD, unlink=True)
    assert len(change.texts) > 2
    write, calls = safewrite.write_text, []

    def full_disk(path, text):
        calls.append(path)
        if len(calls) > 2:
            raise OSError("disk full")
        write(path, text)

    monkeypatch.setattr(safewrite, "write_text", full_disk)
    with pytest.raises(OSError, match="disk full"):
        change.apply(project)
    assert {file: (project / file).read_bytes() for file in files_of(project)} == before
    assert not (project / "new").exists()


def rename(project, new):
    return lambda files: pagechanges.rename_page(project, files, OLD, new)


def test_renaming_is_one_commit_and_keeps_the_history(note, project):
    commits = len(list(note.repo.iter_commits()))
    (project / "staged.adoc").write_text("x")
    note.repo.git.add("staged.adoc")
    _change, committed = note.change_files(rename(project, "Größe/yard.adoc"), "Rename")
    assert committed
    assert len(list(note.repo.iter_commits())) == commits + 1
    assert not note.repo.git.diff("--name-only")
    # Files that were staged by somebody else are not part of it
    assert note.repo.git.diff("--cached", "--name-only") == "staged.adoc"

    history = note.get_file_history("Größe/yard.adoc")
    assert [(c["message"], c["path"]) for c in history] == [
        ("Rename", "Größe/yard.adoc"),
        ("init", OLD),
    ]
    old, new = history[1], history[0]
    assert note.get_file_at_commit(old["path"], old["full_hash"]) == FILES[OLD].strip()
    diff = note.get_file_diff(new["path"], old["full_hash"], new["full_hash"], old["path"])
    assert "-link:shed.adoc[S]" in diff
    assert "+link:../projects/shed.adoc[S]" in diff


def test_deleting_turns_links_into_text(note, project):
    note.change_files(
        lambda files: pagechanges.delete_page(project, files, OLD, unlink=True), "Delete"
    )
    assert not (project / OLD).exists()
    assert (project / "index.asciidoc").read_text().startswith("= Index\n\nG link:projects/shed")
    assert (project / "howto/compost.adoc").read_text() == "root G\n"
    assert OLD not in note.list_all_files()
    assert not note.repo.is_dirty()


def test_renaming_is_refused_when_git_is_busy(note, project):
    before = (project / "index.asciidoc").read_text()
    (project / "index.asciidoc").write_text(before + "x")
    note.repo.git.add("index.asciidoc")
    with pytest.raises(ValueError, match=r"index\.asciidoc"):
        note.change_files(rename(project, "yard.adoc"), "Rename")
    (project / ".git/MERGE_HEAD").write_text(note.repo.head.commit.hexsha)
    with pytest.raises(ValueError, match="merge"):
        note.change_files(rename(project, "yard.adoc"), "Rename")
    assert (project / OLD).exists()


def test_failed_commit_of_a_rename_is_repeated(note, project):
    (project / ".git/index.lock").touch()
    _change, committed = note.change_files(rename(project, "yard.adoc"), "Rename")
    assert not committed
    assert note.status.state is notegit.SyncState.UNCOMMITTED
    assert (project / "yard.adoc").exists()
    (project / ".git/index.lock").unlink()
    note.sync()
    assert wait_until(lambda: note.status.state is notegit.SyncState.NO_REMOTE)
    assert not note.repo.is_dirty()
    assert "yard.adoc" in note.list_all_files()
    assert OLD not in note.list_all_files()


def test_unreadable_pages_are_reported(project):
    (project / "old.adoc").write_bytes(b"\xfc link:projects/garden.adoc[G]")
    change = pagechanges.rename_page(project, files_of(project), OLD, "yard.adoc")
    assert change.unreadable == ["old.adoc"]
    assert "old.adoc" not in change.files


def test_linked_pages_outside_of_the_project_are_not_changed(project, tmp_path):
    outside = tmp_path / "outside.adoc"
    outside.write_text("link:projects/garden.adoc[G]")
    (project / "linked.adoc").symlink_to(outside)
    pagechanges.rename_page(project, files_of(project), OLD, "yard.adoc").apply(project)
    assert outside.read_text() == "link:projects/garden.adoc[G]"


def test_quote_keeps_normal_names_readable():
    assert links.quote_target("../a_b/Küche-2.adoc") == "../a_b/Küche-2.adoc"
    assert urllib.parse.unquote(links.quote_target("a b_.adoc")) == "a b_.adoc"


@pytest.mark.parametrize("fails", [False, True])
def test_no_sync_comes_in_between(note, project, fails):
    """The lock is held from reading the pages until the commit, and always released."""
    # The first sync takes the lock as well, so wait for it and for another one
    done = []
    note.status_changed.connect(done.append)
    note.sync()
    assert wait_until(lambda: len(done) == 2)
    busy = []

    def is_locked():
        # From another thread, like the sync. The same thread may take the lock again
        def try_lock():
            free = note.local.lock.acquire(blocking=False)
            if free:
                note.local.lock.release()
            busy.append(not free)

        thread = threading.Thread(target=try_lock)
        thread.start()
        thread.join()
        return busy[-1]

    def prepare(files):
        assert is_locked()
        assert threading.current_thread() is threading.main_thread()
        if fails:
            raise ValueError("no")
        return rename(project, "yard.adoc")(files)

    if fails:
        with pytest.raises(ValueError, match="no"):
            note.change_files(prepare, "Rename")
    else:
        note.change_files(prepare, "Rename")
    assert busy == [True]
    # The push after the commit may still be running
    assert wait_until(lambda: not is_locked(), 2000)


def test_history_over_several_renames(note, project):
    names = [OLD, "Größe/Übung 1.adoc", "Größe/Übung (2) 'x'.adoc", "ß/€.adoc"]
    for number, (old, new) in enumerate(itertools.pairwise(names)):
        (project / old).write_text(f"{FILES[OLD]}\nVersion {number}\n", encoding="utf-8")
        # Separators of the output of git, a line break and nothing else
        note.repo.git.commit("-am", "a\x1fb\x1ec\x1f\x1ed\n\ntext \x1e")
        note.change_files(
            lambda files, old=old, new=new: pagechanges.rename_page(project, files, old, new),
            f"Rename {number}",
        )
    history = note.get_file_history(names[-1])
    assert [(commit["message"], commit["path"]) for commit in history] == [
        ("Rename 2", names[3]),
        ("a\x1fb\x1ec\x1f\x1ed", names[2]),
        ("Rename 1", names[2]),
        ("a\x1fb\x1ec\x1f\x1ed", names[1]),
        ("Rename 0", names[1]),
        ("a\x1fb\x1ec\x1f\x1ed", names[0]),
        ("init", names[0]),
    ]
    texts = [note.get_file_at_commit(c["path"], c["full_hash"]) for c in history]
    assert all(text.startswith("= Garden") for text in texts)
    # Every version can be compared with the one before it
    for index, (new, old) in enumerate(itertools.pairwise(history)):
        diff = note.get_file_diff(new["path"], old["full_hash"], new["full_hash"], old["path"])
        assert diff.startswith("diff --git") == (texts[index] != texts[index + 1])


def test_moved_file_is_compared_with_its_old_version(note, project):
    commit = note.repo.head.commit.hexsha
    (project / OLD).rename(project / "yard ä.adoc")
    with (project / "yard ä.adoc").open("a", encoding="utf-8") as file:
        file.write("new line\n")
    diff = note.get_file_diff("yard ä.adoc", commit, None, OLD)
    assert "+new line" in diff
    assert "-link:" not in diff


def test_failed_commit_of_many_files_falls_back_to_single_commits(note, project, monkeypatch):
    commit_files = note.local.commit_files
    changed = []

    def only_single_files(repo, names, message):
        if len(names) > 1:
            changed.extend(names)
            (project / ".git/index.lock").touch()
        try:
            return commit_files(repo, names, message)
        finally:
            (project / ".git/index.lock").unlink(missing_ok=True)

    monkeypatch.setattr(note.local, "commit_files", only_single_files)
    head = note.repo.head.commit
    _change, committed = note.change_files(rename(project, "yard.adoc"), "Rename")
    assert not committed
    note.sync()
    assert wait_until(lambda: not note.local.problem(note.repo))
    commits = list(note.repo.iter_commits(f"{head}..HEAD"))
    assert len(commits) == len(changed) > 3
    assert sorted(name for commit in commits for name in commit.stats.files) == sorted(changed)
