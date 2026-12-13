"""Step 13: the code compared with the design (no AI, no Docker)."""

import shutil
from pathlib import Path

import pytest

from app.core.phases import PhaseController
from app.core.schemas import Attribute, ClassDef, Message, Method, Param, Relation
from app.core.structure_check import (
    accept_differences,
    accepted_differences,
    check_folder,
    compare,
    difference_key,
    expected_tags,
    open_differences,
)
from app.core.workspace import Workspace
from app.languages.base import CodeStructure
from app.languages.python import PythonAdapter
from app.tools.example import create, example_design

CODE = Path(__file__).parent / "fixtures" / "library_code"


@pytest.fixture
def folder(tmp_path):
    shutil.copytree(CODE, tmp_path / "project")
    return tmp_path / "project"


def edit(folder, file, old, new):
    path = folder / "src" / file
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def kinds(folder, design=None):
    return {d.kind for d in check_folder(folder, design or example_design())}


def messages(folder, design=None):
    return [d.message for d in check_folder(folder, design or example_design())]


def test_the_example_design_and_matching_code_have_no_differences(folder):
    assert messages(folder) == []


def test_the_matching_code_really_works(folder, monkeypatch):
    """The sample is the reference for later steps, so it must do what the contracts say."""
    monkeypatch.syspath_prepend(str(folder / "src"))
    from datetime import date, timedelta

    from catalog import Catalog
    from library_repository import LibraryRepository
    from loan_service import LoanLimitReached, LoanService, NotAvailable
    from member_registry import MemberRegistry

    repository = LibraryRepository()
    catalog, members, loans = (
        Catalog(repository),
        MemberRegistry(repository),
        LoanService(repository),
    )
    books = [catalog.add_book(f"Book {n}", "A") for n in range(5)]
    member = members.register("Ann", "a@example.org")
    loan = loans.borrow(member.id, books[0].id)
    assert loan.due_date == date.today() + timedelta(days=14) and books[0].on_loan
    with pytest.raises(NotAvailable):
        loans.borrow(member.id, books[0].id)
    loans.borrow(member.id, books[1].id)
    loans.borrow(member.id, books[2].id)
    with pytest.raises(LoanLimitReached):
        loans.borrow(member.id, books[3].id)
    loan.due_date = date.today() - timedelta(days=3)
    assert loans.return_book(loan.id) == 1.5 and not books[0].on_loan


def test_a_removed_method_is_reported(folder):
    edit(folder, "catalog.py", "def search(self", "def find(self")
    found = messages(folder)
    assert "Method Catalog.search is in the design but not the code." in found
    assert "Method Catalog.find is in the code but not the design." in found


def test_a_missing_scenario_call_is_reported_with_its_scenario(folder):
    saved = "loan = self.repository.save_loan(Loan(0, book_id, member_id, due))"
    edit(folder, "loan_service.py", saved, "loan = Loan(1, book_id, member_id, due)")
    edit(folder, "loan_service.py", "        self.repository.save_loan(loan)\n", "")
    found = [d for d in check_folder(folder, example_design()) if d.kind == "call_missing"]
    assert {d.scenario for d in found} == {"SC-01", "SC-02"}
    assert "SC-01: LoanService.borrow never calls LibraryRepository.save_loan." in [
        d.message for d in found
    ]


def test_a_call_on_the_wrong_type_does_not_count(folder):
    design = example_design()
    next(c for c in design.classes if c.name == "LoanService").attributes[0].type = "Catalog"
    assert "call_missing" in kinds(folder, design)


def test_a_missing_class_is_reported_once_not_for_every_call(folder):
    (folder / "src" / "library_repository.py").write_text("class Other:\n    pass\n")
    found = check_folder(folder, example_design())
    assert "Class LibraryRepository is in the design but not the code." in [
        d.message for d in found
    ]
    assert "Class Other is in the code but not the design." in [d.message for d in found]
    assert not [d for d in found if d.kind == "call_missing" and "LibraryRepository" in d.message]


def test_exceptions_from_contracts_and_private_helpers_are_allowed(folder):
    edit(folder, "catalog.py", "class Catalog:", "class _Helper:\n    pass\n\n\nclass Catalog:")
    assert messages(folder) == []  # NotAvailable is in a contract; _Helper is private


def test_private_methods_and_constructors_are_free(folder):
    edit(
        folder,
        "catalog.py",
        "    def search(self",
        "    def _clean(self):\n        pass\n\n    def search(self",
    )
    assert messages(folder) == []


def test_changed_parameters_are_reported(folder):
    edit(folder, "catalog.py", "def search(self, query: str)", "def search(self, text: str)")
    edit(folder, "catalog.py", "find_books(query)", "find_books(text)")
    assert "Catalog.search: the parameters differ: design (query), code (text)." in messages(folder)


def test_a_missing_attribute_is_reported(folder):
    edit(folder, "book.py", "    on_loan: bool = False\n", "")
    assert "Attribute Book.on_loan is in the design but not the code." in messages(folder)


def test_a_property_counts_as_the_attribute(folder):
    edit(folder, "book.py", "    on_loan: bool = False\n",
         "\n    @property\n    def on_loan(self) -> bool:\n        return False\n")  # fmt: skip
    assert "attribute_missing" not in kinds(folder)
    assert "method_extra" not in kinds(folder)


def test_an_entry_point_for_an_actor_must_exist(folder):
    edit(folder, "library_controller.py", "def borrow(self", "def _borrow(self")
    found = messages(folder)
    assert (
        "SC-01: Member calls LibraryController.borrow, but the code has no such public method."
        in found
    )


@pytest.mark.parametrize(
    ("old", "new", "text"),
    [
        (
            '"""Implements: UC-05, REQ-005-AC1, REQ-005-AC2, REQ-006-AC1"""',
            '"""Finds books."""',
            "lacks",
        ),
        ("REQ-006-AC1", "REQ-999-AC1", "aren't in the design"),
    ],
)
def test_trace_tags_are_checked(folder, old, new, text):
    edit(folder, "catalog.py", old, new)
    assert any("Catalog.search" in m and text in m for m in messages(folder))


def test_a_method_without_scenario_or_contract_needs_one_use_case(folder):
    edit(folder, "library_repository.py", '"""Implements: UC-05"""', '"""Finds books."""')
    assert any("find_books" in m and "needs one of" in m for m in messages(folder))


def test_expected_tags_come_from_scenarios_and_contracts():
    tags = expected_tags(example_design())
    assert tags["method:LoanService.borrow"] == [
        "UC-03", "SC-01", "REQ-003-AC1", "REQ-003-AC2", "REQ-003-AC3",
    ]  # fmt: skip
    assert tags["method:Catalog.add_book"] == ["UC-01", "REQ-001-AC1", "REQ-001-AC2"]
    assert tags["method:LibraryController.add_book"] == []  # any of its class's use cases


def test_a_call_through_a_variable_counts(tmp_path):
    design = example_design()
    design.classes.append(ClassDef(name="Note", methods=[Method(name="close")]))
    design.scenarios[1].messages.append(
        Message(**{"from": "LoanService", "to": "Note", "call": "close"})
    )
    src = tmp_path / "src"
    shutil.copytree(CODE / "src", src)
    (src / "note.py").write_text("class Note:\n    def close(self):\n        pass\n")
    path = src / "loan_service.py"
    path.write_text(path.read_text().replace(
        "        return loan.late_fee\n",
        "        note: Note = make()\n        note.close()\n        return loan.late_fee\n",
    ))  # fmt: skip
    code = PythonAdapter().extract_structure(src)
    assert not [d for d in compare(design, code) if d.kind == "call_missing"]


def test_a_call_on_an_interface_reaches_its_implementation(folder):
    design = example_design()
    design.classes.append(
        ClassDef(
            name="SqlRepository",
            relations=[Relation(type="realization", target="LibraryRepository")],
            methods=[Method(name="save_loan", params=[Param(name="loan", type="Loan")])],
        )
    )
    for scenario in design.scenarios:
        for message in scenario.messages:
            if message.call == "save_loan":
                message.to = "SqlRepository"
    (folder / "src" / "sql.py").write_text(
        "class SqlRepository:\n    def save_loan(self, loan):\n        pass\n"
    )
    assert "call_missing" not in {d.kind for d in check_folder(folder, design)}


def test_a_syntax_error_is_a_difference(folder):
    (folder / "src" / "broken.py").write_text("def f(:\n")
    assert "syntax" in kinds(folder)


def test_a_language_without_structure_reading_has_nothing_to_compare():
    code = CodeStructure(supported=False, note="not supported")
    assert compare(example_design(), code) == []


def test_new_attribute_in_the_design_shows_up(folder):
    design = example_design()
    design.classes[4].attributes.append(Attribute(name="isbn", type="str"))
    assert "Attribute Book.isbn is in the design but not the code." in messages(folder, design)


# ---------------------------------------------------------------- found in the step 13 check


def test_a_call_made_by_another_method_does_not_count(folder):
    edit(folder, "loan_service.py", "        self.repository.save_loan(loan)\n", "")
    found = [d.message for d in check_folder(folder, example_design()) if d.kind == "call_missing"]
    assert found == ["SC-02: LoanService.return_book never calls LibraryRepository.save_loan."]


def test_a_call_made_through_a_private_helper_counts(folder):
    edit(folder, "loan_service.py", "        self.repository.save_loan(loan)\n",
         "        self._store(loan)\n")  # fmt: skip
    edit(folder, "loan_service.py", "    def return_book(self",
         "    def _store(self, loan):\n        self.repository.save_loan(loan)\n\n"
         "    def return_book(self")  # fmt: skip
    assert messages(folder) == []


def test_a_call_on_an_unknown_attribute_does_not_count(folder):
    edit(folder, "loan_service.py", "        self.repository.save_loan(loan)\n",
         "        self.audit.save_loan(loan)\n")  # fmt: skip
    assert "SC-02: LoanService.return_book never calls LibraryRepository.save_loan." in messages(
        folder
    )


def test_a_variable_has_the_type_its_source_returns(folder):
    saved = "        book.on_loan = False\n        self.repository.save_book(book)\n"
    edit(
        folder,
        "loan_service.py",
        saved,
        "        book.on_loan = False\n        loan.save_book(book)\n",
    )
    assert "SC-02: LoanService.return_book never calls LibraryRepository.save_book." in messages(
        folder
    )


def test_a_nested_class_is_a_detail_of_its_class(folder):
    edit(folder, "book.py", "    on_loan: bool = False\n",
         "    on_loan: bool = False\n\n    class Meta:\n        table = 'books'\n")  # fmt: skip
    assert messages(folder) == []


# ---------------------------------------------------------------- approval


@pytest.fixture
def project(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = create("code-approval")
    controller = PhaseController(ws)
    controller.approve("design")
    controller.start("code")
    files = {
        p.relative_to(CODE).as_posix(): p.read_text(encoding="utf-8")
        for p in CODE.rglob("*")
        if p.is_file()
    }
    ws.write_files(files, author="environment", message="Code")
    return ws, controller


def test_matching_code_can_be_approved(project):
    ws, controller = project
    assert controller.can_approve("code") == (True, "")


def test_differences_block_the_approval_until_accepted(project):
    ws, controller = project
    edit(ws.root, "catalog.py", "def search(self", "def find(self")
    ws._status_cache = None
    ok, reason = controller.can_approve("code")
    assert not ok and "differs from the design in 2 place(s)" in reason
    left = open_differences(ws)
    accept_differences(ws, left, "Renamed on purpose")
    assert controller.can_approve("code") == (True, "")
    assert accepted_differences(ws)["note"] == "Renamed on purpose"


def test_a_new_difference_blocks_again_after_accepting(project):
    ws, controller = project
    edit(ws.root, "catalog.py", "def search(self", "def find(self")
    accept_differences(ws, open_differences(ws))
    edit(ws.root, "book.py", "    on_loan: bool = False\n", "")
    ok, reason = controller.can_approve("code")
    assert not ok and "1 place(s)" in reason


def test_code_is_linked_to_files_and_lines_in_the_trace(project):
    ws, _ = project
    graph = ws.trace()
    assert graph.links_from("class:LoanService", "implemented_in") == ["file:src/loan_service.py"]
    line = next(
        i
        for i, text in enumerate((CODE / "src/loan_service.py").read_text().split("\n"), 1)
        if "def borrow" in text
    )
    assert graph.links_from("method:LoanService.borrow", "implemented_in") == [
        f"file:src/loan_service.py:{line}"
    ]
    edit(ws.root, "loan_service.py", "class LoanService:", "# moved\nclass LoanService:")
    assert graph is not None
    moved = ws.trace().links_from("method:LoanService.borrow", "implemented_in")
    assert moved == [f"file:src/loan_service.py:{line + 1}"]  # always the current line


def test_a_new_design_approval_ends_an_earlier_acceptance(project):
    ws, controller = project
    edit(ws.root, "catalog.py", "def search(self", "def find(self")
    accept_differences(ws, open_differences(ws), "for the old design")
    assert open_differences(ws) == []
    design = ws.read_design()
    design.classes[4].attributes[1].type = "Text"
    ws.write_design(design, author="developer")
    PhaseController(Workspace(ws.root)).approve("design")
    fresh = Workspace(ws.root)
    assert len(open_differences(fresh)) == 2 and accepted_differences(fresh)["note"] == ""


def test_an_accepted_difference_stays_accepted_when_its_line_moves(project):
    """Karla's KS4: an accepted difference came back when an edit above it moved its line."""
    ws, controller = project
    (ws.root / "src" / "state.py").write_text(SHARED_PY, encoding="utf-8")
    left = [d for d in open_differences(ws) if d.kind == "shared_state"]
    assert [d.message.split(":")[:2] for d in left][0] == ["state.py", "22"]
    accept_differences(ws, open_differences(ws), "One admin, on purpose")
    assert controller.can_approve("code") == (True, "")
    edit(ws.root, "state.py", "count = 0\n", "count = 0\n\n# moved\n")
    fresh = Workspace(ws.root)
    assert open_differences(fresh) == []
    assert difference_key("src/a.py:12: x (src/b.ts:40:3)") == "src/a.py: x (src/b.ts)"


def test_a_file_with_a_syntax_error_cannot_be_accepted(project):
    ws, _ = project
    (ws.root / "src" / "broken.py").write_text("def f(:\n")
    accept_differences(ws, open_differences(ws))
    fresh = Workspace(ws.root)
    assert [d.kind for d in open_differences(fresh)] == ["syntax"]
    assert not PhaseController(fresh).can_approve("code")[0]


def test_an_entry_point_no_route_reaches_is_reported(folder):
    """Found in the check after step 21: DashboardController.create_driver_token existed and
    its tests passed, but no route led to it, so a dispatcher could never use it."""
    edit(folder, "main.py", "controller.return_book(", "controller.return_book_later(")
    found = [d for d in check_folder(folder, example_design()) if d.kind == "entry_unreachable"]
    assert [d.element for d in found] == ["method:LibraryController.return_book"]
    assert "nothing in the program calls it" in found[0].message
    assert found[0].scenario is not None


def test_an_entry_point_passed_as_a_handler_counts_as_reached(folder):
    edit(folder, "main.py", "controller.return_book(", "getattr(controller, 'x')(")
    path = folder / "src" / "main.py"
    path.write_text(path.read_text() + "\nHANDLERS = {'return': LibraryController.return_book}\n")
    assert "entry_unreachable" not in kinds(folder)


def test_an_entry_point_with_a_route_decorator_counts_as_reached(folder):
    """Found in the review of the larger showcase: a framework calls a decorated method
    (a route, a command), which no source line shows."""
    edit(folder, "main.py", "controller.return_book(", "controller.return_book_later(")
    edit(folder, "library_controller.py", "    def return_book(self",
         '    @route(\n        "/loans/<id>/return",\n    )\n    def return_book(self')  # fmt: skip
    assert "entry_unreachable" not in kinds(folder)


def test_a_static_method_still_needs_a_caller(folder):
    edit(folder, "main.py", "controller.return_book(", "controller.return_book_later(")
    edit(folder, "library_controller.py", "    def return_book(self",
         "    @functools.cache\n    def return_book(self")  # fmt: skip
    assert "entry_unreachable" in kinds(folder)


def test_nest_style_controller_methods_are_called_by_the_framework(tmp_path):
    from app.core.structure_check import _framework_dispatched
    from app.languages import adapter_for

    (tmp_path / "src").mkdir()
    shutil.copy(CODE.parent / "nest_controller.ts", tmp_path / "src" / "parcel.controller.ts")
    code = adapter_for("TypeScript").extract_structure(tmp_path / "src")
    dispatched = {
        call: _framework_dispatched(tmp_path, "ParcelController", call, code)
        for call in ("register", "find", "plain")
    }
    assert dispatched == {"register": True, "find": True, "plain": False}


def test_an_entry_to_a_private_method_is_reported_once(folder):
    """Found in the review of the larger showcase: reported both as "no such public method"
    and as "nothing in the program calls it"."""
    design = example_design()
    message = next(
        m for s in design.scenarios for m in s.messages
        if m.to == "LibraryController" and m.call == "return_book"
    )  # fmt: skip
    message.call = "__init__"
    found = [d.kind for d in check_folder(folder, design) if "__init__" in d.message]
    assert "entry_missing" in found and "entry_unreachable" not in found


def test_a_javascript_private_call_counts_as_a_mention(tmp_path):
    """Found in the review of the larger showcase: this.#return_book() was subtracted as a
    call of another class but not counted, so the controller's entry looked unreachable."""
    from app.core.structure_check import unreachable
    from app.languages import adapter_for

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.js").write_text(
        "class LibraryController {\n  return_book(id) { return 1; }\n}\n"
        "class LoanService {\n  #return_book(id) { return 2; }\n"
        "  close(id) { return this.#return_book(id); }\n}\n"
        "const controller = new LibraryController();\ncontroller.return_book(1);\n"
    )
    design = example_design()
    design.tech_stack.language = "JavaScript"
    code = adapter_for("JavaScript").extract_structure(tmp_path / "src")
    found = [d.element for d in unreachable(tmp_path, design, code)]
    assert "method:LibraryController.return_book" not in found


@pytest.mark.parametrize(
    ("attribute", "reported"),
    [
        ("loanService", False),
        ("_loan_service", False),
        ("loanServ", False),
        ("worker", True),
        ("catalog", True),
    ],
)
def test_an_untyped_javascript_attribute_is_known_by_its_name(tmp_path, attribute, reported):
    """F5 (2026-12-10 run): this.deckService.listDecks(), with no type in the code and only
    a relation in the design, was "never called" (a local alias passed), so the Developer
    copied every attribute into a local first. A name that tells no class doesn't count,
    as before (an unknown attribute), nor does one that names another class."""
    from app.languages import adapter_for

    design = example_design()
    design.tech_stack.language = "JavaScript"
    controller = next(c for c in design.classes if c.name == "LibraryController")
    controller.attributes = [a for a in controller.attributes if a.name != "loans"]
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.js").write_text(
        "export class LibraryController {\n"
        f"  constructor(loans) {{ this.{attribute} = loans; }}\n"
        f"  borrow(member, book) {{ return this.{attribute}.borrow(member, book); }}\n"
        "}\n"
        "export class LoanService {\n  borrow(member, book) { return 1; }\n}\n"
    )
    code = adapter_for("JavaScript").extract_structure(tmp_path / "src")
    missing = [d.message for d in compare(design, code) if d.kind == "call_missing"]
    assert any("never calls LoanService.borrow" in m for m in missing) is reported


# ---------------------------------------------------------------- step 49: page, stack, state


def remove_start_page(folder):
    edit(folder, "main.py", '    @app.get("/")\n', "")
    edit(folder, "main.py", "    def page() -> Response:\n", "    def _page() -> Response:\n")


def test_a_web_design_needs_a_page_at_the_root(folder):
    # Karla's showcases (K10): every first code draft lacked the browser page.
    remove_start_page(folder)
    found = [d for d in check_folder(folder, example_design()) if d.kind == "page_missing"]
    assert [d.message for d in found] == [
        "The design's interface is web, but nothing serves the page at /: no route answers "
        "GET / and there is no index.html in src/. Add the page a browser opens."
    ]
    # A static page counts (a program that runs in the browser), and an API has no page.
    (folder / "src" / "static").mkdir()
    (folder / "src" / "static" / "index.html").write_text("<!doctype html>", encoding="utf-8")
    assert "page_missing" not in kinds(folder)
    (folder / "src" / "static" / "index.html").unlink()
    api = example_design()
    api.tech_stack.interface = "web API"
    assert "page_missing" not in kinds(folder, api)


def test_the_start_page_is_never_an_extra_route_to_delete(folder):
    # K1: the contract had only the JSON endpoints, so the page was "extra" and the
    # Developer was asked to delete it. The design check reports the contract instead.
    from tests.test_api_contract import ENDPOINTS, with_contract

    assert "endpoint_extra" not in kinds(folder, with_contract(ENDPOINTS[:5]))
    api = with_contract(ENDPOINTS[:5])
    api.tech_stack.interface = "web API"
    assert "endpoint_extra" in kinds(folder, api)


def test_the_code_must_use_the_database_and_framework_of_the_design(folder):
    # Karla's large project (K11): the design said PostgreSQL, the code kept JSON files.
    design = example_design()
    # Flask is used. SQLite isn't checked: it needs no server, and our example keeps its
    # data in memory ("in this small example").
    assert "stack_differs" not in kinds(folder, design)
    design.tech_stack.database = "PostgreSQL 16"
    found = [d.message for d in check_folder(folder, design) if d.kind == "stack_differs"]
    assert found == [
        "The design's tech stack names the database PostgreSQL 16, but the code doesn't use "
        "it: no PostgreSQL package in requirements.txt and no import of one in src/."
    ]
    (folder / "requirements.txt").write_text("flask==3.1.2\npsycopg[binary]==3.2.3\n")
    assert "stack_differs" not in kinds(folder, design)
    design.tech_stack.database = "JSON files"  # one the check doesn't know: not checked
    design.tech_stack.framework = "FastAPI"
    found = [d.message for d in check_folder(folder, design) if d.kind == "stack_differs"]
    assert found == [
        "The design's tech stack names the framework FastAPI, but the code doesn't use it: "
        "no FastAPI package in requirements.txt and no import of one in src/."
    ]


def test_a_package_only_mentioned_in_the_code_is_no_proof(folder):
    design = example_design()
    design.tech_stack.database = "PostgreSQL"
    edit(folder, "library_repository.py", '"""Stores', '"""Could use psycopg; stores')
    assert "stack_differs" in kinds(folder, design)
    edit(
        folder,
        "library_repository.py",
        "from book import Book",
        "import psycopg\nfrom book import Book",
    )
    assert "stack_differs" not in kinds(folder, design)


SHARED_PY = """
from flask import Flask

current_user = None
_db = None


def database():
    global _db
    if _db is None:
        _db = object()
    return _db


def create_app():
    app = Flask(__name__)
    count = 0

    @app.post("/login")
    def login():
        global current_user
        current_user = "ann"
        return "ok"

    @app.get("/hits")
    def hits():
        nonlocal count
        count += 1  # review of PR #13: += sets it too
        return str(count)

    @app.get("/books")
    def books():
        database()
        return "[]"

    return app
"""


def test_a_web_handler_that_sets_a_module_level_variable_is_reported(folder):
    # Karla's large project (K5): after one admin logged in, every visitor was that admin.
    (folder / "src" / "state.py").write_text(SHARED_PY, encoding="utf-8")
    found = [d.message for d in check_folder(folder, example_design()) if d.kind == "shared_state"]
    assert found == [
        "state.py:22: login() sets the module-level current_user. Every visitor shares it, "
        "so one visitor's state (who is signed in, say) becomes everyone's. Keep it per "
        "visitor: in the session or the request.",
        "state.py:28: hits() sets the module-level count. Every visitor shares it, so one "
        "visitor's state (who is signed in, say) becomes everyone's. Keep it per visitor: in "
        "the session or the request.",
    ]  # a lazily opened database in a helper isn't reported


def test_javascript_route_callbacks_that_set_a_module_level_let_are_reported():
    from app.languages.javascript import JavaScriptAdapter

    source = """
import express from 'express';
let currentUser = null;
const sessions = new Map();
function login(req, res) { currentUser = req.body.name; res.send('ok'); }
const app = express();
app.post('/login', login);
app.post('/session', (req, res) => { sessions.set(req.body.id, req.body.name); res.send('ok'); });
app.get('/', (req, res) => { const currentUser = 'x'; res.send(currentUser); });
"""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "main.js").write_text(source, encoding="utf-8")
        code = JavaScriptAdapter().extract_structure(Path(tmp))
    assert [(s.line, s.handler, s.name) for s in code.shared_state] == [
        (5, "the handler of POST /login", "currentUser")
    ]
