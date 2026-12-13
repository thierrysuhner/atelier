"""System tests (step 28): tests in tests/system that use the deployed software from
outside, over HTTP, and never import the code. They run against the deployment on its
isolated network (`sandbox.run_system_tests`); their results are kept like the other
tests' results, for exactly this code, these tests, and this deployment.

Once a project has system tests, the P6 approval needs them current and passing, and
every use case needs a system test that ran (failures and gaps can be accepted with a
reason, as in P5)."""

from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.core import untrusted
from app.core.schemas import DesignModel
from app.core.workspace import PROPOSALS_DIR, WorkspaceError, write_atomically
from app.languages.base import TestInfo

if TYPE_CHECKING:
    from app.core.workspace import Workspace

SYSTEM_DIR = "tests/system"
BROWSER_DIR = "tests/browser"  # step 39: through a browser, run with the system tests
RESULTS_FILE = "system-test-results.json"
ACCEPTED_FILE = "system-accepted.json"
FAILED = ("failed", "error")


def is_system(test: TestInfo | str) -> bool:
    """A test of the deployed software from outside: over HTTP (step 28) or through a
    browser (step 39). Both run against the deployment, never in the unit test run."""
    file = test if isinstance(test, str) else test.file
    return str(file).startswith((SYSTEM_DIR + "/", BROWSER_DIR + "/"))


def is_browser(test: TestInfo | str) -> bool:
    file = test if isinstance(test, str) else test.file
    return str(file).startswith(BROWSER_DIR + "/")


def level(test: TestInfo) -> str:
    """unit (the classes, directly), property (a rule checked on many generated inputs,
    step 29), scenario (through the web framework's test client, verifies a scenario),
    system (the deployed software, from outside), or browser (its pages, in a browser)."""
    if is_browser(test):
        return "browser"
    if is_system(test):
        return "system"
    if test.is_property:
        return "property"
    if any(i.startswith("SC-") for i in test.verifies):
        return "scenario"
    return "unit"


def covers(test: TestInfo, use_case: str, design: DesignModel) -> bool:
    """A system test belongs to a use case if it verifies it or one of its scenarios."""
    scenarios = {s.id for s in design.scenarios if s.use_case_id == use_case}
    return use_case in test.verifies or bool(scenarios & set(test.verifies))


# ---------------------------------------------------------------- runs


def fingerprint(ws: Workspace) -> str:
    """What a system run was made on: the code and tests, and the deployment."""
    from app.core import deploy_check, test_results

    both = f"{test_results.fingerprint(ws, system=True)}:{deploy_check.fingerprint(ws)}"
    return hashlib.sha256(both.encode()).hexdigest()


def _path(ws: Workspace, name: str) -> Path:
    return ws.root / PROPOSALS_DIR / name


def save_run(ws: Workspace, result: dict[str, Any]) -> dict[str, Any]:
    data = {**result, "fingerprint": fingerprint(ws),
            "time": datetime.now(UTC).isoformat(timespec="seconds")}  # fmt: skip
    path = _path(ws, RESULTS_FILE)
    path.parent.mkdir(exist_ok=True)
    write_atomically(path, json.dumps(data, indent=1, ensure_ascii=False))
    return data


def keep_for_proposal(ws: Workspace, proposal_id: str, run: dict[str, Any]) -> None:
    """The run of proposed system tests, made in the proposal, for when it is accepted (a
    file beside the proposal: removed with it). Found in the 2026-12-11 run: system tests
    proposed after the tests were approved found two bugs, and accepting them lost the run,
    so "fix test_system_…" had no failing test and became a change plan that first writes
    a test showing the bug."""
    write_atomically(
        _path(ws, f"{proposal_id}.{RESULTS_FILE}"), json.dumps(run, ensure_ascii=False)
    )


def proposal_run(ws: Workspace, proposal_id: str) -> dict[str, Any] | None:
    try:
        return json.loads(_path(ws, f"{proposal_id}.{RESULTS_FILE}").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def last_run(ws: Workspace) -> dict[str, Any] | None:
    try:
        return json.loads(_path(ws, RESULTS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def run_is_current(ws: Workspace, run: dict[str, Any] | None = None) -> bool:
    run = run if run is not None else last_run(ws)
    return bool(run) and run.get("fingerprint") == fingerprint(ws)


def failing(run: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [t for t in (run or {}).get("tests", []) if t["status"] in FAILED]


def _key(test: dict[str, Any]) -> str:
    return f"{test.get('file')}::{test['name']}"


# ---------------------------------------------------------------- what's missing


def tests_of(ws: Workspace, design: DesignModel) -> list[TestInfo]:
    from app.core.test_results import read_tests

    return [t for t in read_tests(ws.root, design) if is_system(t)]


def gaps(ws: Workspace, design: DesignModel, run: dict[str, Any] | None) -> list[str]:
    """Each use case without a system test that ran (not skipped) in the run."""
    from app.core.test_results import base_name

    ran = {
        f"{t.get('file')}::{base_name(t['name'])}"
        for t in (run or {}).get("tests", [])
        if t["status"] != "skipped"
    }
    tests = [t for t in tests_of(ws, design) if f"{t.file}::{base_name(t.name)}" in ran]
    return [
        f"{u.id} has no system test that ran."
        for u in design.use_cases
        if not any(covers(t, u.id, design) for t in tests)
    ]


def written_gaps(ws: Workspace, design: DesignModel) -> list[str]:
    """Each use case without a system test (for the Test Engineer, before anything ran)."""
    return written_gaps_in(tests_of(ws, design), design)


def written_gaps_in(tests: list[TestInfo], design: DesignModel) -> list[str]:
    return [
        f"{u.id} has no system test."
        for u in design.use_cases
        if not any(covers(t, u.id, design) for t in tests)
    ]


# ---------------------------------------------------------------- accepting


def accepted(ws: Workspace) -> dict[str, Any]:
    """Failing system tests the developer accepted (for exactly this run's code, tests, and
    deployment) and use cases accepted without a system test (while the use case reads the
    same), with their reason. `reasons`: each accepted test's own reason (`reason` is the
    latest one, for all of them)."""
    nothing: dict[str, Any] = {"tests": [], "gaps": [], "reason": "", "reasons": {}}
    try:
        data = json.loads(_path(ws, ACCEPTED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return nothing
    kept = [g for g in data.get("gaps", []) if g.get("about") == _about(ws, g["element"])]
    tests = data.get("tests", []) if data.get("fingerprint") == fingerprint(ws) else []
    reasons = {t: r for t, r in data.get("reasons", {}).items() if t in tests}
    return {"tests": tests, "gaps": kept, "reason": data.get("reason", ""), "reasons": reasons}


def _about(ws: Workspace, element: str) -> str | None:
    design = ws.read_design()
    use_case = next((u for u in (design.use_cases if design else []) if u.id == element), None)
    if use_case is None:
        return None
    text = json.dumps(use_case.model_dump(), sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def accept(ws: Workspace, tests: list[str], gap_texts: list[str], reason: str) -> None:
    if not reason.strip():
        raise WorkspaceError("Please say why this is acceptable.")
    earlier = accepted(ws)
    known = {g["element"] for g in earlier["gaps"]}
    new = []
    for gap in gap_texts:
        element = gap.split(" ", 1)[0]
        if element not in known:
            known.add(element)
            new.append({"gap": gap, "element": element, "about": _about(ws, element),
                        "reason": reason.strip()})  # fmt: skip
    # Each test keeps the reason it was accepted with (found in the review of PR #3: asking
    # about one quoted the reason given later for another).
    reasons = {t: reason.strip() for t in tests} | earlier["reasons"]
    data = {"tests": sorted(set(earlier["tests"]) | set(tests)), "gaps": [*earlier["gaps"], *new],
            "reason": reason.strip(), "reasons": reasons, "fingerprint": fingerprint(ws),
            "time": datetime.now(UTC).isoformat(timespec="seconds")}  # fmt: skip
    path = _path(ws, ACCEPTED_FILE)
    path.parent.mkdir(exist_ok=True)
    write_atomically(path, json.dumps(data, indent=1, ensure_ascii=False))


def open_failures(ws: Workspace, run: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    run = run if run is not None else last_run(ws)
    taken = set(accepted(ws)["tests"])
    return [t for t in failing(run) if _key(t) not in taken]


def open_gaps(ws: Workspace, design: DesignModel, run: dict[str, Any] | None = None) -> list[str]:
    run = run if run is not None else last_run(ws)
    taken = {g["element"] for g in accepted(ws)["gaps"]}
    return [g for g in gaps(ws, design, run) if g.split(" ", 1)[0] not in taken]


# ---------------------------------------------------------------- the P6 approval


def approval_problem(ws: Workspace, design: DesignModel) -> str | None:
    """None if the system tests allow the deployment's approval (or there are none)."""
    if not tests_of(ws, design):
        return None
    run = last_run(ws)
    if run is None:
        return "Run the system tests first (they use the deployed software)."
    if not run_is_current(ws, run):
        return "The code, the tests, or the deployment changed since the system tests ran."
    left = open_failures(ws, run)
    if left:
        return (
            f'{len(left)} system test(s) fail. Fix them ("Fix failing system tests" in the '
            "Deployment tab, or the change plan during a change), or accept the failures with "
            "a reason."
        )
    if not run.get("ok") and not failing(run):
        return run.get("message") or "The last system test run didn't succeed."
    missing = open_gaps(ws, design, run)
    if missing:
        return (
            f"{len(missing)} use case(s) have no system test that ran. Ask the Test Engineer "
            "for them, or accept the gaps with a reason."
        )
    return None


def imports_the_code(test_file: Path, modules: set[str]) -> list[str]:
    """Modules of src/ a system test imports: it may only use the running software."""
    try:
        text = test_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    found = set()
    for match in re.finditer(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))", text, re.M):
        name = (match.group(1) or match.group(2)).split(".")[0]
        if name in modules or name == "src":
            found.add(name)
    for match in re.finditer(_QUOTED_IMPORT + r"""((?:\.\./)+src/[^'"]*)['"]""", text, re.M):
        found.add(match.group(1))
    return sorted(found)


# import x from '…', import '…', import('…'), require('…'), export … from '…'
_QUOTED_IMPORT = r"""(?:\bfrom\s+|^\s*import\s+|\bimport\s*\(\s*|\brequire\s*\(\s*)['"]"""


def imports_outside(test_file: Path, system_root: Path) -> list[str]:
    """Files outside tests/system a system test imports. Only tests/system goes into the
    system test container, so such an import can't load there (found in the end-to-end
    check: books-client.js imported ../color.js, and all system tests failed)."""
    try:
        text = test_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    root = system_root.resolve()
    found = set()
    for match in re.finditer(_QUOTED_IMPORT + r"""(\.{1,2}/[^'"]*)['"]""", text, re.M):
        target = (test_file.parent / match.group(1)).resolve()
        if not target.is_relative_to(root):
            found.add(match.group(1))
    if test_file.suffix == ".py":
        found |= _python_imports_outside(text, test_file, root)
    return sorted(found)


def _python_imports_outside(text: str, test_file: Path, root: Path) -> set[str]:
    """from .. import x, from tests.color import x, from tests import color, import conftest
    (the last two were missed: found in the review of PR #3)."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return set()  # reported on its own
    depth = len(test_file.parent.resolve().relative_to(root).parts)
    beside = {p.stem for p in (*root.parent.glob("*.py"), *root.parent.glob("*/")) if p != root}
    beside -= {p.stem for p in root.iterdir()} | set(sys.stdlib_module_names)

    def outside(module: str) -> bool:
        first, _, rest = module.partition(".")
        if first == "tests":
            return bool(rest) and rest.split(".")[0] != "system"
        return first in beside

    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names if outside(a.name)}
        elif isinstance(node, ast.ImportFrom) and node.level:
            if node.level - 1 > depth:  # .. leaves the folder of the file
                found.add("." * node.level + (node.module or ""))
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
            if node.module == "tests":
                names = [f"tests.{a.name}" for a in node.names]
            found |= {n for n in names if outside(n)}
    return found


def import_problems(folder: Path, modules: set[str]) -> list[str]:
    """What keeps tests/system from running on its own against the deployment."""
    root = folder / SYSTEM_DIR
    found = []
    for path in sorted(root.rglob("*")) if root.is_dir() else []:
        if not path.is_file() or path.is_symlink() or "node_modules" in path.parts:
            continue
        name = path.relative_to(folder).as_posix()
        imported = imports_the_code(path, modules)
        if imported:
            found.append(
                f"{name} imports the code ({', '.join(imported)}): a system test may only "
                "use the running software."
            )
        outside = [i for i in imports_outside(path, root) if i not in imported]
        if outside:
            found.append(
                f"{name} imports {', '.join(outside)}, outside {SYSTEM_DIR}: only "
                f"{SYSTEM_DIR} goes into the system test container, so it can't load there. "
                f"Put what it needs into {SYSTEM_DIR}."
            )
    return found


# ---------------------------------------------------------------- repairs

PROPOSAL_LABEL = "System tests:"  # the Test Engineer's proposals for tests/system


def waiting_proposal(ws: Workspace) -> str | None:
    """The id of a proposal for the system tests that waits to be accepted or discarded."""
    try:
        return next((p.id for p in ws.list_proposals() if p.label.startswith(PROPOSAL_LABEL)), None)
    except (WorkspaceError, OSError):
        return None


def failures_text(tests: list[dict[str, Any]], root: Path | None = None) -> str:
    """The failing system tests and their errors, framed as data from the run."""
    shown = [
        f"- {_key(t)}: {' '.join((t.get('message') or 'no message').split())[:300]}"
        for t in tests[:10]
    ]
    return untrusted.framed(root, "\n".join(shown), "the system tests' run", "Test Engineer")


def fix_request(tests: list[dict[str, Any]], root: Path | None = None) -> str:
    """What the Test Engineer is asked when these failing system tests are to be fixed."""
    return (
        "Fix the failing system tests. They fail against the deployment like this:\n"
        + failures_text(tests, root)
        + "\nRun them to see why. If a test is wrong (it can't load, or can't reach the "
        "software), fix the test. If the software doesn't do what a requirement or the API "
        "contract says (a documented status code counts), don't weaken the test: say which "
        "requirement or endpoint it breaks. The code is fixed then, not the test."
    )


def gap_request(gaps_left: list[str]) -> str:
    """What the Test Engineer is asked when use cases have no system test that ran."""
    return "Write the missing system tests (a skipped one doesn't count): " + " ".join(gaps_left)
