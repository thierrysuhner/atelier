"""Step 29: property-based tests from the method contracts."""

import asyncio
from pathlib import Path

import pytest

from app.agents import test_engineer as te
from app.core import system_tests, test_results
from app.core.workspace import Workspace
from app.languages import adapter_for
from app.languages.base import TestInfo, counterexample, parse_junit
from app.tools import sandbox
from tests import test_test_engineer as tee
from tests.test_architect import _remember_prompts, prompts  # noqa: F401 (fixture)
from tests.test_llm import managed
from tests.test_llm_openrouter import ScriptedProvider, answer
from tests.test_requirements_agent import MODEL
from tests.test_sandbox import needs_docker
from tests.test_test_engineer import TESTS, no_docker, project, write_tests  # noqa: F401

PROPERTY = Path(__file__).parent / "fixtures" / "library_property" / "test_fee_property.py"
PROPERTY_FILE = "tests/test_fee_property.py"
PROPERTY_TEST = "test_uc04_fee_is_half_per_day_late_and_never_negative"

HYPOTHESIS_OUTPUT = """\
E   AssertionError: assert (0.5 >= 0 and 0.5 == 0.0 ± 1.0e-12)
E   Falsifying example: test_uc04_fee_is_half_per_day_late_and_never_negative(
E       days=1,
E   )
"""
FAST_CHECK_OUTPUT = """\
Error: Property failed after 2 tests
{ seed: 42, path: "1:0", endOnFailure: true }
Counterexample: [1]
Shrunk 1 time(s)
"""


# ---------------------------------------------------------------- reading


def test_counterexamples_are_read_from_both_libraries():
    assert counterexample(HYPOTHESIS_OUTPUT) == "days=1"
    assert counterexample(FAST_CHECK_OUTPUT) == "[1]"
    two = "Falsifying example: test_x(\n    a=0,\n    b='',\n)\n"
    assert counterexample(two) == "a=0, b=''"
    assert counterexample("Failing test case: test_x(\n    days=1,\n)") == "days=1"  # 6.170
    assert counterexample("assert 1 == 2") is None


def test_a_junit_failure_keeps_its_counterexample():
    xml = (
        '<testsuites><testsuite><testcase classname="tests.test_fee_property" '
        f'name="{PROPERTY_TEST}" file="{PROPERTY_FILE}" time="0.4">'
        f'<failure message="AssertionError: assert ...">{HYPOTHESIS_OUTPUT}</failure>'
        "</testcase></testsuite></testsuites>"
    )
    (result,) = parse_junit(xml)
    assert result.status == "failed" and result.counterexample == "days=1"


def test_the_adapters_recognize_property_tests(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_fee_property.py").write_text(PROPERTY.read_text())
    (tests / "test_library.py").write_text(TESTS.read_text())
    found = {t.name: t for t in adapter_for("python").extract_tests(tests)}
    assert found[PROPERTY_TEST].is_property and found[PROPERTY_TEST].verifies == ["REQ-004-AC2"]
    assert not found["test_uc04_late_fee"].is_property
    assert system_tests.level(found[PROPERTY_TEST]) == "property"
    (tests / "fee.test.js").write_text(
        "import fc from 'fast-check'\nimport { test, expect } from 'vitest'\n"
        "test('test_uc04_fee_property', () => {\n  // Verifies: REQ-004-AC2\n"
        "  fc.assert(fc.property(fc.integer({ min: 0 }), (d) => d >= 0), { seed: 42 })\n})\n"
        "test('test_uc04_plain', () => {\n  // Verifies: REQ-004-AC2\n  expect(1).toBe(1)\n})\n"
    )
    js = {t.name: t for t in adapter_for("javascript").extract_tests(tests)}
    assert js["test_uc04_fee_property"].is_property and js["test_uc04_fee_property"].checks
    assert not js["test_uc04_plain"].is_property


def test_the_sandbox_replays_property_tests():
    python = adapter_for("python")
    assert "hypothesis==" in python.install_command() and "se_env_hypothesis.py" in (
        python.install_command()
    )
    assert "-p se_env_hypothesis" in python.test_command()
    assert "derandomize=True" in python.install_command()
    assert "fast-check@" in adapter_for("javascript").install_command()
    assert "seed: 42" in adapter_for("javascript").property_hints()


# ---------------------------------------------------------------- the check


@pytest.fixture
def ws(monkeypatch):
    """The library in the tests phase, with a rule for many inputs in a contract (written
    before the design is approved, as an Architect would)."""
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    original = tee.create

    def with_rule(name):
        ws = original(name)
        design = ws.read_design()
        method = next(m for c in design.classes if c.name == "LoanService" for m in c.methods
                      if m.name == "return_book")  # fmt: skip
        method.contract.post.append("the fee is never negative")
        ws.write_design(design, author="environment", message="A rule for many inputs")
        return Workspace(ws.root)

    monkeypatch.setattr(tee, "create", with_rule)
    return project()


def test_a_contract_with_a_rule_needs_a_property_test(ws):
    design = ws.read_design()
    assert test_results.rule_contracts(design) == [
        ("LoanService.return_book", "the fee is never negative", ["REQ-004-AC1", "REQ-004-AC2"])
    ]
    plain = [TestInfo("test_uc04_late_fee", "tests/test_library.py", 1, ["REQ-004-AC2"])]
    (gap,) = test_results.property_gaps(plain, design)
    assert gap.startswith('LoanService.return_book states a rule for many inputs ("the fee')
    prop = TestInfo(PROPERTY_TEST, PROPERTY_FILE, 1, ["REQ-004-AC2"], is_property=True)
    assert test_results.property_gaps([*plain, prop], design) == []
    system = TestInfo("t", "tests/system/test_s.py", 1, ["REQ-004-AC2"], is_property=True)
    assert test_results.property_gaps([system], design) != []  # must run in P5


def test_the_test_engineer_is_asked_once_for_the_property_test(ws, tmp_path, no_docker):  # noqa: F811
    fake = ScriptedProvider({MODEL: [write_tests(), answer("Done."), answer("I'll leave it.")]})
    reply = asyncio.run(te.run_test_engineer(ws, lambda t: None, provider=managed(fake, tmp_path)))
    asked = [p for p in prompts(fake) if "OUR CHECK FOUND" in p]
    assert len(asked) == 1  # once: the job goes on without it
    assert "LoanService.return_book states a rule" in asked[0]
    assert "Use Hypothesis" in asked[0] and "Don't set seeds" in asked[0]
    assert "I wrote" in reply.text


def test_without_a_rule_nothing_is_asked(tmp_path, monkeypatch, no_docker):  # noqa: F811
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    fake = ScriptedProvider({MODEL: [write_tests(), answer("Done.")]})
    asyncio.run(te.run_test_engineer(project(), lambda t: None, provider=managed(fake, tmp_path)))
    assert not [p for p in prompts(fake) if "OUR CHECK FOUND" in p]


# ---------------------------------------------------------------- with Docker


@needs_docker
def test_a_property_test_runs_replays_and_finds_the_smallest_failing_input(ws):
    """An off-by-one bug in the late fee: Hypothesis shrinks to one day late."""
    files = {"tests/test_library.py": TESTS.read_text(), PROPERTY_FILE: PROPERTY.read_text()}
    ws.write_files(files, author="environment", message="Tests")
    first = sandbox.run_tests(ws.root)
    assert first["ok"], first["message"] + first["log"][-2000:]
    service = ws.root / "src" / "loan_service.py"
    service.write_text(service.read_text().replace(
        "late_days = max((loan.returned_on - loan.due_date).days, 0)",
        "late_days = max((loan.returned_on - loan.due_date).days - 1, 0)"))  # fmt: skip
    runs = [sandbox.run_tests(ws.root) for _ in range(2)]
    failing = [{t["name"]: t.get("counterexample") for t in test_results.failing(r)} for r in runs]
    assert failing[0][PROPERTY_TEST] == "days=1"
    assert failing[0] == failing[1]  # the same result: it replays
