"""What the last test run found, what the tests cover, and when they can be approved
(P5, step 14). Results are runtime data, kept next to the proposals."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.core import fix_log
from app.core.phases import register_check
from app.core.schemas import DesignModel, RequirementsDoc
from app.core.system_tests import BROWSER_DIR, is_browser, is_system
from app.core.workspace import (
    CHANGELOG,
    PROJECT_FILE,
    PROPOSALS_DIR,
    WorkspaceError,
    artefact_of,
    write_atomically,
)
from app.languages import adapter_for, is_supported
from app.languages.base import TestInfo

if TYPE_CHECKING:
    from app.core.workspace import Workspace

RESULTS_FILE = "test-results.json"
ACCEPTED_FILE = "test-accepted-failures.json"
BUG_RECORD = "injected-bug.json"
FAILED = ("failed", "error")


# ---------------------------------------------------------------- reading the tests


def read_tests(folder: Path, design: DesignModel) -> list[TestInfo]:
    """The project's tests; the browser tests (step 39) are Python in every project."""
    adapter = adapter_for(design.tech_stack.language)
    found = adapter.extract_tests(Path(folder) / "tests")
    if adapter.name != "python" and (Path(folder) / BROWSER_DIR).is_dir():
        python = adapter_for("python")
        found += [t for t in python.extract_tests(Path(folder) / "tests") if is_browser(t)]
    return found


def in_scope_criteria(requirements: RequirementsDoc, design: DesignModel) -> list[str]:
    """The same rule as the design check: must, or covered by a use case."""
    covered = {r for use_case in design.use_cases for r in use_case.requirement_ids}
    return [
        criterion.id
        for requirement in requirements.requirements
        if requirement.priority == "must" or requirement.id in covered
        for criterion in requirement.acceptance_criteria
    ]


def known_ids(requirements: RequirementsDoc, design: DesignModel) -> set[str]:
    known = {u.id for u in design.use_cases} | {s.id for s in design.scenarios}
    known |= {a.id for a in design.activities}
    # F9 (2026-12-10 run): the system tests are told to verify the endpoints' IDs (API-01),
    # and all 18 were reported as IDs that don't exist.
    known |= {e.id for e in design.endpoints}
    for requirement in requirements.requirements:
        known.add(requirement.id)
        known |= {c.id for c in requirement.acceptance_criteria}
    return known


def coverage_gaps(
    tests: list[TestInfo], requirements: RequirementsDoc, design: DesignModel
) -> list[str]:
    """Each acceptance criterion and scenario without a test. System tests don't count:
    they run only against the deployment (step 28)."""
    verified = {i for t in tests if not is_system(t) for i in t.verifies}
    gaps = [
        f"{c} has no test." for c in in_scope_criteria(requirements, design) if c not in verified
    ]
    gaps += [f"{s.id} has no test." for s in design.scenarios if s.id not in verified]
    return gaps


def skipped_only_gaps(
    tests: list[TestInfo],
    run: dict[str, Any] | None,
    requirements: RequirementsDoc,
    design: DesignModel,
) -> list[str]:
    """Criteria and scenarios whose only tests were skipped in the run. Found in the check
    after step 21: tests that need a PostgreSQL server skipped themselves in the sandbox
    (no network), and the requirements they verify looked tested although nothing ran."""
    if not run:
        return []
    results: dict[str, set[str]] = {}
    reasons: dict[str, str] = {}
    for result in run.get("tests", []):
        base = base_name(result["name"])
        results.setdefault(base, set()).add(result["status"])
        if result["status"] == "skipped" and result.get("message"):
            reasons.setdefault(base, " ".join(result["message"].split())[:120])
    skipped = {name for name, statuses in results.items() if statuses == {"skipped"}}
    if not skipped:
        return []
    tests = [t for t in tests if not is_system(t)]
    ran = [t for t in tests if base_name(t.name) not in skipped]
    before = set(coverage_gaps(tests, requirements, design))
    found = []
    for gap in coverage_gaps(ran, requirements, design):
        if gap in before:
            continue
        element = gap.removesuffix(" has no test.")
        names = sorted(base_name(t.name) for t in tests if element in t.verifies)
        reason = next((reasons[n] for n in names if n in reasons), "")
        found.append(
            f"{element} is only checked by skipped tests ({', '.join(names[:3])})"
            + (f": {reason}" if reason else ".")
        )
    return found


# Step 29: words that make a contract a rule over many inputs.
RULE = re.compile(
    r"\b(always|never|for (?:every|all|any|each)|at (?:least|most)|between|sorted|unique|"
    r"no more than|not more than)\b",
    re.IGNORECASE,
)


def rule_contracts(design: DesignModel) -> list[tuple[str, str, list[str]]]:
    """(Class.method, the rule's sentence, its criteria) for each contract that states a rule
    over many inputs and is linked to acceptance criteria."""
    found = []
    for cls in design.classes:
        for method in cls.methods:
            contract = method.contract
            if contract is None or not contract.acceptance_criteria:
                continue
            sentences = [*contract.pre, *contract.post, *contract.errors]
            rule = next((t for t in sentences if RULE.search(t)), None)
            if rule:
                criteria = list(contract.acceptance_criteria)
                found.append((f"{cls.name}.{method.name}", rule, criteria))
    return found


def property_gaps(tests: list[TestInfo], design: DesignModel) -> list[str]:
    """Each rule contract without a property-based test that verifies one of its criteria."""
    gaps = []
    properties = [t for t in tests if t.is_property and not is_system(t)]
    for method, rule, criteria in rule_contracts(design):
        if not any(set(criteria) & set(t.verifies) for t in properties):
            gaps.append(
                f'{method} states a rule for many inputs ("{rule}"): it has no property-based '
                f"test that verifies {', '.join(criteria)}."
            )
    return gaps


def traceability_problems(
    tests: list[TestInfo], requirements: RequirementsDoc, design: DesignModel
) -> list[str]:
    """Tests that can't be traced, or that can't fail."""
    known = known_ids(requirements, design)
    problems = []
    for test in tests:
        if not test.verifies:
            problems.append(f"{test.name} ({test.file}) has no 'Verifies:' line.")
        unknown = [i for i in test.verifies if i not in known]
        if unknown:
            problems.append(f"{test.name} verifies IDs that don't exist: {', '.join(unknown)}.")
        if not test.checks:
            problems.append(f"{test.name} has no assertion, so it can never fail.")
    return problems


# ---------------------------------------------------------------- runs


def fingerprint(ws: Workspace, system: bool = False) -> str:
    """Identifies what a run was made on: code, tests, and project files like pytest.ini,
    which also change the result. Not the documents the code is built from, and not the
    system tests, which this run leaves out (step 28; system=True: with them)."""
    digest = hashlib.sha256()
    documents = ("requirements", "design", "deployment")
    for path in ws.all_files():
        if not system and is_system(path):
            continue
        # The change log (step 17) can't change a result: finishing a change would
        # otherwise make its own test run look outdated.
        # .gitignore neither: writing the deployment adds .env to it, and the approved
        # tests looked outdated in the Trace tab (step 18).
        if path in (PROJECT_FILE, CHANGELOG, ".gitignore") or artefact_of(path) in documents:
            continue
        digest.update(path.encode())
        try:
            digest.update((ws.root / path).read_bytes())
        except OSError:
            pass
    return digest.hexdigest()


def _path(ws: Workspace, name: str) -> Path:
    return ws.root / PROPOSALS_DIR / name


def save_run(ws: Workspace, result: dict[str, Any]) -> dict[str, Any]:
    path = _path(ws, RESULTS_FILE)
    path.parent.mkdir(exist_ok=True)
    data = {
        **result,
        "fingerprint": fingerprint(ws),
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    write_atomically(path, json.dumps(data, indent=1, ensure_ascii=False))
    if result.get("ok"):  # whatever repaired it, an injected bug is gone now
        _path(ws, BUG_RECORD).unlink(missing_ok=True)
    _solved_in(ws, data)
    return data


def _solved_in(ws: Workspace, run: dict[str, Any]) -> None:
    """Step 42: a failing test in the fix log that passes now is solved, whoever fixed it
    (an accepted fix, the Architect's design change and the Developer's code, a hand edit)."""
    passed = {f"test:{t.get('file')}::{t['name']}" for t in run.get("tests", [])
              if t["status"] == "passed"}  # fmt: skip
    for problem in fix_log.open_problems(ws):
        if problem["problem"] in passed:
            fix_log.solved(ws, problem["problem"], "Tests", "the test passes now")


def last_run(ws: Workspace) -> dict[str, Any] | None:
    try:
        return json.loads(_path(ws, RESULTS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def run_is_current(ws: Workspace, run: dict[str, Any] | None = None) -> bool:
    run = run if run is not None else last_run(ws)
    return bool(run) and run.get("fingerprint") == fingerprint(ws)


def base_name(name: str) -> str:
    """test_x[1] -> test_x: all cases of a parametrized test belong to one test."""
    return re.sub(r"\[.*\]$", "", name)


def failing(run: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [t for t in (run or {}).get("tests", []) if t["status"] in FAILED]


# ---------------------------------------------------------------- accepted failures


def gap_element(gap: str) -> str:
    """REQ-015-AC1 of "REQ-015-AC1 has no test." or "… is only checked by skipped tests"."""
    return gap.split(" ", 1)[0]


def _about(ws: Workspace, element: str) -> str | None:
    """What an accepted gap is about, as it reads now (a hash of the criterion's text or of
    the scenario); None if it no longer exists."""
    found: Any = None
    if element.startswith("REQ-"):
        requirements = ws.read_requirements()
        criteria = [c for r in (requirements.requirements if requirements else [])
                    for c in r.acceptance_criteria]  # fmt: skip
        found = next((c.text for c in criteria if c.id == element), None)
    elif element.startswith("SC-"):
        design = ws.read_design()
        scenario = next((s for s in (design.scenarios if design else []) if s.id == element), None)
        found = json.dumps(scenario.model_dump(), sort_keys=True) if scenario else None
    if found is None:
        return None
    return hashlib.sha256(" ".join(str(found).split()).encode()).hexdigest()[:16]


def _accepted_gaps(ws: Workspace, data: dict[str, Any]) -> list[dict[str, Any]]:
    """The accepted gaps that still hold: each one only while its criterion or scenario
    reads the same. Found in the review of the larger showcase: a criterion a later change
    rewrote stayed accepted, so the new behaviour never got a test. Entries saved before
    (plain text, one reason for all) hold until they are accepted again."""
    kept = []
    for entry in data.get("gaps", []):
        if isinstance(entry, str):
            entry = {"gap": entry, "element": gap_element(entry), "about": None,
                     "reason": data.get("reason", "")}  # fmt: skip
        about = entry.get("about")
        if about is None or about == _about(ws, entry["element"]):
            kept.append(entry)
    return kept


def accepted_failures(ws: Workspace) -> dict[str, Any]:
    """Failures the developer accepted, for exactly this code and these tests. Accepted
    gaps last: their reason is about the requirement ("needs a real database", "measured
    by hand"), not about one version of the code. Found in the check after step 21: an
    accepted gap came back after an unrelated change, and the Test Engineer, asked to
    close it, made the test pass without the database it was meant to check.
    "gaps": the accepted gaps' texts; "accepted_gaps": each with its own reason."""
    nothing: dict[str, Any] = {"tests": [], "gaps": [], "accepted_gaps": [], "reason": ""}
    try:
        data = json.loads(_path(ws, ACCEPTED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return nothing
    gaps = _accepted_gaps(ws, data)
    found = {**nothing, "gaps": [g["gap"] for g in gaps], "accepted_gaps": gaps}
    if data.get("fingerprint") == fingerprint(ws):
        return {**found, "tests": data.get("tests", []), "reason": data.get("reason", "")}
    still = _still_failing_the_same(ws, data.get("failures", []))
    if still:
        return {**found, "tests": still, "reason": data.get("reason", "")}
    return found


def _test_file_hash(ws: Workspace, file: str | None) -> str | None:
    try:
        return hashlib.sha256((ws.root / file).read_bytes()).hexdigest()[:16] if file else None
    except OSError:
        return None


def _still_failing_the_same(ws: Workspace, failures: list[dict[str, Any]]) -> list[str]:
    """Accepted failures that outlast a change of the code: the test is unchanged and the
    current run shows the same failure. Found in the physio-practice test: a failure
    accepted for a known design gap came back after an unrelated change, though nothing
    about it had changed. A different message means a different cause: open again."""
    run = last_run(ws)
    if not failures or not run or not run_is_current(ws, run):
        return []
    now = {f"{t.get('file')}::{t['name']}": t for t in failing(run)}
    return [
        f["key"]
        for f in failures
        if f["key"] in now
        and now[f["key"]].get("message") == f.get("message")
        # A result without a file (some languages' reports): "the test is unchanged" can't
        # be checked, so it ends with the change as before (review of PR #10).
        and f.get("file_hash") is not None
        and _test_file_hash(ws, f.get("file")) == f["file_hash"]
    ]


def _save_accepted(ws: Workspace, data: dict[str, Any]) -> None:
    path = _path(ws, ACCEPTED_FILE)
    path.parent.mkdir(exist_ok=True)
    write_atomically(path, json.dumps(data, indent=1, ensure_ascii=False))


def accept_failures(
    ws: Workspace, names: list[str], reason: str, gaps: list[str] | None = None
) -> None:
    """Accepts failing tests (for exactly this code) and coverage gaps (while their
    criterion or scenario stays the same), with a reason."""
    if not reason.strip():
        raise WorkspaceError("Please say why these failures are acceptable.")
    earlier = accepted_failures(ws)["accepted_gaps"]
    known = {g["element"] for g in earlier}
    new = []
    for gap in gaps or []:
        element = gap_element(gap)
        if element not in known:
            known.add(element)
            new.append({"gap": gap, "element": element, "about": _about(ws, element),
                        "reason": reason.strip()})  # fmt: skip
    run = last_run(ws)
    shown = {f"{t.get('file')}::{t['name']}": t for t in failing(run)}
    failures = [
        {"key": name, "file": shown[name].get("file"), "message": shown[name].get("message"),
         "file_hash": _test_file_hash(ws, shown[name].get("file"))}
        for name in names
        if name in shown
    ]  # fmt: skip
    _save_accepted(ws, {
        "tests": names,
        "failures": failures,
        "gaps": [*earlier, *new],
        "reason": reason.strip(),
        "fingerprint": fingerprint(ws),
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
    })  # fmt: skip


def revoke_gap(ws: Workspace, element: str) -> None:
    """The developer takes back an accepted gap: it needs a test again."""
    try:
        data = json.loads(_path(ws, ACCEPTED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    data["gaps"] = [g for g in _accepted_gaps(ws, data) if g["element"] != element]
    _save_accepted(ws, data)


def open_failures(ws: Workspace, run: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    run = run if run is not None else last_run(ws)
    accepted = set(accepted_failures(ws)["tests"])
    return [t for t in failing(run) if f"{t.get('file')}::{t['name']}" not in accepted]


def open_gaps(ws: Workspace) -> list[str]:
    """Criteria and scenarios without a test that the developer hasn't accepted. Empty for
    a language whose tests can't be read: nothing can be said about them."""
    design, requirements = ws.read_design(), ws.read_requirements()
    if design is None or requirements is None:
        return []
    if not is_supported(design.tech_stack.language):
        return []
    accepted = {gap_element(g) for g in accepted_failures(ws).get("gaps", [])}
    tests = read_tests(ws.root, design)
    gaps = coverage_gaps(tests, requirements, design)
    run = last_run(ws)
    if run and run_is_current(ws, run):
        gaps += skipped_only_gaps(tests, run, requirements, design)
    return [g for g in gaps if gap_element(g) not in accepted]


def _approval_check(ws: Workspace) -> str | None:
    if not ws.files_of("tests"):
        return None  # the general rule already says there is nothing to approve
    run = last_run(ws)
    if run is None:
        return "Run the tests first."
    if not run_is_current(ws, run):
        return "The code or the tests changed since the last run. Run the tests again."
    left = open_failures(ws, run)
    if left:
        return (
            f"{len(left)} test(s) fail. Fix them, or accept the failures with a reason "
            "in the Tests tab."
        )
    if not run.get("ok") and not failing(run):
        return run.get("message") or "The last test run didn't succeed."
    try:
        gaps = open_gaps(ws)
    except WorkspaceError as error:
        return str(error)
    if gaps:
        return (
            f"{len(gaps)} criteria or scenarios have no test that ran. Add tests, or accept "
            "the gaps with a reason in the Tests tab."
        )
    return None


register_check("tests", _approval_check)


def _injected_bug_check(ws: Workspace) -> str | None:
    """The code with a bug injected for the demo isn't approved (found in the end-to-end check
    of the new UI: "Approve the code" was offered while the bug was in). A passing test run
    removes the record, whatever repaired it."""
    if _path(ws, BUG_RECORD).exists():
        return (
            "A bug injected to test the tests is in the code: accept the Bug Fixer's fix or "
            "undo the bug (Tests tab) first."
        )
    return None


register_check("code", _injected_bug_check)
