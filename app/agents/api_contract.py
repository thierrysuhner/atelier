"""P2 — the Architect writes the API contract (step 37).

The endpoints of every component that offers HTTP: method, path, the fields it reads, what
it answers, its documented errors, the use cases it serves, and the class method that
serves it. A mode of its own, not part of the Architect's design answer: that answer's
schema is in the key of every recorded answer, and a design without endpoints stays
exactly as it was.

Our code gives new endpoints real IDs (API-01, R11), refuses dropped ones that weren't
deleted on purpose, checks the contract (component, use case, handler, no two alike) and,
for an update from the code, that the chosen differences are gone. The result is a
proposal (R5); `design/openapi.yaml` is generated from it.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field

from app.agents.architect import AGENT_NAME
from app.core import drift
from app.core.chat import ChatLog, Reply, title
from app.core.diagram_check import check
from app.core.ids import AgentOutputError
from app.core.jobs import Progress
from app.core.llm import LLMError, make_agent, run_agent
from app.core.schemas import DesignModel, Endpoint
from app.core.structure_check import read_structure
from app.core.workspace import Workspace, WorkspaceError

MAX_ATTEMPTS = 3
WEB_INTERFACES = ("web", "api", "http", "rest", "html")


class ApiContractResult(BaseModel):
    message: str = Field(description="one or two sentences to the developer")
    endpoints: list[Endpoint] = Field(
        description="the COMPLETE contract: existing endpoints with their IDs, new ones "
        "API-NEW-1, ..."
    )
    deletions: list[str] = Field(default=[], description="endpoint IDs removed on purpose")


INSTRUCTIONS = """\
You are the Architect. Write the API contract of an approved software design: the HTTP
endpoints of every component that offers HTTP (a web app's pages and form posts count).
Each endpoint has:
- id: keep existing IDs; new ones API-NEW-1, API-NEW-2, ...
- method and path (path parameters in braces: /books/{book_id});
- summary: what it does, in one short sentence;
- request: the fields it reads from the body (a form or JSON), with types; [] for none;
- response: a class of the design ("Book", "list[Book]"), "html" for a page, "redirect"
  after a form post, or "none";
- errors: the error answers a client can get, each with its status code
  ("404 the book doesn't exist", "409 Not available", "400 the title is empty");
- component: the component that offers it;
- use_case_ids: the use cases it serves (at least one);
- handler: the method of the design that serves it, as Class.method; it must exist.
Every use case a user reaches over HTTP needs its endpoints. A page with a form usually
has a GET (the page) and a POST (the form). Don't invent features beyond the use cases.
If people use the program in a browser (interface web), its pages are endpoints too:
GET / answers "html" (the start page), and so does every other page they open; a program
that runs in the browser alone still has GET /, the page that loads it.
If ROUTES IN THE CODE are listed, the code exists: describe the routes it has, with
their real paths, where they serve the design's use cases. Return ALL endpoints;
list IDs you remove on purpose in deletions.
"""


def offers_http(design: DesignModel) -> bool:
    interface = (design.tech_stack.interface or "").lower()
    return any(word in interface for word in WEB_INTERFACES) or bool(design.endpoints)


def _design_part(design: DesignModel) -> str:
    lines = [f"Tech stack: {design.tech_stack.model_dump(exclude_none=True)}"]
    lines.append("Components: " + ", ".join(c.name for c in design.components))
    for uc in design.use_cases:
        lines.append(f"{uc.id} {uc.name} (actors: {', '.join(uc.actors)})")
    for cls in design.classes:
        lines.append(f"class {cls.name} (component {cls.component}):")
        for method in cls.methods:
            params = ", ".join(f"{p.name}: {p.type}" for p in method.params)
            lines.append(f"  {method.name}({params}) -> {method.returns or 'None'}"
                         + (f"  # {method.description}" if method.description else ""))  # fmt: skip
        for attribute in cls.attributes:
            lines.append(f"  .{attribute.name}: {attribute.type}")
    return "\n".join(lines)


def build_input(ws: Workspace, design: DesignModel, from_code: list[dict] | None) -> str:
    parts = [f"PROJECT: {ws.name}", "DESIGN:\n" + _design_part(design)]
    current = [e.model_dump() for e in design.endpoints]
    parts.append("CURRENT ENDPOINTS:\n" + (json.dumps(current, indent=1) if current else "(none)"))
    if ws.files_of("code"):
        routes = read_structure(ws.root, design).routes
        parts.append("ROUTES IN THE CODE:\n" + ("\n".join(routes) if routes else "(none)"))
    if from_code:
        lines = "\n".join(f"- {item['message']}" for item in from_code)
        parts.append(
            "YOUR TASK:\nUpdate the contract to the code for these differences only; keep "
            f"everything else as it is:\n{lines}"
        )
    else:
        parts.append("YOUR TASK:\nWrite the API contract.")
    return "\n\n".join(parts)


def problems_of(
    ws: Workspace, design: DesignModel, result: ApiContractResult, from_code: list[dict] | None
) -> tuple[DesignModel | None, list[str]]:
    """The design with the proposed contract and real IDs, or what is wrong with it."""
    kept = {e.id for e in result.endpoints} | set(result.deletions)
    dropped = [e.id for e in design.endpoints if e.id not in kept]
    if dropped:
        return None, [f"You left out {', '.join(dropped)}: keep them, or list them in deletions."]
    if not result.endpoints:
        return None, ["The contract has no endpoints."]
    candidate = DesignModel.with_contract(design.core(), result.endpoints)
    try:
        saved = ws.apply_agent_output(candidate, [], result.deletions)
    except (AgentOutputError, WorkspaceError, ValueError) as error:
        return None, [str(error)]
    found = [
        p.message for p in check(saved, ws.read_requirements())
        if p.kind.startswith("endpoint_")
    ]  # fmt: skip
    if from_code:
        found += [
            f"Still differs from the code: {m}" for m in drift.still_differs(ws, saved, from_code)
        ]
    return saved, found


async def write_contract(
    ws: Workspace, progress: Progress, *, from_code: list[dict] | None = None, provider=None
) -> Reply:
    design = ws.read_design()
    if design is None:
        return Reply(AGENT_NAME, "There is no design yet.")
    if not offers_http(design):
        return Reply(AGENT_NAME, "This design offers no HTTP interface, so it needs no API "
                                 "contract.")  # fmt: skip
    progress("The Architect writes the API contract …")
    agent = make_agent(AGENT_NAME, INSTRUCTIONS, "thinking", output_type=ApiContractResult)
    prompt = build_input(ws, design, from_code)
    best: tuple[DesignModel, list[str], str] | None = None
    for attempt in range(MAX_ATTEMPTS):
        run = await run_agent(
            agent,
            prompt,
            ws.root,
            action="Write the API contract",
            why="Update the API contract from the code" if from_code else "API contract (P2)",
            provider=provider,
        )
        result: ApiContractResult = run.final_output
        saved, problems = problems_of(ws, design, result, from_code)
        if saved is not None and (best is None or len(problems) < len(best[1])):
            best = (saved, problems, result.message)
        if saved is not None and not problems:
            break
        progress(f"Asking the Architect again ({attempt + 2} of {MAX_ATTEMPTS}) …")
        prompt += "\n\nYOUR LAST ANSWER HAD THESE PROBLEMS, fix them:\n" + "\n".join(
            f"- {p}" for p in problems
        )
    if best is None:
        # Karla's large project (duplicate endpoint IDs): the failure didn't say why (step 48).
        raise LLMError(
            f"The Architect's API contract couldn't be used ({problems[0].rstrip('.')}). "
            "Please try again."
        )
    saved, problems, message = best
    if saved.endpoints == design.endpoints:
        return Reply(AGENT_NAME, f"{message}\n\nThe contract stays as it is.")
    count = len(saved.endpoints)
    proposal = ws.propose_structured(
        saved, label=f"Design: {title('API contract, ' + str(count) + ' endpoints')}"
    )
    still = "\n".join(f"- {p}" for p in problems)
    return Reply(
        AGENT_NAME,
        f"{message}\n\nI've proposed an API contract with {count} endpoint(s) "
        f"({proposal.id}); design/openapi.yaml is generated from it. Review the diff under "
        '"Proposed changes" in the Design tab.' + (f"\n\nStill open:\n{still}" if still else ""),
    )


def contract_job(ws: Workspace, announcement: str, **kwargs: Any):
    """A background job for "Write the API contract" (announced in the chat, R7)."""
    chat = ChatLog(ws.root)
    announced: list[bool] = []

    async def run(progress: Progress) -> Reply:
        if not announced:
            chat.append("system", announcement)
            announced.append(True)
        reply = await write_contract(ws, progress, **kwargs)
        chat.append("assistant", reply.text, agent=reply.agent, context={"tab": "design"})
        return reply

    return run
