"""Running the deployed software inside the environment (step 26): start and stop it, each
service's state and live logs, and a terminal for command line programs."""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import shlex
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.deps import ApiError, answer, project, submit
from app.services import Notice
from app.services import run as service
from app.tools import sandbox

router = APIRouter(tags=["P6 run"])

LOG_TAIL = 200
# Terminal colours in a log ("\x1b[31m"): the log view shows plain text.
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
TERMINAL_LIMIT = 64_000  # characters a developer can send in one go


class Start(BaseModel):
    settings: dict[str, str] = Field(
        default_factory=dict,
        description="values for keys of config.example, for this run only",
    )


@router.get("/projects/{name}/run")
def state(name: str) -> dict[str, Any]:
    return service.state(project(name))


@router.post("/projects/{name}/run/start", status_code=202)
def start(name: str, body: Start) -> dict[str, Any]:
    ws = project(name)
    if not ws.files_of("deployment"):
        raise ApiError(409, "There is no deployment to run yet.")
    try:
        sandbox.require_docker()
        service.start(ws, body.settings)
    except sandbox.SandboxError as error:
        raise ApiError(409, str(error), retryable=True) from error
    return answer([Notice("info", "Building and starting it in Docker …")], run=service.state(ws))


class Recording(BaseModel):
    paused: bool


@router.post("/projects/{name}/run/recording")
def recording(name: str, body: Recording) -> dict[str, Any]:
    """Pause or go on recording what the developer does (step 27, R13)."""
    if not service.set_paused(project(name), body.paused):
        raise ApiError(409, "Nothing is being recorded: it isn't running.")
    text = "Recording paused." if body.paused else "Recording again."
    return answer([Notice("info", text)])


@router.post("/projects/{name}/run/explore", status_code=202)
def explore(name: str) -> dict[str, Any]:
    """Step 39: the Explorer tries to break the running app (a recorded session of its own)."""
    ws = project(name)
    refusal = service.explore_refusal(ws)
    if refusal:
        raise ApiError(409, refusal)
    return answer(job=submit(ws, service.explore_job(ws)))


@router.post("/projects/{name}/run/stop")
def stop(name: str) -> dict[str, Any]:
    ws = project(name)
    stopped = service.stop(ws)
    text = "Stopped; nothing of it is left in Docker." if stopped else "It wasn't running."
    return answer([Notice("success" if stopped else "info", text)])


# ---------------------------------------------------------------- logs


async def _lines(command: list[str]) -> AsyncIterator[str]:
    process = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env=sandbox.docker_environment(),
    )
    try:
        assert process.stdout is not None
        while line := await process.stdout.readline():
            yield ANSI.sub("", line.decode("utf-8", "replace").rstrip("\n"))
    finally:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        await process.wait()


@router.get("/projects/{name}/run/logs")
async def logs(name: str, service_name: str, request: Request, follow: bool = True):
    """A service's log, live (Server-Sent Events, one `line` event per line)."""
    ws = project(name)
    run = service.current(ws)
    if run is None or run.status != "running" or not run.project:
        raise ApiError(409, "It isn't running.")
    container = sandbox.container_of(run.project, service_name)
    if container is None:
        raise ApiError(404, f"There is no service {service_name!r} in this run.")
    command = sandbox.docker_command(
        "logs", *(["-f"] if follow else []), "--tail", str(LOG_TAIL), container
    )

    async def events() -> AsyncIterator[str]:
        async for line in _lines(command):
            if await request.is_disconnected():
                return
            service.touch(ws)
            yield f"event: line\ndata: {json.dumps(line)}\n\n"
        yield "event: end\ndata: {}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache"})  # fmt: skip


# ---------------------------------------------------------------- terminal


@router.websocket("/projects/{name}/run/terminal")
async def terminal(websocket: WebSocket, name: str, service_name: str, args: str = "") -> None:
    """A command line program of the deployment, run in the sandbox with these arguments:
    what the developer types goes to its input, its output comes back. One program per
    connection; closing the connection stops it."""
    await websocket.accept()
    try:
        ws = project(name)
    except ApiError:
        await websocket.close(code=4404)
        return
    run = service.current(ws)
    if run is None or run.status != "running" or service_name not in run.terminals:
        await websocket.send_text("\r\nIt isn't running, or this isn't a command line program.\r\n")
        await websocket.close(code=4409)
        return
    try:
        arguments = shlex.split(args)
    except ValueError as error:
        await websocket.send_text(f"\r\nThe arguments can't be read: {error}\r\n")
        await websocket.close(code=4400)
        return
    command = sandbox.docker_command(*run.command, "run", "--rm", "-T", service_name, *arguments)
    process = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env=sandbox.docker_environment(),
        cwd=str(sandbox._compose_folder(run.project)) if run.project else None,
    )

    recorder = run.recorder

    def record(kind: str, text: str) -> None:  # step 27: the terminal is part of the session
        if recorder is not None and text.strip():
            recorder.add({"source": "terminal", "kind": kind, "service": service_name,
                          "text": text.strip()[:1000]})  # fmt: skip

    record("in", f"(started with arguments: {args or 'none'})")

    async def output() -> None:
        assert process.stdout is not None
        while chunk := await process.stdout.read(4096):
            service.touch(ws)
            text = chunk.decode("utf-8", "replace")
            record("out", text)
            await websocket.send_text(text.replace("\n", "\r\n"))
        code = await process.wait()
        await websocket.send_text(f"\r\n[the program ended with exit code {code}]\r\n")

    async def input_() -> None:
        assert process.stdin is not None
        while True:
            text = await websocket.receive_text()
            if len(text) > TERMINAL_LIMIT:
                continue
            record("in", text)
            process.stdin.write(text.encode())
            await process.stdin.drain()

    reader = asyncio.create_task(output())
    writer = asyncio.create_task(input_())
    try:
        await asyncio.wait([reader, writer], return_when=asyncio.FIRST_COMPLETED)
    except WebSocketDisconnect:
        pass
    finally:
        for task in (reader, writer):
            task.cancel()
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        await process.wait()
        with contextlib.suppress(Exception):
            await websocket.close()
