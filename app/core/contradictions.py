"""Step 36: requirements that can't all be true, found by Z3 (no model).

A small extractor reads the limits that can be read exactly: "a member may borrow at most
3 books", "up to 5 books", "between 1 and 30 days", "at least 8 characters". Each limit
belongs to a quantity named by who, what they do, and the unit ("member · borrow · book").
A limit states *the* limit of its quantity, so "at most 3" and "up to 5" for the same
quantity can't both be true, and neither can a minimum above the maximum. Z3 checks the
statements of each quantity; when they can't all hold, the smallest set that conflicts
(an unsat core, made minimal) is reported with the criteria that state them.

In a method contract, a comparison with a number ("days <= 30", "1 <= quantity") is a
condition on that method's values: the preconditions of one method that can never hold
together (and the same for its postconditions) are reported as well.

What can't be read exactly is skipped, never guessed: a pronoun as the subject ("they may
borrow up to 5"), numbers in a criterion's Given/When part (a situation, not a rule), a
limit without a number. A conflict is a warning: the reading of the words is
mechanical, and two limits may hold in situations the words don't tell apart.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from fractions import Fraction

import z3

from app.core.schemas import DesignModel, RequirementsDoc

# ---------------------------------------------------------------- reading the limits

_WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "hundred": 100,
}  # fmt: skip
_NUM = r"(?:\d[\d,']*(?:\.\d+)?|" + "|".join(_WORD_NUMBERS) + r")"
_CURRENCY = r"(?:chf|eur|usd|fr\.|\$|€|£)"
_AT_MOST = ("at most", "up to", "no more than", "not more than", "a maximum of",
            "maximum of", "maximum", "max.", "max")  # fmt: skip
_AT_LEAST = ("at least", "no fewer than", "no less than", "not less than", "a minimum of",
             "minimum of", "minimum", "min.", "min")  # fmt: skip
_LIMIT = "|".join(re.escape(w) for w in sorted((*_AT_MOST, *_AT_LEAST, "between"), key=len,
                                                 reverse=True))  # fmt: skip
_PHRASE = re.compile(
    rf"(?:(?P<before>[a-z][\w' -]*?)\s+|^)(?P<limit>{_LIMIT})\s+"
    rf"(?:(?P<cur>{_CURRENCY})\s*)?(?P<n>{_NUM})"
    rf"(?:\s*(?:and|-|–|to)\s*(?:{_CURRENCY}\s*)?(?P<m>{_NUM}))?"
    r"(?P<after>(?:\s*%|\s+[a-z][\w-]*){0,4})",
    re.IGNORECASE,
)
# "3 or fewer loans", "8 or more characters"
_OR_PHRASE = re.compile(
    rf"(?P<before>[a-z][\w' -]*?)\s+(?:(?P<cur>{_CURRENCY})\s*)?(?P<n>{_NUM})\s+or\s+"
    r"(?P<limit>fewer|less|more)(?P<after>(?:\s+[a-z][\w-]*){0,4})",
    re.IGNORECASE,
)

_MODALS = {"may", "can", "must", "should", "shall", "will", "cannot", "could", "might",
           "not", "only", "also", "still", "never", "allowed", "able", "to", "be", "is",
           "are", "was", "were", "been"}  # fmt: skip
_PREPOSITIONS = {"for", "of", "in", "within", "with", "by", "after", "before", "on", "at",
                 "from", "into", "per"}  # fmt: skip
_DETERMINERS = {"a", "an", "the", "each", "every", "any", "all", "one", "this", "that",
                "these", "those", "his", "her", "their", "its", "our", "your", "my", "given",
                "when", "then", "and", "or", "if", "so", "no", "same", "new"}  # fmt: skip
_PRONOUNS = {"they", "it", "he", "she", "we", "you", "i", "them", "him", "who", "which",
             "there", "someone", "anyone", "everyone", "user"}  # fmt: skip
_IRREGULAR = {"has": "have", "had": "have", "is": "be", "are": "be", "was": "be",
              "were": "be", "does": "do", "did": "do", "children": "child",
              "people": "person"}  # fmt: skip
# Units that are converted to one base, so "2 weeks" and "14 days" are the same limit.
_TIME = {"second": 1, "minute": 60, "hour": 3600, "day": 86400, "week": 604800}
_UNITS = {*_TIME, "month", "year", "character", "percent", "%", "byte", "kb", "mb", "gb",
          "time", "attempt", "digit", "letter", "word", "item", "chf", "eur", "usd"}  # fmt: skip
_PERIODS = {"second", "minute", "hour", "day", "week", "month", "year", "request", "order",
            "session", "login"}  # fmt: skip
_STOP_AFTER = _PREPOSITIONS | _DETERMINERS | _MODALS | {"or", "and", "than", "long", "total",
                                                        "once"}  # fmt: skip


def stem(word: str) -> str:
    """A crude, consistent stem: "books"/"book", "borrowed"/"borrows"/"borrow", "has"/"have"."""
    word = _IRREGULAR.get(word.lower(), word.lower())
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    for suffix in ("ing", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return _strip_e(word[: -len(suffix)])
    if word.endswith("es") and re.search(r"(s|x|z|ch|sh)es$", word):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) > 3:
        word = word[:-1]
    return _strip_e(word)


def _strip_e(word: str) -> str:
    return word[:-1] if word.endswith("e") and len(word) > 2 else word


def _number(text: str) -> Fraction:
    text = text.lower()
    if text in _WORD_NUMBERS:
        return Fraction(_WORD_NUMBERS[text])
    return Fraction(text.replace(",", "").replace("'", ""))


@dataclass(frozen=True)
class Statement:
    """One limit as read from one place."""

    source: str  # REQ-003-AC1, REQ-003, or LoanService.borrow (pre)
    text: str  # the words it was read from, e.g. "may borrow at most 3 books"
    quantity: str  # "member · borrow · book", or "LoanService.borrow pre: days"
    low: Fraction | None = None
    high: Fraction | None = None
    # A contract's comparison: a condition on a value, not the limit of a quantity.
    op: str | None = None
    value: Fraction | None = None


def _clauses(text: str) -> list[str]:
    return [c.strip() for c in re.split(r"(?<=[.;:!?])\s+|\n+|\(|\)", text) if c.strip()]


def _rule_part(criterion: str) -> str:
    """The part of a Given/When/Then criterion that states a rule: its Then part. Numbers in
    Given and When describe a situation ("given a member with 3 loans")."""
    if not re.match(r"\s*(given|when)\b", criterion, re.IGNORECASE):
        return criterion
    then = re.search(r"\bthen\b", criterion, re.IGNORECASE)
    return criterion[then.end() :] if then else ""


def _subject_and_verb(before: str) -> tuple[str, str] | None:
    words = [w for w in re.findall(r"[a-z][\w'-]*", before.lower())]
    # From the end: prepositions, modals and "be", then the verb, then the subject.
    while words and (words[-1] in _PREPOSITIONS or words[-1] in _MODALS - {"be", "is", "are"}):
        words.pop()
    if not words:
        return None
    verb = words.pop()
    if verb in _DETERMINERS or verb in _PRONOUNS:
        return None
    while words and words[-1] in _MODALS:
        words.pop()
    subject: list[str] = []
    for word in reversed(words):
        if word in _DETERMINERS or word in _MODALS or word in _PREPOSITIONS or len(subject) == 2:
            break
        subject.insert(0, word)
    if not subject or subject[-1] in _PRONOUNS:
        return None  # "they may borrow …": who is meant isn't in the words
    return " ".join(stem(w) for w in subject), stem(verb)


def _unit_and_rest(after: str, currency: str | None) -> tuple[str, Fraction, list[str]]:
    words = re.findall(r"%|[a-z][\w-]*", after.lower())
    if currency:
        return f"money {currency.lower().strip('.')}", Fraction(1), words
    if not words or words[0] in _STOP_AFTER:
        return "", Fraction(1), words
    first = stem(words[0])
    if first in _UNITS or words[0] == "%":
        unit = "percent" if words[0] in ("%", "percent") else first
        if unit in _TIME:
            return "seconds", Fraction(_TIME[unit]), words[1:]
        return unit, Fraction(1), words[1:]
    unit = [first]
    if len(words) > 1 and words[1] not in _STOP_AFTER:
        unit.append(stem(words[1]))  # "open loans"
        return " ".join(unit), Fraction(1), words[2:]
    return first, Fraction(1), words[1:]


def read_limits(source: str, text: str) -> list[Statement]:
    """The limits in a text; `source` names where it is from (REQ-003-AC1, …)."""
    found: list[Statement] = []
    for clause in _clauses(text):
        for pattern in (_PHRASE, _OR_PHRASE):
            for match in pattern.finditer(clause):
                statement = _statement(source, match)
                if statement is not None:
                    found.append(statement)
    return found


def _statement(source: str, match: re.Match) -> Statement | None:
    unit, scale, rest = _unit_and_rest(match["after"] or "", match["cur"])
    # "per member" names who; "per day" is part of the quantity.
    period, per = "", ""
    if "per" in rest:
        target = rest[rest.index("per") + 1 :][:1]
        if target:
            word = stem(target[0])
            if word in _PERIODS:
                period = f" per {word}"
            elif word not in _DETERMINERS:
                per = word
    if match["before"]:
        who = _subject_and_verb(match["before"])
    else:  # a title like "At most 3 future bookings per member": the member has them
        who = (per, "hav") if per else None
    if who is None:
        return None
    subject, verb = who
    subject = per or subject
    if not unit:
        return None  # "at most 3": three what?
    limit = match["limit"].lower()
    low = high = None
    first = _number(match["n"]) * scale
    try:
        if limit == "between":
            if not match["m"]:
                return None
            low, high = first, _number(match["m"]) * scale
        elif limit in _AT_MOST or limit in ("fewer", "less"):
            high = first
        else:
            low = first
    except (ValueError, ZeroDivisionError):
        return None
    words = " ".join(match.group(0).split())
    return Statement(source, words, f"{subject} · {verb} · {unit}{period}", low, high)


_COMPARE = r"<=|>=|==|!=|<|>|≤|≥|="
_IDENT = r"[A-Za-z_][\w.]*(?:\(\))?"
_SIGNED = r"-?\d+(?:\.\d+)?"
_CHAIN = re.compile(
    rf"(?<![\w.])({_SIGNED})\s*({_COMPARE})\s*({_IDENT})\s*({_COMPARE})\s*({_SIGNED})(?![\w.])"
)
_LEFT = re.compile(rf"(?<![\w.])({_IDENT})\s*({_COMPARE})\s*({_SIGNED})(?![\w.])")
_RIGHT = re.compile(rf"(?<![\w.])({_SIGNED})\s*({_COMPARE})\s*({_IDENT})(?![\w.(])")
_FLIP = {"<": ">", ">": "<", "<=": ">=", ">=": "<=", "==": "==", "!=": "!="}
_NORMAL = {"≤": "<=", "≥": ">=", "=": "=="}
_CASE = re.compile(r"\b(if|when|whenever|unless|otherwise|else|whether|in case)\b", re.I)


def read_conditions(source: str, scope: str, text: str) -> list[Statement]:
    """Comparisons with a number in a contract line: "days <= 30", "1 <= quantity <= 10".
    A line that describes a case ("when count() == 0 …", "if …") states no fact."""
    if _CASE.search(text):
        return []
    found: list[Statement] = []
    for low, op1, name, op2, high in _CHAIN.findall(text):
        found.append(_condition(source, scope, name, _FLIP[_NORMAL.get(op1, op1)], low, text))
        found.append(_condition(source, scope, name, _NORMAL.get(op2, op2), high, text))
    rest = _CHAIN.sub(" ; ", text)
    for name, op, value in _LEFT.findall(rest):
        found.append(_condition(source, scope, name, _NORMAL.get(op, op), value, text))
    for value, op, name in _RIGHT.findall(rest):
        found.append(_condition(source, scope, name, _FLIP[_NORMAL.get(op, op)], value, text))
    return found


def _condition(source: str, scope: str, name: str, op: str, value: str, text: str) -> Statement:
    return Statement(source, " ".join(text.split()), f"{scope}: {name}", op=op,
                     value=Fraction(value))  # fmt: skip


# ---------------------------------------------------------------- where the limits are


def statements(
    requirements: RequirementsDoc | None, design: DesignModel | None = None
) -> list[Statement]:
    """Every limit in the requirements (descriptions and the rule part of each criterion)
    and, with a design, in the method contracts."""
    found: list[Statement] = []
    for req in requirements.requirements if requirements else []:
        found += read_limits(req.id, req.title)
        found += read_limits(req.id, req.description)
        for criterion in req.acceptance_criteria:
            found += read_limits(criterion.id, _rule_part(criterion.text))
    for cls in design.classes if design else []:
        for method in cls.methods:
            if method.contract is None:
                continue
            name = f"{cls.name}.{method.name}"
            for kind in ("pre", "post"):
                for line in getattr(method.contract, kind):
                    source = f"{name} ({kind})"
                    found += read_limits(source, line)
                    found += read_conditions(source, f"{name} {kind}", line)
    return _unique(found)


def _unique(found: list[Statement]) -> list[Statement]:
    """A title and description often say the same; one statement per source and limit."""
    seen: set[tuple] = set()
    kept = []
    for s in found:
        key = (s.source, s.quantity, s.low, s.high, s.op, s.value)
        if key not in seen:
            seen.add(key)
            kept.append(s)
    return kept


# ---------------------------------------------------------------- Z3


@dataclass
class Conflict:
    quantity: str
    statements: list[Statement] = field(default_factory=list)

    @property
    def sources(self) -> list[str]:
        return list(dict.fromkeys(s.source for s in self.statements))

    def message(self) -> str:
        said = "; ".join(f'{s.source}: "{s.text}"' for s in self.statements)
        return f"These can't all be true: {said}."


def _real(value: Fraction) -> z3.ArithRef:
    return z3.RealVal(f"{value.numerator}/{value.denominator}")


def _constraints(statement: Statement, low: z3.ArithRef, high: z3.ArithRef, value: z3.ArithRef):
    if statement.op is not None:
        n = _real(statement.value)
        return {"<": value < n, "<=": value <= n, ">": value > n, ">=": value >= n,
                "==": value == n, "!=": value != n}[statement.op]  # fmt: skip
    parts = []
    if statement.low is not None:
        parts.append(low == _real(statement.low))
    if statement.high is not None:
        parts.append(high == _real(statement.high))
    return z3.And(*parts)


def _unsat(group: list[Statement]) -> bool:
    solver = z3.Solver()
    low, high, value = z3.Reals("low high value")
    solver.add(low <= high)
    for statement in group:
        solver.add(_constraints(statement, low, high, value))
    return solver.check() == z3.unsat


def _core(group: list[Statement]) -> list[Statement] | None:
    """The smallest set of statements that can't all hold (Z3's unsat core, then each one
    left out in turn while the rest still conflicts)."""
    solver = z3.Solver()
    low, high, value = z3.Reals("low high value")
    solver.add(low <= high)
    tracks = {}
    for index, statement in enumerate(group):
        track = z3.Bool(f"s{index}")
        tracks[str(track)] = statement
        solver.assert_and_track(_constraints(statement, low, high, value), track)
    if solver.check() != z3.unsat:
        return None
    core = [tracks[str(t)] for t in solver.unsat_core()]
    for statement in list(core):
        rest = [s for s in core if s is not statement]
        if rest and _unsat(rest):
            core = rest
    return core


# Z3 shares one context between threads and isn't thread-safe; the API answers the page's
# requests in parallel threads (found in the live check: the server crashed with a
# segmentation fault). The checks take milliseconds, so they run one at a time.
_Z3_LOCK = threading.Lock()


def find(statements_: list[Statement]) -> list[Conflict]:
    """Per quantity: the smallest conflicting sets, until what is left can hold together."""
    with _Z3_LOCK:
        return _find(statements_)


def _find(statements_: list[Statement]) -> list[Conflict]:
    groups: dict[str, list[Statement]] = {}
    for statement in statements_:
        groups.setdefault(statement.quantity, []).append(statement)
    conflicts = []
    for quantity, group in groups.items():
        while len(group) > 1:
            core = _core(group)
            if not core:
                break
            conflicts.append(Conflict(quantity, sorted(core, key=group.index)))
            group = [s for s in group if s not in core]
    return conflicts


def requirement_conflicts(requirements: RequirementsDoc | None) -> list[Conflict]:
    """P1: conflicts between the requirements and their criteria."""
    return find(statements(requirements))


def design_conflicts(
    requirements: RequirementsDoc | None, design: DesignModel | None
) -> list[Conflict]:
    """P3: conflicts that involve a method contract (those between requirements alone are
    shown in P1)."""
    if design is None:
        return []
    found = find(statements(requirements, design))
    return [c for c in found if any("(" in s.source for s in c.statements)]
