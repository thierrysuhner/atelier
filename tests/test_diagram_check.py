"""Step 7: the design check (consistency of the model, and with the requirements)."""

import pytest

from app.core.diagram_check import blocking_problem, check
from app.core.phases import PhaseController
from app.tools.example import create, example_design, example_requirements


@pytest.fixture
def model():
    return example_design()


@pytest.fixture
def requirements():
    return example_requirements()


def found(model, requirements):
    return {(p.kind, p.element, p.blocking, p.diagram) for p in check(model, requirements)}


def test_the_example_is_consistent(model, requirements):
    assert blocking_problem(model, requirements) is None
    # Only a warning: "Member" is the actor and a stored class (common, allowed).
    assert found(model, requirements) == {("actor_and_class", "Member", False, "sequence")}


def test_scenario_calling_a_missing_method_is_reported(model, requirements):
    model.scenarios[0].messages[1].call = "lend"
    problems = [p for p in check(model, requirements) if p.kind == "unknown_method"]
    assert problems[0].message == "SC-01 step 2 calls LoanService.lend, which doesn't exist."
    assert problems[0].blocking and problems[0].diagram == "sequence"


def test_unknown_participants_are_reported(model, requirements):
    model.scenarios[1].messages[0].from_ = "Visitor"
    model.scenarios[1].messages[1].to = "LoanManager"
    kinds = [(p.kind, p.element) for p in check(model, requirements)]
    assert kinds.count(("unknown_participant", "SC-02")) == 2


def test_requirement_without_use_case(model, requirements):
    model.use_cases[2].requirement_ids = []  # UC-03 no longer covers REQ-003 (must)
    model.use_cases[4].requirement_ids = ["REQ-006"]  # REQ-005 (should) uncovered
    problems = found(model, requirements)
    assert ("uncovered_requirement", "REQ-003", True, "use_case") in problems
    assert ("uncovered_requirement", "REQ-005", False, "use_case") in problems  # warning
    assert ("uc_no_requirement", "UC-03", True, "use_case") in problems
    assert blocking_problem(model, requirements) == "UC-03 covers no requirement."


def test_unknown_references_are_reported(model, requirements):
    model.use_cases[0].requirement_ids = ["REQ-099"]
    model.use_cases[0].actors = ["A-visitor"]
    model.classes[1].relations[0].target = "Repo"
    model.classes[1].use_case_ids = ["UC-09"]
    model.scenarios[0].use_case_id = "UC-42"
    problems = {(p.kind, p.element) for p in check(model, requirements)}
    assert {
        ("unknown_requirement", "UC-01"),
        ("unknown_actor", "UC-01"),
        ("unknown_class", "Catalog"),
        ("unknown_use_case", "Catalog"),
        ("unknown_use_case", "SC-01"),
    } <= problems


def test_components_and_deployment(model, requirements):
    model.classes[4].component = None  # Book
    model.classes[5].component = "domain"  # Member: no such component
    model.deployment_nodes[0].runs = ["web", "library", "database"]  # storage not deployed
    model.components[0].requires = ["payment API"]
    problems = found(model, requirements)
    assert ("no_component", "Book", True, "class") in problems
    assert ("unknown_component", "Member", True, "class") in problems
    assert ("unknown_component", "app server", True, "deployment") in problems
    assert ("not_deployed", "storage", True, "deployment") in problems
    assert ("unprovided_interface", "web", False, "component") in problems


def test_every_acceptance_criterion_needs_a_method_contract(model, requirements):
    loan_service = model.classes[3]
    loan_service.methods[0].contract.acceptance_criteria = ["REQ-003-AC1", "REQ-003-AC9"]
    model.classes[1].methods[1].contract.acceptance_criteria = ["REQ-005-AC1", "REQ-006-AC1"]
    problems = found(model, requirements)
    assert ("criterion_without_contract", "REQ-003-AC2", True, "class") in problems  # must
    # REQ-005 is "should", but UC-05 covers it: in scope, so blocking (step 8 check).
    assert ("criterion_without_contract", "REQ-005-AC2", True, "class") in problems
    model.use_cases[4].requirement_ids = ["REQ-006"]  # now deliberately out of scope
    problems = found(model, requirements)
    assert ("criterion_without_contract", "REQ-005-AC2", False, "class") in problems
    assert ("unknown_criterion", "LoanService.borrow", True, "class") in problems


def test_activities(model, requirements):
    model.activities[0].steps[1].then = []  # an if with an empty branch
    model.activities[1].use_case_id = "UC-77"
    problems = found(model, requirements)
    assert ("empty_branch", "ACT-01", False, "activity") in problems
    assert ("unknown_use_case", "ACT-02", True, "activity") in problems


def test_duplicate_names(model, requirements):
    model.use_cases[1].name = "add BOOK"
    assert ("duplicate", "add book", True, "use_case") in found(model, requirements)


def test_without_requirements_only_the_model_is_checked(model):
    assert blocking_problem(model, None) is None


def test_design_approval_is_blocked_by_problems():
    ws = create("library")
    controller = PhaseController(ws)
    assert controller.can_approve("design") == (True, "")
    design = ws.read_design()
    design.scenarios[0].messages[1].call = "lend"
    ws.write_design(design, author="developer")
    ok, reason = controller.can_approve("design")
    assert not ok and reason == "SC-01 step 2 calls LoanService.lend, which doesn't exist."
    (ws.root / "design/design.json").write_text("{broken")
    ok, reason = controller.can_approve("design")
    assert not ok and "can't be read" in reason


def test_calls_must_match_the_class_diagram(model, requirements):
    """Found in the check: a sequence diagram could call a class the class diagram
    gives no way to reach (P3: consistent diagrams; P4: calls in the code)."""
    model.classes[3].relations = []  # LoanService: no relation to LibraryRepository ...
    assert ("call_without_relation", "SC-01", False, "sequence") not in found(model, requirements)
    model.classes[3].attributes = []  # ... and now no attribute of that type either
    problems = [p for p in check(model, requirements) if p.kind == "call_without_relation"]
    assert problems[0].message == (
        "SC-01 step 3: LoanService calls LibraryRepository, but the class diagram has no "
        "relation from LoanService to LibraryRepository."
    )
    assert not problems[0].blocking


def test_actor_of_a_scenario_must_be_an_actor_of_its_use_case(model, requirements):
    model.use_cases[2].actors = ["A-librarian"]  # UC-03, but SC-01 starts with the Member
    assert ("actor_not_in_use_case", "SC-01", False, "sequence") in found(model, requirements)


@pytest.mark.parametrize(
    ("database", "node", "reported"),
    [
        ("SQLite", "SQLite database file", True),
        ("sqlite", "database server", True),
        ("JSON file", "data file on disk", True),
        ("PostgreSQL", "database server", False),  # a real server of its own
        ("SQLite", "worker", False),
    ],
)
def test_an_embedded_database_is_not_a_node(model, requirements, database, node, reported):
    model.tech_stack.database = database
    model.deployment_nodes[0].runs = ["web", "library"]
    model.deployment_nodes.append(type(model.deployment_nodes[0])(name=node, runs=["storage"]))
    kinds = {p.kind for p in check(model, requirements) if p.blocking}
    assert ("embedded_database_node" in kinds) is reported


@pytest.mark.parametrize(
    ("database", "node", "runs", "reported"),
    [
        ("PostgreSQL", "Database server (PostgreSQL)", ["storage"], True),
        ("MySQL", "db", ["storage"], True),
        ("PostgreSQL", "Database server (PostgreSQL)", [], False),  # the server alone: right
        ("PostgreSQL", "worker", ["storage"], False),
        ("SQLite", "database server", ["storage"], False),  # the embedded rule covers it
    ],
)
def test_our_code_does_not_run_on_a_database_server(
    model, requirements, database, node, runs, reported
):
    """Found in the check after step 21: the storage component was drawn on the PostgreSQL
    node, although the repository classes run in the Flask application."""
    model.tech_stack.database = database
    model.deployment_nodes[0].runs = ["web", "library", *([] if runs else ["storage"])]
    model.deployment_nodes.append(type(model.deployment_nodes[0])(name=node, runs=runs))
    kinds = {p.kind for p in check(model, requirements) if p.blocking}
    assert ("code_on_database_server" in kinds) is reported
    assert "not_deployed" not in kinds


@pytest.mark.parametrize(
    ("database", "nodes", "reported"),
    [
        ("PostgreSQL", [], True),  # one node: no database would be started
        ("MongoDB", ["worker"], True),
        ("PostgreSQL", ["PostgreSQL database server"], False),
        ("MySQL", ["db"], False),
        ("PostgreSQL", ["Redis cache"], True),  # another server: still no PostgreSQL
        ("PostgreSQL (Redis as cache)", ["Redis cache"], True),  # review of PR #17
        ("PostgreSQL (Redis as cache)", ["Redis cache", "PostgreSQL"], False),
        ("PostgreSQL 16", ["postgres"], False),
        ("PostgreSQL", ["Redis cache database"], True),  # names another server: review of #17
        ("PostgreSQL", ["pg"], False),
        ("SQLite", [], False),  # runs inside the program
        (None, [], False),
    ],
)
def test_a_database_server_needs_its_own_node(model, requirements, database, nodes, reported):
    """Found in the comparison on Claude (2026-12-11): PostgreSQL and one node only, so
    DevOps could start no database and put PostgreSQL into the program's container."""
    model.tech_stack.database = database
    for name in nodes:
        model.deployment_nodes.append(type(model.deployment_nodes[0])(name=name, runs=[]))
    found = [p for p in check(model, requirements) if p.kind == "database_server_missing"]
    assert bool(found) is reported
    if found:
        assert found[0].blocking and found[0].diagram == "deployment"
        assert f'"{database} database server", runs: []' in found[0].message


@pytest.mark.parametrize(
    ("language", "blocked"),
    [("Dart", True), ("Flutter (Dart)", True), ("Kotlin", True), ("TypeScript 5", False),
     ("Go 1.23", False), ("", False)],
)  # fmt: skip
def test_a_language_that_cannot_run_here_stops_the_design(model, requirements, language, blocked):
    """Found in the ski-app run (2026-12-11): Dart went through P1-P4 and failed in P5."""
    model.tech_stack.language = language
    found = [p for p in check(model, requirements) if p.kind == "unrunnable_language"]
    assert bool(found) == blocked and all(p.blocking for p in found)


@pytest.mark.parametrize(
    ("language", "database", "kinds"),
    [
        ("javascript", "SQLite with better-sqlite3", {("native_package", True)}),
        ("typescript", "SQLite (sqlite3 package)", {("native_package", True)}),
        ("javascript", "SQLite via node:sqlite, no better-sqlite3 anywhere", set()),
        ("javascript", "SQLite via node:sqlite; start with --experimental-sqlite",
         {("node_flag", False)}),
        ("python", "SQLite with better-sqlite3", set()),  # only Node installs this way
        # Review of PR #14: the browser's canvas isn't the npm package.
        ("javascript", "none; a web page with an HTML canvas", set()),
    ],
)  # fmt: skip
def test_the_tech_stack_needs_nothing_node_cannot_do_here(model, requirements, language, database,
                                                          kinds):  # fmt: skip
    """F7 (2026-12-10 run): better-sqlite3 in the design, then --experimental-sqlite."""
    model.tech_stack.language = language
    model.tech_stack.database = database
    found = {(p.kind, p.blocking) for p in check(model, requirements)}
    assert found & {("native_package", True), ("node_flag", False)} == kinds
