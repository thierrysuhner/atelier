"""Deterministic quality check of requirements (P1, C7 "precise and complete").

Blocking problems stop the approval; warnings are shown but don't block.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from app.core.contradictions import requirement_conflicts
from app.core.schemas import RequirementsDoc

# Words that make a requirement untestable unless a number makes them concrete.
# Not included: high/low/small/large/some, which are often just values ("priority high").
VAGUE_WORDS = (
    "fast",
    "quick",
    "quickly",
    "slow",
    "user-friendly",
    "user friendly",
    "easy",
    "easily",
    "simple",
    "intuitive",
    "secure",
    "safe",
    "robust",
    "scalable",
    "efficient",
    "flexible",
    "modern",
    "nice",
    "good",
    "appropriate",
    "sufficient",
    "reasonable",
    "many",
    "few",
    "several",
    "responsive",
    "etc",
)
_VAGUE = re.compile(r"\b(" + "|".join(re.escape(w) for w in VAGUE_WORDS) + r")\b", re.IGNORECASE)
_NUMBER = re.compile(r"\d")


@dataclass(frozen=True)
class Problem:
    kind: str
    element: str
    message: str
    blocking: bool
    diagram: str = ""  # design problems: which diagram they show up in (step 7)


def check(doc: RequirementsDoc | None) -> list[Problem]:
    if doc is None or not doc.requirements:
        return [Problem("no_requirements", "", "There are no requirements yet.", blocking=True)]
    problems: list[Problem] = []
    for req in doc.requirements:
        if not req.acceptance_criteria:
            problems.append(
                Problem(
                    "no_criteria",
                    req.id,
                    f"{req.id} has no acceptance criteria, so it can't be tested.",
                    blocking=True,
                )
            )
        text = " ".join([req.title, req.description, *(c.text for c in req.acceptance_criteria)])
        vague = sorted(
            {m.group(1).lower() for m in _VAGUE.finditer(req.title + " " + req.description)}
        )
        if vague and not _NUMBER.search(text):
            problems.append(
                Problem(
                    "vague",
                    req.id,
                    f"{req.id} uses vague words ({', '.join(vague)}) without a number that "
                    "makes them testable.",
                    blocking=False,
                )
            )
    problems += _similar_titles(doc)
    for conflict in requirement_conflicts(doc):  # step 36, Z3; a warning (the words are read
        problems.append(  # mechanically, so two limits may still hold in different cases)
            Problem(
                "contradiction", ", ".join(conflict.sources), conflict.message(), blocking=False
            )  # fmt: skip
        )
    for question in doc.open_questions:
        if question.status == "open":
            problems.append(
                Problem(
                    "open_question",
                    question.id,
                    f"{question.id} is still open: {question.question}",
                    blocking=False,
                )
            )
    return problems


def _normalise(title: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", title.lower()).strip()


def _similar_titles(doc: RequirementsDoc) -> list[Problem]:
    problems = []
    reqs = doc.requirements
    for i, first in enumerate(reqs):
        for second in reqs[i + 1 :]:
            ratio = difflib.SequenceMatcher(
                None, _normalise(first.title), _normalise(second.title)
            ).ratio()
            if ratio >= 0.85:
                problems.append(
                    Problem(
                        "duplicate",
                        f"{first.id}, {second.id}",
                        f"{first.id} and {second.id} have (almost) the same title. "
                        "Are they duplicates?",
                        blocking=False,
                    )
                )
    return problems


def blocking_problem(doc: RequirementsDoc | None) -> str | None:
    """The first problem that blocks approval, or None."""
    for problem in check(doc):
        if problem.blocking:
            return problem.message
    return None
