# Copyright 2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Slow work next to the user interface, so that the windows keep responding."""

import concurrent.futures
import contextlib
import logging
from collections.abc import Callable

from PySide6 import QtCore

logger = logging.getLogger(__name__)

# asciidoc-py can only convert one page at a time, so more threads would not help
_executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="pages")


class Task(QtCore.QObject):
    """A function that runs in another thread.

    Signals:
        finished: Emitted in the thread of the receiver, also after an error
    """

    finished = QtCore.Signal()

    def __init__(self, function: Callable[[], str]) -> None:
        super().__init__()
        self._future = _executor.submit(function)

    def start(self, callback: Callable[[], None]) -> None:
        """Call a method of a QObject in its thread when the function is done."""
        self.finished.connect(callback, QtCore.Qt.ConnectionType.QueuedConnection)
        self._future.add_done_callback(self._emit)

    def _emit(self, _future: concurrent.futures.Future[str]) -> None:
        # The windows may be gone already
        with contextlib.suppress(RuntimeError):
            self.finished.emit()

    def done(self) -> bool:
        """Check whether result() returns immediately."""
        return self._future.done()

    def result(self) -> str:
        """Wait for the function and return its result or raise its exception."""
        return self._future.result()

    def cancel(self) -> None:
        """Forget the task. The function does not run if it has not started yet."""
        with contextlib.suppress(RuntimeError):
            self.finished.disconnect()
        self._future.cancel()
