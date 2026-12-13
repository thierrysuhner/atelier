"""Step 50 (K3): a test proposal that loosens tests is flagged above its diff."""

import pytest

from app.core import test_weakening as tw
from app.core.workspace import Workspace
from app.languages.base import TestInfo
from tests.test_llm_openrouter import answer
from tests.test_system_tests import (  # noqa: F401 (in_p5: a fixture)
    SYSTEM_FILE,
    in_p5,
    run_system,
    system_text,
    write_system,
)
from tests.test_test_engineer import TESTS, no_docker, run, write_tests, ws  # noqa: F401

STRICT = '''def test_login_wrong_password(client):
    """Verifies: REQ-001-AC2"""
    response = client.post("/login", data={"password": "x"})
    assert response.status_code == 401
    assert "wrong password" in response.text
'''


def info(source: str, name: str = "test_login_wrong_password", file: str = "tests/test_a.py"):
    return TestInfo(name, file, 1, source=source)


def compare(before: str, after: str | None, file: str = "tests/test_a.py") -> list[str]:
    now = [info(after, file=file)] if after is not None else []
    return tw.compare([info(before, file=file)], now, {file})


def test_a_status_code_set_that_grew_is_named():
    looser = STRICT.replace("== 401", "in (401, 403)")
    assert compare(STRICT, looser) == [
        "tests/test_a.py::test_login_wrong_password now accepts status 401 or 403 where it "
        "expected 401."
    ]


def test_fewer_assertions_a_removed_and_a_skipped_test_are_named():
    fewer = STRICT.replace('    assert "wrong password" in response.text\n', "")
    assert compare(STRICT, fewer) == [
        "tests/test_a.py::test_login_wrong_password checks less: 2 assertion(s) before, 1 now."
    ]
    assert compare(STRICT, None) == [
        "tests/test_a.py::test_login_wrong_password is removed (or renamed)."
    ]
    skipped = "@pytest.mark.skip(reason='flaky')\n" + STRICT
    assert compare(STRICT, skipped) == [
        "tests/test_a.py::test_login_wrong_password is now skipped."
    ]


def test_a_test_split_into_new_ones_is_not_removed():
    """Found in the 2026-12-11 run: a test of eleven endpoints in one loop became eleven
    tests, and the whole change stopped as if it were removed."""
    one = TestInfo("test_missing", "tests/a.test.js", 1, ["UC-06", "API-03", "API-04"],
                   source="expect(failures).toBe('')")  # fmt: skip

    def split(*parts: tuple[str, list[str], str]) -> list[str]:
        after = [TestInfo(n, "tests/a.test.js", 1, v, source=src) for n, v, src in parts]
        return tw.compare([one], after, {"tests/a.test.js"})

    check = "expect(res.status).toBe(404)"
    assert split(("test_missing_03", ["UC-06", "API-03"], check),
                 ("test_missing_04", ["UC-06", "API-04"], check)) == []  # fmt: skip
    removed = ["tests/a.test.js::test_missing is removed (or renamed)."]
    assert split(("test_missing_03", ["UC-06", "API-03"], check)) == removed  # API-04 lost
    assert split(("test_missing_all", ["UC-06", "API-03", "API-04"], "")) == removed  # no check
    assert split(("test_missing_03", ["UC-06", "API-03"], check),
                 ("test_missing_04", ["API-04"], f"it.skip(); {check}")) == removed  # fmt: skip


def test_one_new_test_does_not_replace_several_removed_ones():
    """Review of PR #14: two removed tests of 3 assertions each were both "replaced" by one
    new test of 3, so half the checks went without a warning."""
    three = "expect(a).toBe(1); expect(b).toBe(2); expect(c).toBe(3)"
    removed = [TestInfo(n, "tests/a.test.js", 1, ["REQ-002-AC1"], source=three)
               for n in ("test_borrow_ok", "test_borrow_limit")]  # fmt: skip
    one = TestInfo("test_borrow", "tests/a.test.js", 1, ["REQ-002-AC1"], source=three)
    assert tw.compare(removed, [one], {"tests/a.test.js"}) == [
        "tests/a.test.js::test_borrow_limit is removed (or renamed)."
    ]
    six = TestInfo("test_borrow", "tests/a.test.js", 1, ["REQ-002-AC1"], source=three * 2)
    assert tw.compare(removed, [six], {"tests/a.test.js"}) == []  # merged: checks as much


@pytest.mark.parametrize(
    "after",
    [
        STRICT,
        STRICT.replace("== 401", "== 403"),  # another expectation, not a looser one
        STRICT + "    assert response.status_code != 500\n",  # one more check
        STRICT.replace("== 401", "in (401,)"),
    ],
)
def test_a_test_that_checks_as_much_is_not_flagged(after):
    assert compare(STRICT, after) == []


def test_only_the_files_the_proposal_changes_count():
    assert tw.compare([info(STRICT)], [], {"tests/test_b.py"}) == []


def test_javascript_expectations_count_too():
    strict = "test('wrong password', async () => {\n  expect(res.status).toBe(401)\n})"
    looser = "test('wrong password', async () => {\n  expect([401, 403]).toContain(res.status)\n})"
    assert compare(strict, looser, "tests/a.test.js") == [
        "tests/a.test.js::test_login_wrong_password now accepts status 401 or 403 where it "
        "expected 401."
    ]
    assert tw.compare(
        [info(strict, file="tests/a.test.js")],
        [info("test.skip('wrong password', () => {})", "other", "tests/a.test.js")],
        {"tests/a.test.js"},
    ) == ["tests/a.test.js::test_login_wrong_password is removed (or renamed)."]


def test_the_reply_lists_them_under_one_warning():
    text = tw.warning([f"t{i} is removed (or renamed)." for i in range(15)])
    assert text.startswith(tw.HEADING) and "- t11 is" in text and "… and 3 more" in text


# ---------------------------------------------------------------- the Test Engineer


def test_a_proposal_that_loosens_a_test_says_so(ws, tmp_path, no_docker):  # noqa: F811
    run(ws, [write_tests(), answer_done()], tmp_path / "first")  # the first draft
    looser = TESTS.read_text().replace("    assert repository.find_book(book.id).on_loan\n", "")
    reply, _ = run(
        Workspace(ws.root),
        [write_tests(looser), answer_done()],
        tmp_path,
        developer_message="test_uc03_borrow_for_fourteen_days fails, fix it",
    )
    assert reply.text.startswith(tw.HEADING), reply.text
    weaker = "test_uc03_borrow_for_fourteen_days checks less: 2 assertion(s) before, 1 now."
    assert weaker in reply.text
    fresh = Workspace(ws.root)
    proposal = fresh.list_proposals()[0]
    found = tw.weakened(fresh.root, proposal.path, fresh.proposal_files(proposal.id),
                        fresh.read_design())  # fmt: skip
    assert found == [f"tests/test_library.py::{weaker}"]


def test_a_draft_of_system_tests_that_loosens_them_is_not_taken_over(in_p5, tmp_path):  # noqa: F811
    """While the tests are a draft, system tests are taken over directly, but not when they
    check less: the developer sees the warning first."""
    in_p5.write_files({SYSTEM_FILE: system_text()}, author="environment", message="System")
    looser = system_text().replace("assert status == 409", "assert status in (200, 409)")
    reply, _ = run_system(Workspace(in_p5.root), [write_system(looser), answer_done()], tmp_path)
    assert reply.text.startswith(tw.HEADING), reply.text
    assert "now accepts status 200 or 409 where it expected 409" in reply.text
    fresh = Workspace(in_p5.root)
    assert len(fresh.list_proposals()) == 1 and "Proposed changes" in reply.text
    assert "in (200, 409)" not in fresh.read_file(SYSTEM_FILE)


def answer_done():
    return answer("Done.")


def test_a_bug_fixers_fix_of_a_test_that_checks_less_says_so(ws):  # noqa: F811
    import json

    from app.agents import bug_fixer
    from app.services import testing

    ws.write_files({"tests/test_library.py": TESTS.read_text()}, author="environment",
                   message="Tests")  # fmt: skip
    proposal = ws.start_proposal("Fix: test_uc03_borrow_for_fourteen_days")
    looser = TESTS.read_text().replace("    assert repository.find_book(book.id).on_loan\n", "")
    (proposal.path / "tests" / "test_library.py").write_text(looser)
    task = {
        "kind": "fix",
        "test": "tests/test_library.py::test_uc03_borrow_for_fourteen_days",
        "cause": "test_bug",
        "explanation": "The test was wrong.",
        "affected_ids": [],
    }
    bug_fixer._task_path(ws, proposal.id).write_text(json.dumps(task), encoding="utf-8")
    shown = testing.task_proposal(Workspace(ws.root), proposal)
    assert shown["weakened"]["tests"] == [
        "tests/test_library.py::test_uc03_borrow_for_fourteen_days checks less: 2 assertion(s) "
        "before, 1 now."
    ]


def test_which_removed_test_is_replaced_does_not_depend_on_the_order():
    """Review of PR #14: A (AC1) and B (AC2) became N1 (AC1 and AC2) and N2 (AC1). In one
    order A took N1, and B was "removed" though N1 was the only test left for it."""
    three = "expect(a).toBe(1); expect(b).toBe(2); expect(c).toBe(3)"

    def test(name, *verifies):
        return TestInfo(name, "tests/a.test.js", 1, list(verifies), source=three)

    removed = [test("test_a", "REQ-001-AC1"), test("test_b", "REQ-002-AC1")]
    n1, n2 = test("test_n1", "REQ-001-AC1", "REQ-002-AC1"), test("test_n2", "REQ-001-AC1")
    for new in ([n1, n2], [n2, n1]):
        assert tw.compare(removed, new, {"tests/a.test.js"}) == []
    for order in (removed, removed[::-1]):  # and the removed ones in either order
        assert tw.compare(order, [n1, n2], {"tests/a.test.js"}) == []
