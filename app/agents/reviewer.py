"""P3 — the Design Reviewer (step 10).

Reviews a design (the current one, or one the Architect proposes) against the
approved requirements and reports concrete problems, each tied to requirements or
design elements, with a suggested fix. It only reads: its tools look things up, its
answer is a list of findings.

Our code adds what the deterministic design check finds (so a blocking problem is
never missing because the model overlooked it), drops findings the developer ignored
before, and numbers the findings F-1, F-2, ...

Findings are runtime data, kept next to the proposals (`.proposals/`, not
versioned): ignoring a finding is not a design change, so it never turns an
approved design back into a draft.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Literal

from agents import function_tool
from agents.exceptions import MaxTurnsExceeded
from pydantic import BaseModel, Field

from app.core import fixing
from app.core.design_diff import Change
from app.core.diagram_check import check
from app.core.diagram_check import negated as _negated
from app.core.jobs import Progress
from app.core.llm import log_event, make_agent, run_agent
from app.core.schemas import DecisionLog, DesignModel, RequirementsDoc
from app.core.trace import TraceGraph
from app.core.workspace import PROPOSALS_DIR, Workspace, write_atomically

AGENT_NAME = "Design Reviewer"
FindingType = Literal[
    "missing_class",
    "uncovered_requirement",
    "unclear_responsibility",
    "unneeded_element",
    "missing_relation",
    "inconsistency",
    "other",
]
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


class ReviewFinding(BaseModel):
    id: str = Field(description="F-1, F-2, ... (renumbered by the environment)")
    type: FindingType
    severity: Literal["high", "medium", "low"]
    elements: list[str] = Field(
        description="the requirements or design elements concerned: REQ-003, REQ-003-AC2, "
        "UC-02, class:Loan, method:LoanService.borrow, component:web"
    )
    explanation: str = Field(description="what is wrong, in one to three sentences")
    suggested_fix: str = Field(description="a concrete change to the design model")


class ReviewResult(BaseModel):
    summary: str = Field(description="one sentence: the overall state of the design")
    findings: list[ReviewFinding]


INSTRUCTIONS = """\
You are the Design Reviewer in a software engineering environment. You review a
software design (one model from which all UML diagrams are drawn) against the
APPROVED requirements and report concrete problems. You never change the design.

Report only problems tied to requirements or design elements:
- uncovered_requirement: a requirement no use case covers, or an acceptance
  criterion no method contract implements, or a contract that contradicts it;
- missing_class: behaviour the requirements need that no class can carry;
- unclear_responsibility: a class that does too much, does nothing, or only holds
  data nobody owns;
- unneeded_element: more design than the requirements need, so it looks
  over-engineered: an interface, class, component or method that no use case, scenario
  or contract uses (an interface no component provides or nobody calls, a method no
  scenario calls and no criterion asks for), or a layer that only passes calls on.
  Suggest removing it, unless a decision in the log explains it;
- missing_relation: two classes the domain links (a booking is for a room) whose link
  the class diagram doesn't show, or a sequence call between classes without a relation;
- inconsistency: diagrams that don't fit together (a method that doesn't exist, a
  component on no node, a node that mixes the user's device and the server, ...);
- other: another concrete problem.
No style or naming preferences, no features beyond the requirements, no repeats of
findings the developer ignored. When you review a change, report the problems the
change introduces or leaves open; problems elsewhere in the design only if they are
high. Severity: high = a requirement can't be met or the
code would be wrong; medium = likely confusion or rework; low = minor.

Each finding names its elements (REQ-003, UC-02, class:Loan, method:X.y, ...), says
what is wrong, and suggests a concrete change to the model. The design check and the
coverage report are in your input; the tools check_design and coverage show them
again. If the design is fine, return no findings.

Your answer is final: put every problem you see into "findings". Never announce
further checks in the summary; do them first with the tools.
"""


# Step 49 (K5): in Karla's large project the login lived in one module-level variable and
# nobody could create the first admin; 27 requirements and 3 review rounds missed both.
# Only for projects with sign-in or roles, so other reviews keep their input as it was.
_ACCESS = re.compile(
    r"\b(log ?ins?|log ?outs?|sign[ -]?ins?|sign[ -]?ups?|passwords?|admins?|administrators?|"
    r"roles?|permissions?|accounts?|authenticat\w*|authori[sz]\w*|api[ -]?keys?)\b",
    re.IGNORECASE,
)
ACCESS_CHECKLIST = """\
ACCESS CHECKLIST (the project has sign-in or roles; report each gap as a finding):
- The first user of each role: how does the first admin come to exist (a seed from the
  settings, a set-up step)? Without one, nobody can sign in after the deployment.
- Who may do what: each use case or endpoint names the roles that may use it, and a
  method or its contract checks it (a visitor gets 401, a user without the role 403).
- State per visitor: who is signed in lives per request (a session cookie, a token),
  never in one variable the whole program shares.
- Secrets at rest: passwords and API keys are stored only as a hash (a slow one such as
  scrypt for passwords), never as plain text, so a copy of the data reveals none."""


def has_access_control(requirements_text: str, design_text: str) -> bool:
    return any(
        not _negated(text, m.start())
        for text in (requirements_text, design_text)
        for m in _ACCESS.finditer(text)
    )


# ---------------------------------------------------------------- storage


def _folder(ws: Workspace) -> Path:
    folder = ws.root / PROPOSALS_DIR
    folder.mkdir(exist_ok=True)
    return folder


def _read(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default
    except (json.JSONDecodeError, OSError):
        return default  # runtime data: a broken file means "no review yet"


def _write(path: Path, data: Any) -> None:
    write_atomically(path, json.dumps(data, indent=1, ensure_ascii=False))


def design_fingerprint(design: DesignModel) -> str:
    text = design.model_dump_json(by_alias=True, exclude_none=True)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def proposal_review(ws: Workspace, proposal_id: str) -> dict | None:
    """The review of a proposal: {request, element, alternative, rounds, summary, findings}."""
    return _read(_folder(ws) / f"{proposal_id}.review.json", None)


def save_proposal_review(ws: Workspace, proposal_id: str, data: dict) -> None:
    _write(_folder(ws) / f"{proposal_id}.review.json", data)


def current_review(ws: Workspace) -> dict | None:
    """The last review of the design itself ("Review design"): {fingerprint, summary,
    findings}."""
    return _read(_folder(ws) / "review.json", None)


def save_current_review(ws: Workspace, design: DesignModel, result: ReviewResult) -> None:
    _write(
        _folder(ws) / "review.json",
        {
            "fingerprint": design_fingerprint(design),
            "summary": result.summary,
            "findings": [f.model_dump() for f in result.findings],
        },
    )


EARLIER_NOTE = " (from the earlier review; the change may have fixed it)"


def _from_earlier(explanation: str) -> str:
    """The proposal's review didn't report this again, so it may be fixed: said so, since the
    review shows as current (re-review of PR #10)."""
    return explanation if explanation.endswith(EARLIER_NOTE) else explanation + EARLIER_NOTE


def carry_over_proposal_review(ws: Workspace, data: dict | None, reviewed_current: bool) -> None:
    """After a design proposal is accepted, its open findings join the design's own review,
    so they can still be fixed or ignored. Found in the physio-practice test: after Accept
    the remaining findings were gone from the Design tab. Merged with the design's earlier
    findings (review of PR #10: overwriting lost them), except those about elements the
    change removed. `reviewed_current`: the proposal's review saw it on top of the current
    design; if not, the review shows as outdated. `data`: the proposal's review, read
    before Accept removes it with the proposal."""
    design, requirements = ws.read_design(), ws.read_requirements()
    if design is None or requirements is None:
        return
    new = (data or {}).get("findings", [])
    earlier = current_review(ws) or {}
    known = _known_elements(requirements, design)
    keys = {_key(f) for f in new}
    kept = [
        {**f, "explanation": _from_earlier(f["explanation"])}
        for f in earlier.get("findings", [])
        if _key(f) not in keys and any(e in known for e in f["elements"])
    ]
    findings = sorted([*new, *kept], key=lambda f: SEVERITY_ORDER[f["severity"]])
    if not findings and not reviewed_current:
        return
    # Also without findings when the proposal's review saw it on top of the current design:
    # found in the review of PR #16, a fix whose review found nothing left the old
    # fingerprint, so the design counted as not reviewed and couldn't be approved (P3).
    _write(
        _folder(ws) / "review.json",
        {
            "fingerprint": design_fingerprint(design) if reviewed_current else "",
            "summary": (data or {}).get("summary") or earlier.get("summary", ""),
            "findings": [{**f, "id": f"F-{n}"} for n, f in enumerate(findings, start=1)],
        },
    )


def ignored_findings(ws: Workspace) -> list[dict]:
    return _read(_folder(ws) / "ignored-findings.json", [])


def _key(finding: dict) -> tuple:
    return (finding["type"], tuple(sorted(finding["elements"])))


def ignore_finding(ws: Workspace, finding_id: str, reason: str, proposal_id: str | None = None):
    """Ignore a finding (with an optional reason): it disappears, and later reviews
    don't report it again."""
    path = (
        _folder(ws) / f"{proposal_id}.review.json" if proposal_id else _folder(ws) / "review.json"
    )
    data = _read(path, None)
    if not data:
        return
    finding = next((f for f in data["findings"] if f["id"] == finding_id), None)
    if finding is None:
        return
    data["findings"] = [f for f in data["findings"] if f["id"] != finding_id]
    _write(path, data)
    ignored = ignored_findings(ws)
    ignored.append({**finding, "reason": reason.strip() or None})
    _write(_folder(ws) / "ignored-findings.json", ignored)


def settle_fixes(ws: Workspace) -> None:
    """Findings sent to *Fix*: forgotten once their proposal is accepted, back in the review
    if it was discarded (review of PR #25; app/core/fixing.py)."""
    ignored = {_key(f) for f in ignored_findings(ws)}
    fixing.settle(ws, "design", _folder(ws) / "review.json", "F-", lambda f: _key(f) in ignored)


def drop_finding(ws: Workspace, finding_id: str, proposal_id: str | None = None) -> None:
    """Remove a finding that is being fixed (not ignored)."""
    path = (
        _folder(ws) / f"{proposal_id}.review.json" if proposal_id else _folder(ws) / "review.json"
    )
    data = _read(path, None)
    if data:
        data["findings"] = [f for f in data["findings"] if f["id"] != finding_id]
        _write(path, data)


# ---------------------------------------------------------------- input


def _coverage(requirements: RequirementsDoc, design: DesignModel) -> list[str]:
    graph = TraceGraph()
    graph.rebuild_from(requirements, design)
    return [f.message for f in graph.coverage() if f.artefact == "design"]


def _check_lines(design: DesignModel, requirements: RequirementsDoc) -> list[str]:
    return [
        f"{'PROBLEM' if p.blocking else 'warning'}: {p.message}"
        for p in check(design, requirements)
    ]


def build_input(
    ws: Workspace,
    requirements: RequirementsDoc,
    design: DesignModel,
    decisions: DecisionLog | None,
    request: str | None = None,
    changes: list[str] | None = None,
) -> str:
    """Deterministic (no dates, no paths), so answers can be replayed."""
    from app.agents.architect import _requirements_text

    dump = design.model_dump(by_alias=True, mode="json", exclude_none=True)
    log = decisions.model_dump(mode="json") if decisions else {"decisions": []}
    ignored = ignored_findings(ws)
    wanted, designed = _requirements_text(requirements), json.dumps(dump, indent=1)
    parts = [
        f"PROJECT: {ws.name}",
        f"APPROVED REQUIREMENTS:\n{wanted}",
        f"DESIGN TO REVIEW:\n{designed}",
        f"DESIGN DECISIONS:\n{json.dumps(log, indent=1)}",
        "DESIGN CHECK:\n" + ("\n".join(_check_lines(design, requirements)) or "no problems"),
        "COVERAGE:\n" + ("\n".join(_coverage(requirements, design)) or "no gaps"),
        "FINDINGS THE DEVELOPER IGNORED (don't report them again):\n"
        + (
            "\n".join(
                f"- {f['type']} {', '.join(f['elements'])}: {f['explanation']}"
                + (f" (reason: {f['reason']})" if f.get("reason") else "")
                for f in ignored
            )
            or "(none)"
        ),
    ]
    if request:
        parts.append(f"THE DESIGN WAS JUST CHANGED FOR THIS REQUEST:\n{request}")
    if changes:  # found in the step 10 check: without it, old problems came back each time
        parts.append("WHAT THE CHANGE DID:\n" + "\n".join(f"- {c}" for c in changes))
    if has_access_control(wanted, designed):
        parts.append(ACCESS_CHECKLIST)
    parts.append("YOUR TASK:\nReview the design. Report concrete problems only.")
    return "\n\n".join(parts)


# ---------------------------------------------------------------- run


MAX_TOOL_CALLS = 3  # per review; then it answers (seen: it re-checked until out of steps)


def touched_elements(changed: list[Change]) -> set[str]:
    """The names a change touched, as findings name them without their prefix ("Loan",
    "LoanService.borrow", "UC-03"); a relation touches both of its classes."""
    names: set[str] = set()
    for change in changed:
        names |= {part.strip() for part in change.element.split("→") if part.strip()}
    return names


def _touches(finding: ReviewFinding, touched: set[str]) -> bool:
    for element in finding.elements:
        name = element.split(":", 1)[-1]
        owner = name.split(".")[0]
        if name in touched or owner in touched or any(t.split(".")[0] == name for t in touched):
            return True
    return False


def in_scope_of_change(finding: ReviewFinding, touched: set[str]) -> bool:
    """Karla's KS8: each "Fix all" round brought two new low findings, so it never ended.
    A review of a change reports high findings anywhere, medium ones in what the change
    touched, and no new low ones (the earlier review's stay, see `carry_over_...`)."""
    if finding.severity == "high":
        return True
    return finding.severity == "medium" and _touches(finding, touched)


def _tools(design: DesignModel, requirements: RequirementsDoc) -> list:
    used = [0]

    def enabled(*args: Any) -> bool:
        return used[0] < MAX_TOOL_CALLS

    @function_tool(is_enabled=enabled)
    def check_design() -> str:
        """The deterministic design check of the design under review."""
        used[0] += 1
        return "\n".join(_check_lines(design, requirements)) or "No problems."

    @function_tool(is_enabled=enabled)
    def coverage() -> str:
        """Coverage gaps (requirements, use cases, classes, components) of the design."""
        used[0] += 1
        return "\n".join(_coverage(requirements, design)) or "No gaps."

    return [check_design, coverage]


def _known_elements(requirements: RequirementsDoc, design: DesignModel) -> set[str]:
    known = set(requirements.all_ids())
    known |= {a.id for a in design.actors} | {u.id for u in design.use_cases}
    known |= {s.id for s in design.scenarios} | {a.id for a in design.activities}
    for cls in design.classes:
        known |= {cls.name, f"class:{cls.name}"}
        known |= {f"{cls.name}.{a.name}" for a in cls.attributes}  # e.g. Book.on_loan
        known |= {f"attribute:{cls.name}.{a.name}" for a in cls.attributes}
        known |= {f"{cls.name}.{m.name}" for m in cls.methods}
        known |= {f"method:{cls.name}.{m.name}" for m in cls.methods}
    known |= {c.name for c in design.components} | {
        f"component:{c.name}" for c in design.components
    }
    known |= {n.name for n in design.deployment_nodes}
    known |= {f"deploy:{n.name}" for n in design.deployment_nodes}
    return known


CHECK_ONLY = "these are the design check's results."


def is_check_only(result: ReviewResult) -> bool:
    """The Reviewer couldn't run or finish, so only our design check ran. Found in the
    2026-12-10 run (F4): the Architect's reply then said "checked it: no findings"."""
    return result.summary.endswith(CHECK_ONLY)


def check_only(design: DesignModel, requirements: RequirementsDoc, why: str) -> ReviewResult:
    """When the Reviewer can't run or finish: the design check's results (R8)."""
    findings = _from_check(design, requirements)
    return ReviewResult(
        summary=f"The Design Reviewer {why}; {CHECK_ONLY}",
        findings=[f.model_copy(update={"id": f"F-{n}"}) for n, f in enumerate(findings, 1)],
    )


def _from_check(design: DesignModel, requirements: RequirementsDoc) -> list[ReviewFinding]:
    """Blocking problems of the design check, as findings (always included)."""
    found = []
    for problem in check(design, requirements):
        if not problem.blocking:
            continue
        kind = (
            "uncovered_requirement"
            if problem.kind in ("uncovered_requirement", "criterion_without_contract")
            else "inconsistency"
        )
        element = problem.element.split(", ")[0] if problem.element else ""
        found.append(
            ReviewFinding(
                id="F-0",
                type=kind,
                severity="high",
                elements=[element] if element else [],
                explanation=f"{problem.message} (design check)",
                suggested_fix="Change the model so the design check passes for this element.",
            )
        )
    return found


def unlinked_additions(before: DesignModel, after: DesignModel) -> list[ReviewFinding]:
    """Classes and methods added to the design from hand-edited code (step 16) that no use
    case uses: a class without use cases, a method no scenario calls and whose contract
    names no acceptance criterion. Possibly a feature no requirement asks for, so the
    developer should see it (not left to the model)."""
    found = []
    old_classes = {c.name: c for c in before.classes}
    for item in after.classes:
        old = old_classes.get(item.name)
        if old is None and not item.use_case_ids:
            found.append(
                ReviewFinding(
                    id="F-0",
                    type="other",
                    severity="medium",
                    elements=[f"class:{item.name}"],
                    explanation=f"{item.name} was added from the hand-edited code, but it isn't "
                    "linked to any use case. It may be a feature no requirement asks for.",
                    suggested_fix="Link it to the use cases it serves, or remove it from the code "
                    "if no requirement needs it.",
                )
            )
            continue
        known = {m.name for m in old.methods} if old else set()
        for method in item.methods:
            if method.name in known:
                continue
            called = any(
                m.to == item.name and m.call == method.name
                for s in after.scenarios
                for m in s.messages
            )
            criteria = method.contract.acceptance_criteria if method.contract else []
            if not called and not criteria:
                found.append(
                    ReviewFinding(
                        id="F-0",
                        type="other",
                        severity="medium",
                        elements=[f"method:{item.name}.{method.name}"],
                        explanation=f"{item.name}.{method.name} was added from the hand-edited "
                        "code, but no use case uses it: no scenario calls it and its contract "
                        "names no acceptance criterion. It may be a feature no requirement asks "
                        "for.",
                        suggested_fix="Link it to the use case it serves (a scenario or an "
                        "acceptance criterion in its contract), or remove it from the code if no "
                        "requirement needs it.",
                    )
                )
    return found


_ANNOUNCES = re.compile(
    r"\b(I['’]ll|I will|I['’]m going to|I am going to|let me|next,? I|before finali[sz]ing)\b",
    re.IGNORECASE,
)


def _announces_more(summary: str) -> bool:
    """A summary that announces work still to do ("I'll check coverage as well before
    finalizing findings.") is not a review result."""
    return bool(_ANNOUNCES.search(summary))


async def review(
    ws: Workspace,
    design: DesignModel,
    decisions: DecisionLog | None,
    progress: Progress,
    *,
    request: str | None = None,
    changes: list[str] | None = None,
    provider=None,
    added_from_code: DesignModel | None = None,
    changed: list[Change] | None = None,
) -> ReviewResult:
    """Review a design (the current one or a proposed one; for a proposal, `changes`
    lists what it changed). Returns the findings, numbered F-1, ..., most severe first.
    `added_from_code`: the design before an update from the code (step 16); what that
    update added without a link to a use case is always reported. `changed`: what the
    change did, element by element; its review keeps only what `in_scope_of_change`."""
    requirements = ws.read_requirements()
    progress("The Design Reviewer is reviewing the design …")
    agent = make_agent(
        AGENT_NAME,
        INSTRUCTIONS,
        "thinking",
        tools=_tools(design, requirements),
        output_type=ReviewResult,
        # Seen in the browser check: it answered before looking ("I'll check the
        # deterministic results first"), with no findings. So it looks first.
        tool_choice="check_design",
    )
    prompt = build_input(ws, requirements, design, decisions, request, changes)
    known = _known_elements(requirements, design)
    result = None
    for _ in range(3):
        agent.tools = _tools(design, requirements)  # a fresh budget per try
        try:
            run = await run_agent(
                agent,
                prompt,
                ws.root,
                action="Review the design",
                why=f"Check the change: {request[:80]}" if request else "Design review (P3)",
                provider=provider,
                max_turns=8,
            )
        except MaxTurnsExceeded:
            prompt += "\n\nIMPORTANT: everything you need is in this input; answer directly."
            continue
        result = run.final_output
        if len(re.findall(r"[A-Za-z]{2,}", result.summary)) < 4:
            # Seen in the browser check: summary "x", no findings, almost no cost.
            prompt += "\n\nIMPORTANT: actually review the design; summarise it in a sentence."
            result = None
            continue
        if not result.findings and _announces_more(result.summary):
            # Seen in the physio-practice test: "I'll check coverage as well before
            # finalizing findings." with no findings was saved as a clean review. Only
            # without findings (review of PR #10): "let me point out the 3 gaps below"
            # with its findings is a real review.
            prompt += (
                "\n\nIMPORTANT: your last answer announced more checks instead of giving the "
                "result. Do the checks with the tools now, then give the final findings."
            )
            result = None
            continue
        # Unknown element names are dropped below, not sent back: measured in the
        # browser check, re-running the review for them tripled its time and cost.
        break
    if result is None:  # it couldn't finish: show what the design check found (R8)
        log_event(ws.root, AGENT_NAME, "Couldn't finish the review; showing the design check")
        result = ReviewResult(
            summary=f"The Design Reviewer couldn't finish a real review; {CHECK_ONLY}",
            findings=[],
        )
    findings = [
        f.model_copy(update={"elements": [e for e in f.elements if e in known]})
        for f in result.findings
    ]
    # Every finding names its elements (plan, step 10); one that names none is dropped.
    findings = [f for f in findings if f.elements]
    # The design check's blocking problems are always there (not left to the model).
    covered = {e for f in findings for e in f.elements}
    findings += [
        f
        for f in _from_check(design, requirements)
        if not f.elements or not set(f.elements) & covered
    ]
    if added_from_code is not None:
        findings += [
            f for f in unlinked_additions(added_from_code, design) if not set(f.elements) & covered
        ]
    ignored = {_key(f) for f in ignored_findings(ws)}
    findings = [f for f in findings if _key(f.model_dump()) not in ignored]
    left_out = ""
    if changed is not None:
        touched = touched_elements(changed)
        kept = [f for f in findings if in_scope_of_change(f, touched)]
        if len(kept) < len(findings):
            left_out = (
                f" ({len(findings) - len(kept)} low or outside the change left out: a review "
                "of a change reports high ones, and medium ones in what it touched)"
            )
        findings = kept
    findings.sort(key=lambda f: SEVERITY_ORDER[f.severity])
    findings = [f.model_copy(update={"id": f"F-{n}"}) for n, f in enumerate(findings, start=1)]
    high = sum(f.severity == "high" for f in findings)
    log_event(
        ws.root,
        AGENT_NAME,
        f"Reviewed the design: {len(findings)} finding(s), {high} high{left_out}",
        "Review (P3)",
    )
    return ReviewResult(summary=result.summary, findings=findings)


def findings_text(findings: list[dict] | list[ReviewFinding]) -> str:
    """For the Architect (fix them) and the chat."""
    lines = []
    for f in findings:
        f = f.model_dump() if isinstance(f, ReviewFinding) else f
        elements = f" ({', '.join(f['elements'])})" if f["elements"] else ""
        lines.append(
            f"- {f['id']} [{f['severity']}, {f['type']}]{elements}: {f['explanation']} "
            f"Suggested fix: {f['suggested_fix']}"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------- "Review design" (step 10)


async def review_current(ws: Workspace, progress: Progress, provider=None):
    """Review the current design, keep the findings, and answer in the chat."""
    from app.core.chat import Reply

    design = ws.read_design()
    if design is None:
        return Reply(AGENT_NAME, "There is no design yet to review.")
    result = await review(ws, design, ws.read_decisions(), progress, provider=provider)
    save_current_review(ws, design, result)
    if not result.findings:
        return Reply(AGENT_NAME, f"{result.summary}\n\nNo findings.")
    return Reply(
        AGENT_NAME,
        f"{result.summary}\n\n{findings_text(result.findings)}\n\nThe findings are listed in "
        "the Design tab: Fix one (the Architect proposes the fix) or Ignore it.",
    )


def review_job(ws: Workspace, announcement: str):
    """A background job for the "Review design" button (announced in the chat, R7)."""
    from app.core.chat import ChatLog

    chat = ChatLog(ws.root)
    announced: list[bool] = []

    async def run(progress: Progress):
        if not announced:
            chat.append("system", announcement)
            announced.append(True)
        reply = await review_current(ws, progress)
        chat.append("assistant", reply.text, agent=reply.agent, context={"tab": "design"})
        return reply

    return run
