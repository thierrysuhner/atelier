import pytest

from app.core.ids import Rename, rename_class
from app.core.trace import TraceError, TraceGraph
from app.core.workspace import Workspace, WorkspaceError
from tests import factories


@pytest.fixture
def graph() -> TraceGraph:
    """Small hand-built graph: two requirements, each with its own chain down to a service."""
    g = TraceGraph()
    for node_id, kind in [
        ("REQ-001", "requirement"),
        ("REQ-002", "requirement"),
        ("REQ-002-AC1", "criterion"),
        ("UC-01", "use_case"),
        ("UC-02", "use_case"),
        ("SC-02", "scenario"),
        ("class:Book", "class"),
        ("class:Loan", "class"),
        ("method:Loan.create", "method"),
        ("component:backend", "component"),
        ("component:frontend", "component"),
        ("deploy:web", "deploy"),
        ("deploy:ui", "deploy"),
        ("file:src/book.py", "file"),
        ("file:src/loan.py", "file"),
        ("test:tests/test_uc01.py::test_list", "test"),
        ("test:tests/test_uc02.py::test_borrow", "test"),
    ]:
        g.add_node(node_id, kind)
    for src, dst, edge in [
        ("REQ-002-AC1", "REQ-002", "part_of"),
        ("UC-01", "REQ-001", "covers"),
        ("UC-02", "REQ-002", "covers"),
        ("SC-02", "UC-02", "realizes"),
        ("class:Book", "UC-01", "realizes"),
        ("class:Loan", "UC-02", "realizes"),
        ("method:Loan.create", "class:Loan", "part_of"),
        ("method:Loan.create", "REQ-002-AC1", "specifies"),
        ("SC-02", "method:Loan.create", "uses"),
        ("class:Book", "component:frontend", "in_component"),
        ("class:Loan", "component:backend", "in_component"),
        ("component:backend", "deploy:web", "deployed_as"),
        ("component:frontend", "deploy:ui", "deployed_as"),
        ("class:Book", "file:src/book.py", "implemented_in"),
        ("method:Loan.create", "file:src/loan.py", "implemented_in"),
        ("UC-01", "test:tests/test_uc01.py::test_list", "tested_by"),
        ("REQ-002-AC1", "test:tests/test_uc02.py::test_borrow", "tested_by"),
    ]:
        g.link(src, dst, edge)
    return g


def test_impact_of_a_requirement_reaches_design_code_tests_and_deployment(graph):
    assert graph.impact(["REQ-002"]) == {
        "requirements": ["REQ-002-AC1"],
        "design": ["SC-02", "UC-02", "class:Loan", "component:backend", "method:Loan.create"],
        "code": ["file:src/loan.py"],
        "tests": ["test:tests/test_uc02.py::test_borrow"],
        "deployment": ["deploy:web"],
    }


def test_impact_stays_on_its_own_chain(graph):
    affected = {n for nodes in graph.impact(["REQ-002"]).values() for n in nodes}
    assert not affected & {"UC-01", "class:Book", "file:src/book.py", "deploy:ui"}


def test_a_class_reaches_the_tests_of_its_requirements_criteria(graph):
    """Found in step 16: tests verify criteria, which aren't upstream of a class."""
    graph.unlink("method:Loan.create", "class:Loan", "part_of")  # only class -> UC -> REQ
    assert graph.impact(["class:Loan"])["tests"] == ["test:tests/test_uc02.py::test_borrow"]


def test_upstream_of_a_file_leads_back_to_its_requirement(graph):
    assert {"REQ-002", "REQ-002-AC1", "class:Loan", "method:Loan.create"} <= graph.upstream(
        "file:src/loan.py"
    )


def test_coverage_finds_gaps(graph):
    graph.add_node("REQ-001-AC1", "criterion")
    graph.link("REQ-001-AC1", "REQ-001", "part_of")
    graph.add_node("REQ-003", "requirement")
    graph.add_node("class:Orphan", "class")
    graph.add_node("component:lonely", "component")
    found = {(f.kind, f.element) for f in graph.coverage()}
    assert found == {
        ("criterion_without_test", "REQ-001-AC1"),
        ("requirement_without_use_case", "REQ-003"),
        ("class_without_use_case", "class:Orphan"),
        ("component_without_deployment", "component:lonely"),
    }


def test_link_to_unknown_node_is_refused(graph):
    with pytest.raises(TraceError, match="unknown node"):
        graph.link("class:Book", "file:nope.py", "implemented_in")


def test_unlink_and_remove_node(graph):
    graph.unlink("class:Book", "file:src/book.py")
    assert "file:src/book.py" not in graph.downstream("class:Book")
    graph.remove_node("class:Loan")
    assert all("class:Loan" not in (e[0], e[1]) for e in graph.edges)


def test_rebuild_from_example_design_gives_expected_links():
    g = TraceGraph()
    g.rebuild_from(factories.requirements(), factories.design())
    assert g.links_to("REQ-001", "covers") == ["UC-01"]
    assert g.links_to("UC-01", "realizes") == [
        "SC-01",
        "class:Loan",
        "class:LoanRepository",
        "class:LoanService",
    ]
    assert g.links_from("method:LoanService.borrow", "part_of") == ["class:LoanService"]
    assert g.links_from("SC-01", "uses") == [
        "method:LoanRepository.save",
        "method:LoanService.borrow",
    ]
    assert g.links_from("component:app", "deployed_as") == ["deploy:local"]
    assert g.links_from("REQ-001-AC1", "part_of") == ["REQ-001"]


def test_rebuild_keeps_code_links_of_existing_elements_and_drops_deleted_ones():
    g = TraceGraph()
    g.rebuild_from(factories.requirements(), factories.design())
    g.add_node("file:src/loan.py", "file")
    g.link("class:Loan", "file:src/loan.py", "implemented_in")

    g.rebuild_from(factories.requirements(), factories.design())
    assert g.links_from("class:Loan", "implemented_in") == ["file:src/loan.py"]

    design = factories.design()
    design.classes = [c for c in design.classes if c.name != "Loan"]
    g.rebuild_from(factories.requirements(), design)
    assert "class:Loan" not in g.nodes
    assert all(e[0] != "class:Loan" for e in g.edges)


def test_rename_class_keeps_links_and_renames_its_methods(graph):
    graph.rename_node("class:Loan", "class:Lending")
    assert graph.links_from("class:Lending", "realizes") == ["UC-02"]
    assert "method:Lending.create" in graph.nodes
    assert graph.links_from("method:Lending.create", "implemented_in") == ["file:src/loan.py"]


def test_save_and_load_round_trip(graph, tmp_path):
    graph.save(tmp_path / "trace.json")
    loaded = TraceGraph.load(tmp_path / "trace.json")
    assert loaded.nodes == graph.nodes and loaded.edges == graph.edges


# ---------------------------------------------------------------- workspace


def _workspace_with_code_link() -> Workspace:
    ws = Workspace.create("trace-demo")
    ws.write_requirements(factories.requirements(), author="environment")
    ws.write_design(factories.design(), author="environment")
    graph = ws.trace()
    graph.add_node("file:src/loan.py", "file")
    graph.link("class:Loan", "file:src/loan.py", "implemented_in")
    ws.save_trace(graph)
    return ws


def test_workspace_trace_follows_outside_edits():
    ws = _workspace_with_code_link()
    path = ws.root / "design/design.json"
    design = factories.design()
    design.use_cases[0].requirement_ids = ["REQ-001", "REQ-002"]
    path.write_text(design.model_dump_json(by_alias=True, exclude_none=True))  # edited by hand
    assert ws.trace().links_to("REQ-002", "covers") == ["UC-01"]


def test_workspace_rename_moves_code_links_along():
    ws = _workspace_with_code_link()
    ws.rename("class", "Loan", "Lending")
    graph = ws.trace()
    assert graph.links_from("class:Lending", "implemented_in") == ["file:src/loan.py"]
    assert "class:Loan" not in graph.nodes


def test_renames_recorded_on_a_proposal_move_code_links_when_accepted():
    ws = _workspace_with_code_link()
    renames = [Rename(kind="class", old="Loan", new="Lending")]
    renamed = ws.apply_agent_output(_renamed(ws.read_design(), "Loan", "Lending"), renames=renames)
    proposal = ws.start_proposal("rename Loan")
    (proposal.path / "design/design.json").write_text(
        renamed.model_dump_json(by_alias=True, exclude_none=True)
    )
    ws.record_renames(proposal.id, renames)
    ws.accept_proposal(proposal.id)
    assert ws.trace().links_from("class:Lending", "implemented_in") == ["file:src/loan.py"]


def _renamed(design, old, new):
    return rename_class(design, old, new)


def test_broken_design_file_keeps_the_last_graph():
    ws = _workspace_with_code_link()
    (ws.root / "design/design.json").write_text("{broken")
    graph = ws.trace()
    assert "class:Loan" in graph.nodes  # last good graph, no crash


# ---------------------------------------------------------------- found in the step 4 review


def test_rename_to_an_existing_class_is_refused_and_project_stays_readable():
    ws = _workspace_with_code_link()
    with pytest.raises(WorkspaceError, match="already exists"):
        ws.rename("class", "Loan", "LoanService")
    with pytest.raises(WorkspaceError, match="already exists"):
        ws.rename("method", "LoanService.borrow", "LoanService.borrow")
    with pytest.raises(WorkspaceError, match="no method"):
        ws.rename("method", "LoanService.nope", "LoanService.other")
    assert ws.read_design() == factories.design()  # unchanged and still readable


def test_rename_node_to_an_existing_node_is_refused(graph):
    with pytest.raises(TraceError, match="already exists"):
        graph.rename_node("class:Loan", "class:Book")


def test_test_of_a_deleted_requirement_is_reported():
    ws = _workspace_with_code_link()
    graph = ws.trace()
    graph.add_node("test:tests/test_x.py::test_x", "test")
    graph.link("REQ-003-AC1", "test:tests/test_x.py::test_x", "tested_by")
    ws.save_trace(graph)

    doc = ws.read_requirements()
    doc.requirements = doc.requirements[:2]  # REQ-003 deleted
    ws.write_requirements(doc, author="developer")
    found = {(f.kind, f.element) for f in ws.trace().coverage()}
    assert ("test_without_link", "test:tests/test_x.py::test_x") in found


# ---------------------------------------------------------------- found in the step 4 check


def test_design_change_to_a_class_re_runs_the_tests_of_its_use_case(graph):
    assert graph.impact(["class:Loan"])["tests"] == ["test:tests/test_uc02.py::test_borrow"]


def test_hand_edited_code_file_re_runs_the_tests_of_what_it_implements(graph):
    assert graph.impact(["file:src/loan.py"]) == {"tests": ["test:tests/test_uc02.py::test_borrow"]}
    assert graph.impact(["file:src/book.py"]) == {"tests": ["test:tests/test_uc01.py::test_list"]}


def test_changed_scenario_re_runs_the_tests_of_its_use_case(graph):
    assert "test:tests/test_uc02.py::test_borrow" in graph.impact(["SC-02"])["tests"]


def test_unknown_node_kind_or_link_type_is_refused(graph):
    with pytest.raises(TraceError, match="unknown node kind 'Klasse'"):
        graph.add_node("x", "Klasse")
    with pytest.raises(TraceError, match="unknown link type 'calls'"):
        graph.link("class:Book", "class:Loan", "calls")
