"""Step 35: mutation testing (rules, choice, the container's script, scores, the Test
Engineer's test for a surviving mutant, injecting a mutant, and real runs in Docker)."""

import asyncio
import json
from dataclasses import asdict
from pathlib import Path

import pytest

from app.agents import bug_fixer
from app.agents import test_engineer as te
from app.core import mutation
from app.core.test_results import fingerprint, save_run
from app.core.workspace import Workspace
from app.languages import adapter_for
from app.languages.base import TestInfo
from app.languages.mutants import JAVASCRIPT, PYTHON, TYPESCRIPT, Site, apply, find_sites
from app.tools import sandbox
from tests.test_sandbox import needs_docker
from tests.test_test_engineer import TESTS, passed, project

PYTHON_CODE = '''\
class Fees:
    """Implements: UC-04"""

    def fee(self, days: int, limit: int = 14) -> float:
        """Implements: REQ-004-AC2"""
        if days > limit and days != 0:
            self.log.write(days)
            return (days - limit) * 0.5
        return 0


def label(name):
    return "Fee for " + name + "!"
'''

TS_CODE = """\
export class Fees {
  // Implements: REQ-004-AC2
  fee(days: number, limit = 14): number {
    if (days > limit && days !== 0) {
      this.log.write(days);
      return (days - limit) * 2;
    }
    return 0;
  }
}

export const label = (name: string) => { return 'Fee for ' + name; };
"""


def write(folder: Path, name: str, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")
    return folder


# ---------------------------------------------------------------- the rules


def _changes(sites: list[Site], source: str) -> list[tuple[str, str, str]]:
    return [(s.rule, s.old, s.new) for s in sites]


def test_the_python_rules_change_one_place_each_and_keep_it_valid(tmp_path):
    folder = write(tmp_path / "src", "fees.py", PYTHON_CODE)
    sites = find_sites(folder, PYTHON, (".py",))
    found = _changes(sites, PYTHON_CODE)
    assert ("comparison", ">", ">=") in found and ("comparison", "!=", "==") in found
    assert ("logical", "and", "or") in found
    assert ("arithmetic", "-", "+") in found and ("arithmetic", "*", "/") in found
    assert ("constant", "0", "1") in found  # days != 0
    assert ("condition", "days > limit and days != 0", "not (days > limit and days != 0)") in found
    assert ("return", "(days - limit) * 0.5", "None") in found
    assert ("call", "self.log.write(days)", "pass") in found
    assert {s.function for s in sites} == {"Fees.fee", "label"}
    source = PYTHON_CODE.encode()
    for site in sites:
        mutated = apply(source, site).decode()
        compile(mutated, "fees.py", "exec")  # every mutant is valid Python
        # Never the signature, the default value, or a docstring.
        assert "def fee(self, days: int, limit: int = 14) -> float:" in mutated
        assert '"""Implements: REQ-004-AC2"""' in mutated


def test_joining_text_is_not_mutated(tmp_path):
    """ "Fee for " - name only crashes, which every test notices: it tells nothing."""
    folder = write(tmp_path / "src", "fees.py", PYTHON_CODE)
    assert not [s for s in find_sites(folder, PYTHON, (".py",)) if s.function == "label"
                and s.rule == "arithmetic"]  # fmt: skip
    ts = write(tmp_path / "ts", "fees.ts", TS_CODE)
    assert not [s for s in find_sites(ts, TYPESCRIPT, (".ts",)) if s.function == "label"
                and s.rule == "arithmetic"]  # fmt: skip


def test_the_typescript_rules_and_their_functions(tmp_path):
    folder = write(tmp_path / "src", "fees.ts", TS_CODE)
    sites = find_sites(folder, TYPESCRIPT, (".ts",))
    found = _changes(sites, TS_CODE)
    assert ("comparison", ">", ">=") in found and ("comparison", "!==", "===") in found
    assert ("logical", "&&", "||") in found
    assert ("constant", "2", "3") in found
    assert ("call", "this.log.write(days);", ";") in found
    assert ("return", "(days - limit) * 2", "undefined") in found
    assert ("condition", "(days > limit && days !== 0)", "(!(days > limit && days !== 0))") in found
    assert {s.function for s in sites} == {"Fees.fee", "label"}
    for site in sites:
        assert "fee(days: number, limit = 14): number {" in apply(TS_CODE.encode(), site).decode()


def test_javascript_files_use_the_javascript_rules(tmp_path):
    folder = write(tmp_path / "src", "fees.js", TS_CODE.replace(": number", "").replace(
        "(name: string)", "(name)"))  # fmt: skip
    assert find_sites(folder, JAVASCRIPT, (".js",))
    assert adapter_for("javascript").mutation_sites(folder)


def test_a_changed_file_is_not_mutated_blindly():
    site = Site("fees.py", "Fees.fee", 1, 0, 3, "abc", "x", "constant")
    with pytest.raises(ValueError, match="changed"):
        apply(b"xyz", site)


def test_other_languages_have_no_mutation_testing(tmp_path):
    adapter = adapter_for("go")
    assert adapter.mutation_test_command([]) is None and adapter.mutation_sites(tmp_path) == []


def test_the_test_commands_run_only_the_chosen_tests():
    tests = [TestInfo("TestA::test_b", "tests/test_x.py", 1),
             TestInfo("test_c", "tests/test_y.py", 1)]  # fmt: skip
    python = adapter_for("python").mutation_test_command(tests)
    assert "-x" in python and "tests/test_x.py::TestA::test_b tests/test_y.py::test_c" in python
    js = adapter_for("typescript").mutation_test_command(
        [
            TestInfo("Loans > adds (one)", "tests/a.test.ts", 1),
            TestInfo("x.y", "tests/b.test.ts", 1),
        ]
    )
    assert "--bail=1" in js and "tests/a.test.ts tests/b.test.ts" in js
    assert "-t 'adds \\(one\\)|x\\.y'" in js  # each test's own name, escaped for a RegExp


# ---------------------------------------------------------------- which mutants


def _site(function: str, rule: str, start: int) -> Site:
    return Site("a.py", function, 1, start, start + 1, "<", "<=", rule)


def test_the_choice_is_spread_over_functions_and_rules_and_repeatable():
    sites = [_site("A.f", "call", i) for i in range(10)]
    sites += [_site("A.f", "comparison", 100 + i) for i in range(3)]
    sites += [_site("B.g", "return", 200 + i) for i in range(5)]
    chosen = mutation._spread(sites, 4)
    assert len(chosen) == 4
    assert {s.function for s in chosen} == {"A.f", "B.g"}
    # A boundary tells more than a left-out call: it comes first in its function.
    assert any(s.rule == "comparison" for s in chosen if s.function == "A.f")
    assert mutation._spread(sites, 4) == chosen


@pytest.fixture
def library(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = project()
    ws.write_files({"tests/test_library.py": TESTS.read_text()}, author="environment",
                   message="Tests")  # fmt: skip
    return Workspace(ws.root)


def test_only_methods_linked_to_a_criterion_are_mutated(library):
    design = library.read_design()
    links = mutation.criteria_of_functions(library.root, design)
    assert set(links["LoanService.borrow"]) >= {"REQ-003-AC1", "REQ-003-AC2", "REQ-003-AC3"}
    mutants = mutation.make_mutants(library.root, design)
    assert mutants and all(m.function in links and m.criteria for m in mutants)
    assert [m.id for m in mutants[:2]] == ["M-01", "M-02"]
    borrow = [m for m in mutants if m.function == "LoanService.borrow"]
    assert borrow and all(m.file == "src/loan_service.py" for m in borrow)
    assert "tests/test_library.py::test_uc03_book_on_loan_is_refused" in borrow[0].tests
    assert len(mutation.make_mutants(library.root, design, limit=3)) == 3


def test_a_test_of_an_endpoint_runs_for_its_handlers_mutants(library):
    """Found in the 2026-12-11 run: the tests of the 404 answers named the endpoints
    (API-12), so a mutant 404 -> 405 in the handler ran none of them, and survived."""
    from app.core.schemas import Endpoint

    design = library.read_design()
    design.endpoints = [
        Endpoint(
            id="API-01",
            method="POST",
            path="/loans",
            summary="Borrow a book.",
            response="Loan",
            component="web",
            use_case_ids=["UC-03"],
            handler="LoanService.borrow",
        )  # fmt: skip
    ]
    test = 'def test_borrow_over_http():\n    """Verifies: API-01"""\n    assert True\n'
    write(library.root / "tests", "test_api.py", test)
    mutants = mutation.make_mutants(library.root, design)
    borrow = [m for m in mutants if m.function == "LoanService.borrow"]
    assert borrow and all("tests/test_api.py::test_borrow_over_http" in m.tests for m in borrow)
    assert all("API-01" not in m.criteria for m in mutants)  # the score stays per criterion
    others = [m for m in mutants if m.function != "LoanService.borrow"]
    assert others and not any("tests/test_api.py::test_borrow_over_http" in m.tests for m in others)


def test_exit_codes_become_statuses():
    assert mutation._status(0) == "survived"
    assert mutation._status(1) == "killed" and mutation._status(2) == "killed"
    assert mutation._status(124) == "timeout" and mutation._status(137) == "timeout"
    assert mutation._status(5) == "error" and mutation._status(None) == "not_run"


def test_the_container_script_restores_each_file_and_writes_no_bytecode():
    runs = [sandbox.MutantRun("M-01", "src/a.py", b"", "pytest -x 'tests/t.py::a'"),
            sandbox.MutantRun("M-02", "src/b/c.py", b"", "pytest")]  # fmt: skip
    script = sandbox.mutation_script(runs, "pytest all", 30)
    assert script.startswith("export PYTHONDONTWRITEBYTECODE=1")
    assert "mv src src.se-original && cp -R src.se-original src" in script
    assert "cp .se-mutants/M-01 src/a.py" in script and "cp src.se-original/a.py src/a.py" in script
    assert "cp src.se-original/b/c.py src/b/c.py" in script
    assert "timeout -k 5 30 sh -c 'pytest -x '\"'\"'tests/t.py::a'\"'\"''" in script
    assert script.index("baseline") < script.index("M-01")
    report = sandbox.read_mutation_report("baseline 0 3\nM-01 1\nM-02 0\nM-03 x\nfake line\n")
    assert report == {"baseline": (0, 3), "codes": {"M-01": 1, "M-02": 0}}


# ---------------------------------------------------------------- scores


def _result(statuses: dict[str, str]) -> dict:
    mutants = [
        mutation.Mutant(
            mid, "src/a.py", "A.f", 1, 0, 1, "<", "<=", "comparison", criteria, ["t"], status
        )  # fmt: skip
        for mid, (status, criteria) in statuses.items()
    ]
    return {"mutants": [asdict(m) for m in mutants]}


def test_scores_per_criterion_and_requirement():
    result = _result({
        "M-01": ("killed", ["REQ-001-AC1"]),
        "M-02": ("survived", ["REQ-001-AC1", "REQ-001-AC2"]),
        "M-03": ("timeout", ["REQ-001-AC2"]),
        "M-04": ("not_run", ["REQ-001-AC2"]),
        "M-05": ("no_tests", ["REQ-002-AC1"]),
    })  # fmt: skip
    scores = mutation.scores(result)
    assert scores["REQ-001-AC1"] == {"caught": 1, "total": 2, "survived": ["M-02"], "score": 0.5}
    assert scores["REQ-001-AC2"]["score"] == 0.5  # a timeout is caught, not_run isn't counted
    assert scores["REQ-002-AC1"]["score"] == 0.0
    assert mutation.requirement_scores(result)["REQ-001"] == {"caught": 2, "total": 3,
                                                              "score": 0.67}  # fmt: skip
    summary = mutation.summary(result)
    assert summary == {"total": 4, "caught": 2, "survived": 1, "no_tests": 1, "not_run": 1,
                       "score": 0.5}  # fmt: skip
    warnings = mutation.warnings(result)
    assert any(w.startswith("REQ-001-AC1: its tests notice 1 of 2") for w in warnings)
    assert all("M-" in w for w in warnings)


def test_a_result_is_current_only_for_the_same_code_and_tests(library):
    mutation.save(library, {"fingerprint": fingerprint(library), "mutants": []})
    assert mutation.is_current(library)
    service = library.root / "src" / "loan_service.py"
    service.write_text(service.read_text() + "\n")
    assert not mutation.is_current(Workspace(library.root))
    assert mutation.find(library, "M-01") is None


def test_the_test_engineer_is_asked_without_the_code():
    mutant = mutation.Mutant("M-07", "src/loan_service.py", "LoanService.borrow", 28, 0, 1,
                             "self.repository.find_member(member_id)", "pass", "call",
                             ["REQ-003-AC1"])  # fmt: skip
    text = mutation.test_request(mutant, None)
    assert "LoanService.borrow" in text and "a call was left out" in text and "REQ-003-AC1" in text
    assert "find_member" not in text  # R4: no method body


def test_the_test_engineer_is_asked_for_all_mutants_at_once_without_the_code():
    borrow = mutation.Mutant("M-07", "src/loan_service.py", "LoanService.borrow", 28, 0, 1,
                             "self.repository.find_member(member_id)", "pass", "call",
                             ["REQ-003-AC1"])  # fmt: skip
    due = mutation.Mutant("M-09", "src/loan_service.py", "LoanService.due", 40, 0, 1,
                          "days > 14", "days >= 14", "comparison",
                          ["REQ-003-AC1", "REQ-004-AC2"])  # fmt: skip
    text = mutation.tests_request([borrow, due], None)
    assert "- M-07: LoanService.borrow (a call was left out)" in text
    assert "- M-09: LoanService.due" in text and "Don't change or remove" in text
    assert text.count("- REQ-003-AC1") == 1  # each criterion once
    assert "find_member" not in text  # R4: no method body


# ---------------------------------------------------------------- the Test Engineer's test


def _mutant(mutant_id: str = "M-03") -> mutation.Mutant:
    return mutation.Mutant(mutant_id, "src/loan_service.py", "LoanService.borrow", 28, 0, 1,
                           "x", "pass", "call", ["REQ-003-AC1"])  # fmt: skip


def test_a_test_that_fails_on_the_real_code_is_not_proposed(library, monkeypatch):
    save_run(library, passed())
    run = passed()
    run["tests"].append({"name": "test_new", "file": "tests/test_library.py", "status": "failed"})
    refusal = te._mutant_refusal(library, library.root, library.read_design(), _mutant(), run)
    assert "don't pass on the code as it is (test_new)" in refusal


def test_a_test_that_misses_the_mutant_is_not_proposed(library, monkeypatch):
    save_run(library, passed())
    monkeypatch.setattr(mutation, "check_mutant", lambda *a: "survived")
    refusal = te._mutant_refusal(library, library.root, library.read_design(), _mutant(), passed())
    assert "don't catch M-03" in refusal
    monkeypatch.setattr(mutation, "check_mutant", lambda *a: "killed")
    assert te._mutant_refusal(library, library.root, library.read_design(), _mutant(),
                              passed()) is None  # fmt: skip


def test_the_rounds_tell_the_test_engineer_while_the_mutant_survives(library, monkeypatch):
    statuses = ["survived", "killed"]
    monkeypatch.setattr(mutation, "check_mutant", lambda *a: statuses.pop(0))
    problems = te._catching(library.root, library.read_design(), _mutant(), lambda: [],
                            lambda text: None)  # fmt: skip
    first = problems()
    assert len(first) == 1 and "a call was left out in LoanService.borrow" in first[0]
    assert problems() == []
    # Our other checks come first: no Docker run while they find something.
    blocked = te._catching(library.root, library.read_design(), _mutant(), lambda: ["gap"],
                           lambda text: None)  # fmt: skip
    assert blocked() == ["gap"]


def test_the_rounds_tell_which_of_all_mutants_still_survive(library, monkeypatch):
    runs = []

    def check(folder, design, mutants):
        runs.append([m.id for m in mutants])
        return {"M-03": "killed", "M-04": "survived"}

    monkeypatch.setattr(mutation, "check_mutants", check)
    problems = te._catching(library.root, library.read_design(), [_mutant(), _mutant("M-04")],
                            lambda: [], lambda text: None)  # fmt: skip
    found = problems()
    assert runs == [["M-03", "M-04"]]  # one run for all of them
    assert len(found) == 1 and found[0].startswith(te.STILL_PASS)


def test_tests_for_all_mutants_are_proposed_when_they_catch_one(library, monkeypatch):
    save_run(library, passed())
    design, both = library.read_design(), [_mutant(), _mutant("M-04")]
    monkeypatch.setattr(mutation, "check_mutants", lambda *a: {"M-03": "survived",
                                                                "M-04": "survived"})  # fmt: skip
    refusal, note = te._mutants_outcome(library, library.root, design, both, passed())
    assert "don't catch any of them" in refusal and not note
    monkeypatch.setattr(mutation, "check_mutants", lambda *a: {"M-03": "killed",
                                                                "M-04": "survived"})  # fmt: skip
    refusal, note = te._mutants_outcome(library, library.root, design, both, passed())
    assert refusal is None
    assert note.startswith("The new tests catch 1 of the 2 mutants (M-03).")
    assert "Not caught: M-04 (LoanService.borrow)" in note
    failed = passed()
    failed["tests"].append({"name": "test_new", "file": "tests/test_library.py",
                            "status": "failed"})  # fmt: skip
    refusal, _ = te._mutants_outcome(library, library.root, design, both, failed)
    assert "don't pass on the code as it is (test_new)" in refusal
    # Not run at all (review of PR #16): the reason is our checks' problems, or Docker's.
    problem = "tests/test_library.py: REQ-002-AC1 has no test"
    refusal, _ = te._mutants_outcome(library, library.root, design, both, None, problems=[problem])
    assert "couldn't be checked" in refusal and problem in refusal and "don't pass" not in refusal
    refusal, _ = te._mutants_outcome(library, library.root, design, both, None,
                                     cannot_run="Docker isn't running")  # fmt: skip
    assert "they couldn't run: Docker isn't running" in refusal


# ---------------------------------------------------------------- injecting a mutant


def test_only_a_caught_mutant_of_a_current_run_is_injected(library):
    design = library.read_design()
    mutants = mutation.make_mutants(library.root, design, limit=2)
    mutants[0].status, mutants[1].status = "survived", "killed"
    mutation.save(library, {"fingerprint": fingerprint(library),
                            "mutants": [asdict(m) for m in mutants]})  # fmt: skip
    reply = asyncio.run(bug_fixer.propose_mutant(library, lambda t: None, mutant_id="M-01"))
    assert "wasn't caught" in reply.text
    reply = asyncio.run(bug_fixer.propose_mutant(library, lambda t: None, mutant_id="M-09"))
    assert "isn't in a current mutation run" in reply.text
    assert not library.list_proposals()


# ---------------------------------------------------------------- with Docker


@needs_docker
def test_a_mutation_run_on_the_library_example(library):
    """The tests catch most mutants; leaving out the member check in borrow survives (no
    test borrows for an unknown member)."""
    before = fingerprint(library)
    result = mutation.run(library)
    assert fingerprint(Workspace(library.root)) == before  # the project is unchanged
    assert mutation.is_current(library, result)
    summary = mutation.summary(result)
    assert summary["total"] >= 10 and summary["caught"] > summary["survived"] > 0
    survived = [m for m in mutation.mutants_of(result) if m.status == "survived"]
    member_check = next(m for m in survived if m.old == "self.repository.find_member(member_id)")
    assert member_check.function == "LoanService.borrow" and member_check.rule == "call"
    assert mutation.scores(result)["REQ-003-AC1"]["survived"]
    # A test for an unknown member catches it.
    extra = TESTS.read_text() + (
        "\n\ndef test_uc03_unknown_member_is_refused(library):\n"
        '    """Verifies: REQ-003-AC1"""\n'
        "    _, catalog, _, loans = library\n"
        "    book = catalog.add_book('Dune', 'H')\n"
        "    with pytest.raises(KeyError):\n"
        "        loans.borrow(999, book.id)\n"
    )
    (library.root / "tests" / "test_library.py").write_text(extra)
    assert mutation.check_mutant(library.root, library.read_design(), member_check) == "killed"


@needs_docker
def test_a_caught_mutant_is_proposed_as_the_injected_bug(library):
    save_run(library, sandbox.run_tests(library.root))
    design = library.read_design()
    mutants = [m for m in mutation.make_mutants(library.root, design) if m.rule == "comparison"]
    target = mutants[0]
    target.status = "killed"
    mutation.save(library, {"fingerprint": fingerprint(library), "mutants": [asdict(target)]})
    reply = asyncio.run(bug_fixer.propose_mutant(library, lambda t: None, mutant_id=target.id))
    assert "Proposed bug" in reply.text, reply.text
    (proposal,) = library.list_proposals()
    task = bug_fixer.proposal_task(library, proposal.id)
    assert task["kind"] == "bug" and task["tests"] and target.id in task["description"]
    assert json.loads(json.dumps(task))  # stored as JSON


def test_a_test_of_an_endpoint_runs_for_what_its_handler_calls():
    """Found in the 2026-12-11 night check: a 404 thrown in HabitService.unmarkDone, which
    the handler calls, ran none of the endpoint's tests (TypeScript: the attribute's type;
    plain JavaScript: only its name)."""
    from types import SimpleNamespace

    from app.languages.base import Attribute, Call, ClassInfo, CodeStructure, MethodInfo

    def cls(name, attributes, methods):
        return ClassInfo(name, f"{name}.js", 1, attributes=attributes, methods=methods)

    calls = [Call("store", "find", 10), Call("this", "check", 11, via="self")]
    controller = [MethodInfo("unmarkDay", 3, calls=[Call("habitService", "unmarkDone", 4)])]
    service = [MethodInfo("unmarkDone", 9, calls=calls), MethodInfo("check", 20)]
    code = CodeStructure(
        classes=[
            cls("HabitController", [Attribute("habitService")], controller),
            cls("HabitService", [Attribute("store", "HabitRepository")], service),
            cls("HabitRepository", [], [MethodInfo("find", 2), MethodInfo("save", 5)]),
        ]
    )
    design = SimpleNamespace(
        endpoints=[SimpleNamespace(id="API-05", handler="HabitController.unmarkDay")]
    )
    reach = mutation.endpoints_reaching(code, design)
    assert {name for name, ids in reach.items() if "API-05" in ids} == {
        "HabitController.unmarkDay",
        "HabitService.unmarkDone",
        "HabitService.check",
        "HabitRepository.find",
    }


def test_the_call_graph_reads_optional_types_and_short_names():
    """Review of PR #15: an attribute typed Optional[BookService] or LoanStore | None, or
    named repo, led nowhere. A short name of two classes tells none."""
    from types import SimpleNamespace

    from app.languages.base import Attribute, Call, ClassInfo, CodeStructure, MethodInfo

    def handle(*calls):
        return [MethodInfo("handle", 1, calls=[Call(t, m, 2) for t, m in calls])]

    uses = (("repo", "find"), ("loans", "find"))

    def graph(*extra):
        code = CodeStructure(
            classes=[
                ClassInfo("BookController", "c.py", 1, methods=handle(("service", "handle")),
                          attributes=[Attribute("service", "Optional[BookService]")]),
                ClassInfo("BookService", "s.py", 1, methods=handle(*uses),
                          attributes=[Attribute("loans", "LoanStore | None")]),
                ClassInfo("BookRepository", "r.py", 1, methods=[MethodInfo("find", 1)]),
                ClassInfo("LoanStore", "l.py", 1, methods=[MethodInfo("find", 1)]),
                *extra,
            ]
        )  # fmt: skip
        design = SimpleNamespace(
            endpoints=[SimpleNamespace(id="API-01", handler="BookController.handle")]
        )
        return set(mutation.endpoints_reaching(code, design))

    assert {"BookService.handle", "BookRepository.find", "LoanStore.find"} <= graph()
    other = ClassInfo("MemberRepository", "m.py", 1, methods=[MethodInfo("find", 1)])
    assert "BookRepository.find" not in graph(other)  # repo: which one?
