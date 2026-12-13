"""Chat history of a project, saved in chat.jsonl (a runtime file), so it survives reloads."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

Role = Literal["developer", "assistant", "system"]


@dataclass
class Reply:
    """An agent's answer to one chat message."""

    agent: str
    text: str


@dataclass
class ChatMessage:
    role: Role
    text: str
    agent: str | None = None  # which agent answered (assistant messages)
    context: dict[str, Any] = field(default_factory=dict)  # open tab, selected element, ...
    time: str = ""


class ChatLog:
    def __init__(self, workspace_root: Path):
        self.path = Path(workspace_root) / "chat.jsonl"

    def append(
        self,
        role: Role,
        text: str,
        agent: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> ChatMessage:
        message = ChatMessage(
            role=role,
            text=text,
            agent=agent,
            context=context or {},
            time=datetime.now(UTC).isoformat(timespec="seconds"),
        )
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(asdict(message), ensure_ascii=False) + "\n")
        return message

    def messages(self, limit: int | None = None) -> list[ChatMessage]:
        if not self.path.exists():
            return []
        lines = [line for line in self.path.read_text(encoding="utf-8").split("\n") if line]
        if limit is not None:
            lines = lines[-limit:]
        return [ChatMessage(**json.loads(line)) for line in lines]


_MEMORY_CHARS = 1500  # per message


def not_an_answer(text: str) -> bool:
    """Seen in real runs: "placeholder", "...", and answers that stop mid-sentence
    ("It comes from your description (": 2 of 10 calls in the step 11 check)."""
    text = text.strip()
    words = re.findall(r"[^\W\d_]{2,}", text)
    if len(words) < 6 or "placeholder" in text.lower():
        return True
    return text[-1] in "([{,:;—–-" or text.count("(") > text.count(")")


def no_message(text: str) -> bool:
    """Nothing the developer could read ("", "x", "placeholder")."""
    return len(re.findall(r"[^\W\d_]{2,}", text)) < 3 or "placeholder" in text.lower()


# How an agent says that nothing needs to change (step 48). Found in the 2026-12-09 run: a
# change step's "Working on it." counted as "no change", and the whole change went on
# with a green check although the design lacked what the code then needed.
_NO_CHANGE = re.compile(
    r"\bno\s+(?:\w+\s+){0,2}changes?\s+(?:is\s+|are\s+)?(?:needed|necessary|required)"
    r"|\bnothing\s+(?:\w+\s+){0,3}(?:to\s+(?:change|update|add)|needs\s+to\s+change|"
    r"has\s+to\s+change|is\s+missing)"
    r"|\balready\s+(?:\w+\s+){0,2}(?:covers?|covered|has|have|contains?|includes?|meets?|"
    r"handles?|does|supports?|matches|implements?|in\s+place|there)\b"
    r"|\b(?:needs?|requires?)\s+no\s+(?:\w+\s+)?changes?\b"
    r"|\b(?:doesn't|does\s+not|don't|do\s+not)\s+need\s+(?:to\s+(?:be\s+)?chang|"
    r"(?:a|any)\s+(?:\w+\s+)?change)"
    r"|\b(?:stays?|remains?)\s+(?:unchanged|valid|correct|as\s+(?:it\s+)?is)\b",
    re.IGNORECASE,
)
# A negation just before it turns it round (review of PR #12): "UC-07 is not already
# covered", "the contract no longer stays valid", "the design cannot already cover it".
_NEGATED = re.compile(
    r"(?:\bnot|\bcannot|n['’]t|\bnever|\bno\s+longer|\bnor)\s+(?:\w+\s+){0,2}$", re.I
)


def names_no_change(text: str) -> bool:
    """The text says somewhere, not negated, that nothing needs to change. A part of an
    answer too ("No change needed: I added ..."), so no minimum length."""
    return any(not _NEGATED.search(text[: m.start()]) for m in _NO_CHANGE.finditer(text))


def states_no_change(text: str) -> bool:
    """The agent said why nothing needs to change: not a question, not a note about its
    work ("Working on it."), but a reason the developer can check."""
    text = " ".join(text.split())
    return (
        len(text.split()) >= 5
        and not no_message(text)
        and "?" not in text
        and names_no_change(text)
    )


def title(text: str, width: int = 60) -> str:
    """A proposal title cut at a word, with "…" (seen in the check after the larger
    showcase: "…IDs are stable and assi.")."""
    text = " ".join(text.split())
    if len(text) <= width:
        return text
    cut = text[:width]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:.—–-") + "…"


def sentence(text: str) -> str:
    """Ends with a period unless it already ends a sentence (found in the 2026-12-11 night
    check: "Accepted: Design change: Fixing F-1 to F-4 as requested..")."""
    text = text.rstrip()
    return text if text.endswith((".", "!", "?", "…")) else f"{text}."


def _before_current(root: Path, current: str | None) -> list[ChatMessage]:
    """The chat before the current message (and its routing line)."""
    messages = ChatLog(root).messages(limit=80)
    while messages and messages[-1].role == "system":
        messages = messages[:-1]
    if messages and messages[-1].role == "developer" and messages[-1].text == current:
        messages = messages[:-1]
    return messages


def discussion(
    root: Path, tab: str | None, current: str | None, limit: int = 6
) -> list[tuple[str, str]]:
    """For questions and discussion: the last messages about the same tab, as
    (speaker, text), so follow-up questions work (step 11)."""
    about_tab = [
        m
        for m in _before_current(root, current)
        if m.role != "system" and m.context.get("tab") == tab
    ]
    return [
        ("Developer" if m.role == "developer" else (m.agent or "Assistant"), m.text[:_MEMORY_CHARS])
        for m in about_tab[-limit:]
    ]


def open_exchange(
    root: Path, agent: str, current: str | None, exchanges: int = 2
) -> list[tuple[str, str]]:
    """For jobs that generate artefacts: no chat history (R4), except when this agent
    has just asked the developer something and the current message is the reply.

    A developer message counts only if the orchestrator sent it to this agent (a
    message about something else must never reach it)."""
    messages = _before_current(root, current)
    found: list[tuple[str, str]] = []
    index = len(messages) - 1
    for _ in range(exchanges):
        while index >= 0 and messages[index].role == "system":
            index -= 1
        if index < 0:
            break
        reply = messages[index]
        if reply.role != "assistant" or reply.agent != agent or "?" not in reply.text:
            break
        index -= 1
        routed = False
        while index >= 0 and messages[index].role == "system":
            routed = routed or messages[index].context.get("routed_to") == agent
            index -= 1
        found.insert(0, (agent, reply.text[:_MEMORY_CHARS]))
        if not routed or index < 0 or messages[index].role != "developer":
            break
        found.insert(0, ("Developer", messages[index].text[:_MEMORY_CHARS]))
        index -= 1
    return found


FEED_BYTES = 2_000_000  # the end of events.jsonl the feed reads (tool calls make it long)


def _event_lines(workspace_root: Path) -> list[dict[str, Any]]:
    path = Path(workspace_root) / "events.jsonl"
    try:
        with path.open("rb") as file:
            file.seek(0, 2)
            size = file.tell()
            file.seek(max(size - FEED_BYTES, 0))
            data = file.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    lines = data.split("\n")
    if size > FEED_BYTES:
        lines = lines[1:]  # the first one may be cut
    events = []
    for line in lines:
        if line.strip():
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
    return events


def _is_step(event: dict[str, Any]) -> bool:
    """A tool call, or the line a run writes when it starts: only in the grouped feed."""
    return event.get("kind") == "tool" or event.get("status") == "running"


def read_events(workspace_root: Path, limit: int = 10) -> list[dict[str, Any]]:
    """The last finished entries of the activity feed (events.jsonl, written by run_agent
    and log_event), newest first: runs and what our code did, without tool calls."""
    events = [e for e in _event_lines(workspace_root) if not _is_step(e)]
    return list(reversed(events[-limit:]))


def activity_feed(workspace_root: Path, limit: int = 15) -> list[dict[str, Any]]:
    """The feed as the UI shows it (step 40), newest first: each agent run with its steps in
    the order they happened (the model's tool calls, what our code did, runs it started),
    a run that hasn't ended as "running"; and what our code did outside any run."""
    runs: dict[str, dict[str, Any]] = {}
    top: list[dict[str, Any]] = []
    for event in _event_lines(workspace_root):
        kind = event.get("kind") or ("run" if "tokens" in event else "code")  # older lines
        event = {**event, "kind": kind}
        run = event.get("run")
        if kind == "run" and run in runs:  # its end line: status, cost, time
            item = runs[run]
            steps = item["steps"]
            item.clear()
            item.update({**event, "steps": steps})
            continue
        if kind == "run":
            item = {**event, "steps": []}
            parent = runs.get(event.get("parent") or "")
            (parent["steps"] if parent else top).append(item)
            if run:
                runs[run] = item
            continue
        owner = runs.get(run or "")
        if owner is not None:
            owner["steps"].append(event)
        else:
            top.append({**event, "steps": []})
    return list(reversed(top[-limit:]))
