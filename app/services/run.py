"""Running the deployed software inside the environment (step 26).

One run at a time (starting one stops the other), isolated like the smoke test (R10, R13):
the services on their own network, the developer's way in through a gateway on 127.0.0.1.
A run isn't an agent job: agents can keep working while it runs (R12). It stops on *Stop*,
when another project starts a run, when the environment closes, or after 30 minutes
without use; once the code or the deployment changes, it says it's outdated.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from app.core.deploy_check import fingerprint, read_compose, smoke_checks
from app.core.workspace import Workspace
from app.services import JobSpec, sessions
from app.tools import sandbox

IDLE_SECONDS = 30 * 60
WATCH_SECONDS = 60
Status = Literal["starting", "running", "failed", "stopping"]


@dataclass
class Target:
    service: str
    port: int
    path: str = "/"


@dataclass
class Run:
    root: Path
    status: Status = "starting"
    started: float = field(default_factory=time.time)
    last_used: float = field(default_factory=time.time)
    project: str | None = None
    command: list[str] = field(default_factory=list)
    endpoints: list[dict[str, Any]] = field(default_factory=list)
    terminals: list[str] = field(default_factory=list)
    silent: list[str] = field(default_factory=list)  # "service:port" that didn't answer
    error: str | None = None
    log: str = ""
    fingerprint: str = ""
    recorder: sessions.Recorder | None = None  # step 27: what the developer does while it runs
    services: list[str] = field(default_factory=list)  # the started services (their logs)


_runs: dict[Path, Run] = {}
_lock = threading.Lock()
_watching = False
# Set once the leftovers of an earlier environment are gone: a run started meanwhile has
# the same compose name as its leftover and would be removed with it (seen live).
_leftovers_removed = threading.Event()
_leftovers_removed.set()  # nothing to wait for unless the API's start cleans up


# ---------------------------------------------------------------- what can be run


def _container_ports(service: dict[str, Any]) -> list[int]:
    """The container ports of a compose service: "127.0.0.1:${PORT:-8000}:8000" -> 8000."""
    found = []
    for entry in [*(service.get("ports") or []), *(service.get("expose") or [])]:
        if isinstance(entry, dict):
            value = entry.get("target")
        else:
            value = str(entry).split("/")[0].rsplit(":", 1)[-1]
        if value is not None and re.fullmatch(r"\d{1,5}", str(value)):
            found.append(int(value))
    return found


def plan(folder: Path) -> dict[str, Any]:
    """What a run starts: the services that serve pages (with the smoke test's page, if it
    has one), the command line programs (run in a terminal), the other services."""
    data = read_compose(folder) or {"services": {}}
    checks = smoke_checks(folder)
    cli = sorted({c.service for c in checks if c.kind == "run"})
    targets: dict[tuple[str, int], Target] = {}
    for check in checks:
        if check.kind == "http":
            targets[(check.service, check.port)] = Target(check.service, check.port, check.path)
    for name, service in data["services"].items():
        if str(name) in cli or not isinstance(service, dict):
            continue
        for port in _container_ports(service):
            targets.setdefault((str(name), port), Target(str(name), port))
    names = [str(n) for n in data["services"]]
    start = [n for n in names if n not in cli]
    return {
        "targets": list(targets.values()),
        "terminals": cli,
        "services": None if len(start) == len(names) else start,
        "settings": [{"key": k, "example": v} for k, v in sandbox.config_keys(folder)],
    }


# ---------------------------------------------------------------- the runs


def _key(ws: Workspace) -> Path:
    return Path(ws.root).resolve()


def running_roots() -> list[Path]:
    """The projects with a run in this environment (the Gardener keeps their containers)."""
    with _lock:
        return list(_runs)


def current(ws: Workspace) -> Run | None:
    with _lock:
        return _runs.get(_key(ws))


def touch(ws: Workspace) -> None:
    """The developer uses the run (its view, its logs, its terminal): it isn't idle."""
    with _lock:
        run = _runs.get(_key(ws))
        if run:
            run.last_used = time.time()


def start(ws: Workspace, settings: dict[str, str] | None = None) -> Run:
    """Starts a run in the background (building can take minutes). Another project's run
    stops first: one at a time."""
    key = _key(ws)
    others = []
    with _lock:
        if key in _runs and _runs[key].status in ("starting", "stopping"):
            raise sandbox.SandboxError("The run is already starting or stopping.")
        others = [root for root in _runs if root != key]
        run = Run(root=key, fingerprint=fingerprint(ws))
        _runs[key] = run
    for root in others:
        _stop_root(root)
    _watch()
    folder_plan = plan(ws.root)
    run.terminals = folder_plan["terminals"]
    threading.Thread(
        target=_start, args=(ws, run, folder_plan, settings or {}), daemon=True
    ).start()
    return run


def _start(ws: Workspace, run: Run, folder_plan: dict[str, Any], settings: dict[str, str]) -> None:
    targets: list[Target] = folder_plan["targets"]
    _leftovers_removed.wait(120)
    try:
        result = sandbox.run_up(
            ws.root,
            [(t.service, t.port) for t in targets],
            services=folder_plan["services"],
            settings=settings,
        )
    except sandbox.SandboxError as error:
        result = {"ok": False, "error": str(error), "log": ""}
    except Exception as error:  # nothing fails silently (R8)
        result = {"ok": False, "error": f"The run couldn't start ({type(error).__name__}).",
                  "log": str(error)}  # fmt: skip
    with _lock:
        # Decided under the lock: _stop_root either sees "running" (and takes it down
        # itself) or has already marked it "stopping" (then it's taken down below).
        stopped = _runs.get(run.root) is not run or run.status == "stopping"
        if not stopped:
            _started(ws, run, folder_plan, result)
            return
    # Stopped while it was building (Stop, or another project's run): what compose started
    # after that is taken down here, or it would keep running, untracked (found in the
    # review of PR #2). It shows as "stopping" until then.
    try:
        sandbox.run_down(ws.root)
    except sandbox.SandboxError:
        pass
    finally:
        with _lock:
            if _runs.get(run.root) is run:
                del _runs[run.root]


def _started(ws: Workspace, run: Run, folder_plan: dict[str, Any], result: dict[str, Any]) -> None:
    """The run is up (or failed): what the view shows. Called with the lock held."""
    targets: list[Target] = folder_plan["targets"]
    if not result["ok"]:
        run.status, run.error, run.log = "failed", result["error"], result.get("log", "")
        return
    paths = {(t.service, t.port): t.path for t in targets}
    run.status, run.project, run.command = "running", result["project"], result["command"]
    started = folder_plan["services"]
    if started is None:
        started = [str(n) for n in (read_compose(ws.root) or {"services": {}})["services"]]
    run.services = started
    try:
        run.recorder = sessions.start(ws, result["project"], started)
    except (OSError, sandbox.SandboxError):
        run.recorder = None  # recording is a help, not a condition for using the software
    run.silent = result.get("silent", [])
    run.endpoints = []
    for endpoint in result["endpoints"]:
        path = paths.get((endpoint["service"], endpoint["port"]), "/")
        url = f"http://127.0.0.1:{endpoint['local_port']}{path}"
        run.endpoints.append({**endpoint, "path": path, "url": url})


def stop(ws: Workspace) -> bool:
    return _stop_root(_key(ws))


def _stop_root(root: Path) -> bool:
    """Stops a run. It shows as "stopping" until Docker has removed everything (found in
    the step 26 check: it said "stopped" while a container was still being removed). A run
    that is still being built stays "stopping" until the build is over and `_start` has
    taken it down: so it can't be started again in the meantime."""
    with _lock:
        run = _runs.get(root)
        if run is None or run.status == "stopping":
            return False
        building = run.status == "starting"
        run.status = "stopping"
    if run.recorder is not None:
        run.recorder.stop()
    try:
        sandbox.run_down(root)
    except sandbox.SandboxError:
        pass
    finally:
        with _lock:
            if _runs.get(root) is run and not building:
                del _runs[root]
    return True


def stop_all() -> None:
    """When the environment closes: nothing keeps running."""
    with _lock:
        roots = list(_runs)
    for root in roots:
        _stop_root(root)


def begin_removing_leftovers() -> None:
    """Called before `remove_leftovers` runs in the background: runs started until it's
    done wait for it."""
    _leftovers_removed.clear()


def remove_leftovers() -> None:
    """Runs left behind by an environment that was killed (its containers are labelled)."""
    try:
        for name in sandbox.run_leftovers():
            sandbox.remove_run(name)
    except sandbox.SandboxError:
        pass
    finally:
        _leftovers_removed.set()


def _watch() -> None:
    """Stops runs nobody used for IDLE_SECONDS (a forgotten run would keep using memory)."""
    global _watching
    with _lock:
        if _watching:
            return
        _watching = True

    def loop() -> None:
        while True:
            time.sleep(WATCH_SECONDS)
            now = time.time()
            with _lock:
                idle = [
                    root
                    for root, run in _runs.items()
                    if run.status == "running" and now - run.last_used > IDLE_SECONDS
                ]
            for root in idle:
                _stop_root(root)

    threading.Thread(target=loop, daemon=True).start()


def set_paused(ws: Workspace, paused: bool) -> bool:
    """Pause or go on recording (the developer decides what is recorded, R13)."""
    run = current(ws)
    if run is None or run.recorder is None:
        return False
    run.recorder.paused = paused
    return True


def explore_refusal(ws: Workspace) -> str | None:
    """Why the Explorer (step 39) can't try to break the app now."""
    design = ws.read_design()
    if design is None or not design.use_cases:
        return "There are no use cases to explore yet."
    run = current(ws)
    if run is None or run.status != "running" or not run.project:
        return "Start the app first: the Explorer uses the running software."
    if not run.endpoints:
        return "The Explorer needs a web page or an HTTP service; this app has none to open."
    return None


def explore_job(ws: Workspace) -> JobSpec:
    from app.agents import explorer

    return JobSpec(
        "Exploring the running app",
        explorer.explore_job(ws, "The Explorer tries to break the running app."),
    )


def state(ws: Workspace) -> dict[str, Any]:
    """The run as the P6 view shows it."""
    from app.agents import explorer

    folder_plan = plan(ws.root)
    run = current(ws)
    base = {
        "exploration": explorer.last_exploration(ws),
        "explore_refusal": explore_refusal(ws),
        "can_run": bool(ws.files_of("deployment")),
        "targets": [t.__dict__ for t in folder_plan["targets"]],
        "terminals": folder_plan["terminals"],
        "settings": folder_plan["settings"],
        "idle_minutes": IDLE_SECONDS // 60,
    }
    if run is None:
        return {**base, "status": "stopped"}
    touch(ws)
    services = {}
    if run.status == "running" and run.project:
        try:
            services = sandbox.service_report(ws.root, project=run.project)
        except sandbox.SandboxError:
            services = {}
    return {
        **base,
        "status": run.status,
        "started": run.started,
        "endpoints": run.endpoints,
        "terminals": run.terminals,
        "silent": run.silent,
        "listen_seconds": sandbox.LISTEN_TIMEOUT,
        "services": services,
        "error": run.error,
        "log": run.log[-8000:],
        "outdated": run.status == "running" and run.fingerprint != fingerprint(ws),
        "recording": (
            {
                "session": run.recorder.id,
                "steps": run.recorder.steps,
                "problems": run.recorder.problems,
                "paused": run.recorder.paused,
            }
            if run.recorder is not None
            else None
        ),  # fmt: skip
    }
