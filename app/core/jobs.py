"""Background jobs: agents run in a thread, so the UI never freezes (R7, R8, R12).

- One job at a time per project (R12): submitting while one runs raises JobBusyError.
- The job reports progress text; the UI polls it.
- A failed job keeps a readable error message and can be retried (R8).

The registry lives in this process, so jobs survive page reloads (the UI reads them
through the API).
"""

from __future__ import annotations

import asyncio
import inspect
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from app import config
from app.core.cache import CacheMissError
from app.core.llm import LLMError
from app.core.workspace import WorkspaceError

Progress = Callable[[str], None]
JobFunction = Callable[[Progress], Any]  # may also be an async function


class JobBusyError(RuntimeError):
    """Another job is still running for this project (R12)."""


@dataclass
class Job:
    id: str
    label: str
    status: Literal["running", "done", "failed"] = "running"
    progress: str = ""
    error: str | None = None
    result: Any = None
    started: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    finished: str | None = None


def readable_error(error: BaseException) -> str:
    """A message the developer can act on (R8). Our own errors are already readable."""
    if isinstance(error, LLMError | WorkspaceError | config.MissingAPIKeyError | CacheMissError):
        return str(error)
    # Also ours, and written for the developer: "Docker isn't running, please start Docker
    # Desktop." (found in the check after step 21: it came wrapped as "unexpected").
    from app.tools.plantuml import RendererUnavailable
    from app.tools.sandbox import SandboxError

    if isinstance(error, SandboxError | RendererUnavailable):
        return str(error)
    return f"Something unexpected went wrong ({type(error).__name__}: {error})."


class JobRunner:
    _registry: dict[str, JobRunner] = {}
    _registry_lock = threading.Lock()

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._job: Job | None = None
        self._last: tuple[str, JobFunction] | None = None  # for retry
        self._thread: threading.Thread | None = None

    @classmethod
    def for_workspace(cls, root: Path) -> JobRunner:
        key = str(Path(root).resolve())
        with cls._registry_lock:
            if key not in cls._registry:
                cls._registry[key] = cls()
            return cls._registry[key]

    # ------------------------------------------------------------ state

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._job is not None and self._job.status == "running"

    def current(self) -> Job | None:
        """The running job, or the last one that finished (until dismissed)."""
        with self._lock:
            return self._job

    def dismiss(self) -> None:
        """Hide a finished job's result/error in the UI."""
        with self._lock:
            if self._job is not None and self._job.status != "running":
                self._job = None

    # ------------------------------------------------------------ run

    def submit(self, label: str, function: JobFunction) -> Job:
        with self._lock:
            if self._job is not None and self._job.status == "running":
                raise JobBusyError(
                    f"Please wait: {self._job.label!r} is still running (one job at a time)."
                )
            job = Job(id=uuid.uuid4().hex[:8], label=label, progress="Starting …")
            self._job = job
            self._last = (label, function)
        self._thread = threading.Thread(target=self._run, args=(job, function), daemon=True)
        self._thread.start()
        return job

    def retry(self) -> Job:
        if self._last is None:
            raise RuntimeError("There is nothing to retry.")
        label, function = self._last
        return self.submit(label, function)

    def wait(self, timeout: float = 30) -> Job | None:
        """Block until the current job is finished (for tests and scripts)."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return self.current()

    def _run(self, job: Job, function: JobFunction) -> None:
        def progress(text: str) -> None:
            with self._lock:
                job.progress = text

        try:
            if inspect.iscoroutinefunction(function):
                result = asyncio.run(function(progress))
            else:
                result = function(progress)
        except Exception as error:  # every failure becomes a readable message (R8)
            with self._lock:
                job.status, job.error = "failed", readable_error(error)
                job.finished = datetime.now(UTC).isoformat(timespec="seconds")
            return
        with self._lock:
            job.status, job.result = "done", result
            job.finished = datetime.now(UTC).isoformat(timespec="seconds")
