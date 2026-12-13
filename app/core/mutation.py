"""Mutation testing (step 35): how many small changes to the code do the tests notice?

*Inject bug* (step 14) shows that a test CAN catch a bug. This measures how many it
catches: fixed rewrite rules (no model, `app/languages/mutants.py`) change one place at a
time in the methods that implement an acceptance criterion, and the tests that verify
that criterion run on each changed version ("mutant") in Docker (R10). A mutant the tests
notice is caught; one they don't is a gap in the tests, shown with what changed. The
mutation score per criterion is caught / all.

It never blocks an approval: a low score is a warning, and the developer decides.
"""

from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app import config
from app.core.schemas import AC_PATTERN, DesignModel, RequirementsDoc
from app.core.structure_check import class_named, read_structure
from app.core.system_tests import is_system
from app.core.test_results import fingerprint, read_tests
from app.core.workspace import PROPOSALS_DIR, write_atomically
from app.languages import adapter_for
from app.languages.base import CodeStructure, TestInfo
from app.languages.mutants import Site, apply
from app.tools import sandbox

if TYPE_CHECKING:
    from app.core.workspace import Workspace

AGENT_NAME = "Mutation testing"  # in the activity feed: our code, not a model
RESULTS_FILE = "mutation-results.json"
CHUNK = 12  # mutants per container: the progress moves on after each
MIN_SCORE = 0.6  # below this, a criterion gets a warning (never a block)
CAUGHT = ("killed", "timeout")
COUNTED = ("killed", "timeout", "survived", "no_tests")  # what the score is made of
_TIMEOUT_CODES = (124, 137)  # `timeout` after its limit, and after its kill
_ERROR_CODES = (4, 5)  # pytest: wrong usage, no tests selected
RULE_ORDER = ("comparison", "constant", "arithmetic", "logical", "condition", "return", "call")


def max_mutants() -> int:
    """How many mutants one run tries at most (spread over the criteria)."""
    return int(os.getenv("MUTATION_MAX_MUTANTS", "60"))


class MutationError(RuntimeError):
    """Mutation testing can't run (no rules for the language, tests failing, Docker)."""


@dataclass
class Mutant:
    id: str  # M-01
    file: str  # relative to the project: src/loan_service.py
    function: str
    line: int
    start: int
    end: int
    old: str
    new: str
    rule: str
    criteria: list[str] = field(default_factory=list)
    tests: list[str] = field(default_factory=list)  # file::name of the tests that verify them
    status: str = "not_run"  # killed | timeout | survived | no_tests | error | not_run

    @property
    def site(self) -> Site:
        return Site(self.file.removeprefix("src/"), self.function, self.line, self.start,
                    self.end, self.old, self.new, self.rule)  # fmt: skip

    @property
    def description(self) -> str:
        return f"{self.function} (line {self.line}): {self.site.description}"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Mutant:
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


# ---------------------------------------------------------------- which mutants


def criteria_of_functions(
    folder: Path, design: DesignModel, code: CodeStructure | None = None
) -> dict[str, list[str]]:
    """The acceptance criteria each method implements: from its contract in the design and
    from the trace tags in the code ("Implements: REQ-004-AC2")."""
    links: dict[str, list[str]] = defaultdict(list)
    for cls in design.classes:
        for method in cls.methods:
            if method.contract:
                links[f"{cls.name}.{method.name}"] += method.contract.acceptance_criteria
    for cls in (code or read_structure(folder, design)).classes:
        for method in cls.methods:
            tags = [t for t in method.tags if re.fullmatch(AC_PATTERN, t)]
            links[f"{cls.name}.{method.name}"] += tags
    return {name: list(dict.fromkeys(ids)) for name, ids in links.items() if ids}


def _class_in(text: str | None, classes: set[str]) -> str | None:
    """The project's class a type names: BookRepository in Optional[BookRepository] and in
    BookRepository | None (review of PR #15: only a bare type was read)."""
    return next((w for w in re.findall(r"[A-Za-z_]\w*", text or "") if w in classes), None)


def _class_named(attribute: str, classes: set[str]) -> str | None:
    """The class an attribute's name tells, as the structure check reads it (deckService,
    _deck_service), or a short name for one word of a class's name (repo: BookRepository),
    if only one class has it (review of PR #15)."""
    found = class_named(attribute, classes)
    key = re.sub(r"[^a-z0-9]", "", attribute.lower())
    if found or len(key) < 3:
        return found
    near = [
        c
        for c in classes
        if any(w.lower().startswith(key) for w in re.findall(r"[A-Z][a-z0-9]*", c))
    ]
    return near[0] if len(near) == 1 else None


def _calls(code: CodeStructure) -> dict[str, set[str]]:
    """Class.method -> the methods of the project's classes it calls. The class comes from
    the call, else from the attribute's type, else from its name (deckService: DeckService;
    plain JavaScript has no types)."""
    classes = {c.name for c in code.classes}
    graph: dict[str, set[str]] = defaultdict(set)
    for cls in code.classes:
        types = {a.name: a.type for a in cls.attributes}
        for method in cls.methods:
            for call in method.calls:
                if call.via == "self":
                    found: str | None = cls.name
                else:
                    found = (
                        _class_in(call.target_type, classes)
                        or _class_in(types.get(call.target), classes)
                        or _class_named(call.target, classes)
                    )
                if found:
                    graph[f"{cls.name}.{method.name}"].add(f"{found}.{call.method}")
    return graph


def endpoints_reaching(code: CodeStructure, design: DesignModel) -> dict[str, set[str]]:
    """The endpoints whose handler calls each method, directly or further down: a test of
    the endpoint tests that method too. Found in the 2026-12-11 night check: a 404 thrown
    by HabitService.unmarkDone, which the handler calls, ran none of the endpoint's tests."""
    graph = _calls(code)
    found: dict[str, set[str]] = defaultdict(set)
    for endpoint in design.endpoints:
        seen: set[str] = set()
        todo = [endpoint.handler]
        while todo:
            name = todo.pop()
            if name not in seen:
                seen.add(name)
                found[name].add(endpoint.id)
                todo += sorted(graph.get(name, ()))
    return found


def unit_tests(folder: Path, design: DesignModel) -> list[TestInfo]:
    """The tests that run on the code directly (system tests need the deployment)."""
    return [t for t in read_tests(folder, design) if not is_system(t)]


def _spread(sites: list[Site], limit: int) -> list[Site]:
    """At most `limit` sites, spread evenly: each function in turn, and within a function
    each rule in turn, so a long method doesn't take every place. No randomness: the same
    code gives the same mutants."""
    per_function: dict[str, list[Site]] = defaultdict(list)
    for site in sites:
        per_function[site.function].append(site)
    ordered: dict[str, list[Site]] = {}
    for function, found in per_function.items():
        by_rule: dict[str, list[Site]] = defaultdict(list)
        for site in found:
            by_rule[site.rule].append(site)
        # The rules that say most about a test first: when there are more functions than
        # mutants, each function gets one, and a boundary tells more than a left-out call.
        queues = [by_rule[r] for r in RULE_ORDER if r in by_rule]
        mixed: list[Site] = []
        while any(queues):
            for queue in queues:
                if queue:
                    mixed.append(queue.pop(0))
        ordered[function] = mixed
    chosen: list[Site] = []
    queues = list(ordered.values())
    while len(chosen) < limit and any(queues):
        for queue in queues:
            if queue and len(chosen) < limit:
                chosen.append(queue.pop(0))
    return sorted(chosen, key=lambda s: (s.file, s.start, s.new))


def make_mutants(folder: Path, design: DesignModel, limit: int | None = None) -> list[Mutant]:
    """The mutants of a run: places in methods linked to a criterion, each with the tests
    that verify that criterion."""
    adapter = adapter_for(design.tech_stack.language)
    code = read_structure(folder, design)
    links = criteria_of_functions(folder, design, code)
    sites = [s for s in adapter.mutation_sites(Path(folder) / "src") if s.function in links]
    tests = unit_tests(folder, design)
    # A test of an endpoint tests its handler too, and what the handler calls. Found in the
    # 2026-12-11 run: the web tests of the 404 answers name the endpoints (API-12), so a
    # mutant 404 -> 405 in the handler ran none of them, and survived.
    endpoints = endpoints_reaching(code, design)
    mutants = []
    for number, site in enumerate(_spread(sites, limit or max_mutants()), start=1):
        criteria = links[site.function]
        ids = set(criteria) | endpoints.get(site.function, set())
        verifying = [f"{t.file}::{t.name}" for t in tests if set(t.verifies) & ids]
        mutants.append(
            Mutant(
                f"M-{number:02d}",
                f"src/{site.file}",
                site.function,
                site.line,
                site.start,
                site.end,
                site.old,
                site.new,
                site.rule,
                criteria,
                verifying,
            )  # fmt: skip
        )
    return mutants


# ---------------------------------------------------------------- running them


def _status(code: int | None) -> str:
    if code is None:
        return "not_run"
    if code == 0:
        return "survived"
    if code in _TIMEOUT_CODES:
        return "timeout"  # the tests didn't finish: a mutant that loops forever is caught
    if code in _ERROR_CODES:
        return "error"
    return "killed"


def _baseline(folder: Path, command: str) -> int:
    """Runs the selected tests on the unchanged code; returns the seconds they took."""
    found = sandbox.run_mutants(folder, [], baseline=command, timeout=config.test_timeout())
    if found["baseline"] is None:
        raise MutationError(
            found.get("problem")
            or ("The tests took too long." if found["timed_out"] else "The tests didn't run.")
        )
    code, seconds = found["baseline"]
    if code != 0:
        raise MutationError(
            "The tests of the mutated methods don't all pass on the unchanged code, so a "
            "mutant's failure would mean nothing. Run the tests and fix them first."
        )
    return seconds


def limit_for(baseline_seconds: int) -> int:
    """Seconds one mutant's tests may take: well above the unchanged code's time, so a
    slow container isn't taken for an endless loop."""
    return int(min(config.test_timeout(), max(30, 3 * baseline_seconds + 20)))


def run_mutants(
    folder: Path,
    design: DesignModel,
    mutants: list[Mutant],
    progress: Callable[[str], None] = lambda _: None,
) -> dict[str, Any]:
    """Runs each mutant's tests and sets its status. Returns the limit and baseline time."""
    folder = Path(folder)
    adapter = adapter_for(design.tech_stack.language)
    tests = {f"{t.file}::{t.name}": t for t in unit_tests(folder, design)}
    runnable = [m for m in mutants if m.tests]
    for mutant in mutants:
        mutant.status = "not_run" if mutant.tests else "no_tests"
    if not runnable:
        return {"limit": None, "baseline_seconds": None}
    every = sorted({name for m in runnable for name in m.tests})
    command = adapter.mutation_test_command([tests[name] for name in every if name in tests])
    if command is None:
        raise MutationError(f"There is no mutation testing for {design.tech_stack.language}.")
    progress("Running the tests on the unchanged code …")
    seconds = _baseline(folder, command)
    limit = limit_for(seconds)
    sources: dict[str, bytes] = {}
    for start in range(0, len(runnable), CHUNK):
        chunk = runnable[start : start + CHUNK]
        progress(f"Mutants {start + 1} to {start + len(chunk)} of {len(runnable)} …")
        runs = []
        for mutant in chunk:
            if mutant.file not in sources:
                sources[mutant.file] = (folder / mutant.file).read_bytes()
            selected = [tests[name] for name in mutant.tests if name in tests]
            try:
                source = apply(sources[mutant.file], mutant.site)
            except ValueError:
                mutant.status = "error"
                continue
            own = adapter.mutation_test_command(selected) or command
            runs.append(sandbox.MutantRun(mutant.id, mutant.file, source, own))
        if not runs:
            continue
        found = sandbox.run_mutants(folder, runs, limit=limit)
        for mutant in chunk:
            if mutant.status != "error":
                mutant.status = _status(found["codes"].get(mutant.id))
    return {"limit": limit, "baseline_seconds": seconds}


def run(ws: Workspace, progress: Callable[[str], None] = lambda _: None) -> dict[str, Any]:
    """A whole mutation run on the project, saved for the Tests tab."""
    design = ws.read_design()
    if design is None:
        raise MutationError("There is no design.")
    adapter = adapter_for(design.tech_stack.language)
    if adapter.mutation_test_command([]) is None:
        raise MutationError(
            f"Mutation testing isn't available for {design.tech_stack.language} "
            "(only Python, JavaScript, and TypeScript)."
        )
    progress("Finding places to change …")
    mutants = make_mutants(ws.root, design)
    before = fingerprint(ws)
    timing = run_mutants(ws.root, design, mutants, progress) if mutants else {}
    result = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "fingerprint": before,
        "language": design.tech_stack.language,
        "limit": timing.get("limit"),
        "baseline_seconds": timing.get("baseline_seconds"),
        "mutants": [asdict(m) for m in mutants],
    }
    return save(ws, result)


# ---------------------------------------------------------------- results


def _path(ws: Workspace) -> Path:
    return ws.root / PROPOSALS_DIR / RESULTS_FILE


def save(ws: Workspace, result: dict[str, Any]) -> dict[str, Any]:
    path = _path(ws)
    path.parent.mkdir(exist_ok=True)
    write_atomically(path, json.dumps(result, ensure_ascii=False, indent=1))
    return result


def last_run(ws: Workspace) -> dict[str, Any] | None:
    try:
        return json.loads(_path(ws).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def is_current(ws: Workspace, result: dict[str, Any] | None = None) -> bool:
    """Made on the code and tests as they are now."""
    result = result if result is not None else last_run(ws)
    return bool(result) and result.get("fingerprint") == fingerprint(ws)


def mutants_of(result: dict[str, Any] | None) -> list[Mutant]:
    return [Mutant.from_dict(m) for m in (result or {}).get("mutants", [])]


def find(ws: Workspace, mutant_id: str) -> Mutant | None:
    """A mutant of the current run."""
    result = last_run(ws)
    if not result or not is_current(ws, result):
        return None
    return next((m for m in mutants_of(result) if m.id == mutant_id), None)


def scores(result: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Per criterion: caught, all (counted), the score, and the mutants that survived."""
    found: dict[str, dict[str, Any]] = {}
    for mutant in mutants_of(result):
        if mutant.status not in COUNTED:
            continue
        for criterion in mutant.criteria:
            entry = found.setdefault(criterion, {"caught": 0, "total": 0, "survived": []})
            entry["total"] += 1
            if mutant.status in CAUGHT:
                entry["caught"] += 1
            else:
                entry["survived"].append(mutant.id)
    for entry in found.values():
        entry["score"] = round(entry["caught"] / entry["total"], 2) if entry["total"] else None
    return dict(sorted(found.items()))


def requirement_scores(result: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """The same per requirement: its criteria's mutants together (each mutant once)."""
    found: dict[str, dict[str, Any]] = {}
    for mutant in mutants_of(result):
        if mutant.status not in COUNTED:
            continue
        owners = {re.fullmatch(AC_PATTERN, c).group("req") for c in mutant.criteria
                  if re.fullmatch(AC_PATTERN, c)}  # fmt: skip
        for requirement in owners:
            entry = found.setdefault(requirement, {"caught": 0, "total": 0})
            entry["total"] += 1
            entry["caught"] += mutant.status in CAUGHT
    for entry in found.values():
        entry["score"] = round(entry["caught"] / entry["total"], 2) if entry["total"] else None
    return dict(sorted(found.items()))


def summary(result: dict[str, Any] | None) -> dict[str, Any]:
    mutants = mutants_of(result)
    counted = [m for m in mutants if m.status in COUNTED]
    caught = sum(m.status in CAUGHT for m in counted)
    return {
        "total": len(counted),
        "caught": caught,
        "survived": sum(m.status == "survived" for m in counted),
        "no_tests": sum(m.status == "no_tests" for m in counted),
        "not_run": sum(m.status in ("not_run", "error") for m in mutants),
        "score": round(caught / len(counted), 2) if counted else None,
    }


def warnings(result: dict[str, Any] | None) -> list[str]:
    """Criteria whose tests notice too few mutants (never blocking)."""
    found = []
    for criterion, entry in scores(result).items():
        if entry["score"] is not None and entry["score"] < MIN_SCORE:
            found.append(
                f"{criterion}: its tests notice {entry['caught']} of {entry['total']} small "
                f"changes to the code that implements it (mutation score "
                f"{round(100 * entry['score'])} %). Surviving: {', '.join(entry['survived'])}."
            )
    return found


def test_request(mutant: Mutant, requirements: RequirementsDoc | None) -> str:
    """What the Test Engineer is asked for a surviving mutant. It sees the method, the
    criterion, and what kind of change survived, never the method's code (R4)."""
    texts = {c.id: c.text for r in (requirements.requirements if requirements else [])
             for c in r.acceptance_criteria}  # fmt: skip
    criteria = "\n".join(f"- {c}: {texts.get(c, '')}".rstrip(": ") for c in mutant.criteria)
    return (
        f"Mutation testing changed {mutant.function} on purpose ({mutant.site.description}), "
        "and all tests for its criteria still passed, so they don't check this. Add a test "
        "that verifies these criteria and would fail on such a change, for example by "
        "checking the criterion's exact values and the values at its limits:\n"
        f"{criteria}\nDon't change or remove existing tests."
    )


def tests_request(mutants: list[Mutant], requirements: RequirementsDoc | None) -> str:
    """What the Test Engineer is asked for all surviving mutants at once (one proposal):
    each method and what kind of change survived, and the criteria, never the code (R4)."""
    texts = {c.id: c.text for r in (requirements.requirements if requirements else [])
             for c in r.acceptance_criteria}  # fmt: skip
    changes = "\n".join(
        f"- {m.id}: {m.function} ({m.site.description}), criteria {', '.join(m.criteria)}"
        for m in mutants
    )
    ids = list(dict.fromkeys(c for m in mutants for c in m.criteria))
    criteria = "\n".join(f"- {c}: {texts.get(c, '')}".rstrip(": ") for c in ids)
    return (
        "Mutation testing changed these methods on purpose, one change at a time, and all "
        "tests for their criteria still passed, so they don't check these changes:\n"
        f"{changes}\nAdd tests that verify these criteria and would fail on such changes, for "
        "example by checking each criterion's exact values and the values at its limits:\n"
        f"{criteria}\nDon't change or remove existing tests."
    )


def check_mutant(folder: Path, design: DesignModel, mutant: Mutant) -> str:
    """The status of one mutant against the tests in `folder` (e.g. a proposal with a new
    test). The tests are those that verify the mutant's criteria now. "baseline_failed":
    they don't pass on the unchanged code."""
    return check_mutants(folder, design, [mutant])[mutant.id]


def check_mutants(folder: Path, design: DesignModel, mutants: list[Mutant]) -> dict[str, str]:
    """check_mutant for several mutants in one run: each one's status, by its id."""
    tests = unit_tests(folder, design)
    copies = []
    for mutant in mutants:
        copy = Mutant.from_dict(asdict(mutant))
        copy.tests = [f"{t.file}::{t.name}" for t in tests if set(t.verifies) & set(copy.criteria)]
        copies.append(copy)
    try:
        run_mutants(folder, design, copies)
    except MutationError:
        return {m.id: "baseline_failed" for m in mutants}
    return {copy.id: copy.status for copy in copies}
