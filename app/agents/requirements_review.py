"""P1 — the Requirements Analyst's review for conflicts and overlaps (step 36).

The deterministic check (`app.core.contradictions`, Z3) finds limits that can't all be
true. What it can't read (two rules that exclude each other in words, the same thing said
twice) the analyst reviews on request: pairs of requirements or criteria, each with a
reason. Our code keeps only findings whose IDs exist. The result is runtime data next to
the proposals, valid while the requirements are unchanged, and shown as warnings: it
never blocks an approval.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.agents.requirements import AGENT_NAME, _requirements_yaml
from app.core.chat import ChatLog, Reply
from app.core.contradictions import requirement_conflicts
from app.core.jobs import Progress
from app.core.llm import LLMError, make_agent, run_agent
from app.core.schemas import RequirementsDoc
from app.core.workspace import PROPOSALS_DIR, Workspace, WorkspaceError, write_atomically

REVIEW_FILE = "requirements-review.json"


class ConflictFinding(BaseModel):
    kind: Literal["conflict", "overlap"] = Field(
        description="conflict: they can't all be met as written; overlap: the same rule is "
        "stated twice, possibly a little differently"
    )
    ids: list[str] = Field(
        description="the requirements or criteria concerned, at least two: REQ-003, REQ-005-AC2"
    )
    reason: str = Field(description="one or two sentences: what clashes or what is repeated")


class ConflictReview(BaseModel):
    summary: str = Field(
        description="one complete sentence on how consistent the requirements are (shown on "
        "its own, not an introduction to the findings)"
    )
    findings: list[ConflictFinding]


INSTRUCTIONS = """\
You are the Requirements Analyst. Review the requirements below for two things only:
- conflict: two or more requirements or acceptance criteria that can't all be met as
  written (different limits for the same thing, a rule and an exception that exclude each
  other, an action that one requirement allows and another forbids);
- overlap: the same rule stated twice, so a later change could update one and not the
  other.
Name each finding's requirements or criteria by their IDs (at least two). Report only
real clashes you can point to in the text; no style remarks, no missing features, no
guesses about what the developer might want. If there are none, return no findings.
The findings of the automatic limit check are listed; don't repeat them.
"""


def _folder(ws: Workspace):
    folder = ws.root / PROPOSALS_DIR
    folder.mkdir(exist_ok=True)
    return folder


def fingerprint(doc: RequirementsDoc) -> str:
    data = [r.model_dump(by_alias=True, mode="json") for r in doc.requirements]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]


def last_review(ws: Workspace) -> dict[str, Any] | None:
    path = _folder(ws) / REVIEW_FILE
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    except (json.JSONDecodeError, OSError):
        return None  # runtime data: a broken file means "not reviewed yet"


def is_current(review: dict[str, Any] | None, doc: RequirementsDoc | None) -> bool:
    return bool(review and doc and review.get("fingerprint") == fingerprint(doc))


def build_input(doc: RequirementsDoc) -> str:
    found = requirement_conflicts(doc)
    automatic = "\n".join(f"- {c.message()}" for c in found) or "(none)"
    return (
        f"PROJECT: {doc.project}\n\nREQUIREMENTS (YAML):\n{_requirements_yaml(doc)}\n"
        f"FOUND BY THE AUTOMATIC LIMIT CHECK:\n{automatic}\n\n"
        "YOUR TASK:\nReview the requirements for conflicts and overlaps."
    )


def known_findings(doc: RequirementsDoc, result: ConflictReview) -> tuple[list[dict], list[str]]:
    """The findings that name at least two existing IDs; and the IDs that don't exist."""
    known = set(doc.all_ids()) - {q.id for q in doc.open_questions}
    kept, unknown = [], []
    for finding in result.findings:
        ids = list(dict.fromkeys(i.strip() for i in finding.ids))
        unknown += [i for i in ids if i not in known]
        ids = [i for i in ids if i in known]
        if len(ids) >= 2 and finding.reason.strip():
            kept.append({"kind": finding.kind, "ids": ids, "reason": finding.reason.strip()})
    return kept, sorted(set(unknown))


async def review(ws: Workspace, progress: Progress, provider=None) -> Reply:
    """Review the requirements for conflicts and overlaps, keep the result, and answer."""
    doc = ws.read_requirements()
    if doc is None or not doc.requirements:
        return Reply(AGENT_NAME, "There are no requirements yet to review.")
    progress("The Requirements Analyst looks for conflicts and overlaps …")
    agent = make_agent(AGENT_NAME, INSTRUCTIONS, "thinking", output_type=ConflictReview)
    prompt = build_input(doc)
    findings: list[dict] = []
    summary = ""
    for _ in range(2):
        run = await run_agent(
            agent,
            prompt,
            ws.root,
            action="Review the requirements for conflicts",
            why="The developer asked for a review before approving (P1)",
            provider=provider,
        )
        result: ConflictReview = run.final_output
        summary = result.summary.strip()
        findings, unknown = known_findings(doc, result)
        if not unknown:
            break
        prompt += f"\n\nIMPORTANT: {', '.join(unknown)} don't exist. Cite only real IDs."
    if len(re.findall(r"[A-Za-z]{2,}", summary)) < 3:
        raise LLMError("The Requirements Analyst's review had no usable answer. Please try again.")
    write_atomically(
        _folder(ws) / REVIEW_FILE,
        json.dumps(
            {
                "time": datetime.now(UTC).isoformat(timespec="seconds"),
                "fingerprint": fingerprint(doc),
                "summary": summary,
                "findings": findings,
            },
            indent=1,
            ensure_ascii=False,
        ),
    )
    if not findings:
        return Reply(AGENT_NAME, f"{summary}\n\nNo conflicts or overlaps found.")
    lines = "\n".join(
        f"- {f['kind'].capitalize()} ({', '.join(f['ids'])}): {f['reason']}" for f in findings
    )
    return Reply(
        AGENT_NAME,
        f"{summary}\n\n{lines}\n\nThey're listed as warnings in the Requirements tab; ask me in "
        "the chat to change a requirement, or edit it yourself.",
    )


# ---------------------------------------------------------------- found, resolved (2026-12-11)


def finding_text(finding: dict[str, Any]) -> str:
    return f"{finding['kind'].capitalize()} ({', '.join(finding['ids'])}): {finding['reason']}"


def conflict_key(finding: dict[str, Any]) -> str:
    return f"{finding['kind']}:{','.join(finding['ids'])}"


def known_conflicts(ws: Workspace, doc: RequirementsDoc | None) -> list[dict[str, Any]]:
    """The conflicts and overlaps found in these requirements: the automatic limit check's,
    and the last review's if it is of these requirements (an older one may be resolved)."""
    if doc is None or not doc.requirements:
        return []
    found = [
        {"kind": "conflict", "ids": c.sources, "reason": c.message(), "source": "check"}
        for c in requirement_conflicts(doc)
    ]
    review = last_review(ws)
    if is_current(review, doc):
        found += [{**f, "source": "review"} for f in review["findings"]]
    # Found in the review of PR #16: two findings between the same requirements had one
    # key, so one Resolve resolved both (and React saw the key twice). The same finding
    # twice is listed once; another one between the same requirements gets a number.
    keyed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for finding in found:
        if finding_text(finding) in seen:
            continue
        seen.add(finding_text(finding))
        key = conflict_key(finding)
        taken = {f["key"] for f in keyed}
        number = 2
        while key in taken:
            key, number = f"{conflict_key(finding)}#{number}", number + 1
        keyed.append({**finding, "key": key})
    return keyed


def resolve_request(findings: list[dict[str, Any]]) -> str:
    """The request to the analyst (or the change plan) that resolves exactly these."""
    lines = "\n".join(f"- {finding_text(f)}" for f in findings)
    return (
        "Resolve these conflicts and overlaps found in the requirements, and only these: for "
        "a conflict, change the requirements so that all of them can be met; for an overlap, "
        "keep the rule in one place. Don't look for other problems.\n" + lines
    )


def current_fingerprint(ws: Workspace) -> str:
    """The requirements' fingerprint now ("" without any, or if they can't be read: the
    analyst may be about to repair them), for `review_if_changed`."""
    try:
        doc = ws.read_requirements()
    except WorkspaceError:
        return ""
    return fingerprint(doc) if doc is not None else ""


async def review_if_changed(
    ws: Workspace, progress: Progress, before: str | None = None
) -> str | None:
    """After the requirements changed, the review runs by itself (2026-12-11, the
    developer's request). Its answer for the chat, or None if there was nothing to do.
    `before`: their fingerprint before the analyst ran; unchanged, nothing runs (found in
    the review of PR #16: an answer or a proposal that changed nothing yet started it)."""
    from app import config

    doc = ws.read_requirements()
    if not config.requirements_auto_review() or doc is None or not doc.requirements:
        return None
    if is_current(last_review(ws), doc) or before == fingerprint(doc):
        return None
    try:
        reply = await review(ws, progress)
    except LLMError as error:
        return (
            f"Looking for conflicts didn't work this time ({error}). Use Look for conflicts in "
            "the Requirements tab."
        )
    return reply.text


def auto_review_job(ws: Workspace, announcement: str):
    """After an accepted change of the requirements: the review, if they changed."""
    chat = ChatLog(ws.root)

    async def run(progress: Progress) -> Reply:
        text = await review_if_changed(ws, progress)
        if text:
            chat.append("system", announcement)
            chat.append("assistant", text, agent=AGENT_NAME, context={"tab": "requirements"})
        return Reply(AGENT_NAME, text or "The requirements were reviewed already.")

    return run


def review_job(ws: Workspace, announcement: str):
    """A background job for the "Look for conflicts" button (announced in the chat, R7)."""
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
