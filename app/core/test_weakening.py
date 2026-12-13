"""Step 50 (K3): a test proposal that loosens the tests it changes.

Found in the showcases: asked to fix failing tests, the Test Engineer removed the
assertions about the start page, accepted 403 where the contract says 401, and dropped
checks, so the tests passed and showed nothing. This compares each test in the files a
proposal changes with the same test now: one that is gone, now skipped, has fewer
assertions, or accepts more status codes than before is named. The developer still
decides (a test can be wrong); the warning stands above the diff and in the reply.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.core.schemas import DesignModel
from app.core.test_results import read_tests
from app.languages.base import TestInfo

# Python (assert, pytest.raises, unittest's assert*, mock's assert_*) and JavaScript
# (expect, assert, fast-check); Playwright's expect() in the browser tests too.
_ASSERTION = re.compile(
    r"\bassert\b|\braises\(|\bassert_\w+\(|\bself\.assert\w+\(|\bexpect\s*\(|\bfc\.assert\s*\("
)
_SKIPPED = re.compile(
    r"@pytest\.mark\.(?:skip|skipif|xfail)\b|\bpytest\.(?:skip|xfail)\(|@unittest\.skip"
    r"|\.skip\s*\(|\bxit\s*\(|\.todo\s*\("
)
_STATUS_CODE = re.compile(r"(?<![\w.])[1-5]\d\d(?![\w.])")
MAX_SHOWN = 12


def assertions(test: TestInfo) -> int:
    return len(_ASSERTION.findall(test.source))


def skipped(test: TestInfo) -> bool:
    return bool(_SKIPPED.search(test.source))


def status_sets(test: TestInfo) -> list[frozenset[str]]:
    """The status codes each assertion about a status accepts: `== 401` is {401},
    `in (401, 403)` is {401, 403}."""
    found = []
    for line in test.source.splitlines():
        if "status" not in line.lower() or not _ASSERTION.search(line):
            continue
        codes = frozenset(_STATUS_CODE.findall(line))
        if codes:
            found.append(codes)
    return found


def _widened(before: TestInfo, after: TestInfo) -> list[tuple[frozenset[str], frozenset[str]]]:
    """(was, now) for each status assertion that now accepts more codes than before."""
    now = status_sets(after)
    found = []
    for was in status_sets(before):
        if was in now:
            continue
        wider = next((codes for codes in now if was < codes), None)
        if wider is not None:
            found.append((was, wider))
    return found


def _codes(codes: frozenset[str]) -> str:
    listed = sorted(codes)
    return listed[0] if len(listed) == 1 else f"{', '.join(listed[:-1])} or {listed[-1]}"


def _replaced(test: TestInfo, new: list[TestInfo], left: dict[tuple[str, str], int]) -> bool:
    """A test split into new ones, or renamed: the new tests verify all it verified, check at
    least as much, and none is skipped. Found in the 2026-12-11 run: twice a test of eleven
    endpoints became eleven tests, and it was named as removed (a whole change stopped).
    `left`: the assertions of each new test not yet counted for a removed one. One new
    test's assertions count once (review of PR #14: one test of 3 "replaced" two of 3).
    The most specific new tests are used first: a test that also verifies what another
    removed test verified may be the only one left for that test (review of PR #14)."""
    wanted = set(test.verifies)
    taking = sorted(
        (t for t in new if wanted & set(t.verifies) and not skipped(t)),
        key=lambda t: len(set(t.verifies) - wanted),
    )
    covered = {v for t in taking for v in t.verifies}
    need = assertions(test)
    if not wanted or not wanted <= covered or sum(left[(t.file, t.name)] for t in taking) < need:
        return False
    for t in taking:
        used = min(need, left[(t.file, t.name)])
        left[(t.file, t.name)] -= used
        need -= used
    return True


def compare(before: list[TestInfo], after: list[TestInfo], files: set[str]) -> list[str]:
    """What the change does to the tests in `files`: one line per weakened test."""
    now = {(t.file, t.name): t for t in after}
    had = {(t.file, t.name) for t in before}
    new = [t for t in after if t.file in files and (t.file, t.name) not in had]
    left = {(t.file, t.name): assertions(t) for t in new}
    gone = [t for t in before if t.file in files and (t.file, t.name) not in now]
    # The removed tests with the fewest new tests to take from go first, so the order of
    # the tests doesn't decide which one is "removed" (review of PR #14).
    candidates = {
        (t.file, t.name): sum(1 for n in new if set(t.verifies) & set(n.verifies)) for t in gone
    }
    replaced = {
        (t.file, t.name)
        for t in sorted(gone, key=lambda t: candidates[(t.file, t.name)])
        if _replaced(t, new, left)
    }
    found: list[str] = []
    for test in before:
        if test.file not in files:
            continue
        name = f"{test.file}::{test.name}"
        changed = now.get((test.file, test.name))
        if changed is None:
            if (test.file, test.name) not in replaced:
                found.append(f"{name} is removed (or renamed).")
            continue
        if skipped(changed) and not skipped(test):
            found.append(f"{name} is now skipped.")
            continue
        had, has = assertions(test), assertions(changed)
        if has < had:
            found.append(f"{name} checks less: {had} assertion(s) before, {has} now.")
        for was, wider in _widened(test, changed):
            found.append(
                f"{name} now accepts status {_codes(wider)} where it expected {_codes(was)}."
            )
    return found


def weakened(
    current: Path, proposed: Path, changed_files: list[str], design: DesignModel
) -> list[str]:
    """The tests a proposal (its folder: `proposed`) weakens, compared with `current`."""
    files = {f for f in changed_files if f.startswith("tests/")}
    if not files:
        return []
    return compare(read_tests(current, design), read_tests(proposed, design), files)


HEADING = "Careful: this change weakens tests that exist now. Accept it only if they were wrong:"


def warning(found: list[str]) -> str:
    """The text in the agent's reply; the page shows HEADING and the list above the diff."""
    shown = "\n".join(f"- {line}" for line in found[:MAX_SHOWN])
    more = f"\n- … and {len(found) - MAX_SHOWN} more" if len(found) > MAX_SHOWN else ""
    return f"{HEADING}\n{shown}{more}"
