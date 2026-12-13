"""Step 18: the data behind the Trace tab, on the example after all phases."""

import pytest

from app.core.diagrams import HIGHLIGHT, HIGHLIGHT_PART, HIGHLIGHT_TEXT, all_diagrams
from app.core.test_results import save_run
from app.core.trace_view import code_chain, code_files, requirement_chain, stale_causes
from app.core.workspace import Workspace
from tests.test_drift import maintenance_project
from tests.test_test_engineer import passed


@pytest.fixture
def ws(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    return maintenance_project()


def ids(items):
    return [i.id for i in items]


def test_the_full_chain_of_req_001(ws):
    """The plan's test: requirement -> criteria -> use case -> classes/methods with their
    place in the code -> tests with their result -> deployment."""
    save_run(ws, passed(("test_uc01_add_book", "test_uc01_empty_title_is_refused")))
    chain = requirement_chain(Workspace(ws.root), "REQ-001")
    assert chain["requirement"].label == "Add a book"
    assert ids(chain["criteria"]) == ["REQ-001-AC1", "REQ-001-AC2"]
    assert ids(chain["use_cases"]) == ["UC-01"]
    assert "class:Catalog" in ids(chain["classes"])
    add_book = next(m for m in chain["methods"] if m.id == "method:Catalog.add_book")
    assert (add_book.file, add_book.line) == ("src/catalog.py", 13)
    catalog = next(c for c in chain["classes"] if c.id == "class:Catalog")
    assert (catalog.file, catalog.line) == ("src/catalog.py", 7)
    assert ids(chain["tests"]) == [
        "test:tests/test_library.py::test_uc01_add_book",
        "test:tests/test_library.py::test_uc01_empty_title_is_refused",
    ]
    assert [t.result for t in chain["tests"]] == ["passed", "passed"]
    assert chain["tests"][0].file == "tests/test_library.py" and chain["tests"][0].line > 0
    assert chain["tests_current"]
    assert ids(chain["deployment"]) == ["deploy:app server"]
    assert chain["criteria"][0].links == ["test:tests/test_library.py::test_uc01_add_book"]


def test_a_requirement_with_a_scenario_reaches_the_methods_it_calls(ws):
    chain = requirement_chain(ws, "REQ-003")
    assert ids(chain["scenarios"]) == ["SC-01"] and ids(chain["activities"]) == ["ACT-01"]
    methods = ids(chain["methods"])
    assert "method:LoanService.borrow" in methods
    assert "method:LibraryRepository.count_open_loans" in methods  # called in SC-01


def test_an_unknown_requirement_has_no_chain(ws):
    assert requirement_chain(ws, "REQ-999") is None
    assert requirement_chain(ws, "UC-01") is None  # not a requirement


def test_from_a_code_file_back_to_its_requirements(ws):
    assert "src/loan_service.py" in code_files(ws)
    chain = code_chain(ws, "src/loan_service.py")
    assert ids(chain["elements"]) == [
        "class:LoanService", "method:LoanService.borrow", "method:LoanService.return_book"
    ]  # fmt: skip
    assert [e.line for e in chain["elements"]] == [17, 26, 40]
    assert ids(chain["requirements"]) == ["REQ-003", "REQ-004"]
    assert "REQ-004-AC2" in ids(chain["criteria"])
    assert ids(chain["use_cases"]) == ["UC-03", "UC-04"]
    assert "test:tests/test_library.py::test_uc04_late_fee" in ids(chain["tests"])


def test_nothing_is_stale_while_everything_is_approved(ws):
    assert stale_causes(ws) == {}


def test_a_changed_criterion_marks_exactly_what_is_built_from_it(ws):
    doc = ws.read_requirements()
    doc.requirements[3].acceptance_criteria[1].text += " (1.00 per day)"
    ws.write_requirements(doc, author="developer")
    causes = stale_causes(Workspace(ws.root))
    assert causes["REQ-004-AC2"] == "REQ-004-AC2 changed since the requirements were approved"
    reason = "stale: REQ-004-AC2 changed since the requirements were approved"
    assert causes["method:LoanService.return_book"] == reason
    assert causes["test:tests/test_library.py::test_uc04_late_fee"] == reason
    # Not what only shares a class with it (impact() would mark those to run again).
    assert "test:tests/test_library.py::test_uc03_borrow_for_fourteen_days" not in causes
    assert "REQ-004-AC1" not in causes
    chain = requirement_chain(Workspace(ws.root), "REQ-004")
    late_fee = next(t for t in chain["tests"] if t.id.endswith("test_uc04_late_fee"))
    assert late_fee.stale == reason


def test_a_changed_design_method_marks_its_code_and_the_tests_of_its_criteria(ws):
    design = ws.read_design()
    catalog = next(c for c in design.classes if c.name == "Catalog")
    next(m for m in catalog.methods if m.name == "search").description = "Changed."
    ws.write_design(design, author="developer")
    causes = stale_causes(Workspace(ws.root))
    assert causes["method:Catalog.search"].endswith("changed since the design was approved")
    assert "file:src/catalog.py:19" in causes
    assert "test:tests/test_library.py::test_uc05_search_ignores_case" in causes


def test_a_code_file_changed_by_hand_is_marked(ws):
    ws.write_file("src/loan.py", ws.read_file("src/loan.py") + "\n# edited\n", author="developer")
    causes = stale_causes(Workspace(ws.root))
    assert causes["file:src/loan.py"] == "src/loan.py changed since the code was approved"


@pytest.mark.parametrize(
    "element, color, diagram",
    [("UC-01", HIGHLIGHT, "use_case"), ("class:Loan", HIGHLIGHT, "class"),
     ("method:LoanService.borrow", HIGHLIGHT_PART, "class"),
     ("method:LoanService.borrow", HIGHLIGHT_TEXT, "sequence_SC-01"),
     ("component:library", HIGHLIGHT, "component"), ("deploy:app server", HIGHLIGHT, "deployment")],
)  # fmt: skip
def test_a_chosen_element_is_drawn_in_color(ws, element, color, diagram):
    diagrams = {d.key: d.puml for d in all_diagrams(ws.read_design(), "library", element)}
    assert color in diagrams[diagram]
    plain = {d.key: d.puml for d in all_diagrams(ws.read_design(), "library")}
    assert color not in plain[diagram]


def test_writing_the_deployment_does_not_make_the_test_run_outdated(ws):
    """Found in the step 18 check on a generated project: the Trace tab called the run of
    approved tests outdated, because the deployment adds .env to .gitignore."""
    from app.core.test_results import last_run, run_is_current

    save_run(ws, passed())
    (ws.root / ".gitignore").write_text((ws.root / ".gitignore").read_text() + "other\n")
    fresh = Workspace(ws.root)
    assert run_is_current(fresh, last_run(fresh))
