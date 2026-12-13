"""P6 — the DevOps agent (step 15).

Writes a Dockerfile, a compose file, a configuration example, and a guide, from the
approved design. Our code then checks them against the design and really runs them:
build, start on an isolated network, answer a request or run a sample command, stop.

`run.sh` is written by our code, not the model: it runs directly on the developer's
machine, outside Docker (R10).
"""

from __future__ import annotations

import json
import re
import shlex
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agents import ToolsToFinalOutputResult, function_tool
from agents.exceptions import MaxTurnsExceeded
from pydantic import BaseModel, Field

from app.core import api_smoke, untrusted
from app.core.chat import ChatLog, Reply, discussion, not_an_answer, title
from app.core.deploy_check import (
    COMPOSE_FILE,
    CONFIG_FILE,
    DOCKER_IGNORE,
    DOCKERFILE,
    GUIDE,
    RUN_SCRIPT,
    SmokeCheck,
    check,
    read_compose,
    save_smoke,
    service_name,
    smoke_checks,
)
from app.core.jobs import Progress
from app.core.llm import (
    LLMError,
    log_event,
    make_agent,
    more_reasoning,
    raise_effort,
    run_agent,
)
from app.core.phases import PHASES
from app.core.schemas import DesignModel
from app.core.structure_check import read_structure
from app.core.workspace import RUNTIME_FILES, Workspace
from app.languages import adapter_for
from app.languages.generic import UnknownToolchain
from app.tools import sandbox
from app.tools.files_mcp import DELETE_TOOL, FileAccessError, file_server

AGENT_NAME = "DevOps"
MAX_TURNS = 30
MAX_SMOKE_TESTS = 3  # per job, then everything is shown to the developer (plan)
MAX_LOG_FOR_AGENT = 3000
HTTP_TRIES = 20  # one per second, while the server starts
# Seconds every service has run before it is checked for a crash: a worker that fails at its
# first query a few seconds after the start is caught too (review of the larger showcase).
SETTLE_SECONDS = 8.0
VIRTUAL_ROOT = "/project"
# delete_file: a check can say a file must go (step 48, found in the 2026-12-09 run).
FILE_TOOLS = frozenset({"read_text_file", "write_file", "edit_file", "list_directory", DELETE_TOOL})
WRITABLE = ("deploy/", CONFIG_FILE, GUIDE)
# Not an input of the deployment (R4, phases.INPUTS): the requirements stay hidden, as
# they do from the Developer. Found in the slide check of 2026-12-11: the server reached
# the whole proposal, so DevOps could read requirements/requirements.yaml.
HIDDEN = ("requirements/",)
NOT_IN_IMAGES = (
    ".git",
    ".env",
    ".env.*",
    "!.env.example",
    ".proposals",
    *RUNTIME_FILES,
    "reports",
    "requirements",  # HIDDEN: not in the images either (review of PR #18)
    "**/__pycache__",
)

INSTRUCTIONS = f"""\
You are the DevOps engineer in a software engineering environment. You make an approved
design runnable on a normal computer with Docker.

Write these files (paths start with {VIRTUAL_ROOT}/):
- {DOCKERFILE}: builds the program. The build context is the project root.
- {COMPOSE_FILE}: use "build: {{context: .., dockerfile: {DOCKERFILE}}}". Exactly one
  service per entry in SERVICES, with exactly that name. Each service has the label
  se-env.components with its components, comma-separated, exactly as in SERVICES.
  One service has the label se-env.smoke, which shows that the program works:
  - web program: "http:<container port>:<path>", a GET path of a real route that answers
    without any data. If there is none, use any real route.
  - command line program: the Dockerfile's ENTRYPOINT is the program, so arguments reach
    it, and the label is "run:<harmless arguments>", for example "run:--help".
  Publish ports only on this machine: "127.0.0.1:${{PORT:-8000}}:8000". That variable is
  only the port on this machine: never pass it into the container, where the program
  keeps its fixed port. Keep data in named volumes, but only when the TECH STACK names a
  database: a program that keeps nothing gets no volume. Settings are environment
  variables with defaults: ${{NAME:-default}}.
  Every service runs a real part of the program: never one that only waits or sleeps.
  No privileged mode, host network, host folders, or restart policies. A service that is
  built has no "image:" key, so it can't replace an image on the developer's machine.
- {CONFIG_FILE}: every variable the compose file uses, with a safe example value and a
  comment. Never a real secret.
- {GUIDE}: how to start it (./run.sh), use it, change settings, and stop it (./run.sh
  stop). The environment writes run.sh itself: don't write it.

Tools:
1. Read what you need first, such as src/main.py and requirements.txt.
2. write_file for each file.
3. deploy_check, then fix what it lists.
4. smoke_test: it builds, starts, checks, and stops the program on an isolated network
   without internet. If it fails, read the log, fix the cause in your files, and run it
   again. You can't change src/: if the code itself is the problem, say so in finish.
5. finish: what you built, in a few sentences, and anything the developer must know.
"""

EXPLAIN_INSTRUCTIONS = """\
You are the DevOps engineer in a software engineering environment. Answer the
developer's question about the deployment from the design's deployment nodes, its
decisions, and the deployment files. Name the service, component, or decision (D-002).
If the reason isn't recorded, say so instead of inventing one. You change nothing.
Answer in the language of the question.
"""


class DeployExplanation(BaseModel):
    answer: str = Field(description="the answer for the developer")


# ---------------------------------------------------------------- run.sh (not from the model)


def run_script(project: str, checks: list[SmokeCheck]) -> str:
    """The start script. Fixed text with checked names, because it runs outside Docker."""
    name = re.sub(r"[^a-z0-9-]+", "-", project.lower()).strip("-") or "app"
    command_line = next((c for c in checks if c.kind == "run"), None)
    head = f"""#!/bin/sh
# Starts {name} with Docker. Written by the environment.
set -eu
cd "$(dirname "$0")"
command -v docker >/dev/null 2>&1 || {{ echo "Please install Docker Desktop." >&2; exit 1; }}
docker info >/dev/null 2>&1 || {{ echo "Please start Docker Desktop." >&2; exit 1; }}
[ -f .env ] || cp {CONFIG_FILE} .env
compose() {{ docker compose -p {name} --env-file .env -f {COMPOSE_FILE} "$@"; }}
"""
    if command_line and not any(c.kind == "http" for c in checks):
        service = shlex.quote(command_line.service)
        return (
            head
            + f"""
# ./run.sh <arguments>   runs the program      ./run.sh stop   removes its containers
if [ "${{1:-}}" = "stop" ]; then
  compose down
else
  compose build --quiet {service}
  compose run --rm {service} "$@"
fi
"""
        )
    return (
        head
        + """
# ./run.sh   starts it      ./run.sh logs   shows its output      ./run.sh stop   stops it
case "${1:-start}" in
  stop) compose down ;;
  logs) compose logs -f ;;
  *)
    compose up --build --detach --wait
    echo "It is running:"
    compose ps --format '{{.Service}}: {{.Ports}}'
    echo "Stop it with: ./run.sh stop"
    ;;
esac
"""
    )


def write_run_script(folder: Path, project: str) -> None:
    path = folder / RUN_SCRIPT
    path.write_text(run_script(project, smoke_checks(folder)), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    # A real build sees the project folder, with .env and the chat, unlike our sandbox.
    (folder / DOCKER_IGNORE).write_text("\n".join(NOT_IN_IMAGES) + "\n", encoding="utf-8")
    ignore = folder / ".gitignore"
    lines = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
    if ".env" not in lines:  # run.sh creates it, and it can hold real settings
        ignore.write_text("\n".join([*lines, ".env"]) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- smoke test


def _http_step(folder: Path, item: SmokeCheck) -> dict[str, Any]:
    url = f"http://{item.service}:{item.port}{item.path}"
    answer: dict[str, Any] = {}
    for _ in range(HTTP_TRIES):
        answer = sandbox.http_check(folder, url)
        status = answer.get("status")
        # 405: the route exists but wants another method, so the program is serving it.
        if status is not None and (status < 400 or status == 405):
            return {"step": f"GET {url}", "ok": True, "detail": f"answered {status}"}
        if status is not None:
            break
        time.sleep(1)
    detail = f"answered {answer['status']}" if answer.get("status") else answer.get("error")
    return {"step": f"GET {url}", "ok": False, "detail": str(detail)}


def smoke_test(folder: Path, design: DesignModel) -> dict[str, Any]:
    """Deploy check, then build, start, check, stop. Nothing keeps running afterwards."""
    problems = check(design, folder)
    if problems:
        return {
            "ok": False,
            "steps": [{"step": "Deployment check", "ok": False, "detail": problems[0].message}],
            "message": "The deployment doesn't match the design.",
            "log": "\n".join(p.message for p in problems),
        }
    items = smoke_checks(folder)
    steps: list[dict[str, Any]] = [{"step": "Deployment check", "ok": True, "detail": ""}]
    log = ""
    try:
        web = [c for c in items if c.kind == "http"]
        commands = [c for c in items if c.kind == "run"]
        # Without a web check, the services that aren't command line programs (a worker, a
        # database) are started and checked too: found in the review of the larger
        # showcase, they never ran in the smoke test.
        services = (read_compose(folder) or {"services": {}})["services"]
        others = [str(s) for s in services if str(s) not in {c.service for c in commands}]
        if web or others:
            began = time.monotonic()
            started = sandbox.compose_up(folder, services=None if web else others)
            log += started.get("log", "")
            steps.append(
                {"step": "Build and start", "ok": started["ok"], "detail": started.get("error", "")}
            )
            if not started["ok"]:
                return _failed(steps, log, str(started.get("error")))
            try:
                steps += [_http_step(folder, item) for item in web]
                if design is not None and design.endpoints and web and all(s["ok"] for s in steps):
                    steps.append(_endpoints_step(folder, design, web))
                settle = max(0.0, SETTLE_SECONDS - (time.monotonic() - began))
                steps.append(_services_step(folder, settle))
            finally:
                sandbox.compose_down(folder)
        for item in commands:
            run = sandbox.compose_run(folder, item.service, item.command)
            log += run["stdout"] + run["stderr"]
            detail = "timed out" if run["timed_out"] else f"exit code {run['exit_code']}"
            steps.append({"step": f"Run: {item.command}", "ok": run["ok"], "detail": detail})
    except sandbox.DockerUnavailable as error:
        return {"ok": False, "steps": steps, "message": str(error), "log": log, "no_docker": True}
    except sandbox.SandboxError as error:
        steps.append({"step": "Docker", "ok": False, "detail": str(error)[:300]})
        return _failed(steps, f"{log}\n{error}", str(error))
    if not all(s["ok"] for s in steps):
        failed = next(s for s in steps if not s["ok"])
        return _failed(steps, log, f"{failed['step']}: {failed['detail']}")
    return {"ok": True, "steps": steps, "message": "It builds, starts, and works.", "log": log}


def _endpoints_step(folder: Path, design: DesignModel, web: list) -> dict[str, Any]:
    """Step 37: every endpoint of the API contract, called once (app/core/api_smoke.py)."""
    planned = api_smoke.calls(design, web)
    requests = [call for _, call in planned if call is not None]
    answers = sandbox.http_calls(folder, requests) if requests else []
    return api_smoke.step(planned, answers)


def _services_step(folder: Path, settle: float = 0.0) -> dict[str, Any]:
    """Every service still runs and none logged a crash (a worker, a second API), not only
    the one asked for a page (found in the check after step 21). A running service whose
    crash only says that something couldn't be reached is a warning: the smoke network has
    no internet, so a mail server or an outside API never answers there (found in the
    review of the larger showcase: such a deployment could never be approved)."""
    problems, warnings = [], []
    for service, info in sorted(sandbox.service_report(folder, settle=settle).items()):
        if info["state"] != "running":
            problems.append(f"{service} isn't running ({info['state']})")
        elif info["crash"] and info.get("network"):
            warnings.append(
                f"{service} couldn't reach something ({info['crash']}); the smoke network has "
                "no internet, so check this on the real network"
            )
        elif info["crash"]:
            problems.append(f"{service} logged a crash: {info['crash']}")
    return {"step": "All services run without a crash", "ok": not problems,
            "detail": "; ".join(problems or warnings)}  # fmt: skip


def _failed(steps: list, log: str, message: str) -> dict[str, Any]:
    return {"ok": False, "steps": steps, "message": message, "log": log[-sandbox.MAX_OUTPUT :]}


def run_and_save(ws: Workspace) -> dict[str, Any]:
    """The smoke test on the project's deployment, with its result kept."""
    fresh = Workspace(ws.root)
    design = fresh.read_design()
    if design is None:
        raise LLMError("There is no design yet.")
    result = smoke_test(fresh.root, design)
    if result.get("no_docker"):
        raise LLMError(result["message"])
    return save_smoke(fresh, result)


def smoke_job(ws: Workspace, announcement: str):
    """The background job for "Run smoke test": no AI involved."""
    chat = ChatLog(ws.root)
    announced: list[bool] = []

    async def run(progress: Progress) -> Reply:
        if not announced:
            chat.append("system", announcement)
            announced.append(True)
        progress("Building and starting it in Docker …")
        result = run_and_save(ws)
        log_event(ws.root, AGENT_NAME, f"Smoke test: {'passed' if result['ok'] else 'failed'}")
        reply = Reply(AGENT_NAME, f"Smoke test: {result['message']}")
        chat.append("assistant", reply.text, agent=reply.agent, context={"tab": "deployment"})
        return reply

    return run


# ---------------------------------------------------------------- input


def _services_text(design: DesignModel) -> str:
    return "\n".join(
        f"{service_name(n.name)} (deployment node {n.name!r}): {', '.join(n.runs)}"
        for n in design.deployment_nodes
    )


def build_input(
    ws: Workspace,
    design: DesignModel,
    message: str | None = None,
    existing: list[str] | None = None,
) -> str:
    """The agent's input: approved design and files. Deterministic, without real paths."""
    adapter = adapter_for(design.tech_stack.language)
    stack = design.tech_stack.model_dump(mode="json", exclude_none=True)
    components = [c.model_dump(mode="json") for c in design.components]
    code = read_structure(ws.root, design)
    try:
        dependencies = adapter.dependency_file()
    except UnknownToolchain:
        dependencies = "(none known)"
    parts = [
        f"TECH STACK:\n{json.dumps(stack)}",
        f"COMPONENTS:\n{json.dumps(components, indent=1)}",
        f"SERVICES (name: components):\n{_services_text(design)}",
        "PROJECT FILES:\n" + "\n".join(f"{VIRTUAL_ROOT}/{f}" for f in ws.files_of("code")),
        f"DEPENDENCY FILE: {dependencies}",
    ]
    if code.routes:
        parts.append("ROUTES IN THE CODE:\n" + "\n".join(code.routes))
    hints = adapter.deploy_hints()
    if hints:
        parts.append(f"LANGUAGE RULES:\n{hints}")
    if existing:
        parts.append("DEPLOYMENT FILES THAT EXIST:\n" + "\n".join(existing))
    if message:
        parts.append(f"REQUEST FROM THE DEVELOPER:\n{message}")
    else:
        parts.append("YOUR TASK:\nWrite the complete deployment.")
    return "\n\n".join(parts)


# ---------------------------------------------------------------- the agent


@dataclass
class _Session:
    ws: Workspace
    folder: Path
    design: DesignModel
    attempts: int = 0
    last: dict[str, Any] | None = None
    summary: str | None = None


def _tools(session: _Session) -> list:
    @function_tool
    def deploy_check() -> str:
        """Compare the deployment files with the design."""
        write_run_script(session.folder, session.ws.name)
        found = check(session.design, session.folder)
        if not found:
            return "It matches the design. Now call smoke_test."
        return f"{len(found)} problem(s):\n" + "\n".join(f"- {p.message}" for p in found)

    @function_tool(name_override="smoke_test")
    def smoke_test_tool() -> str:
        """Build, start, check, and stop the program in Docker. Returns what happened."""
        if session.attempts >= MAX_SMOKE_TESTS:
            return "No more attempts. Call finish and say what still fails."
        write_run_script(session.folder, session.ws.name)
        if check(session.design, session.folder):
            return "Fix what deploy_check lists first."
        session.attempts += 1
        session.last = smoke_test(session.folder, session.design)
        passed = session.last["ok"]
        log_event(session.ws.root, AGENT_NAME, f"Smoke test: {'passed' if passed else 'failed'}")
        if passed:
            return "It works. Call finish."
        if session.last.get("no_docker"):
            return f"{session.last['message']} Call finish and say so."
        log = session.last.get("log", "")[-MAX_LOG_FOR_AGENT:]
        log = untrusted.framed(session.ws.root, log, "the services' log", AGENT_NAME)
        return f"It failed: {session.last['message']}\nLOG:\n{log}"

    @function_tool
    def finish(summary: str) -> str:
        """End the job. summary: what you built, and anything the developer must know."""
        if not_an_answer(summary):
            return "Not accepted: write a real summary."
        last = session.last or {}
        if last.get("ok") or last.get("no_docker") or session.attempts >= MAX_SMOKE_TESTS:
            session.summary = summary.strip()
            return "Done."
        return "Not accepted: the smoke test hasn't passed yet. Fix it and run it."

    return [deploy_check, smoke_test_tool, finish]


def _refusal(ws: Workspace) -> str | None:
    state = ws.refresh_status()
    if PHASES.index(state.phase) < PHASES.index("deployment"):
        return (
            "The deployment phase hasn't started. Approve the tests, then click ▶ Start deployment."
        )
    for artefact in ("design", "code", "tests"):
        status = state.artefacts[artefact]
        if status != "approved":
            return (
                f"I deploy only approved work, and {artefact} is {status} now. "
                f"Approve it first ({artefact.capitalize()} tab)."
            )
    return None


async def run_devops(
    ws: Workspace,
    progress: Progress,
    *,
    developer_message: str | None = None,
    provider=None,
) -> Reply:
    """One job of the DevOps agent. Returns the reply for the chat."""
    ws = Workspace(ws.root)  # the page's cached status can be old, above all on a Retry
    refusal = _refusal(ws)
    if refusal:
        return Reply(AGENT_NAME, refusal)
    design = ws.read_design()
    existing = ws.files_of("deployment")
    first = not existing
    prompt = build_input(ws, design, developer_message, existing)
    summary = " ".join((developer_message or "from the approved design").split())
    proposal = ws.start_proposal(f"Deployment: {title(summary)}")
    (proposal.path / "deploy").mkdir(exist_ok=True)
    session = _Session(ws, proposal.path, design)
    progress("The DevOps agent reads the design and the project …")
    try:
        async with file_server(
            proposal.path,
            write=True,
            virtual=VIRTUAL_ROOT,
            tools=FILE_TOOLS,
            writable=WRITABLE,
            hidden=HIDDEN,
        ) as files:
            agent = make_agent(
                AGENT_NAME,
                INSTRUCTIONS,
                "working",
                tools=_tools(session),
                mcp_servers=[files],
                tool_choice="required",  # every step is a tool call; finish ends it
            )
            agent.reset_tool_choice = False

            def ended(context, results) -> ToolsToFinalOutputResult:
                done = session.summary is not None
                return ToolsToFinalOutputResult(
                    is_final_output=done, final_output=session.summary if done else None
                )

            agent.tool_use_behavior = ended
            outcomes: list[str] = []  # how each try ended
            for attempt in range(2):
                try:
                    await run_agent(
                        agent,
                        prompt,
                        ws.root,
                        action="Write the deployment",
                        why="Make the approved design runnable (P6)",
                        provider=provider,
                        max_turns=MAX_TURNS,
                    )
                    outcomes.append("ended")
                except MaxTurnsExceeded:
                    log_event(ws.root, AGENT_NAME, "Ran out of steps")
                    outcomes.append("ran out of steps")
                # Found in the large end-to-end test: the first try ended after one model
                # call without writing a file (the job failed; Retry then worked). Ask
                # once more within the job before giving up.
                if not first or (proposal.path / COMPOSE_FILE).is_file() or attempt:
                    break
                log_event(ws.root, AGENT_NAME, "Asked again: it wrote no deployment")
                more_reasoning(ws.root, AGENT_NAME, "working", 1, "It wrote no deployment")
                raise_effort(agent, "working", 1)  # step 44: the cascade
                progress("Asking the DevOps agent again: it wrote no deployment yet …")
                prompt = (
                    f"{prompt}\n\nIMPORTANT: you ended without writing {COMPOSE_FILE}. Write "
                    "the deployment files now with the file tools, then run the checks."
                )
        if (proposal.path / COMPOSE_FILE).is_file():
            write_run_script(proposal.path, ws.name)
        changed = ws.proposal_files(proposal.id)
    except FileAccessError as error:
        ws.discard_proposal(proposal.id)
        raise LLMError(str(error)) from error
    except BaseException:
        ws.discard_proposal(proposal.id)
        raise
    written = [f for f in changed if f != ".gitignore"]
    if first and COMPOSE_FILE not in written:
        ws.discard_proposal(proposal.id)
        # Each try as it ended (review of PR #5: "twice" described only the last one).
        if len(set(outcomes)) == 1:
            how = outcomes[0] + (" twice" if len(outcomes) == 2 else "")
        else:
            how = f"first {outcomes[0]}, then {outcomes[1]}"
        files = f" (it wrote only {', '.join(written)})" if written else ""
        raise LLMError(
            f"The DevOps agent {how} without writing {COMPOSE_FILE}{files}, so there is no "
            "deployment. Please try again."
        )
    if not first and outcomes[-1:] == ["ran out of steps"] and session.summary is None:
        # Found in the 2026-12-09 run: a fix run ran out of steps, and its half-done files
        # (a smoke label "/nope", an emptied config.example, a probe.txt) were offered as a
        # proposal to accept (step 48). A run that didn't finish proposes nothing.
        ws.discard_proposal(proposal.id)
        touched = f" It had changed {', '.join(written)}." if written else ""
        last = (session.last or {}).get("message") or "none ran"
        raise LLMError(
            "The DevOps agent ran out of steps before it finished, so nothing is proposed: "
            f"a half-done change could break the deployment.{touched} Its last smoke test: "
            f"{str(last).rstrip('.')}. Please try again, or describe the fix more narrowly in "
            "the chat."
        )
    if not written:
        ws.discard_proposal(proposal.id)
        return Reply(AGENT_NAME, session.summary or "Nothing in the deployment needed to change.")
    text = f"{session.summary}\n\n" if session.summary else ""
    if first:
        ws.accept_proposal(proposal.id, "First draft of the deployment")
        fresh = Workspace(ws.root)
        progress("Running the smoke test on the saved files …")
        result = smoke_test(fresh.root, design)
        if result.get("no_docker"):
            return Reply(AGENT_NAME, f"{text}The deployment is saved, but: {result['message']}")
        save_smoke(fresh, result)
        return Reply(
            AGENT_NAME,
            f"{text}Smoke test: {result['message']}\n\nSee the Deployment tab. To run it "
            "yourself: ./run.sh",
        )
    outcome = (session.last or {}).get("message", "The smoke test didn't run.")
    return Reply(
        AGENT_NAME,
        f"{text}Smoke test of the proposal: {outcome}\n\nReview the diff under "
        '"Proposed changes" in the Deployment tab and accept or discard it.',
    )


# ---------------------------------------------------------------- explain


async def explain(
    ws: Workspace,
    progress: Progress,
    message: str,
    *,
    tab: str | None = "deployment",
    provider=None,
) -> Reply:
    """Questions about the deployment, read-only."""
    design = ws.read_design()
    files = ws.files_of("deployment")
    if design is None or not files:
        return Reply(AGENT_NAME, "There is no deployment yet to explain.")
    decisions = ws.read_decisions()
    texts = []
    for path in files:
        try:
            texts.append(f"--- {path}\n{ws.read_file(path)[:6000]}")
        except (OSError, UnicodeDecodeError):
            continue
    parts = [
        f"SERVICES:\n{_services_text(design)}",
        "DESIGN DECISIONS:\n"
        + json.dumps(
            [d.model_dump(mode="json") for d in (decisions.decisions if decisions else [])],
            indent=1,
        ),
        "DEPLOYMENT FILES:\n" + "\n".join(texts),
    ]
    chat = discussion(ws.root, tab, message)
    if chat:
        lines = "\n".join(f"{who}: {text}" for who, text in chat)
        parts.append(f"RECENT CHAT (oldest first):\n{lines}")
    parts.append(f"THE QUESTION:\n{message}")
    prompt = "\n\n".join(parts)
    progress("The DevOps agent reads the deployment …")
    agent = make_agent(AGENT_NAME, EXPLAIN_INSTRUCTIONS, "working", output_type=DeployExplanation)
    for _ in range(3):
        result = await run_agent(
            agent,
            prompt,
            ws.root,
            action="Explain the deployment",
            why="The developer asked about the deployment (P6)",
            provider=provider,
        )
        answer = result.final_output.answer.strip()
        if not not_an_answer(answer):
            return Reply(AGENT_NAME, answer)
        prompt += "\n\nIMPORTANT: write the actual answer in 'answer'."
    raise LLMError("The DevOps agent didn't give an answer. Please ask again.")


# ---------------------------------------------------------------- job


def devops_job(ws: Workspace, announcement: str, **kwargs: Any):
    """A background job for the UI buttons: announces itself (R7), runs the agent."""
    chat = ChatLog(ws.root)
    announced: list[bool] = []

    async def run(progress: Progress) -> Reply:
        if not announced:
            chat.append("system", announcement)
            announced.append(True)
        reply = await run_devops(ws, progress, **kwargs)
        chat.append("assistant", reply.text, agent=reply.agent, context={"tab": "deployment"})
        return reply

    return run
