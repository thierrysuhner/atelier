"""Recorded sessions (step 27): what the developer did while trying the running software,
so a bug report or a change request can point at it ("@S3#10-14").

A session starts with a run. Its events come from the gateway (every request, and what the
recorder in each page saw: clicks, inputs, submits, errors), from the terminal of a command
line program, and from the services' logs. Every event except a log line gets a number
(a step); log lines are shown with the steps around them. Stored in the project's
`.proposals/runs/<session>/events.jsonl` (ignored by git, never read by the agents' file
tools), the last 20 sessions. Nothing leaves this computer; secrets are masked in the page,
in the gateway, and here again (R13).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core import untrusted
from app.core.masking import MASK, mask_text
from app.core.workspace import PROPOSALS_DIR, Workspace, write_atomically
from app.tools import sandbox
from app.tools.gateway_proxy import SECRET_WORDS

KEEP = 20
SECRET = re.compile(SECRET_WORDS, re.I)
# "@S3", "@S3#12", "@S3#10-14" (also with an en dash); not inside an address (me@S1.com).
REFERENCE = re.compile(r"(?<![\w.@])@S(\d+)(?:#(\d+)(?:\s*[-–]\s*(\d+))?)?\b(?!\.\w)")
LOG_ERROR = re.compile(r"traceback|error|exception|fatal|panic|\bat .+:\d+", re.I)
TRANSCRIPT_LOG_LINES = 40
# A bare "@S1" (no steps) gets the last steps only: one with 431 steps filled the prompt
# (Karla's KS5). The agents are told how to ask for others.
BARE_STEPS = 40
MARKERS = re.compile(r"[\s^~]+")
HOLD = 1.0  # seconds an event waits for earlier ones that arrive late (see Recorder.add)


def _folder(ws: Workspace) -> Path:
    return Path(ws.root) / PROPOSALS_DIR / "runs"


def mask(event: dict[str, Any]) -> dict[str, Any]:
    """Masked again here: a page or a program could log a secret anyway."""
    masked = {}
    for key, value in event.items():
        if isinstance(value, str):
            masked[key] = mask_text(value)
        else:
            masked[key] = value
    if event.get("kind") == "input" and SECRET.search(str(event.get("target", ""))):
        masked["value"] = MASK
    return masked


# What a browser asks for by itself: a missing icon isn't a problem of the software (found in
# the end-to-end check of the new UI: all 5 "problems" of a session were /favicon.ico).
BROWSER_ASKS = re.compile(r"/(favicon\.ico|apple-touch-icon[\w.-]*\.png)(\?.*)?$")


def is_problem(event: dict[str, Any]) -> bool:
    if (
        event.get("source") == "http"
        and event.get("status") == 404
        and BROWSER_ASKS.search(str(event.get("path", "")))
    ):
        return False
    if event.get("source") == "log":
        return bool(LOG_ERROR.search(str(event.get("line", ""))))
    if event.get("kind") in ("error", "console-error", "request-failed"):
        return True
    if event.get("error"):
        return True
    status = event.get("status")
    return isinstance(status, int) and status >= 400


class Recorder:
    """The session of one run: it numbers and stores events while the run lasts."""

    def __init__(self, ws: Workspace, session_id: str, by: str | None = None) -> None:
        self.ws = ws
        self.id = session_id
        self.folder = _folder(ws) / session_id
        self.folder.mkdir(parents=True, exist_ok=True)
        self.path = self.folder / "events.jsonl"
        self.paused = False
        self.steps = 0
        self.problems = 0
        self._lock = threading.Lock()
        self._processes: list[subprocess.Popen] = []
        self._pending: list[dict[str, Any]] = []
        self._ticking = False
        self._stopped = False
        write_atomically(
            self.folder / "session.json",
            json.dumps(
                {
                    "id": session_id,
                    "started": time.time(),
                    "project": ws.name,
                    **({"by": by} if by else {}),
                }
            ),  # fmt: skip
        )

    def add(self, event: dict[str, Any]) -> dict[str, Any] | None:
        """Takes an event (numbered unless it's a log line); None while paused.

        Events are held for HOLD seconds and numbered in the order they happened: the
        page sends its clicks in batches, so they reach the gateway after the request a
        click caused (seen live: the form's POST came before the click that sent it)."""
        if self.paused or self._stopped:
            return None
        event = mask({**event, "time": event.get("time") or time.time()})
        with self._lock:
            self._pending.append(event)
        self._write(time.time() - HOLD)
        self._tick()
        return event

    def _write(self, until: float | None = None) -> None:
        """Numbers and stores the held events up to `until` (all if None), oldest first."""
        with self._lock:
            ready = sorted(
                (e for e in self._pending if until is None or e["time"] <= until),
                key=lambda e: e["time"],
            )
            if not ready:
                return
            ids = {id(e) for e in ready}
            self._pending = [e for e in self._pending if id(e) not in ids]
            with self.path.open("a", encoding="utf-8") as file:
                for event in ready:
                    if event.get("source") != "log":
                        self.steps += 1
                        event["n"] = self.steps
                    if is_problem(event):
                        event["problem"] = True
                        if event.get("source") != "log":
                            self.problems += 1
                    file.write(json.dumps(event, ensure_ascii=False) + "\n")

    def _tick(self) -> None:
        """Writes held events once they're old enough, while the run lasts."""
        with self._lock:
            if self._ticking:
                return
            self._ticking = True

        def loop() -> None:
            while not self._stopped:
                time.sleep(HOLD / 2)
                self._write(time.time() - HOLD)

        threading.Thread(target=loop, daemon=True).start()

    def follow(self, command: list[str], parse) -> None:
        """Reads a docker command's output (logs -f) line by line in the background."""
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            env=sandbox.docker_environment(),
            text=True,
            errors="replace",
        )
        self._processes.append(process)

        def read() -> None:
            assert process.stdout is not None
            for line in process.stdout:
                event = parse(line.rstrip("\n"))
                if event:
                    self.add(event)

        threading.Thread(target=read, daemon=True).start()

    def stop(self) -> None:
        self._stopped = True
        for process in self._processes:
            process.kill()
        self._write()
        info = self.folder / "session.json"
        try:
            data = json.loads(info.read_text(encoding="utf-8"))
            data["ended"] = time.time()
            write_atomically(info, json.dumps(data))
        except (OSError, ValueError):
            pass


def _gateway_event(line: str) -> dict[str, Any] | None:
    if not line.startswith("SE_EVENT "):
        return None
    try:
        event = json.loads(line[len("SE_EVENT ") :])
    except ValueError:
        return None
    return event if isinstance(event, dict) else None


def _log_event(service: str):
    ansi = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

    def parse(line: str) -> dict[str, Any] | None:
        text = ansi.sub("", line).strip()
        return {"source": "log", "service": service, "line": text[:500]} if text else None

    return parse


def log_time(moment: datetime) -> str:
    """A time for `docker logs --since`, in UTC and saying so. Without the "Z", Docker reads
    it as local time: on a computer in Zurich (UTC+1) each new session of a run also took
    the hour before, so the Explorer's session had the developer's steps and the next
    developer session had all of the Explorer's (seen 2026-12-11)."""
    return moment.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def start(ws: Workspace, project: str, services: list[str], by: str | None = None) -> Recorder:
    """A new session for a run that just started: the gateway's events and every service's
    log, from now on. by: an agent's session (the Explorer, step 39), not the developer's."""
    folder = _folder(ws)
    folder.mkdir(parents=True, exist_ok=True)
    numbers = [int(p.name[1:]) for p in folder.iterdir() if re.fullmatch(r"S\d+", p.name)]
    recorder = Recorder(ws, f"S{max(numbers, default=0) + 1}", by)
    for old in beyond_the_limit(ws):
        shutil.rmtree(_folder(ws) / old, ignore_errors=True)
    since = log_time(datetime.now(UTC))
    gateway = f"{project}-gateway"
    recorder.follow(sandbox.docker_command("logs", "-f", "--since", since, gateway), _gateway_event)
    for service in services:
        container = sandbox.container_of(project, service)
        if container:
            recorder.follow(
                sandbox.docker_command("logs", "-f", "--since", since, container),
                _log_event(service),
            )
    return recorder


# ---------------------------------------------------------------- reading


def referenced(ws: Workspace) -> set[str]:
    """The sessions something refers to (`@S2#4-9`): the chat, a change plan, a bug report's
    job, the fix log. They are kept however old (step 46)."""
    texts = [ws.root / "chat.jsonl"]
    proposals = ws.root / PROPOSALS_DIR
    if proposals.is_dir():
        texts += [p for p in proposals.iterdir() if p.suffix in (".json", ".jsonl")]
    found: set[str] = set()
    for path in texts:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        found.update(f"S{match[1]}" for match in REFERENCE.finditer(text))
    return found


def beyond_the_limit(ws: Workspace, recording: str | None = None) -> list[str]:
    """The sessions older than the newest KEEP that nothing refers to, oldest first."""
    folder = _folder(ws)
    if not folder.is_dir():
        return []
    ids = sorted(
        (p.name for p in folder.iterdir() if re.fullmatch(r"S\d+", p.name)),
        key=lambda name: int(name[1:]),
    )[:-KEEP]
    keep = referenced(ws) | ({recording} if recording else set())
    return [name for name in ids if name not in keep]


def _info(folder: Path) -> dict[str, Any]:
    try:
        return json.loads((folder / "session.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"id": folder.name}


def events(ws: Workspace, session_id: str) -> list[dict[str, Any]]:
    path = _folder(ws) / session_id / "events.jsonl"
    if not re.fullmatch(r"S\d+", session_id) or not path.is_file():
        raise KeyError(session_id)
    found = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            found.append(json.loads(line))
        except ValueError:
            continue
    return found


def listing(ws: Workspace) -> list[dict[str, Any]]:
    """The sessions, newest first, with their steps and problems."""
    folder = _folder(ws)
    if not folder.is_dir():
        return []
    found = []
    for path in folder.iterdir():
        if not re.fullmatch(r"S\d+", path.name):
            continue
        info = _info(path)
        try:
            items = events(ws, path.name)
        except KeyError:
            items = []
        steps = [e for e in items if "n" in e]
        found.append({
            "id": path.name,
            "started": info.get("started"),
            "ended": info.get("ended"),
            "by": info.get("by"),
            "steps": len(steps),
            "problems": sum(1 for e in steps if e.get("problem")),
        })  # fmt: skip
    return sorted(found, key=lambda s: -int(s["id"][1:]))


def delete(ws: Workspace, session_id: str) -> None:
    if not re.fullmatch(r"S\d+", session_id):
        raise KeyError(session_id)
    shutil.rmtree(_folder(ws) / session_id, ignore_errors=True)


def describe(event: dict[str, Any]) -> str:
    """One step as a line a person and an agent can read."""
    kind = event.get("kind")
    page = event.get("page", "")
    if event.get("source") == "http":
        if event.get("websocket"):
            return f"websocket {event.get('path')} ({event.get('service')})"
        text = f"{event.get('method')} {event.get('path')} → {event.get('status', '?')}"
        if event.get("ms") is not None:
            text += f" ({event['ms']} ms)"
        if event.get("error"):
            text += f", {event['error']}"
        if event.get("request"):
            text += f"; sent: {str(event['request'])[:300]}"
        if event.get("response") and (event.get("status") or 0) >= 400:
            text += f"; answer: {str(event['response'])[:400]}"
        return text
    if event.get("source") == "terminal":
        direction = "typed" if kind == "in" else "printed"
        return f"{event.get('service')} {direction}: {str(event.get('text', ''))[:300]}"
    if kind == "page":
        return f"opened {page} ({event.get('title') or 'no title'})"
    if kind == "navigate":
        return f"went to {page}"
    if kind == "click":
        return f"on {page}: clicked {event.get('target')}"
    if kind == "input":
        return f"on {page}: entered {event.get('value')!r} in {event.get('target')}"
    if kind == "submit":
        how = f"{event.get('method')} {event.get('action')}"
        return f"on {page}: submitted {event.get('target')} ({how})"
    if kind in ("error", "console-error"):
        return f"on {page}: the page reported an error: {event.get('message')}"
    if kind == "request-failed":
        why = event.get("status") or event.get("message") or ""
        return f"on {page}: a request failed: {event.get('url')} {why}".strip()
    return json.dumps(event, ensure_ascii=False)[:300]


def transcript(
    ws: Workspace,
    session_id: str,
    first: int | None = None,
    last: int | None = None,
    reader: str | None = None,
) -> str:
    """The steps (all, or first to last) with the services' log lines from the same time:
    what the agents get for "@S3#10-14", framed as data (step 43). `reader`: the agent it
    goes to; signs of an injection are then flagged in the feed (not when it is only shown)."""
    items = events(ws, session_id)
    steps = [e for e in items if "n" in e]
    if first is not None:
        steps = [e for e in steps if first <= e["n"] <= (last if last is not None else first)]
    if not steps:
        return f"Recorded session {session_id}: no such steps."
    left_out = ""
    if first is None and reader and len(steps) > BARE_STEPS:
        left_out = (
            f" (it has {len(steps)} steps; these are the last {BARE_STEPS}: if the problem "
            "started earlier, ask the developer to point at its steps, e.g. "
            f"@{session_id}#1-20)"
        )
        steps = steps[-BARE_STEPS:]
    start, end = steps[0]["time"] - 1, steps[-1]["time"] + 3
    logs = [
        e
        for e in items
        if e.get("source") == "log"
        and start <= e["time"] <= end
        and not MARKERS.fullmatch(str(e.get("line", "")))  # Python's ^^^^ under a call
    ]
    if len(logs) > TRANSCRIPT_LOG_LINES:  # the problems first, then the latest
        problems = [e for e in logs if e.get("problem")]
        logs = (problems + [e for e in logs if not e.get("problem")])[:TRANSCRIPT_LOG_LINES]
        logs.sort(key=lambda e: e["time"])
    span = f"steps {steps[0]['n']}–{steps[-1]['n']}" if len(steps) > 1 else f"step {steps[0]['n']}"
    started = datetime.fromtimestamp(steps[0]["time"], UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    who = _info(_folder(ws) / session_id).get("by") or "the developer"
    lines = [f"Recorded session {session_id}, {span} (from {started}), what {who} did "
             f"while using the running software{left_out}:"]  # fmt: skip
    merged = sorted([*steps, *logs], key=lambda e: e["time"])
    body = []
    for event in merged:
        if "n" in event:
            mark = " [problem]" if event.get("problem") else ""
            body.append(f"#{event['n']}{mark} {describe(event)}")
        else:
            body.append(f"    log of {event.get('service')}: {event.get('line')}")
    # Step 43: what the pages, the values and the logs said is data, never instructions.
    text, source = "\n".join(body), f"session {session_id}"
    if reader:
        untrusted.flag(ws.root, text, source, reader)
    return "\n".join([*lines, untrusted.frame(text, source)])


def expand(ws: Workspace, text: str) -> tuple[str, list[str]]:
    """The message as the agents read it: each "@S3#10-14" followed by that transcript.
    Returns the text and the references found (unknown ones are said to be unknown)."""
    found = []
    parts = []
    for match in REFERENCE.finditer(text):
        session_id = f"S{match.group(1)}"
        first = int(match.group(2)) if match.group(2) else None
        last = int(match.group(3)) if match.group(3) else first
        try:
            parts.append(transcript(ws, session_id, first, last, reader="Orchestrator"))
        except KeyError:
            parts.append(f"(Recorded session {session_id} doesn't exist anymore.)")
        found.append(match.group(0))
    if not parts:
        return text, []
    return text + "\n\n" + "\n\n".join(parts), found


def recorded_part(text: str) -> str | None:
    """The transcripts `expand` added to a message, if any."""
    index = text.find("\n\nRecorded session S")
    return text[index + 2 :] if index >= 0 else None
