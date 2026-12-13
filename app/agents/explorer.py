"""Step 39: the Explorer tries to break the running software, through its pages and over
HTTP, one use case at a time.

It uses a real browser (Chromium in the Playwright image) on the run's isolated network,
going through the run's gateway: what it does is recorded as a session of its own, like
what the developer does (step 27). Our code finds the plain failures by itself (an answer
of 500 or more, an error in the page or its console, a request that failed, a value that
isn't one of a choice's options and is taken anyway); the agent reports what contradicts an
acceptance criterion. Every finding points at its recorded
steps (`@S5#3-9`), so *Report a bug* takes the existing path: the change plan's tests step
repeats them in a failing test, then the code is fixed (steps 17 and 27).

Limits: a number of browser steps per use case, a number of use cases and a time limit
for the whole run; no internet (the run's network is internal); secrets masked by the
recorder (R13).
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from agents import ToolsToFinalOutputResult, function_tool
from agents.exceptions import MaxTurnsExceeded
from pydantic import BaseModel

from app.core import untrusted
from app.core.chat import ChatLog, Reply
from app.core.jobs import Progress
from app.core.llm import LLMError, ManagedProvider, log_event, make_agent, run_agent
from app.core.schemas import DesignModel, RequirementsDoc
from app.core.workspace import PROPOSALS_DIR, Workspace, write_atomically
from app.tools import sandbox

AGENT_NAME = "Explorer"
MAX_STEPS = 20  # browser steps per use case
MAX_USE_CASES = 8
MAX_SECONDS = 20 * 60  # for the whole run
WINDOW = 12  # a finding points back at most this many of the Explorer's steps
FINDINGS_FILE = "explorer.json"
PAGE_TEXT = 1500  # characters of a page's text shown to the model
# The browser's line for every answer of 400 or more: a 404 while exploring is no bug, and
# an answer of 500 is a finding of its own already.
_FAILED_RESOURCE = re.compile(r"^Failed to load resource", re.I)
# A request the browser cut off itself (a poll when the page changes): no failure of the app
# (Karla's KS9: "/api/scoreboard net::ERR_ABORTED" was reported as a finding).
_ABORTED = re.compile(r"ERR_ABORTED|NS_BINDING_ABORTED|\bcancell?ed\b", re.I)
# A path's ids, so that /tasks/7 and /tasks/12 are the same form's action.
_ID = re.compile(r"^(\d+|[0-9a-fA-F-]{8,}|(?=.*\d)[\w-]{12,})$")
WRITES = ("POST", "PUT", "PATCH")
# A report field with nothing in it: seen live, a report of "N/A" three times (2026-12-11).
_EMPTY = re.compile(r"^\W*(n/?a|none|null|nothing|unknown|tbd|todo)?\W*$", re.I)

INSTRUCTIONS = """\
You are the Explorer. You try to break a running web application the way a careless or
hostile user would, through its pages and directly over HTTP, for one use case at a time.
Every step is a tool call.

How:
- Start with open on the page of the use case (the start page if you don't know it), then
  use fill and click like a user. Use http for what a page can't send: a value that isn't
  one of a choice's options, a missing field, a wrong type, an id that doesn't exist.
- http sends with the browser's cookies: it is the same visitor. To try what someone else
  may do with this visitor's data, send it with as_another_visitor.
- Try: empty and too long inputs (just over a maxlength), wrong types (text where a number
  is expected), values just outside the limits the acceptance criteria give, values that
  aren't one of the options, the same form twice, steps in the wrong order (change or
  delete something that doesn't exist or was already deleted).
- Our code reports by itself: answers of 500 and more, errors in the page, and a value that
  isn't one of a choice's options but is taken anyway (send it with http to the action of a
  form you've seen). Don't report those.
- Call report only when what you see contradicts an acceptance criterion of this use case:
  name the criterion, what it expects, and what happened instead (the status and what the
  page or the answer showed). A wrong input that is refused (an answer of 400-499, an error
  message on the page) is correct, not a finding. Check before you report: open the
  page that shows the result and look for it (read_page with find searches the whole page),
  and only report what you've seen, not what you expect.
- Don't report the same thing twice. Call done when you've tried the use case's inputs.
"""


class Field(BaseModel):
    name: str
    value: str


@dataclass
class Finding:
    id: str  # F1, F2 … within one exploration
    kind: str  # server-error | page-error | console-error | request-failed | unknown-option
    #            | criterion
    title: str
    use_case: str
    criterion: str | None = None
    expected: str | None = None
    actual: str | None = None
    started: float = 0.0  # the first of the Explorer's steps it points at
    ended: float = 0.0
    steps: list[str] = field(default_factory=list)  # the Explorer's steps, as it did them
    session: str | None = None
    first: int | None = None  # recorded step numbers in the session
    last: int | None = None

    @property
    def reference(self) -> str | None:
        if self.session is None or self.first is None:
            return None
        span = (
            f"{self.first}-{self.last}"
            if self.last and self.last != self.first
            else f"{self.first}"
        )
        return f"@{self.session}#{span}"

    def bug_report(self) -> str:
        """What *Report a bug* puts into the chat field (unsent, R1)."""
        where = f"{self.reference} " if self.reference else ""
        text = f"Bug: {where}— {self.title}"
        if self.criterion:
            text += f" ({self.criterion}: expected {self.expected}; instead {self.actual})"
        return text

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "reference": self.reference, "bug_report": self.bug_report()}


@dataclass
class _Exploration:
    """What one exploration has done so far (shared by the use cases' agent runs)."""

    browser: Any  # sandbox.Browser, or a stand-in in tests
    deadline: float
    root: Path | None = None  # the workspace, for the activity feed
    findings: list[Finding] = field(default_factory=list)
    actions: list[tuple[float, float, str]] = field(default_factory=list)  # start, end, text
    use_case: str = ""
    criteria: dict[str, str] = field(default_factory=dict)  # this use case's: id -> text
    steps_left: int = MAX_STEPS
    since: int = 0  # index of the first action a new finding points at
    finished: bool = False
    seen: set[str] = field(default_factory=set)  # findings' keys, against repeats
    # The choices of the forms seen: (path of the action, field) -> the options' values.
    options: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    tried: list[str] = field(default_factory=list)  # the use cases started

    def add_finding(self, finding: Finding, key: str) -> bool:
        if key in self.seen:
            return False
        self.seen.add(key)
        window = self.actions[max(self.since, len(self.actions) - WINDOW) :]
        if window:
            finding.started, finding.ended = window[0][0], window[-1][1]
            finding.steps = [text for _, _, text in window]
        finding.id = f"F{len(self.findings) + 1}"
        self.findings.append(finding)
        self.since = len(self.actions)
        return True


def _path_only(url: str) -> str:
    return str(url or "").split("?", 1)[0]


def action_path(path: str) -> str:
    """A form's action without its query and with its ids as {id}."""
    parts = _path_only(path).rstrip("/").split("/")
    return "/".join("{id}" if _ID.match(part) else part for part in parts) or "/"


def remember_options(state: _Exploration, answer: dict[str, Any]) -> None:
    """The choices (select fields) of the page's forms, by their action."""
    for form in answer.get("forms") or []:
        if str(form.get("method") or "GET").upper() == "GET":
            continue
        action = action_path(form.get("action") or str(answer.get("url") or "/"))
        for item in form.get("fields") or []:
            values = [str(o.get("value")) for o in item.get("options") or []]
            if item.get("tag") == "select" and item.get("name") and values:
                state.options[(action, str(item["name"]))] = values


def _unknown_options(state: _Exploration, method: str, path: str, sent: dict[str, Any],
                     status: Any) -> list[str]:  # fmt: skip
    """A value that isn't one of a choice's options, taken anyway (an answer below 400)."""
    if method not in WRITES or not isinstance(status, int) or status >= 400:
        return []
    found = []
    action = action_path(path)
    for name, value in sent.items():
        values = state.options.get((action, str(name)))
        if values is None or str(value) in values:
            continue
        title = (f"{method} {action} took {name}={value}, which isn't one of its options "
                 f"({', '.join(values)}), and answered {status}")  # fmt: skip
        finding = Finding("", "unknown-option", title, state.use_case)
        if state.add_finding(finding, f"unknown-option {action} {name}"):
            found.append(title)
    return found


def _automatic(state: _Exploration, problems: list[dict[str, Any]]) -> list[str]:
    """Findings our code sees in an answer by itself (no model): returns their titles."""
    found = []
    for problem in problems:
        kind = problem.get("kind")
        if kind == "console-error" and _FAILED_RESOURCE.search(str(problem.get("message", ""))):
            continue  # the browser's line about an answer of 400 or more
        if kind == "server-error":
            request = f"{problem.get('method')} {_path_only(problem.get('url'))}"
            title = f"{request} answered {problem.get('status')}"
            key = f"server-error {request}"
        elif kind in ("page-error", "console-error"):
            where = "page" if kind == "page-error" else "page's console"
            title = f"An error in the {where}: {str(problem.get('message'))[:160]}"
            key = f"{kind} {problem.get('message')}"
        elif kind == "request-failed":
            if _ABORTED.search(str(problem.get("message", ""))):
                continue
            title = (
                f"A request failed: {_path_only(problem.get('url'))} {problem.get('message', '')}"
            )
            key = f"{kind} {_path_only(problem.get('url'))}"
        else:
            continue
        finding = Finding("", str(kind), title.strip(), state.use_case)
        if state.add_finding(finding, key):
            found.append(finding.title)
    return found


def describe_page(answer: dict[str, Any]) -> str:
    """A page as the model reads it: status, text, forms with their fields' limits, links."""
    lines = [
        f"PAGE {answer.get('url')} → {answer.get('status')} {answer.get('title') or ''}".strip()
    ]
    text = re.sub(r"\s+\n", "\n", str(answer.get("text") or "")).strip()
    if text:
        lines.append(f"TEXT: {text[:PAGE_TEXT]}")
        if int(answer.get("text_length") or len(text)) > PAGE_TEXT:
            lines.append("(the page goes on: read_page with find searches all of it)")
    if "matches" in answer:
        matches = answer["matches"]
        lines.append("FOUND ON THE PAGE: " + (" | ".join(matches) if matches else "nothing"))
    for form in answer.get("forms") or []:
        fields = []
        for item in form.get("fields") or []:
            if item.get("hidden"):
                fields.append(f"(hidden) {item.get('name')}={item.get('value', '')}")
                continue
            facts = [item.get("type") or item.get("tag")]
            for key in ("required", "minlength", "maxlength", "min", "max", "pattern"):
                if key in item:
                    facts.append(key if item[key] is True else f"{key} {item[key]}")
            if item.get("options"):
                facts.append("options: " + " | ".join(
                    f"{o['value']} \"{o['text']}\"" for o in item["options"][:12]))  # fmt: skip
            name = item.get("label") or item.get("name")
            fields.append(f"{name} [{item.get('name')}: {', '.join(map(str, facts))}]")
        buttons = ", ".join(form.get("buttons") or []) or "none"
        lines.append(f"FORM {form.get('method')} {form.get('action') or '(this page)'}: "
                     f"{'; '.join(fields) or 'no fields'}; buttons: {buttons}")  # fmt: skip
    links = [
        f"{link['text'] or '(no text)'} → {link['href']}" for link in answer.get("links") or []
    ]
    if links:
        lines.append("LINKS: " + "; ".join(links[:25]))
    if answer.get("buttons"):
        lines.append("OTHER BUTTONS: " + ", ".join(answer["buttons"]))
    return "\n".join(lines)


async def _act(state: _Exploration, command: dict[str, Any], text: str) -> dict[str, Any] | str:
    """One browser step, with the limits; the answer, or why it wasn't done.

    The tools are async (sync tools ran in threads, at once, on the one browser), and since
    step 52 `run_agent` runs a turn's calls one after the other in the model's order: each
    answer shows the steps left after its own step, whatever the timing, so a recorded
    exploration replays."""
    if state.finished:
        return "This use case is done."
    if time.time() > state.deadline:
        return "The time for exploring is up. Call done."
    if state.steps_left <= 0:
        return "No browser steps left for this use case. Call done."
    state.steps_left -= 1
    started = time.time()
    try:
        answer = state.browser.call(command)
    except sandbox.SandboxError as error:
        state.finished = True
        return f"The browser stopped: {error}"
    state.actions.append((started, time.time(), text))
    return answer


def _with_problems(state: _Exploration, answer: dict[str, Any], body: str,
                   also: list[str] | None = None) -> str:  # fmt: skip
    if answer.get("error"):
        return f"Not done: {answer['error']}"
    if body and body != "Filled.":  # what the app showed or answered: data (step 43)
        body = untrusted.framed(state.root, body, "the running app", AGENT_NAME)
    remember_options(state, answer)
    found = _automatic(state, answer.get("problems") or []) + (also or [])
    if found:
        body += "\nFOUND BY OUR CODE (already reported): " + "; ".join(found)
    return f"{body}\n({state.steps_left} browser steps left)"


def _tools(state: _Exploration) -> list:
    @function_tool
    async def open(path: str) -> str:
        """Open a page of the application, e.g. "/" or "/tasks/3/edit"."""
        answer = await _act(state, {"do": "open", "path": path}, f"opened {path}")
        return (
            answer
            if isinstance(answer, str)
            else _with_problems(state, answer, describe_page(answer))
        )

    @function_tool
    async def fill(field: str, value: str) -> str:
        """Type a value into a field of the page (its label or name), or choose an option of
        a choice (its value or text)."""
        answer = await _act(state, {"do": "fill", "target": field, "value": value},
                      f"entered {value[:80]!r} in {field}")  # fmt: skip
        return answer if isinstance(answer, str) else _with_problems(state, answer, "Filled.")

    @function_tool
    async def click(target: str) -> str:
        """Click a button or a link by its text. Shows the page afterwards."""
        answer = await _act(state, {"do": "click", "target": target}, f"clicked {target}")
        return (
            answer
            if isinstance(answer, str)
            else _with_problems(state, answer, describe_page(answer))
        )

    @function_tool
    async def read_page(find: str | None = None) -> str:
        """The current page again. find: a text to look for in the whole page (its lines
        that contain it are shown), e.g. a title you've just saved."""
        command: dict[str, Any] = {"do": "read_page"}
        if find:
            command["find"] = find
        answer = await _act(state, command, f"looked for {find!r} on the page" if find
                      else "read the page")  # fmt: skip
        return (
            answer
            if isinstance(answer, str)
            else _with_problems(state, answer, describe_page(answer))
        )

    @function_tool
    async def http(
        method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"],
        path: str,
        form: list[Field] | None = None,
        json_body: str | None = None,
        as_another_visitor: bool = False,
    ) -> str:
        """Send a request to the application directly (only to it): form fields as a form,
        or json_body as JSON text. Redirects aren't followed: you see where they go. It
        carries the browser's cookies (the same visitor); as_another_visitor: true sends it
        as a second visitor with cookies of its own, kept between its requests."""
        command: dict[str, Any] = {"do": "http", "method": method, "path": path}
        if as_another_visitor:
            command["visitor"] = "other"
        sent = ""
        if json_body:
            try:
                command["json"] = json.loads(json_body)
            except ValueError:
                return "json_body isn't valid JSON."
            sent = f" with {json_body[:200]}"
        elif form:
            command["form"] = {f.name: f.value for f in form}
            sent = " with " + "&".join(f"{f.name}={f.value}" for f in form)[:200]
        who = " as another visitor" if as_another_visitor else ""
        answer = await _act(state, command, f"sent {method} {path}{sent}{who}")
        if isinstance(answer, str):
            return answer
        if answer.get("error"):
            return _with_problems(state, answer, "")
        body = f"ANSWER {answer.get('status')} {answer.get('type') or ''}".strip()
        if answer.get("location"):
            body += f", redirects to {answer['location']}"
        if answer.get("body"):
            body += f"\n{str(answer['body'])[:1200]}"
        values = command.get("json") if isinstance(command.get("json"), dict) else None
        values = values or command.get("form") or {}
        taken = _unknown_options(state, method, path, values, answer.get("status"))
        return _with_problems(state, answer, body, taken)

    @function_tool
    async def report(criterion_id: str, title: str, expected: str, actual: str) -> str:
        """Report that the application contradicts an acceptance criterion of this use case.
        title: one line, what is wrong. expected: what the criterion says. actual: what
        happened instead (status, what the page or the answer showed)."""
        if criterion_id not in state.criteria:
            known = ", ".join(state.criteria) or "(none)"
            return f"Not reported: {criterion_id} isn't a criterion of this use case ({known})."
        if not state.actions:
            return "Not reported: try it first."
        fields = {"title": title, "expected": expected, "actual": actual}
        empty = [name for name, value in fields.items() if _EMPTY.match(value or "")]
        if empty:
            return (
                f"Not reported: {', '.join(empty)} {'is' if len(empty) == 1 else 'are'} empty. "
                "Say what is wrong, what the criterion expects and what happened, or call done "
                "if nothing contradicts it."
            )
        finding = Finding("", "criterion", title.strip()[:200], state.use_case, criterion_id,
                          expected.strip()[:300], actual.strip()[:400])  # fmt: skip
        if not state.add_finding(finding, f"criterion {criterion_id} {title.strip().lower()}"):
            return "Already reported."
        log_event(state.root, AGENT_NAME, f"Found: {finding.title}")
        return f"Reported as {finding.id}."

    @function_tool
    async def done(summary: str) -> str:
        """End this use case: what you tried, in one or two sentences."""
        state.finished = True
        return "Done."

    return [open, fill, click, read_page, http, report, done]


def _agent(state: _Exploration):
    agent = make_agent(AGENT_NAME, INSTRUCTIONS, "working", tools=_tools(state),
                       tool_choice="required")  # fmt: skip
    agent.reset_tool_choice = False

    def ended(context, results) -> ToolsToFinalOutputResult:
        done = state.finished
        return ToolsToFinalOutputResult(is_final_output=done, final_output="done" if done else None)

    agent.tool_use_behavior = ended
    return agent


# ---------------------------------------------------------------- the input


def use_case_input(
    design: DesignModel,
    requirements: RequirementsDoc,
    use_case_id: str,
    start: str,
    found: list[Finding],
) -> tuple[str, dict[str, str]]:
    """The prompt for one use case, and its criteria (id -> text)."""
    use_case = next(u for u in design.use_cases if u.id == use_case_id)
    criteria: dict[str, str] = {}
    lines = []
    for requirement in requirements.requirements:
        if requirement.id in use_case.requirement_ids:
            lines.append(f"{requirement.id} {requirement.title}: {requirement.description}")
            for criterion in requirement.acceptance_criteria:
                criteria[criterion.id] = criterion.text
                lines.append(f"  {criterion.id}: {criterion.text}")
    endpoints = [
        f"{e.method} {e.path}: {e.summary}"
        + (f" (fields: {', '.join(f'{p.name}: {p.type}' for p in e.request)})" if e.request else "")
        for e in design.endpoints
        if use_case_id in e.use_case_ids
    ]
    parts = [
        f"THE USE CASE: {use_case.id} {use_case.name}"
        + (f"\n{use_case.description}" if use_case.description else ""),
        "ITS REQUIREMENTS AND ACCEPTANCE CRITERIA:\n" + ("\n".join(lines) or "(none)"),
        f"THE START PAGE: {start}",
    ]
    if endpoints:
        parts.append("ITS ENDPOINTS (from the design):\n" + "\n".join(endpoints))
    if found:
        parts.append("ALREADY FOUND (don't report again):\n"
                     + "\n".join(f"- {f.title}" for f in found))  # fmt: skip
    parts.append(f"You have {MAX_STEPS} browser steps for this use case. Try to break it.")
    return "\n\n".join(parts), criteria


# ---------------------------------------------------------------- one exploration


async def explore_with(
    browser: Any,
    ws: Workspace,
    design: DesignModel,
    requirements: RequirementsDoc,
    start: str,
    progress: Progress,
    provider: ManagedProvider | None = None,
    use_cases: list[str] | None = None,
    seconds: float = MAX_SECONDS,
) -> tuple[list[Finding], list[str]]:
    """The use cases, one agent run each, with one browser, until the time is up. Returns
    the findings (without recorded step numbers: see `refer`) and the use cases tried."""
    state = _Exploration(browser, time.time() + seconds, ws.root)
    chosen = use_cases or [u.id for u in design.use_cases][:MAX_USE_CASES]
    for use_case_id in chosen:
        if time.time() > state.deadline:
            break
        prompt, criteria = use_case_input(design, requirements, use_case_id, start,
                                          state.findings)  # fmt: skip
        state.use_case, state.criteria = use_case_id, criteria
        state.steps_left, state.finished, state.since = MAX_STEPS, False, len(state.actions)
        state.tried.append(use_case_id)
        progress(f"The Explorer tries to break {use_case_id} …")
        try:
            await run_agent(_agent(state), prompt, ws.root, action=f"Explore {use_case_id}",
                            why="Try to break the running app (P5)", provider=provider,
                            max_turns=MAX_STEPS + 8)  # fmt: skip
        except MaxTurnsExceeded:
            pass  # the steps are used up: what it found is kept
    return state.findings, state.tried


def refer(findings: list[Finding], session: str, events: list[dict[str, Any]]) -> None:
    """Each finding's recorded steps: the session's numbered steps between its first and
    last action (the browser's clock and ours differ by a moment: a little room on both
    sides)."""
    numbered = [e for e in events if "n" in e and isinstance(e.get("time"), (int, float))]
    for finding in findings:
        if not finding.started:
            continue
        inside = [e["n"] for e in numbered
                  if finding.started - 0.5 <= e["time"] <= finding.ended + 1.5]  # fmt: skip
        if inside:
            finding.session, finding.first, finding.last = session, min(inside), max(inside)


# ---------------------------------------------------------------- kept results


def _path(ws: Workspace) -> Path:
    return ws.root / PROPOSALS_DIR / FINDINGS_FILE


def last_exploration(ws: Workspace) -> dict[str, Any] | None:
    try:
        data = json.loads(_path(ws).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def save(ws: Workspace, session: str | None, findings: list[Finding], use_cases: list[str],
         steps: int, note: str | None = None) -> dict[str, Any]:  # fmt: skip
    data = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "session": session,
        "use_cases": use_cases,
        "steps": steps,
        "findings": [f.to_dict() for f in findings],
        "note": note,
    }
    path = _path(ws)
    path.parent.mkdir(exist_ok=True)
    write_atomically(path, json.dumps(data, indent=1, ensure_ascii=False))
    return data


def summary(findings: list[Finding], use_cases: list[str], session: str | None) -> str:
    tried = ", ".join(use_cases) or "no use case"
    where = f" (recorded as {session})" if session else ""
    if not findings:
        return f"The Explorer tried {tried}{where} and found nothing that breaks."
    lines = [f"The Explorer tried {tried}{where} and found {len(findings)} problem(s):"]
    for finding in findings:
        reference = f" {finding.reference}" if finding.reference else ""
        lines.append(f"- {finding.id}{reference}: {finding.title}")
    lines.append("\nEach one can be reported as a bug from the Deployment tab: the change plan's "
                 "failing test repeats its recorded steps.")  # fmt: skip
    return "\n".join(lines)


def next_use_cases(design: DesignModel, last: dict[str, Any] | None) -> list[str]:
    """The use cases for this run: those the last run didn't get to first (Karla's KS9: it
    stopped after 8 of 14, and each run began with the same 8), then the others."""
    ids = [u.id for u in design.use_cases]
    before = set((last or {}).get("use_cases") or [])
    return ([u for u in ids if u not in before] + [u for u in ids if u in before])[:MAX_USE_CASES]


async def explore(
    ws: Workspace, progress: Progress, provider: ManagedProvider | None = None
) -> Reply:
    """ "Explore": the running deployment (step 26), in a recorded session of its own."""
    from app.services import run as runs
    from app.services import sessions

    design, requirements = ws.read_design(), ws.read_requirements()
    if design is None or requirements is None or not design.use_cases:
        return Reply(AGENT_NAME, "There are no use cases to explore yet.")
    run = runs.current(ws)
    if run is None or run.status != "running" or not run.endpoints or not run.project:
        return Reply(AGENT_NAME, "Start the app first (Run in the Deployment tab): the Explorer "
                     "uses the running software.")  # fmt: skip
    endpoint = run.endpoints[0]
    base = sandbox.gateway_address(run.project, endpoint.get("gateway_index", 0))
    developer_session, paused = run.recorder, bool(run.recorder and run.recorder.paused)
    recorder = None
    if developer_session is not None:
        developer_session.stop()
        try:
            recorder = sessions.start(ws, run.project, run.services, by=AGENT_NAME)
        except (OSError, sandbox.SandboxError):
            recorder = None
        run.recorder = recorder
    chosen = next_use_cases(design, last_exploration(ws))
    findings: list[Finding] = []
    tried: list[str] = []
    note = None
    progress("Starting a browser next to the running app …")
    try:
        with sandbox.Browser(run.project, base) as browser:
            runs.touch(ws)
            findings, tried = await explore_with(browser, ws, design, requirements,
                                          endpoint.get("path") or "/", progress, provider,
                                          chosen)  # fmt: skip
    except sandbox.SandboxError as error:
        note = str(error)
    except LLMError as error:
        note = f"The model stopped: {error}"
    finally:
        session_id = recorder.id if recorder else None
        events = []
        try:
            if recorder is not None:
                time.sleep(sessions.HOLD + 0.5)  # the last events arrive a moment later
                recorder.stop()
                try:
                    events = sessions.events(ws, recorder.id)
                except KeyError:
                    # Nothing was recorded (the browser never started, review of 2026-12-13):
                    # before, the job crashed here and the developer's recording stayed off.
                    session_id = None
        finally:
            # Always: the developer's own session again.
            if (
                runs.current(ws) is run
                and run.status == "running"
                and developer_session is not None
            ):
                try:
                    run.recorder = sessions.start(ws, run.project, run.services)
                    run.recorder.paused = paused
                except (OSError, sandbox.SandboxError):
                    run.recorder = None
            runs.touch(ws)
    if session_id:
        refer(findings, session_id, events)
    steps = len([e for e in events if "n" in e])
    left = [u for u in chosen if u not in tried]
    if left and note is None:
        note = f"The time was up before {', '.join(left)}."
    save(ws, session_id, findings, tried, steps, note)
    text = summary(findings, tried, session_id)
    if note:
        text = f"The exploration stopped early: {note}\n\n{text}"
    later = [u.id for u in design.use_cases if u.id not in tried]
    if later:
        text += (
            f"\n\nIt tried {len(tried)} of {len(design.use_cases)} use cases; Explore again "
            f"to try {', '.join(later)}."
        )
    return Reply(AGENT_NAME, text)


def explore_job(ws: Workspace, announcement: str):
    """A background job for the Deployment tab's button: announces itself (R7), explores."""
    chat = ChatLog(ws.root)

    async def run(progress: Progress) -> Reply:
        chat.append("system", announcement)
        reply = await explore(ws, progress)
        chat.append("assistant", reply.text, agent=reply.agent, context={"tab": "deployment"})
        return reply

    return run
