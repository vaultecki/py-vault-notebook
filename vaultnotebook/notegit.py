# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Git access for the notebook.

Two threads use the repository. Commits are made in the main thread, syncing runs
in a worker thread. Two rules keep them apart:

- Everything that changes the index, the current branch or the working tree holds
  the lock of LocalChanges: commits, merging, rolling back a merge. So do changes of
  the git settings.
- Network commands (fetch, push) run without the lock. They only touch
  remote-tracking branches, so saving never waits for a slow server.
"""

import contextlib
import dataclasses
import enum
import logging
import os
import pathlib
import re
import shutil
import signal
import subprocess
import tempfile
import threading
from collections.abc import Callable

import git
from PySide6 import QtCore

from vaultnotebook.pagechanges import Change

logger = logging.getLogger(__name__)

# How long closing a project waits for a running sync
SHUTDOWN_GRACE_MS = 2000


class SyncState(enum.Enum):
    """State of the synchronisation, from harmless to serious."""

    NO_REMOTE = "Not synced"
    SYNCED = "Synced"
    PENDING = "Sync pending"
    RUNNING = "Syncing …"
    OFFLINE = "Server not reachable"
    FAILED = "Sync failed"
    PUSH_FAILED = "Push failed"
    AUTH_FAILED = "Login failed"
    UNCOMMITTED = "Changes not committed"
    CONFLICT = "Merge conflict"

    @property
    def is_problem(self) -> bool:
        """Return True if the user should know about it."""
        return self.severity >= SyncState.OFFLINE.severity

    @property
    def severity(self) -> int:
        """Position in the list of states."""
        return list(SyncState).index(self)


@dataclasses.dataclass(frozen=True)
class SyncStatus:
    """State of the synchronisation with an explanation for the user."""

    state: SyncState
    detail: str = ""


class SyncError(Exception):
    """A git command failed. The message is the output of git."""


class SyncAborted(Exception):  # noqa: N818 - not an error
    """The project is being closed, stop syncing."""


AUTH_ERRORS = re.compile(
    r"authentication failed|permission denied \(|could not read (username|password)"
    r"|host key verification failed|terminal prompts disabled|invalid username"
    r"|returned error: 40[13]|access denied",
    re.IGNORECASE,
)
OFFLINE_ERRORS = re.compile(
    r"could not resolve|name resolution|no route to host|network is (unreachable|down)"
    r"|connection (timed out|refused|reset|closed)|operation timed out|failed to connect"
    r"|couldn't connect|returned error: 5\d\d|does not appear to be a git repository",
    re.IGNORECASE,
)
REJECTED_ERRORS = re.compile(r"non-fast-forward|fetch first|\[rejected\]", re.IGNORECASE)


def classify_error(output: str, default: SyncState) -> SyncState:
    """Find out from the (English) output of git why a network command failed."""
    if AUTH_ERRORS.search(output):
        return SyncState.AUTH_FAILED
    if OFFLINE_ERRORS.search(output):
        return SyncState.OFFLINE
    return default


def _git_command(*args: str | None) -> list[str]:
    """Build a git command line, None is skipped."""
    return [git.Git.GIT_PYTHON_GIT_EXECUTABLE or "git", *(a for a in args if a)]


def _git_environment() -> dict[str, str]:
    """Environment for git: English messages, and never ask in a hidden terminal."""
    return {**os.environ, "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0", "GIT_MERGE_AUTOEDIT": "no"}


def _stop(process: subprocess.Popen[bytes], force: bool) -> None:
    """Stop git and the programs it started, for example ssh.

    Args:
        process: Process that was started with start_new_session
        force: Kill the processes instead of asking them to stop
    """
    if os.name == "nt":
        process.terminate()
        return
    # They may be gone already
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL if force else signal.SIGTERM)


def _commit_environment(repo: git.Repo) -> dict[str, str]:
    """Environment for commits.

    Without a configured name git refuses to commit. GitPython uses the name of the
    computer account then.
    """
    with repo.config_reader() as config:
        author = git.Actor.author(config)
        committer = git.Actor.committer(config)
    return {
        **_git_environment(),
        "GIT_AUTHOR_NAME": author.name or "",
        "GIT_AUTHOR_EMAIL": author.email or "",
        "GIT_COMMITTER_NAME": committer.name or "",
        "GIT_COMMITTER_EMAIL": committer.email or "",
        # File names are no patterns
        "GIT_LITERAL_PATHSPECS": "1",
    }


def _staged_files(repo: git.Repo) -> list[str]:
    """List the files with staged changes. The app itself never leaves any."""
    names = repo.git.diff("--cached", "--name-only", "--no-renames", "-z").split("\0")
    return [name for name in names if name]


def _changed_files(repo: git.Repo) -> list[str]:
    """List the tracked files with changes that are not staged."""
    names = repo.git.diff("--name-only", "--no-renames", "--ignore-submodules=dirty", "-z")
    return [name for name in names.split("\0") if name]


def _clean_output(output: bytes) -> str:
    """Decode the output of git and remove passwords from URLs."""
    return re.sub(r"://[^/@\s]+@", "://", output.decode("utf-8", "replace")).strip()


def _merge_in_progress(repo: git.Repo) -> bool:
    """Return True while a merge or rebase is unfinished."""
    git_dir = pathlib.Path(repo.git_dir)
    return any((git_dir / name).exists() for name in ("MERGE_HEAD", "rebase-merge", "rebase-apply"))


def _tracks(repo: git.Repo, remote: git.Remote) -> bool:
    """Return True if the current branch has its upstream on this remote."""
    tracking = repo.active_branch.tracking_branch()
    return tracking is not None and tracking.remote_name == remote.name


def _remote_ref(repo: git.Repo, remote: git.Remote) -> str | None:
    """Return the remote-tracking branch to compare with, None if it does not exist."""
    branch = repo.active_branch
    tracking = branch.tracking_branch()
    if tracking is not None and tracking.remote_name == remote.name:
        ref = str(tracking.path)
    else:
        ref = f"refs/remotes/{remote.name}/{branch.name}"
    try:
        repo.git.rev_parse("--verify", "--quiet", ref)
    except git.GitCommandError:
        return None
    return ref


def _count_commits(repo: git.Repo, commits: str) -> int:
    """Count the commits in a range."""
    return int(repo.git.rev_list("--count", commits))


class LocalChanges:
    """Commits files and guards everything that changes the local repository."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        # Files whose commit failed, with the commit message. They are tried again
        self._failed: dict[str, str] = {}
        self._last_error = ""

    def commit(self, repo: git.Repo, file_name: str, message: str) -> bool:
        """Commit one file, and nothing else that is staged.

        Returns:
            False if that is not possible right now
        """
        return self.commit_files(repo, [file_name], message)

    def commit_files(self, repo: git.Repo, file_names: list[str], message: str) -> bool:
        """Commit several files together, and nothing else that is staged.

        If this fails, commit_all() tries again, but with one commit for each file.

        Returns:
            False if that is not possible right now
        """
        names = ", ".join(file_names)
        with self.lock:
            self._failed.update(dict.fromkeys(file_names, message))
            if _merge_in_progress(repo):
                logger.warning(f"Unfinished merge, {names} not committed")
                return False
            try:
                env = _commit_environment(repo)
                known = []
                for file_name in file_names:
                    tracked = repo.git.ls_files("--", file_name, env=env)
                    exists = (pathlib.Path(repo.working_dir) / file_name).exists()
                    if exists and not tracked:
                        # Only announces the file. If the commit fails, it counts as a normal
                        # change and not as a staged one, so the next sync tries it again
                        repo.git.add("--intent-to-add", "--force", "--", file_name, env=env)
                    if exists or tracked:
                        known.append(file_name)
                if known and repo.git.status("--porcelain", "--", *known, env=env):
                    options = ("--only", "--no-gpg-sign", "--quiet", "-m", message)
                    repo.git.commit(*options, "--", *known, env=env)
            except Exception as e:
                logger.error(f"Error committing {names}: {e}")
                self._last_error = str(e)
                return False
            for file_name in file_names:
                del self._failed[file_name]
            return True

    def commit_all(self, repo: git.Repo) -> None:
        """Commit files that failed before and changes made outside of the app.

        Files with staged changes are left alone: somebody prepares a commit with git.
        Untracked files are left alone as well, they may not be meant for the server.
        """
        with self.lock:
            if _merge_in_progress(repo):
                return
            for file_name, message in list(self._failed.items()):
                if (pathlib.Path(repo.working_dir) / file_name).exists():
                    self.commit(repo, file_name, message)
                else:
                    del self._failed[file_name]
            staged = _staged_files(repo)
            for file_name in _changed_files(repo):
                if file_name not in staged:
                    self.commit(repo, file_name, f"Update file {file_name}")

    def has_failed(self) -> bool:
        """Return True if the commit of a file failed and was not repeated yet."""
        return bool(self._failed)

    def problem(self, repo: git.Repo) -> SyncStatus | None:
        """Return why changes are not committed, None if everything is."""
        with self.lock:
            if _merge_in_progress(repo):
                return SyncStatus(
                    SyncState.CONFLICT,
                    "A merge or rebase in this project is not finished. New changes are "
                    "saved, but not committed. Please finish it with git.",
                )
            staged = _staged_files(repo)
            if self._failed or set(_changed_files(repo)) - set(staged):
                names = ", ".join(sorted(self._failed))
                reason = f"\n{names}\n{self._last_error}" if self._failed else ""
                return SyncStatus(
                    SyncState.UNCOMMITTED,
                    "Some changes are saved, but could not be committed. This is tried "
                    f"again with the next sync.{reason}",
                )
            if staged:
                names = "\n".join(staged)
                return SyncStatus(
                    SyncState.UNCOMMITTED,
                    "These files were staged with git outside of the app. They are left "
                    f"as they are, please commit them with git:\n{names}",
                )
        return None


class GitWorker(QtCore.QObject):
    """Syncs with the remotes in a separate thread.

    Signals:
        status_changed: The state of the synchronisation changed (SyncStatus)
        notes_updated: Changes from a remote were merged
    """

    status_changed = QtCore.Signal(object)
    notes_updated = QtCore.Signal()

    def __init__(self, local: LocalChanges) -> None:
        super().__init__()
        self.local = local
        # Set while a push waits in the queue, further ones are not needed
        self.push_queued = threading.Event()
        self._results: dict[str, SyncStatus] = {}
        self._lock = threading.Lock()
        self._process: subprocess.Popen[bytes] | None = None
        self._aborted = False

    def _run_git(self, repo: git.Repo, *args: str | None) -> None:
        """Run a git network command that abort() can stop.

        Args:
            repo: Repository to run in
            args: Git arguments, None is skipped

        Raises:
            SyncError: If git fails
            SyncAborted: If abort() was called
        """
        # A file instead of a pipe: ssh may outlive git and keep a pipe open
        with tempfile.TemporaryFile() as output:
            with self._lock:
                if self._aborted:
                    raise SyncAborted()
                self._process = subprocess.Popen(  # noqa: S603 - fixed command, no shell
                    _git_command(*args),
                    cwd=repo.working_dir,
                    env=_git_environment(),
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    # A group of its own, so that abort() can stop ssh as well. It also
                    # keeps ssh from asking questions in the terminal of the app
                    start_new_session=True,
                )
            returncode = self._process.wait()
            if returncode != 0:
                if self._aborted:
                    # Git is gone, what it started may not be
                    _stop(self._process, force=True)
                    raise SyncAborted()
                output.seek(0)
                raise SyncError(_clean_output(output.read()))

    def abort(self, force: bool = False) -> None:
        """Stop the running network command. Called from the main thread.

        Args:
            force: Kill git instead of asking it to stop
        """
        with self._lock:
            self._aborted = True
            if self._process and self._process.poll() is None:
                _stop(self._process, force)

    @QtCore.Slot(str)
    def do_sync(self, project_path: str) -> None:
        """Commit leftovers, then fetch, merge and push for all remotes.

        Args:
            project_path: Path to the git repository
        """
        self._for_all_remotes(project_path, self._sync_remote)

    @QtCore.Slot(str)
    def do_push(self, project_path: str) -> None:
        """Push new commits to all remotes.

        Args:
            project_path: Path to the git repository
        """
        self.push_queued.clear()
        self._for_all_remotes(project_path, self._push_to_remote)

    def _for_all_remotes(
        self, project_path: str, action: Callable[[git.Repo, git.Remote], SyncStatus]
    ) -> None:
        """Run an action for each remote and report the result."""
        try:
            repo = git.Repo(project_path)
            remotes = list(repo.remotes)
            if remotes:
                self.status_changed.emit(SyncStatus(SyncState.RUNNING))
            self.local.commit_all(repo)
            results = {}
            for remote in remotes:
                # An error with one remote does not stop the others
                try:
                    if not repo.head.is_detached or _merge_in_progress(repo):
                        results[remote.name] = action(repo, remote)
                        continue
                except TypeError:
                    # GitPython found no branch: somebody changed it during the sync
                    if not repo.head.is_detached:
                        raise
                results[remote.name] = SyncStatus(
                    SyncState.FAILED,
                    "No branch is checked out in this project. Your changes are saved here, "
                    "but not synced. Please check out a branch with git, for example with\n"
                    "git switch main",
                )
            self._results = results
            self.status_changed.emit(self._summary(repo))
        except SyncAborted:
            logger.info("Background sync aborted")
        except Exception as e:
            logger.exception("Background sync failed")
            self.status_changed.emit(SyncStatus(SyncState.FAILED, str(e)))

    def _summary(self, repo: git.Repo) -> SyncStatus:
        """Combine the results of all remotes, the most serious one counts."""
        states = [status.state for status in self._results.values()]
        details = [f"{name}: {s.detail or s.state.value}" for name, s in self._results.items()]
        problem = self.local.problem(repo)
        if problem:
            states.append(problem.state)
            details.insert(0, problem.detail)
        if not states:
            return SyncStatus(SyncState.NO_REMOTE)
        return SyncStatus(max(states, key=lambda s: s.severity), "\n\n".join(details))

    def _sync_remote(self, repo: git.Repo, remote: git.Remote) -> SyncStatus:
        """Fetch, merge and push for one remote."""
        try:
            # --prune: notice when the branch no longer exists on the server
            self._run_git(repo, "fetch", "--prune", remote.name)
        except SyncError as e:
            logger.warning(f"Git fetch error for remote {remote.name}: {e}")
            state = classify_error(str(e), SyncState.FAILED)
            return SyncStatus(state, f"{self._waiting(repo, remote)}{e}")
        problem = self._merge(repo, remote)
        if problem:
            return problem
        self._results.pop(remote.name, None)
        return self._push_to_remote(repo, remote)

    def _merge(self, repo: git.Repo, remote: git.Remote) -> SyncStatus | None:
        """Merge the fetched commits of a remote. Returns the problem, if any.

        A conflicting merge is rolled back. Otherwise the conflict markers would stay
        in the notes and be committed and pushed as regular changes.
        """
        with self.local.lock:
            if _merge_in_progress(repo):
                return SyncStatus(SyncState.CONFLICT, "Skipped, a merge is not finished.")
            ref = _remote_ref(repo, remote)
            if ref is None or (repo.head.is_valid() and _count_commits(repo, f"HEAD..{ref}") == 0):
                return None
            self.local.commit_all(repo)

            # Pulling from the own repository is a merge or rebase, as configured
            args = ["pull", None if self._has_pull_config(repo) else "--no-rebase", ".", ref]
            result = subprocess.run(  # noqa: S603 - fixed command, no shell
                _git_command(*args),
                cwd=repo.working_dir,
                env=_git_environment(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
            if result.returncode == 0:
                self.notes_updated.emit()
                return None

            output = _clean_output(result.stdout)
            logger.warning(f"Merging changes of {remote.name} failed: {output}")
            if not _merge_in_progress(repo):
                return SyncStatus(SyncState.FAILED, output)
            files = repo.git.diff("--name-only", "--diff-filter=U", "-z").split("\0")
            if (pathlib.Path(repo.git_dir) / "MERGE_HEAD").exists():
                repo.git.merge("--abort")
            else:
                repo.git.rebase("--abort")
            logger.warning("The merge was rolled back")
            names = "\n".join(name for name in files if name)
            return SyncStatus(
                SyncState.CONFLICT,
                "These pages were changed here and on the server. Your version is "
                f"unchanged, the other one is on the server:\n{names}",
            )

    @staticmethod
    def _has_pull_config(repo: git.Repo) -> bool:
        """Return True if the user chose how to combine diverged branches."""
        pattern = rf"^(pull\.(rebase|ff)|branch\.{re.escape(repo.active_branch.name)}\.rebase)$"
        try:
            return bool(repo.git.config("--get-regexp", pattern))
        except git.GitCommandError:
            return False

    @staticmethod
    def _unpushed(repo: git.Repo, remote: git.Remote) -> int:
        """Count the commits that are not on the remote yet."""
        if repo.head.is_detached or not repo.head.is_valid():
            return 0
        ref = _remote_ref(repo, remote)
        return _count_commits(repo, f"{ref}..HEAD" if ref else "HEAD")

    def _waiting(self, repo: git.Repo, remote: git.Remote) -> str:
        """Describe the commits that are not on the remote yet."""
        count = self._unpushed(repo, remote)
        return f"{count} commit(s) not on the server yet.\n" if count else ""

    def _push_to_remote(self, repo: git.Repo, remote: git.Remote) -> SyncStatus:
        """Push new commits to one remote."""
        previous = self._results.get(remote.name)
        if _merge_in_progress(repo):
            return SyncStatus(SyncState.CONFLICT, "Skipped, a merge is not finished.")
        if not self._unpushed(repo, remote):
            return previous or SyncStatus(SyncState.SYNCED)
        # The branch has to be named if it does not track this remote
        branch = None if _tracks(repo, remote) else repo.active_branch.name
        try:
            self._run_git(repo, "push", remote.name, branch)
        except SyncError as e:
            logger.warning(f"Git push error for remote {remote.name}: {e}")
            waiting = self._waiting(repo, remote)
            if REJECTED_ERRORS.search(str(e)):
                if previous and previous.state is SyncState.CONFLICT:
                    return previous
                return SyncStatus(
                    SyncState.PUSH_FAILED,
                    f"{waiting}The server has newer changes. Sync to load them.\n{e}",
                )
            return SyncStatus(classify_error(str(e), SyncState.PUSH_FAILED), f"{waiting}{e}")
        return SyncStatus(SyncState.SYNCED)


class NoteGit(QtCore.QObject):
    """Git access for one project.

    Signals:
        trigger_push: Triggers a background push operation
        trigger_sync: Triggers fetch, merge and push in the background
        status_changed: The state of the synchronisation changed (SyncStatus)
        notes_updated: Changes from a remote were merged
    """

    # Signals to trigger worker in other thread
    trigger_push = QtCore.Signal(str)
    trigger_sync = QtCore.Signal(str)
    status_changed = QtCore.Signal(object)
    notes_updated = QtCore.Signal()

    def __init__(self, project_path: str) -> None:
        """Initialize Git wrapper for given project path.

        Args:
            project_path: Path to the project directory

        Raises:
            Exception: If the repository cannot be opened or initialized
        """
        super().__init__()

        logger.info(f"Initializing git wrapper for path {project_path}")
        self.project_path = project_path
        # A new repository has no remote yet, so there is nothing to pull
        is_new = False

        try:
            self.repo = git.Repo(project_path)
        except git.exc.InvalidGitRepositoryError:
            logger.info(f"No git repository found at {project_path}, initializing new one")
            self.repo = self.init_git(project_path)
            is_new = True

        self.local = LocalChanges()
        self.status = SyncStatus(SyncState.PENDING if self.repo.remotes else SyncState.NO_REMOTE)

        # Setup worker thread
        self.git_thread = QtCore.QThread()
        self.git_worker = GitWorker(self.local)
        self.git_worker.moveToThread(self.git_thread)

        # Connect trigger signals to worker slots
        self.trigger_sync.connect(self.git_worker.do_sync)
        self.trigger_push.connect(self.git_worker.do_push)

        # Connect result signals
        self.git_worker.status_changed.connect(self._set_status)
        self.git_worker.notes_updated.connect(self.notes_updated)

        # Start thread
        self.git_thread.start()

        if not is_new:
            logger.info("Repository loaded successfully")
            self.sync()

    @QtCore.Slot(object)
    def _set_status(self, status: SyncStatus) -> None:
        """Remember and announce the state of the synchronisation."""
        if not status.state.is_problem and self.local.has_failed():
            # The worker checked this before a commit failed, and its message comes late
            status = self.local.problem(self.repo) or status
        logger.info(f"Sync status: {status.state.name} {status.detail}")
        self.status = status
        self.status_changed.emit(status)

    def sync(self) -> None:
        """Commit leftovers, fetch, merge and push in the background."""
        self.trigger_sync.emit(self.project_path)

    def get_remotes(self) -> list[dict[str, str]]:
        """List all remotes as dicts with 'name' and 'url'."""
        try:
            return [{"name": r.name, "url": r.url} for r in self.repo.remotes]
        except Exception as e:
            logger.error(f"Error listing remotes: {e}")
            return []

    def add_remote(self, name: str, url: str) -> bool:
        """Add a remote. Returns False if it exists or is invalid."""
        try:
            with self.local.lock:
                self.repo.create_remote(name, url)
            return True
        except Exception as e:
            logger.error(f"Error adding remote {name}: {e}")
            return False

    def update_remote_url(self, name: str, url: str) -> bool:
        """Change the URL of an existing remote."""
        try:
            with self.local.lock:
                self.repo.remote(name).set_url(url)
            return True
        except Exception as e:
            logger.error(f"Error updating remote {name}: {e}")
            return False

    def remove_remote(self, name: str) -> bool:
        """Remove an existing remote."""
        try:
            with self.local.lock:
                self.repo.delete_remote(self.repo.remote(name))
            return True
        except Exception as e:
            logger.error(f"Error removing remote {name}: {e}")
            return False

    def get_git_config(self) -> dict[str, str]:
        """Return the effective user.name and user.email."""
        try:
            with self.repo.config_reader() as reader:
                return {
                    f"user.{key}": str(reader.get_value("user", key, ""))
                    for key in ("name", "email")
                }
        except Exception as e:
            logger.error(f"Error reading git config: {e}")
            return {}

    def set_git_config(self, name: str, email: str) -> bool:
        """Store user name and email for this repository only."""
        try:
            with self.local.lock, self.repo.config_writer() as writer:
                writer.set_value("user", "name", name)
                writer.set_value("user", "email", email)
            return True
        except Exception as e:
            logger.error(f"Error writing git config: {e}")
            return False

    def get_file_history(self, file_path: str, max_count: int = 100) -> list[dict[str, str]]:
        """List the commits that changed a file, newest first, also under its older names.

        Args:
            file_path: Relative path of the file
            max_count: Maximum number of commits to retrieve

        Returns:
            Dicts with hash, full_hash, date, author, message and path, the name at that time
        """
        try:
            log = self.repo.git.log(
                "--pretty=format:%x1e%h%x1f%H%x1f%ad%x1f%an%x1f%s%x1f",
                "--date=format:%Y-%m-%d %H:%M",
                "--follow",
                # Adapting its links can change most of a short page that was moved
                "-M10%",
                "--name-only",
                "-z",
                f"-n{max_count}",
                "--",
                file_path,
            )
        except Exception as e:
            logger.error(f"Error reading history of {file_path}: {e}")
            return []
        keys = ("hash", "full_hash", "date", "author", "message", "path")
        result = []
        # A message may contain any character, so look for the hash as well
        for entry in re.split(r"\x1e(?=[0-9a-f]+\x1f[0-9a-f]{40,64}\x1f)", log)[1:]:
            *values, rest = entry.split("\x1f", 4)
            message, _, path = rest.rpartition("\x1f")
            values += [message, path.strip("\0\n") or file_path]
            result.append(dict(zip(keys, values, strict=True)))
        return result

    def get_file_at_commit(self, file_path: str, commit_hash: str) -> str | None:
        """Return the file content at a commit, or None if not available."""
        try:
            return str(self.repo.git.show(f"{commit_hash}:{pathlib.Path(file_path).as_posix()}"))
        except Exception as e:
            logger.error(f"Error reading {file_path} at {commit_hash}: {e}")
            return None

    def get_file_diff(
        self, file_path: str, old_commit: str, new_commit: str | None, old_path: str | None = None
    ) -> str:
        """Diff a file between two commits, or against the working tree (None).

        Args:
            file_path: Relative path of the file
            old_commit: Older version
            new_commit: Newer version
            old_path: Path in the older version if the file was renamed
        """
        commits = [old_commit] if new_commit is None else [old_commit, new_commit]
        try:
            if old_path and old_path != file_path:
                old_version = f"{old_commit}:{old_path}"
                if new_commit is None:
                    return str(self.repo.git.diff(old_version, "--", file_path))
                return str(self.repo.git.diff(old_version, f"{new_commit}:{file_path}"))
            return str(self.repo.git.diff(*commits, "--", file_path))
        except Exception as e:
            logger.error(f"Error diffing {file_path}: {e}")
            return f"Comparison failed:\n{e}"

    @staticmethod
    def init_git(project_path: str) -> git.Repo:
        """Initialize a new git repository.

        Args:
            project_path: Path where to initialize the repository

        Returns:
            The new repository
        """
        logger.info(f"Initializing git in path {project_path}")
        repo = git.Repo.init(project_path)

        # Copy template .gitignore
        script_dir = pathlib.Path(__file__).parent.resolve()
        template_gitignore = script_dir / "data" / "template_gitignore"
        target_gitignore = pathlib.Path(project_path) / ".gitignore"

        try:
            if target_gitignore.exists():
                logger.info("Keeping the existing .gitignore")
            elif template_gitignore.exists():
                logger.info(f"Copying gitignore {template_gitignore} -> {target_gitignore}")
                shutil.copy(template_gitignore, target_gitignore)
                repo.index.add([str(target_gitignore)])
            else:
                logger.warning(f"Template gitignore not found at {template_gitignore}")

            repo.index.commit("Initial commit")
        except Exception as e:
            logger.error(f"Error during git initialization: {e}")
            raise
        return repo

    def add_file(self, file_name: str) -> bool:
        """Add a new file to git and commit.

        Args:
            file_name: Relative path of the file to add

        Returns:
            False if the commit failed. The status then has the reason
        """
        return self._commit(file_name, f"Add file {file_name}")

    def update_file(self, file_name: str) -> bool:
        """Update an existing file in git and commit.

        Args:
            file_name: Relative path of the file to update

        Returns:
            False if the commit failed. The status then has the reason
        """
        return self._commit(file_name, f"Update file {file_name}")

    def _commit(self, file_name: str, message: str) -> bool:
        """Commit a file and push it in the background."""
        logger.info(message)
        return self._announce(self.local.commit(self.repo, file_name, message))

    def change_files(
        self, prepare: Callable[[list[str]], Change], message: str
    ) -> tuple[Change, bool]:
        """Change several files at once and commit them together. No sync comes in between.

        Args:
            prepare: Gets the files of the project and returns what to change
            message: Commit message

        Returns:
            What was changed, and False if the commit failed. The status then has the reason

        Raises:
            ValueError: If this is not possible right now, with an explanation
            OSError: If a file could not be changed. Nothing is changed then
        """
        logger.info(message)
        with self.local.lock:
            if _merge_in_progress(self.repo):
                raise ValueError("A merge or rebase is not finished. Please finish it with git.")
            change = prepare(self.list_all_files())
            staged = sorted(set(_staged_files(self.repo)) & set(change.files))
            if staged:
                raise ValueError(
                    "These files were staged with git outside of the app. Please commit them "
                    "first:\n" + "\n".join(staged)
                )
            change.apply(pathlib.Path(self.project_path))
            committed = self.local.commit_files(self.repo, change.files, message)
        return change, self._announce(committed)

    def _announce(self, committed: bool) -> bool:
        """Push a new commit in the background, or show why there is none."""
        if committed:
            if self.repo.remotes:
                self._set_status(SyncStatus(SyncState.PENDING))
            self.push()
            return True
        problem = self.local.problem(self.repo)
        if problem:
            self._set_status(problem)
        return False

    def push(self) -> None:
        """Push in the background. Commits made until it starts are included."""
        if not self.git_worker.push_queued.is_set():
            self.git_worker.push_queued.set()
            self.trigger_push.emit(self.project_path)

    def list_all_files(self) -> list[str]:
        """List all files tracked by git.

        Returns:
            List of file paths relative to repository root
        """
        try:
            # -z: without it, git escapes names with umlauts
            files = self.repo.git.ls_files("-z").split("\0")
            return [f for f in files if f]  # Filter empty strings
        except Exception as e:
            logger.error(f"Error listing files: {e}")
            return []

    def get_commit_log(self, max_count: int = 50) -> str:
        """Get formatted commit log.

        Args:
            max_count: Maximum number of commits to retrieve

        Returns:
            Formatted string with commit history
        """
        try:
            log_format = "%h %ad | %s (%an)"
            date_format = "%Y-%m-%d %H:%M"
            log_string: str = self.repo.git.log(
                f"--pretty=format:{log_format}", f"--date=format:{date_format}", f"-n{max_count}"
            )
            return log_string
        except Exception as e:
            logger.error(f"Error retrieving git log: {e}")
            return f"Error retrieving log:\n{e}"

    def cleanup(self) -> None:
        """Clean shutdown of git thread. Must be called when closing the application."""
        logger.info("Shutting down Git thread...")

        # Disconnect all signals to prevent further operations
        try:
            self.trigger_sync.disconnect()
            self.trigger_push.disconnect()
        except TypeError:
            pass  # Already disconnected

        # Request thread to quit
        self.git_thread.quit()

        # Stop the git process if it takes too long, e.g. server not reachable.
        # Never QThread.terminate(): that kills Python code at a random point.
        if not self.git_thread.wait(SHUTDOWN_GRACE_MS):
            logger.warning("Git is still syncing, aborting. It is repeated on next start.")
            self.git_worker.abort()
            if not self.git_thread.wait(2000):
                self.git_worker.abort(force=True)
                self.git_thread.wait()

        logger.info("Git thread shut down successfully")
