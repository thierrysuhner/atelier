"""P1 — the Requirements Reviewer (step 62).

Karla's idea: like a pull request, the work of an agent gets a review before it goes on.
The Design Reviewer did that for the design (step 10); the requirements only had the
search for conflicts (step 36), which leaves out what a tester trips over: a rule the
features need that nobody wrote down, "an error message is shown" without saying which,
a limit tested on one side only. Found in the study-rooms showcase (13 December).

Like the Design Reviewer it only reads, and its findings are comments, not a gate: each
names its requirements or criteria and suggests the wording; the developer fixes one (the
Requirements Analyst proposes the change, or after the design phase a change plan) or
ignores it with a reason. It runs on request, so a fix never starts another review by
itself (no ping-pong between agents). REVIEWER_MODEL puts it on another model than the
analyst's, as for the Design Reviewer: the same model tends to miss the same things.

Findings are runtime data next to the proposals (`.proposals/`, not versioned), valid for
the requirements they were found in.
"""

from __future__ import annotations

import inspect
import json
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.agents.requirements import _requirements_yaml
from app.agents.requirements_review import fingerprint, known_conflicts
from app.core import fixing
from app.core.chat import ChatLog, Reply
from app.core.jobs import Progress
from app.core.llm import LLMError, log_event, make_agent, run_agent
from app.core.requirements_check import check
from app.core.schemas import RequirementsDoc
from app.core.workspace import PROPOSALS_DIR, Workspace, write_atomically

AGENT_NAME = "Requirements Reviewer"
REVIEW_FILE = "requirements-findings.json"
IGNORED_FILE = "ignored-requirements-findings.json"
MAX_FINDINGS = 10  # the most important; more reads as noise (as a long PR review does)
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}

FindingType = Literal[
    "missing_rule",
    "untestable_criterion",
    "one_sided_limit",
    "not_atomic",
    "unmeasurable",
    "other",
]


class RequirementFinding(BaseModel):
    id: str = Field(description="R-1, R-2, ... (renumbered by the environment)")
    type: FindingType
    severity: Literal["high", "medium", "low"]
    elements: list[str] = Field(
        description="the requirements or acceptance criteria concerned: REQ-003, REQ-003-AC2"
    )
    explanation: str = Field(description="what is wrong, in one to three sentences")
    suggested_fix: str = Field(
        description="the concrete change: the wording of the new or changed requirement or "
        "acceptance criterion"
    )


class RequirementsReviewResult(BaseModel):
    summary: str = Field(
        description="one complete sentence on the overall state of the requirements"
    )
    findings: list[RequirementFinding]


INSTRUCTIONS = """\
You are the Requirements Reviewer in a software engineering environment. Like the reviewer
of a pull request, you read the requirements the Requirements Analyst wrote and report the
concrete problems a developer or a tester would trip over. You never change them.

Report only these, each tied to requirements or criteria by their IDs:
- missing_rule: a rule the described features need to work correctly that no requirement
  states (an end that comes after its start, only the person who booked may cancel, what
  happens to an empty input). Only rules the described features need; never new features;
- untestable_criterion: an acceptance criterion a tester can't check as written: "an error
  message is shown" without saying which, "quickly", "easily", a result without its value;
- one_sided_limit: a limit whose criteria test one side only (the largest value allowed,
  but not the first one refused, or the other way round);
- not_atomic: a requirement that says several things at once (a technology and a
  behaviour, two unrelated rules), so it can't be approved, traced or changed on its own;
- unmeasurable: a non-functional requirement without a measurable target (a time, a
  number, a named standard);
- other: another concrete problem.
No style or wording preferences, no conflicts or overlaps (the conflict search reports
those), nothing the quality check already lists, no repeats of findings the developer
ignored. Severity: high = the program would likely be built wrong; medium = a developer or
tester would have to guess; low = minor. Report at most the ten most important.

Each finding names its requirements or criteria, says what is wrong in one to three
sentences, and suggests the concrete change: the wording of the new or changed requirement
or criterion. If the requirements are fine, return no findings.
"""


# ---------------------------------------------------------------- storage


def _folder(ws: Workspace) -> Path:
    folder = ws.root / PROPOSALS_DIR
    folder.mkdir(exist_ok=True)
    return folder


def _read(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default
    except (json.JSONDecodeError, OSError):
        return default  # runtime data: a broken file means "not reviewed yet"


def _write(path: Path, data: Any) -> None:
    write_atomically(path, json.dumps(data, indent=1, ensure_ascii=False))


def last_review(ws: Workspace) -> dict[str, Any] | None:
    """{fingerprint, summary, findings} of the last review, or None."""
    return _read(_folder(ws) / REVIEW_FILE, None)


def ignored_findings(ws: Workspace) -> list[dict[str, Any]]:
    return _read(_folder(ws) / IGNORED_FILE, [])


def _key(finding: dict[str, Any]) -> tuple:
    return (finding["type"], tuple(sorted(finding["elements"])))


def ignore_finding(ws: Workspace, finding_id: str, reason: str) -> dict[str, Any] | None:
    """The finding disappears, and later reviews don't report it again. Returns it."""
    data = last_review(ws)
    finding = next((f for f in (data or {}).get("findings", []) if f["id"] == finding_id), None)
    if data is None or finding is None:
        return None
    data["findings"] = [f for f in data["findings"] if f["id"] != finding_id]
    _write(_folder(ws) / REVIEW_FILE, data)
    _write(
        _folder(ws) / IGNORED_FILE,
        [*ignored_findings(ws), {**finding, "reason": reason.strip() or None}],
    )
    return finding


def settle_fixes(ws: Workspace) -> None:
    """Findings sent to *Fix*: forgotten once their proposal is accepted or their change is
    finished, back in the review if it came to nothing (review of PR #25; app/core/fixing.py)."""
    ignored = {_key(f) for f in ignored_findings(ws)}
    fixing.settle(ws, "requirements", _folder(ws) / REVIEW_FILE, "R-", lambda f: _key(f) in ignored)


def drop_findings(ws: Workspace, finding_ids: list[str]) -> None:
    """Remove findings that are being fixed (not ignored)."""
    data = last_review(ws)
    if data:
        data["findings"] = [f for f in data["findings"] if f["id"] not in finding_ids]
        _write(_folder(ws) / REVIEW_FILE, data)


# ---------------------------------------------------------------- input


def build_input(ws: Workspace, doc: RequirementsDoc) -> str:
    """Deterministic (no dates, no paths), so answers can be replayed."""
    quality = [f"- {p.message}" for p in check(doc) if p.kind != "open_question"]
    conflicts = [
        f"- {f['kind']} ({', '.join(f['ids'])}): {f['reason']}" for f in known_conflicts(ws, doc)
    ]
    ignored = [
        f"- {f['type']} {', '.join(f['elements'])}: {f['explanation']}"
        + (f" (reason: {f['reason']})" if f.get("reason") else "")
        for f in ignored_findings(ws)
    ]
    return "\n\n".join(
        [
            f"PROJECT: {ws.name}",
            f"DESCRIPTION FROM THE DEVELOPER:\n{ws.description() or '(none)'}",
            f"REQUIREMENTS (YAML):\n{_requirements_yaml(doc)}",
            "FOUND BY THE QUALITY CHECK (don't repeat):\n" + ("\n".join(quality) or "(none)"),
            "CONFLICTS AND OVERLAPS ALREADY KNOWN (don't repeat):\n"
            + ("\n".join(conflicts) or "(none)"),
            "FINDINGS THE DEVELOPER IGNORED (don't report them again):\n"
            + ("\n".join(ignored) or "(none)"),
            "YOUR TASK:\nReview the requirements. Report concrete problems only.",
        ]
    )


def kept_findings(
    doc: RequirementsDoc, result: RequirementsReviewResult, ignored: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[str]]:
    """The findings to show, numbered R-1, ..., most severe first; and the IDs they named
    that don't exist. A finding keeps only existing IDs; one left with none is dropped, as
    is one the developer ignored before."""
    known = set(doc.all_ids()) - {q.id for q in doc.open_questions}
    skipped = {_key(f) for f in ignored}
    kept, unknown = [], []
    for finding in result.findings:
        named = list(dict.fromkeys(e.strip() for e in finding.elements))
        unknown += [e for e in named if e not in known]
        data = finding.model_dump() | {"elements": [e for e in named if e in known]}
        if data["elements"] and finding.explanation.strip() and _key(data) not in skipped:
            kept.append(data)
    kept.sort(key=lambda f: SEVERITY_ORDER[f["severity"]])
    kept = [{**f, "id": f"R-{n}"} for n, f in enumerate(kept[:MAX_FINDINGS], start=1)]
    return kept, sorted(set(unknown))


def findings_text(findings: list[dict[str, Any]]) -> str:
    return "\n".join(
        f"- {f['id']} [{f['severity']}, {f['type'].replace('_', ' ')}] "
        f"({', '.join(f['elements'])}): {f['explanation']} Suggested fix: {f['suggested_fix']}"
        for f in findings
    )


def fix_request(findings: list[dict[str, Any]]) -> str:
    """The request to the analyst (or the change plan) that fixes exactly these."""
    return (
        "Fix these findings of the Requirements Reviewer in the requirements, and only these. "
        "Use the suggested wording where it fits; keep every other requirement as it is.\n"
        + findings_text(findings)
    )


# ---------------------------------------------------------------- run


async def review(ws: Workspace, progress: Progress, provider=None) -> Reply:
    """Review the requirements, keep the findings, and answer in the chat."""
    doc = ws.read_requirements()
    if doc is None or not doc.requirements:
        return Reply(AGENT_NAME, "There are no requirements yet to review.")
    progress("The Requirements Reviewer reviews the requirements …")
    agent = make_agent(AGENT_NAME, INSTRUCTIONS, "thinking", output_type=RequirementsReviewResult)
    prompt = build_input(ws, doc)
    ignored = ignored_findings(ws)
    findings: list[dict[str, Any]] = []
    summary = ""
    for _ in range(2):
        run = await run_agent(
            agent,
            prompt,
            ws.root,
            action="Review the requirements",
            why="The developer asked for a review of the requirements (P1)",
            provider=provider,
        )
        result: RequirementsReviewResult = run.final_output
        summary = result.summary.strip()
        findings, unknown = kept_findings(doc, result, ignored)
        if not unknown:
            break
        prompt += f"\n\nIMPORTANT: {', '.join(unknown)} don't exist. Cite only real IDs."
    if len(re.findall(r"[A-Za-z]{2,}", summary)) < 3:
        raise LLMError("The Requirements Reviewer had no usable answer. Please try again.")
    _write(
        _folder(ws) / REVIEW_FILE,
        {"fingerprint": fingerprint(doc), "summary": summary, "findings": findings},
    )
    high = sum(f["severity"] == "high" for f in findings)
    log_event(
        ws.root,
        AGENT_NAME,
        f"Reviewed the requirements: {len(findings)} finding(s), {high} high",
        "Review (P1)",
    )
    if not findings:
        return Reply(AGENT_NAME, f"{summary}\n\nNo findings.")
    return Reply(
        AGENT_NAME,
        f"{summary}\n\n{findings_text(findings)}\n\nThe findings are listed in the Requirements "
        "tab: Fix one (the Requirements Analyst proposes the change) or Ignore it.",
    )


def review_job(ws: Workspace, announcement: str):
    """A background job for the "Review requirements" button (announced in the chat, R7)."""
    chat = ChatLog(ws.root)
    announced: list[bool] = []

    async def run(progress: Progress) -> Reply:
        if not announced:
            chat.append("system", announcement)
            announced.append(True)
        reply = await review(ws, progress)
        chat.append("assistant", reply.text, agent=reply.agent, context={"tab": "requirements"})
        return reply

    return run


def fix_job(ws: Workspace, finding_ids: list[str], after_design: bool):
    """Fix these findings: until the code phase the analyst proposes the change; later a
    change plan carries it through everything built from the requirements (as for the
    conflicts). The findings are dropped once there is a proposal or a plan, not when the
    analyst only asked back (as for the Design Reviewer's, step 10)."""
    from app.agents import consistency
    from app.agents import requirements as analyst
    from app.core import change as plans

    found = [f for f in (last_review(ws) or {}).get("findings", []) if f["id"] in finding_ids]
    request = fix_request(found)
    what = ", ".join(finding_ids)
    if after_design:
        inner = consistency.plan_job(
            ws, f"The Consistency Keeper plans the fix of {what} in the requirements.", request
        )
    else:
        inner = analyst.analyst_job(
            ws,
            f"The Requirements Analyst fixes {what} (found by the Requirements Reviewer).",
            developer_message=request,
        )

    async def run(progress: Progress) -> Reply:
        proposals = {p.id for p in ws.list_proposals()}
        had_plan = plans.load(ws) is not None
        reply = inner(progress)
        if inspect.isawaitable(reply):  # the agents' jobs are async, a test's may not be
            reply = await reply
        plan = None if had_plan else plans.load(ws)
        made = {p.id for p in ws.list_proposals()} - proposals
        if plan is not None or made:  # the findings wait for their fix (review of PR #25)
            fixing.remember(ws, "requirements", found, proposals=sorted(made), change=plan)
            drop_findings(ws, finding_ids)
        return reply

    return run
