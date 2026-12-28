# Copyright [2025] [ecki]
# SPDX-License-Identifier: Apache-2.0

"""
Git wrapper for notebook application with thread-safe operations.
"""
import git
import logging
import pathlib
import shutil
import subprocess
import tempfile
import threading
from typing import Dict, List, Optional
from PySide6 import QtCore

logger = logging.getLogger(__name__)

# How long closing a project waits for a running push or pull
SHUTDOWN_GRACE_MS = 2000


class SyncError(Exception):
    """A git network command failed."""


class SyncAborted(Exception):
    """The project is being closed, stop syncing."""


def _merge_in_progress(repo: git.Repo) -> bool:
    """Return True while a merge or rebase is unfinished."""
    git_dir = pathlib.Path(repo.git_dir)
    return any(
        (git_dir / name).exists()
        for name in ("MERGE_HEAD", "rebase-merge", "rebase-apply")
    )


def _refspec(repo: git.Repo, remote: git.Remote) -> Optional[str]:
    """
    Return the branch to name explicitly when syncing with a remote.

    None means the current branch already tracks this remote, so git knows
    what to do. Remotes without tracking information need the branch name.
    """
    if repo.head.is_detached:
        return None
    branch = repo.active_branch
    tracking = branch.tracking_branch()
    if tracking is not None and tracking.remote_name == remote.name:
        return None
    return branch.name


class GitWorker(QtCore.QObject):
    """
    Worker that runs in a separate thread for slow Git network operations.
    """
    # Signals for results
    push_finished = QtCore.Signal()
    push_failed = QtCore.Signal(str)
    pull_finished = QtCore.Signal()
    pull_failed = QtCore.Signal(str)
    # A single remote could not be synchronised (user readable message)
    remote_failed = QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()
        self._process: Optional[subprocess.Popen] = None
        self._aborted = False

    def _run_git(self, repo: git.Repo, *args: Optional[str]) -> None:
        """
        Run a git network command that abort() can stop.

        Args:
            repo: Repository to run in
            args: Git arguments, None is skipped

        Raises:
            SyncError: If git fails
            SyncAborted: If abort() was called
        """
        command = [git.Git.GIT_PYTHON_GIT_EXECUTABLE or "git", *(a for a in args if a)]
        # A file instead of a pipe: ssh may outlive git and keep a pipe open
        with tempfile.TemporaryFile() as output:
            with self._lock:
                if self._aborted:
                    raise SyncAborted()
                self._process = subprocess.Popen(
                    command,
                    cwd=repo.working_dir,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            returncode = self._process.wait()
            if returncode != 0:
                if self._aborted:
                    raise SyncAborted()
                output.seek(0)
                raise SyncError(output.read().decode("utf-8", "replace").strip())

    def abort(self, force: bool = False) -> None:
        """
        Stop the running git command. Called from the main thread.

        Args:
            force: Kill git instead of asking it to stop
        """
        with self._lock:
            self._aborted = True
            if self._process and self._process.poll() is None:
                if force:
                    self._process.kill()
                else:
                    self._process.terminate()

    @QtCore.Slot(str)
    def do_pull(self, project_path: str) -> None:
        """
        Executes 'git pull' for all remotes.
        
        Args:
            project_path: Path to the git repository
        """
        try:
            repo = git.Repo(project_path)
            if not repo.remotes:
                logger.info("No remotes configured, skipping pull")
                self.pull_finished.emit()
                return
                
            if _merge_in_progress(repo):
                self.remote_failed.emit(
                    "Unfertiger Merge im Projekt, bitte zuerst mit git auflösen"
                )
                self.pull_finished.emit()
                return

            for remote in repo.remotes:
                try:
                    logger.debug(f"Pulling from {remote.name} in background...")
                    self._run_git(repo, "pull", remote.name, _refspec(repo, remote))
                    if self._has_unpushed_commits(repo, remote):
                        # Left over from a push that failed or was aborted
                        self._run_git(repo, "push", remote.name)
                except SyncError as e:
                    # Error with one remote shouldn't abort the entire pull
                    logger.warning(f"Git pull error for remote {remote.name}: {e}")
                    self._abort_merge(repo)
                    self.remote_failed.emit(f"Sync mit '{remote.name}' fehlgeschlagen")
            self.pull_finished.emit()
        except SyncAborted:
            self._abort_merge(repo)
            logger.info("Background pull aborted")
        except Exception as e:
            logger.error(f"Failed to run background pull: {e}")
            self.pull_failed.emit(str(e))

    @staticmethod
    def _has_unpushed_commits(repo: git.Repo, remote: git.Remote) -> bool:
        """Return True if the branch is ahead of its upstream on this remote."""
        if repo.head.is_detached or _refspec(repo, remote) is not None:
            return False
        return any(repo.iter_commits("@{upstream}..HEAD", max_count=1))

    @staticmethod
    def _abort_merge(repo: git.Repo) -> None:
        """
        Undo a conflicting pull.

        Otherwise the conflict markers would stay in the notes and be committed
        and pushed as regular changes.
        """
        if not _merge_in_progress(repo):
            return
        if (pathlib.Path(repo.git_dir) / "MERGE_HEAD").exists():
            repo.git.merge("--abort")
        else:
            repo.git.rebase("--abort")
        logger.warning("Pull caused conflicts and was rolled back")

    @QtCore.Slot(str)
    def do_push(self, project_path: str) -> None:
        """
        Executes 'git push' for all remotes.
        
        Args:
            project_path: Path to the git repository
        """
        try:
            repo = git.Repo(project_path)
            if not repo.remotes:
                logger.info("No remotes configured, skipping push")
                self.push_finished.emit()
                return
                
            for remote in repo.remotes:
                try:
                    logger.debug(f"Pushing to {remote.name} in background...")
                    self._run_git(repo, "push", remote.name, _refspec(repo, remote))
                except SyncError as e:
                    logger.warning(f"Git push error for remote {remote.name}: {e}")
                    self.remote_failed.emit(f"Push zu '{remote.name}' fehlgeschlagen")
            self.push_finished.emit()
        except SyncAborted:
            logger.info("Background push aborted")
        except Exception as e:
            logger.error(f"Failed to run background push: {e}")
            self.push_failed.emit(str(e))


class NoteGit(QtCore.QObject):
    """
    Main Git wrapper class with thread-safe operations.
    
    Signals:
        trigger_push: Triggers a background push operation
        trigger_pull: Triggers a background pull operation
        sync_failed: A remote could not be synchronised (str: message)
    """
    # Signals to trigger worker in other thread
    trigger_push = QtCore.Signal(str)
    trigger_pull = QtCore.Signal(str)
    sync_failed = QtCore.Signal(str)

    def __init__(self, project_path: str):
        """
        Initialize Git wrapper for given project path.
        
        Args:
            project_path: Path to the project directory
            
        Raises:
            ImportError: If repository cannot be initialized
        """
        super().__init__()

        logger.info(f"Initializing git wrapper for path {project_path}")
        self.project_path = project_path
        self.repo: Optional[git.Repo] = None
        self.repo_load_ok = False

        try:
            self.repo = git.Repo(project_path)
            self.repo_load_ok = True
        except git.exc.InvalidGitRepositoryError:
            logger.info(f"No git repository found at {project_path}, initializing new one")
            self.init_git(project_path)

        if not self.repo:
            raise ImportError(f"Failed to initialize git repository at {project_path}")

        # Setup worker thread
        self.git_thread = QtCore.QThread()
        self.git_worker = GitWorker()
        self.git_worker.moveToThread(self.git_thread)

        # Connect trigger signals to worker slots
        self.trigger_pull.connect(self.git_worker.do_pull)
        self.trigger_push.connect(self.git_worker.do_push)

        # Connect result signals
        self.git_worker.push_finished.connect(
            lambda: logger.info("Background push finished")
        )
        self.git_worker.push_failed.connect(
            lambda err: logger.error(f"Background push failed: {err}")
        )
        self.git_worker.pull_finished.connect(self.on_pull_finished)
        self.git_worker.remote_failed.connect(self.sync_failed)
        self.git_worker.pull_failed.connect(
            lambda err: logger.error(f"Background pull failed: {err}")
        )

        # Start thread
        self.git_thread.start()

        if self.repo_load_ok:
            logger.info("Repository loaded successfully")
            # Start initial pull asynchronously
            self.trigger_pull.emit(self.project_path)

    def on_pull_finished(self) -> None:
        """Called when background pull completes."""
        logger.info("Background pull finished")
        self._check_dirty_git()

    def get_remotes(self) -> List[Dict[str, str]]:
        """List all remotes as dicts with 'name' and 'url'."""
        try:
            return [{"name": r.name, "url": r.url} for r in self.repo.remotes]
        except Exception as e:
            logger.error(f"Error listing remotes: {e}")
            return []

    def add_remote(self, name: str, url: str) -> bool:
        """Add a remote. Returns False if it exists or is invalid."""
        try:
            self.repo.create_remote(name, url)
            return True
        except Exception as e:
            logger.error(f"Error adding remote {name}: {e}")
            return False

    def update_remote_url(self, name: str, url: str) -> bool:
        """Change the URL of an existing remote."""
        try:
            self.repo.remote(name).set_url(url)
            return True
        except Exception as e:
            logger.error(f"Error updating remote {name}: {e}")
            return False

    def remove_remote(self, name: str) -> bool:
        """Remove an existing remote."""
        try:
            self.repo.delete_remote(self.repo.remote(name))
            return True
        except Exception as e:
            logger.error(f"Error removing remote {name}: {e}")
            return False

    def get_git_config(self) -> Dict[str, str]:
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
            with self.repo.config_writer() as writer:
                writer.set_value("user", "name", name)
                writer.set_value("user", "email", email)
            return True
        except Exception as e:
            logger.error(f"Error writing git config: {e}")
            return False

    def get_file_history(self, file_path: str, max_count: int = 100) -> List[Dict[str, str]]:
        """
        List the commits that changed a file, newest first.

        Args:
            file_path: Relative path of the file
            max_count: Maximum number of commits to retrieve

        Returns:
            Dicts with hash, full_hash, date, author and message
        """
        try:
            log = self.repo.git.log(
                "--pretty=format:%h%x1f%H%x1f%ad%x1f%an%x1f%s",
                "--date=format:%Y-%m-%d %H:%M",
                f"-n{max_count}",
                "--",
                file_path,
            )
        except Exception as e:
            logger.error(f"Error reading history of {file_path}: {e}")
            return []
        keys = ("hash", "full_hash", "date", "author", "message")
        return [dict(zip(keys, line.split("\x1f"))) for line in log.split("\n") if line]

    def get_file_at_commit(self, file_path: str, commit_hash: str) -> Optional[str]:
        """Return the file content at a commit, or None if not available."""
        try:
            return self.repo.git.show(f"{commit_hash}:{pathlib.Path(file_path).as_posix()}")
        except Exception as e:
            logger.error(f"Error reading {file_path} at {commit_hash}: {e}")
            return None

    def get_file_diff(self, file_path: str, old_commit: str, new_commit: Optional[str]) -> str:
        """Diff a file between two commits, or against the working tree (None)."""
        commits = [old_commit] if new_commit is None else [old_commit, new_commit]
        try:
            return self.repo.git.diff(*commits, "--", file_path)
        except Exception as e:
            logger.error(f"Error diffing {file_path}: {e}")
            return f"Fehler beim Vergleichen:\n{e}"

    def _check_dirty_git(self) -> None:
        """Check if git repository has uncommitted changes and commit them."""
        if not self.repo or _merge_in_progress(self.repo):
            return

        logger.info("Checking if git is dirty")
        if self.repo.is_dirty():
            logger.warning("Git repository has uncommitted changes")
            try:
                diffs = self.repo.index.diff(None)
                for diff in diffs:
                    if diff.a_path:
                        self.update_file(diff.a_path)
            except Exception as e:
                logger.error(f"Error checking dirty files: {e}")

    def init_git(self, project_path: str) -> None:
        """
        Initialize a new git repository.
        
        Args:
            project_path: Path where to initialize the repository
        """
        logger.info(f"Initializing git in path {project_path}")
        self.repo = git.Repo.init(project_path)

        # Copy template .gitignore
        script_dir = pathlib.Path(__file__).parent.resolve()
        template_gitignore = script_dir / "data" / "template_gitignore"
        target_gitignore = pathlib.Path(project_path) / ".gitignore"

        try:
            if template_gitignore.exists():
                logger.info(f"Copying gitignore {template_gitignore} -> {target_gitignore}")
                shutil.copy(template_gitignore, target_gitignore)
                self.repo.index.add([str(target_gitignore)])
            else:
                logger.warning(f"Template gitignore not found at {template_gitignore}")
                
            self.repo.index.commit("Initial commit")
            self.repo_load_ok = True
        except Exception as e:
            logger.error(f"Error during git initialization: {e}")
            raise

    def add_file(self, file_name: str) -> None:
        """
        Add a new file to git and commit.
        
        Args:
            file_name: Relative path of the file to add
        """
        if not self.repo:
            logger.error("Repository not initialized")
            return
            
        logger.info(f"Adding file {file_name} to git")
        try:
            self.repo.index.add([file_name])
            self.repo.index.commit(f"Add file {file_name}")
            self.push()
        except Exception as e:
            logger.error(f"Error adding file {file_name}: {e}")

    def update_file(self, file_name: str) -> None:
        """
        Update an existing file in git and commit.
        
        Args:
            file_name: Relative path of the file to update
        """
        if not self.repo:
            logger.error("Repository not initialized")
            return
            
        logger.info(f"Updating file {file_name}")
        try:
            self.repo.index.add([file_name])
            self.repo.index.commit(f"Update file {file_name}")
            self.push()
        except Exception as e:
            logger.error(f"Error updating file {file_name}: {e}")

    def push(self) -> None:
        """Trigger background push operation."""
        logger.debug("Triggering background push...")
        self.trigger_push.emit(self.project_path)

    def list_all_files(self) -> List[str]:
        """
        List all files tracked by git.
        
        Returns:
            List of file paths relative to repository root
        """
        if not self.repo:
            logger.error("Repository not initialized")
            return []
            
        try:
            # -z: without it, git escapes names with umlauts
            files = self.repo.git.ls_files("-z").split('\0')
            return [f for f in files if f]  # Filter empty strings
        except Exception as e:
            logger.error(f"Error listing files: {e}")
            return []

    def get_commit_log(self, max_count: int = 50) -> str:
        """
        Get formatted commit log.
        
        Args:
            max_count: Maximum number of commits to retrieve
            
        Returns:
            Formatted string with commit history
        """
        if not self.repo_load_ok or not self.repo:
            return "Git repository not loaded."
            
        try:
            log_format = "%h %ad | %s (%an)"
            date_format = "%Y-%m-%d %H:%M"
            log_string = self.repo.git.log(
                f"--pretty=format:{log_format}",
                f"--date=format:{date_format}",
                f"-n{max_count}"
            )
            return log_string
        except Exception as e:
            logger.error(f"Error retrieving git log: {e}")
            return f"Error retrieving log:\n{e}"

    def cleanup(self) -> None:
        """
        Clean shutdown of git thread. Must be called when closing the application.
        """
        logger.info("Shutting down Git thread...")
        
        # Disconnect all signals to prevent further operations
        try:
            self.trigger_pull.disconnect()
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


if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG)
    logger.info("Testing NoteGit...")
    
    # Example usage
    test_path = "/tmp/test_notebook"
    pathlib.Path(test_path).mkdir(exist_ok=True)
    
    git_wrapper = NoteGit(test_path)
    print(f"Files: {git_wrapper.list_all_files()}")
    
    # Cleanup
    git_wrapper.cleanup()
