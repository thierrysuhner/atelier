"""Step 16: drift detection (no AI) and the two ways to fix it (fake model).

All tests start from a copy of the example project that went through every phase:
requirements, design, code, tests, and deployment approved, now in maintenance.
"""

import asyncio
import json
import shutil

import pytest

from app.agents import architect, developer
from app.agents import reviewer as reviewer_agent
from app.agents.devops import write_run_script
from app.core import drift
from app.core.deploy_check import COMPOSE_FILE, save_smoke
from app.core.phases import PhaseController
from app.core.structure_check import accept_differences, check_folder
from app.core.workspace import Workspace
from tests.test_architect import _remember_prompts, prompts, result  # noqa: F401 (fixture)
from tests.test_deploy_check import DEPLOY
from tests.test_developer import calls, needs_npx
from tests.test_devops import GOOD, deployment_project
from tests.test_llm import managed
from tests.test_llm_openrouter import ScriptedProvider, answer
from tests.test_requirements_agent import MODEL
from tests.test_reviewer import review_answer


def maintenance_project(name="library") -> Workspace:
    """The example with everything approved, in the maintenance phase."""
    ws = deployment_project(name)
    for path in DEPLOY.rglob("*"):
        if path.is_file():
            target = ws.root / path.relative_to(DEPLOY)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(path, target)
    write_run_script(ws.root, ws.name)
    ws._commit_all("Deployment", author="environment")
    fresh = Workspace(ws.root)
    save_smoke(fresh, GOOD)
    controller = PhaseController(fresh)
    controller.approve("deployment")
    controller.start("maintenance")
    return Workspace(ws.root)


@pytest.fixture
def ws(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    return maintenance_project()


def edit(ws: Workspace, path: str, old: str, new: str) -> None:
    """An edit in another editor: not committed, not through the environment."""
    target = ws.root / path
    text = target.read_text(encoding="utf-8")
    assert old in text, old
    target.write_text(text.replace(old, new, 1), encoding="utf-8")


COUNT_BOOKS = """
    def count_books(self) -> int:
        return len(self.repository.find_books(""))
"""


def add_method(ws: Workspace) -> None:
    edit(ws, "src/catalog.py", "    def search(", COUNT_BOOKS.lstrip("\n") + "\n    def search(")


def remove_count_call(ws: Workspace) -> None:
    edit(
        ws,
        "src/loan_service.py",
        "        if self.repository.count_open_loans(member_id) >= self.max_open_loans:\n"
        '            raise LoanLimitReached("Loan limit reached")\n',
        "",
    )


def messages(report) -> list[str]:
    return [item.message for item in report.items]


# ---------------------------------------------------------------- detection


def test_a_project_where_everything_matches_has_no_drift(ws):
    report = drift.detect(ws)
    assert report.active and not report.drift
    assert report.hand_edits == {}


def test_nothing_is_reported_before_the_code_was_approved(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    from tests.test_test_engineer import project

    ws = project("early", phase="code")
    edit(ws, "src/catalog.py", "def search(self", "def find(self")
    report = drift.detect(Workspace(ws.root))
    assert not report.active and not report.drift  # the Code tab shows it as work in progress


def test_a_method_added_by_hand_is_an_extra_method_in_a_hand_edited_file(ws):
    add_method(ws)
    report = drift.detect(Workspace(ws.root))
    assert messages(report) == ["Method Catalog.count_books is in the code but not the design."]
    item = report.items[0]
    assert item.kind == "method_extra" and item.directions == ("design", "code")
    assert item.classes == ("Catalog",)
    assert report.hand_edits == {"code": ["src/catalog.py"]}


def test_each_difference_is_linked_to_its_diagrams_trace_and_tests(ws):
    add_method(ws)
    item = drift.detect(Workspace(ws.root)).items[0]
    assert item.diagrams == ("class diagram",)
    assert {"UC-01", "UC-05", "REQ-001", "REQ-005"} <= set(item.trace)
    assert item.tests and all(t.startswith("tests/test_library.py::") for t in item.tests)


def test_a_class_deleted_by_hand_is_a_missing_class(ws):
    (ws.root / "src" / "member.py").unlink()
    report = drift.detect(Workspace(ws.root))
    assert "Class Member is in the design but not the code." in messages(report)
    assert report.hand_edits == {"code": ["src/member.py"]}
    item = next(i for i in report.items if i.kind == "class_missing")
    # Its tests verify criteria (REQ-002-AC1), not the requirement: they count too.
    assert "tests/test_library.py::test_uc02_register_member" in item.tests


def test_a_scenario_call_removed_by_hand_is_a_missing_call(ws):
    remove_count_call(ws)
    report = drift.detect(Workspace(ws.root))
    expected = "SC-01: LoanService.borrow never calls LibraryRepository.count_open_loans."
    assert expected in messages(report)
    item = next(i for i in report.items if i.message == expected)
    assert item.kind == "call_missing" and item.element == "SC-01"
    assert item.diagrams == ("sequence diagram SC-01",)
    assert item.classes == ("LoanService", "LibraryRepository")
    assert "UC-03" in item.trace


def test_a_changed_parameter_lists_the_sequence_diagrams_that_call_it(ws):
    edit(ws, "src/loan_service.py", "def borrow(self, member_id: int, book_id: int)",
         "def borrow(self, member: int, book_id: int)")  # fmt: skip
    edit(ws, "src/loan_service.py", "find_member(member_id)", "find_member(member)")
    edit(ws, "src/loan_service.py", "count_open_loans(member_id)", "count_open_loans(member)")
    edit(
        ws,
        "src/loan_service.py",
        "Loan(0, book_id, member_id, due)",
        "Loan(0, book_id, member, due)",
    )
    item = next(i for i in drift.detect(Workspace(ws.root)).items if i.kind == "parameters_differ")
    assert item.diagrams == ("class diagram", "sequence diagram SC-01")


def test_a_missing_trace_tag_can_only_be_fixed_in_the_code(ws):
    edit(
        ws,
        "src/catalog.py",
        '        """Implements: UC-05, REQ-005-AC1, REQ-005-AC2, REQ-006-AC1"""\n',
        "",
    )
    report = drift.detect(Workspace(ws.root))
    assert [i.kind for i in report.items] == ["tag_missing"]
    assert report.items[0].directions == ("code",)


@pytest.mark.parametrize(
    "old, new",
    [("class Catalog:", "class Catalog"),  # the class disappears for the parser
     ("    def add_book(self", "  def add_book(self")],  # only Python sees this error
)  # fmt: skip
def test_while_a_file_has_a_syntax_error_only_that_can_be_fixed(ws, old, new):
    """Found in the step 16 check: "Update design" would have deleted the class."""
    edit(ws, "src/catalog.py", old, new)
    report = drift.detect(Workspace(ws.root))
    syntax = [i for i in report.items if i.kind == "syntax"]
    assert len(syntax) == 1 and syntax[0].directions == ("code",)
    others = [i for i in report.items if i.kind != "syntax"]
    assert others and all(i.directions == () for i in others)
    assert "syntax error" in report.note


def test_differences_accepted_in_the_code_tab_are_not_drift(ws):
    add_method(ws)
    accept_differences(ws, check_folder(ws.root, ws.read_design()), "Helper for the demo")
    report = drift.detect(Workspace(ws.root))
    assert not report.drift
    assert report.accepted == ["Method Catalog.count_books is in the code but not the design."]


def test_a_hand_edit_counts_until_the_code_is_approved_again(ws):
    edit(ws, "src/catalog.py", "return self.repository.find_books(query)",
         "return list(self.repository.find_books(query))")  # fmt: skip
    fresh = Workspace(ws.root)
    report = drift.detect(fresh)
    assert not report.drift  # the structure still matches
    assert report.hand_edits == {"code": ["src/catalog.py"]}
    PhaseController(fresh).approve("code")
    assert drift.detect(Workspace(ws.root)).hand_edits == {}


def test_a_renamed_compose_service_can_be_fixed_on_either_side(ws):
    edit(ws, COMPOSE_FILE, "  app-server:", "  server:")
    report = drift.detect(Workspace(ws.root))
    deployment = [i for i in report.items if i.source == "deployment"]
    assert {i.kind for i in deployment} == {"service_missing", "service_extra"}
    assert all(i.directions == ("deployment", "design") for i in deployment)
    missing = next(i for i in deployment if i.kind == "service_missing")
    assert missing.diagrams == ("deployment diagram",)
    assert report.hand_edits == {"deployment": [COMPOSE_FILE]}


def test_a_deployment_problem_the_design_cannot_explain_is_fixed_in_the_deployment(ws):
    edit(ws, COMPOSE_FILE, '"127.0.0.1:', '"')
    items = [i for i in drift.detect(Workspace(ws.root)).items if i.kind == "port_public"]
    assert items and items[0].directions == ("deployment",)


def test_item_keys_are_stable_and_distinct(ws):
    add_method(ws)
    remove_count_call(ws)
    first = [i.key for i in drift.detect(Workspace(ws.root)).items]
    again = [i.key for i in drift.detect(Workspace(ws.root)).items]
    assert first == again and len(set(first)) == len(first) == 2


def test_still_differs_checks_a_proposed_design_against_the_code(ws):
    add_method(ws)
    item = drift.detect(Workspace(ws.root)).items[0].to_dict()
    design = ws.read_design()
    assert drift.still_differs(ws, design, [item]) == [item["message"]]
    catalog = next(c for c in design.classes if c.name == "Catalog")
    catalog.methods.append(
        catalog.methods[0].model_copy(update={"name": "count_books", "params": []})
    )
    assert drift.still_differs(ws, design, [item]) == []


# ---------------------------------------------------------------- update design from code


def method_item(name="Catalog.count_books"):
    return {"source": "structure", "kind": "method_extra", "element": f"method:{name}",
            "message": f"Method {name} is in the code but not the design.",
            "classes": [name.split(".")[0]]}  # fmt: skip


def test_an_update_from_code_may_change_only_what_the_differences_concern(ws):
    before = ws.read_design()
    after = before.model_copy(deep=True)
    catalog = next(c for c in after.classes if c.name == "Catalog")
    catalog.methods.append(catalog.methods[0].model_copy(update={"name": "count_books"}))
    assert drift.unrelated_changes(before, after, [method_item()]) == []
    # Seen in a real run: descriptions and contracts written for other elements.
    after.use_cases[1].description = "Written although nobody asked."
    controller = next(c for c in after.classes if c.name == "LibraryController")
    controller.methods[0].description = "Also new."
    catalog.methods[0].description = "Another method of the same class."
    found = drift.unrelated_changes(before, after, [method_item()])
    assert found == [
        f"use case {after.use_cases[1].id} changed: description",
        f"method LibraryController.{controller.methods[0].name} changed: description changed",
        f"method Catalog.{catalog.methods[0].name} changed: description changed",
    ]


def test_removing_a_class_may_take_its_relations_types_and_messages_along(ws):
    before = ws.read_design()
    after = before.model_copy(deep=True)
    after.classes = [c for c in after.classes if c.name != "Member"]
    for cls in after.classes:
        cls.relations = [r for r in cls.relations if r.target != "Member"]
    for scenario in after.scenarios:
        scenario.messages = [m for m in scenario.messages if "Member" not in (m.from_, m.to)]
    item = {"source": "structure", "kind": "class_missing", "element": "class:Member",
            "message": "Class Member is in the design but not the code.",
            "classes": ["Member"]}  # fmt: skip
    assert drift.unrelated_changes(before, after, [item]) == []


def test_a_scenario_difference_may_change_that_scenario_and_its_classes(ws):
    before = ws.read_design()
    after = before.model_copy(deep=True)
    sc1 = next(s for s in after.scenarios if s.id == "SC-01")
    sc1.messages = [m for m in sc1.messages if m.call != "count_open_loans"]
    item = {"source": "structure", "kind": "call_missing", "element": "SC-01",
            "message": "SC-01: LoanService.borrow never calls LibraryRepository.count_open_loans.",
            "classes": ["LoanService", "LibraryRepository"]}  # fmt: skip
    assert drift.unrelated_changes(before, after, [item]) == []
    after.deployment_nodes[0].name = "server"
    assert drift.unrelated_changes(before, after, [item])  # a deployment node wasn't asked for


def test_a_scenario_difference_may_change_only_the_methods_it_names(ws):
    """Found in the step 16 check: with both classes in scope, the model rewrote every
    description of LibraryRepository."""
    remove_count_call(ws)
    item = next(i for i in drift.detect(Workspace(ws.root)).items if i.kind == "call_missing")
    assert item.methods == ("LoanService.borrow", "LibraryRepository.count_open_loans")
    before = ws.read_design()
    after = before.model_copy(deep=True)
    sc1 = next(s for s in after.scenarios if s.id == "SC-01")
    sc1.messages = [m for m in sc1.messages if m.call != "count_open_loans"]
    service = next(c for c in after.classes if c.name == "LoanService")
    next(m for m in service.methods if m.name == "borrow").description = "No limit check."
    repo = next(c for c in after.classes if c.name == "LibraryRepository")
    repo.methods[0].description = "Rewritten although nobody asked."
    found = drift.unrelated_changes(before, after, [item.to_dict()])
    assert found == [
        f"method LibraryRepository.{repo.methods[0].name} changed: description changed"
    ]
    kept = drift.keep_in_scope(before, after, [item.to_dict()])
    assert drift.unrelated_changes(before, kept, [item.to_dict()]) == []
    assert next(c for c in kept.classes if c.name == "LibraryRepository") == next(
        c for c in before.classes if c.name == "LibraryRepository"
    )
    # The activity of the same use case shows the same flow, so it may follow.
    flow = next(a for a in after.activities if a.use_case_id == sc1.use_case_id)
    flow.steps = [step for step in flow.steps if isinstance(step, str)]
    other = next(a for a in after.activities if a.use_case_id != sc1.use_case_id)
    other.name = "Renamed although nobody asked"
    assert drift.unrelated_changes(before, after, [item.to_dict()]) == [
        f"method LibraryRepository.{repo.methods[0].name} changed: description changed",
        f"activity {other.id} changed: name",
    ]
    kept = drift.keep_in_scope(before, after, [item.to_dict()])
    assert next(a for a in kept.activities if a.id == flow.id) == flow
    assert next(a for a in kept.activities if a.id == other.id).name != other.name


def test_extra_changes_are_put_back_and_the_developer_is_told(ws, tmp_path):
    add_method(ws)
    items = [i.to_dict() for i in drift.detect(Workspace(ws.root)).items]
    too_much = from_code_draft(ws)
    too_much["design"]["use_cases"][0]["description"] = "Nobody asked for this."
    reply, fake = run_architect(
        ws, [result("Added count_books.", draft=too_much)], tmp_path,
        from_code=items, with_review=False,
    )  # fmt: skip
    assert len(prompts(fake)) == 1
    assert "I left out 1 change(s) the differences didn't ask for" in reply.text
    proposal = Workspace(ws.root).list_proposals()[0]
    proposed = Workspace(ws.root).proposal_result(proposal.id, "design/design.json")
    assert proposed.use_cases[0] == ws.read_design().use_cases[0]
    assert any(m.name == "count_books" for c in proposed.classes for m in c.methods)


def test_keep_in_scope_puts_back_what_a_real_run_added(ws):
    """The changes the model made in a real run, on every try."""
    before = ws.read_design()
    after = before.model_copy(deep=True)
    catalog = next(c for c in after.classes if c.name == "Catalog")
    catalog.methods.append(catalog.methods[0].model_copy(update={"name": "count_books"}))
    for use_case in after.use_cases:
        use_case.description = "Written although nobody asked."
    for cls in after.classes:
        if cls.name != "Catalog":
            for method in cls.methods:
                method.description = (method.description or "") + " More."
    kept = drift.keep_in_scope(before, after, [method_item()])
    assert drift.unrelated_changes(before, kept, [method_item()]) == []
    assert any(m.name == "count_books" for c in kept.classes for m in c.methods)
    assert kept.use_cases == before.use_cases


def test_a_decision_about_other_elements_is_put_back(ws, tmp_path):
    add_method(ws)
    items = [i.to_dict() for i in drift.detect(Workspace(ws.root)).items]
    changed = from_code_draft(ws)
    other = next(d for d in changed["decisions"] if "class:Catalog" not in d["affected"])
    other["alternatives"] = ["Rewritten although nobody asked."]
    reply, _ = run_architect(
        ws, [result("Added count_books.", draft=changed)], tmp_path,
        from_code=items, with_review=False,
    )  # fmt: skip
    assert f"decision {other['id']} changed" in reply.text
    proposal = Workspace(ws.root).list_proposals()[0]
    proposed = Workspace(ws.root).proposal_result(proposal.id, "design/decisions.yaml")
    assert proposed.decisions == ws.read_decisions().decisions


def test_a_decision_about_other_elements_is_not_deleted(ws, tmp_path):
    add_method(ws)
    items = [i.to_dict() for i in drift.detect(Workspace(ws.root)).items]
    changed = from_code_draft(ws)
    other = next(d for d in changed["decisions"] if "class:Catalog" not in d["affected"])
    changed["decisions"].remove(other)
    changed["deletions"] = [other["id"]]
    reply, _ = run_architect(
        ws, [result("Added count_books.", draft=changed)], tmp_path,
        from_code=items, with_review=False,
    )  # fmt: skip
    assert f"decision {other['id']} deleted" in reply.text
    proposal = Workspace(ws.root).list_proposals()[0]
    proposed = Workspace(ws.root).proposal_result(proposal.id, "design/decisions.yaml")
    assert other["id"] in [d.id for d in proposed.decisions]


def test_a_linked_compose_file_is_never_sent_to_the_model(ws):
    (ws.root / ".env").write_text("OPENROUTER_API_KEY=secret-value\n")
    compose = ws.root / COMPOSE_FILE
    compose.unlink()
    compose.symlink_to(ws.root / ".env")
    item = {"source": "deployment", "kind": "service_missing", "element": "deploy:app server",
            "message": "x", "classes": []}  # fmt: skip
    assert "secret-value" not in architect._from_code_part(ws, ws.read_design(), [item])


def test_fixing_a_finding_may_touch_its_elements(ws):
    add_method(ws)
    items = [i.to_dict() for i in drift.detect(Workspace(ws.root)).items]
    current = ws.read_design()
    proposed = current.model_copy(deep=True)
    repo = next(c for c in proposed.classes if c.name == "LibraryRepository")
    repo.methods[0].description = "Says what an empty search returns."
    element = f"method:LibraryRepository.{repo.methods[0].name}"
    scope = [*items, *architect._finding_scope([{"elements": [element]}])]
    assert drift.unrelated_changes(current, proposed, items)  # not without the finding
    assert drift.unrelated_changes(current, proposed, scope) == []


def test_what_cannot_be_put_back_is_sent_back(ws, tmp_path):
    add_method(ws)
    items = [i.to_dict() for i in drift.detect(Workspace(ws.root)).items]
    current = ws.read_design()
    proposed = current.model_copy(deep=True)
    proposed.use_cases[0].description = "Not asked for."
    problems = architect._from_code_problems(ws, current, proposed, items)
    assert architect.STILL_DIFFERS + items[0]["message"] in problems
    assert any(p.startswith(architect.NOT_ASKED + "use case UC-01") for p in problems)


def run_architect(ws, answers, tmp_path, **kwargs):
    fake = ScriptedProvider({MODEL: [answer(a) if isinstance(a, str) else a for a in answers]})
    reply = asyncio.run(
        architect.run_architect(
            ws, lambda text: None, provider=managed(fake, tmp_path), use_mcp=False, **kwargs
        )
    )
    return reply, fake


def from_code_draft(ws, add=True) -> dict:
    design = ws.read_design().model_dump(by_alias=True, mode="json", exclude_none=True)
    if add:
        catalog = next(c for c in design["classes"] if c["name"] == "Catalog")
        catalog["methods"].append({
            "name": "count_books", "params": [], "returns": "int",
            "description": "How many books the catalogue has.",
            "contract": {"pre": [], "post": ["returns the number of books"], "errors": [],
                         "acceptance_criteria": []},
        })  # fmt: skip
    decisions = [d.model_dump(mode="json") for d in ws.read_decisions().decisions]
    return {"design": design, "decisions": decisions, "renames": [], "deletions": []}


def test_update_design_from_code_works_after_the_design_phase(ws, tmp_path):
    add_method(ws)
    items = [i.to_dict() for i in drift.detect(Workspace(ws.root)).items]
    reply, fake = run_architect(
        ws, [result("Added count_books.", draft=from_code_draft(ws))], tmp_path,
        from_code=items, with_review=False,
    )  # fmt: skip
    proposal = Workspace(ws.root).list_proposals()[0]
    assert proposal.label.startswith("Design from code:")
    assert "Proposed" in reply.text or "proposed" in reply.text
    prompt = prompts(fake)[0]
    assert architect.FROM_CODE_TASK in prompt
    assert "Method Catalog.count_books is in the code but not the design." in prompt
    assert "--- src/catalog.py" in prompt and "def count_books" in prompt
    # R4: only the code concerned, nothing else.
    assert "--- src/loan_service.py" not in prompt and "class LoanService" not in prompt
    Workspace(ws.root).accept_proposal(proposal.id)
    fresh = Workspace(ws.root)
    assert any(m.name == "count_books" for c in fresh.read_design().classes for m in c.methods)
    assert "Method Catalog.count_books" not in " ".join(messages(drift.detect(fresh)))


def test_a_design_that_still_differs_from_the_code_is_sent_back(ws, tmp_path):
    add_method(ws)
    items = [i.to_dict() for i in drift.detect(Workspace(ws.root)).items]
    reply, fake = run_architect(
        ws,
        [result("Done.", draft=from_code_draft(ws, add=False)),
         result("Added count_books.", draft=from_code_draft(ws))],
        tmp_path, from_code=items, with_review=False,
    )  # fmt: skip
    assert len(prompts(fake)) == 2
    assert architect.STILL_DIFFERS + items[0]["message"] in prompts(fake)[1]
    assert len(Workspace(ws.root).list_proposals()) == 1


def test_a_difference_left_after_every_try_is_shown_not_hidden(ws, tmp_path):
    add_method(ws)
    items = [i.to_dict() for i in drift.detect(Workspace(ws.root)).items]
    unchanged = from_code_draft(ws, add=False)
    reply, _ = run_architect(
        ws, [result("Done.", draft=unchanged)] * 3, tmp_path, from_code=items, with_review=False
    )
    assert "still differs from the code" in reply.text and items[0]["message"] in reply.text
    assert "can't be approved" not in reply.text  # that's for design check problems


def test_an_answer_without_a_design_is_sent_back(ws, tmp_path):
    """Seen in the step 16 check: it described the update but returned no design."""
    add_method(ws)
    items = [i.to_dict() for i in drift.detect(Workspace(ws.root)).items]
    reply, fake = run_architect(
        ws,
        [result("Updating Catalog to what the code has."),
         result("Added count_books.", draft=from_code_draft(ws))],
        tmp_path, from_code=items, with_review=False,
    )  # fmt: skip
    assert len(prompts(fake)) == 2 and "return the complete design" in prompts(fake)[1]
    assert Workspace(ws.root).list_proposals()


def test_update_from_code_without_code_is_refused(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    from app.tools.example import create

    ws = create("lib")  # design phase
    reply, fake = run_architect(
        ws, [], tmp_path, from_code=[{"message": "x", "source": "structure"}]
    )
    assert "no code yet" in reply.text and fake.models == {}


def test_the_reviewer_reports_a_method_from_the_code_that_no_use_case_uses(ws, tmp_path):
    add_method(ws)
    items = [i.to_dict() for i in drift.detect(Workspace(ws.root)).items]
    reviewer_tool = calls(("check_design", {}))
    reply, _ = run_architect(
        ws,
        [result("Added count_books; no use case uses it.", draft=from_code_draft(ws)),
         reviewer_tool, review_answer()],
        tmp_path, from_code=items, with_review=True,
    )  # fmt: skip
    proposal = Workspace(ws.root).list_proposals()[0]
    review = reviewer_agent.proposal_review(ws, proposal.id)
    assert review["from_code"] == items  # Fix redoes it in this mode
    finding = review["findings"][0]
    assert finding["elements"] == ["method:Catalog.count_books"]
    assert finding["severity"] == "medium" and "no use case uses it" in finding["explanation"]


def test_a_high_finding_goes_to_the_developer_not_back_to_the_architect(ws, tmp_path):
    remove_count_call(ws)
    items = [i.to_dict() for i in drift.detect(Workspace(ws.root)).items]
    proposed = from_code_draft(ws, add=False)
    sc1 = next(s for s in proposed["design"]["scenarios"] if s["id"] == "SC-01")
    sc1["messages"] = [m for m in sc1["messages"] if m["call"] != "count_open_loans"]
    high = {"id": "F-1", "type": "uncovered_requirement", "severity": "high",
            "elements": ["REQ-003-AC3"], "explanation": "The loan limit is no longer met.",
            "suggested_fix": "Check the limit again."}  # fmt: skip
    reply, fake = run_architect(
        ws,
        [result("Removed the call from SC-01.", draft=proposed),
         calls(("check_design", {})), review_answer(high)],
        tmp_path, from_code=items, with_review=True,
    )  # fmt: skip
    assert len(prompts(fake)) == 3  # no second Architect round
    review = reviewer_agent.proposal_review(ws, Workspace(ws.root).list_proposals()[0].id)
    assert review["findings"][0]["severity"] == "high" and review["rounds"] == 0


def test_a_method_from_the_code_that_a_scenario_calls_is_not_reported(ws):
    before = ws.read_design()
    after = before.model_copy(deep=True)
    catalog = next(c for c in after.classes if c.name == "Catalog")
    catalog.methods.append(catalog.methods[0].model_copy(update={"name": "count_books"}))
    assert reviewer_agent.unlinked_additions(before, after) == []  # its contract names criteria
    catalog.methods[-1] = catalog.methods[-1].model_copy(update={"contract": None})
    assert [f.elements for f in reviewer_agent.unlinked_additions(before, after)] == [
        ["method:Catalog.count_books"]
    ]
    after.scenarios[0].messages[0] = (
        after.scenarios[0].messages[0].model_copy(update={"to": "Catalog", "call": "count_books"})
    )
    assert reviewer_agent.unlinked_additions(before, after) == []


# ---------------------------------------------------------------- change code to match design


@needs_npx
def test_change_code_fixes_only_the_chosen_difference(ws, tmp_path):
    add_method(ws)
    remove_count_call(ws)
    report = drift.detect(Workspace(ws.root))
    chosen = next(i for i in report.items if i.kind == "method_extra")
    other = next(i for i in report.items if i.kind == "call_missing")
    catalog = (ws.root / "src" / "catalog.py").read_text(encoding="utf-8")
    fixed = catalog.replace(COUNT_BOOKS.lstrip("\n") + "\n", "")
    fake = ScriptedProvider({MODEL: [
        calls(("write_file", {"path": "/project/src/catalog.py", "content": fixed})),
        answer("I removed count_books."),
    ]})  # fmt: skip
    reply = asyncio.run(
        developer.run_developer(
            Workspace(ws.root),
            lambda t: None,
            developer_message="Change the code to match the design.",
            fix_only=[chosen.message],
            provider=managed(fake, tmp_path),
        )
    )
    assert "adds no new differences" in reply.text  # the other one is known, not "left"
    prompt = fake.models[MODEL].prompts[0]
    assert "KNOWN DIFFERENCES" in prompt and other.message in prompt
    assert chosen.message not in prompt.split("KNOWN DIFFERENCES", 1)[1].split("CHANGE REQUEST")[0]
    proposal = Workspace(ws.root).list_proposals()[0]
    Workspace(ws.root).accept_proposal(proposal.id)
    assert messages(drift.detect(Workspace(ws.root))) == [other.message]


def test_the_drift_report_survives_a_broken_design_file(ws):
    (ws.root / "design" / "design.json").write_text("{", encoding="utf-8")
    from app.services.drift import drift_report

    report = drift_report(Workspace(ws.root))
    assert not report.active and "can't be checked" in report.note


def test_to_dict_is_plain_data(ws):
    add_method(ws)
    data = drift.detect(Workspace(ws.root)).items[0].to_dict()
    assert json.loads(json.dumps(data)) == data


def test_a_design_from_code_without_a_message_still_has_a_title(ws, tmp_path):
    """Checked in the review of the larger showcase: an empty answer must not give the
    proposal the title "Design from code: " (the request text names the drift)."""
    add_method(ws)
    items = [i.to_dict() for i in drift.detect(Workspace(ws.root)).items]
    run_architect(ws, [result("", draft=from_code_draft(ws))], tmp_path,
                  from_code=items, with_review=False)  # fmt: skip
    (proposal,) = Workspace(ws.root).list_proposals()
    assert proposal.label.startswith("Design from code: Update the design so it matches")


def test_an_empty_proposal_doesnt_block_the_fixes(ws):
    """Found in the 2026-12-11 night check: an empty proposal a stopped job left (no tab
    shows it) blocked every direction with "A proposed change is waiting"."""
    from app.services import drift as drift_service

    ws.start_proposal("Tests: The test run never ends")
    assert drift_service.waiting_proposals(ws) == []
    reasons, notes = drift_service.blocked_reasons(ws)
    assert not any("is waiting" in str(r) for r in reasons.values()) and not notes
    real = ws.start_proposal("Code: a real change")
    (real.path / "src" / "extra.py").write_text("x = 1\n")
    assert drift_service.waiting_proposals(ws) == [("Code: a real change", "code")]
