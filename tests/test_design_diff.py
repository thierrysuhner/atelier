"""Step 9: discussing the design: the model diff, explain mode ("why?"), alternatives."""

import json

import pytest

from app.agents import architect
from app.core.design_diff import Change, change_marks, changed_diagrams, decisions_diff, design_diff
from app.core.diagrams import MARK_FILL, MARK_PART, MARK_TEXT
from app.core.ids import Rename, apply_renames
from app.core.llm import LLMError
from app.core.schemas import Message, Param
from app.tools.example import create, example_decisions, example_design
from tests.test_architect import _remember_prompts, placeholder_design, prompts, result, run  # noqa: F401 (fixture)
from tests.test_llm import managed
from tests.test_llm_openrouter import ScriptedProvider, answer
from tests.test_requirements_agent import MODEL

# ---------------------------------------------------------------- the model diff


def texts(changes) -> list[str]:
    return [c.text() for c in changes]


def test_diff_lists_added_removed_and_changed_elements():
    old, new = example_design(), example_design()
    new.classes = [c for c in new.classes if c.name != "Loan"]  # removed class
    loans = next(c for c in new.classes if c.name == "LoanService")
    loans.methods[0].params.append(Param(name="days", type="int"))  # changed method
    loans.methods.append(loans.methods[1].model_copy(update={"name": "extend"}))  # added
    catalog = next(c for c in new.classes if c.name == "Catalog")
    catalog.methods = catalog.methods[:1]  # removed method
    new.scenarios[0].messages.append(Message(**{"from": "LoanService", "to": "Book", "call": "x"}))
    new.scenarios[1].messages.pop()  # removed message
    new.use_cases[0].name = "Add a book"
    found = texts(design_diff(old, new))
    assert "class Loan removed" in found
    assert (
        "method LoanService.borrow changed: borrow(member_id: int, book_id: int): Loan → "
        "borrow(member_id: int, book_id: int, days: int): Loan"
    ) in found
    assert "method LoanService.extend added: extend(loan_id: int): float" in found
    assert "method Catalog.search removed" in found
    assert "message SC-01 added: LoanService → Book.x" in found
    assert "message SC-02 removed: LoanService → LibraryRepository.save_book" in found
    assert "use case UC-01 changed: name" in found


def test_diff_of_identical_designs_is_empty_and_a_first_design_is_one_line():
    assert design_diff(example_design(), example_design()) == []
    assert texts(design_diff(None, example_design())) == ["design  added: first design"]


def test_a_declared_rename_is_one_change_not_two():
    old = example_design()
    renames = [Rename(kind="class", old="Catalog", new="BookCatalog")]
    new = apply_renames(old, renames)
    assert texts(design_diff(old, new, renames)) == ["class Catalog renamed: → BookCatalog"]
    without = texts(design_diff(old, new))
    assert "class Catalog removed" in without and "class BookCatalog added: in library" in without


def test_relations_components_nodes_and_tech_stack():
    old, new = example_design(), example_design()
    new.tech_stack.database = "postgresql"
    new.classes[1].relations = []
    new.components[0].requires = []
    new.deployment_nodes[0].runs = ["web"]
    found = texts(design_diff(old, new))
    assert "tech stack  changed: database: sqlite → postgresql" in found
    assert "relation Catalog → LibraryRepository removed: association" in found
    assert "component web changed: requires" in found
    assert "deployment node app server changed: runs web, library, storage → web" in found


def test_decisions_diff_and_changed_diagrams():
    old_log, new_log = example_decisions(), example_decisions()
    new_log.decisions[1].choice = "Loan fields on Book"
    new_log.decisions.pop()
    assert texts(decisions_diff(old_log, new_log)) == [
        "decision D-003 (One repository for all data) removed",
        "decision D-002 (Separate Loan class) changed: choice",
    ]
    old, new = example_design(), example_design()
    new.scenarios[0].messages.pop()
    pairs = changed_diagrams(old, new)
    assert [(a.key, b.key) for a, b in pairs] == [("sequence_SC-01", "sequence_SC-01")]
    assert changed_diagrams(old, example_design()) == []


def test_what_a_change_did_is_marked_on_each_side():
    """Step 60, asked for while using it: in the diagrams before and after a change, the
    changed elements were hard to find. What it removes or changes is colored before, what
    it adds or changes after; what no diagram draws (a description) isn't."""
    old, new = example_design(), example_design()
    loans = next(c for c in new.classes if c.name == "LoanService")
    catalog = next(c for c in new.classes if c.name == "Catalog")
    returned = loans.methods.pop()
    loans.attributes[1].type = "str"
    catalog.methods.append(catalog.methods[0].model_copy(update={"name": "count"}))
    catalog.relations.append(catalog.relations[0].model_copy(update={"target": "Loan"}))
    message = new.scenarios[0].messages[0]
    new.scenarios[0].messages.append(message.model_copy(update={"call": "renew"}))
    new.use_cases[0].description = "Said differently."
    changes = design_diff(old, new)

    before, after = change_marks(changes, "before"), change_marks(changes, "after")
    assert before == {
        f"method:LoanService.{returned.name}": "removed",
        "attribute:LoanService.loan_days": "changed",
    }
    assert after == {
        "attribute:LoanService.loan_days": "changed",
        "method:Catalog.count": "added",
        "relation:Catalog → Loan": "added",
        f"message:SC-01:{message.from_} → {message.to}.renew": "added",
    }
    assert "UC-01" not in after  # only its description changed

    plain = changed_diagrams(old, new)
    marked = changed_diagrams(old, new, changes=changes)
    assert [(a.key, b.key) for a, b in marked] == [(a.key, b.key) for a, b in plain]
    by_key = {b.key: (a, b) for a, b in marked}
    class_before, class_after = by_key["class"]
    assert MARK_TEXT["removed"] in class_before.puml and MARK_TEXT["added"] not in class_before.puml
    assert MARK_TEXT["added"] in class_after.puml and MARK_PART in class_after.puml
    assert MARK_TEXT["removed"] not in class_after.puml
    assert f"-[{MARK_TEXT['added']},bold]>" in by_key["sequence_SC-01"][1].puml


def test_a_rename_is_marked_under_both_names_and_a_new_element_filled():
    changes = [
        Change("class", "Loan", "renamed", "→ Lending"),
        Change("method", "Catalog.search", "renamed", "→ Catalog.find"),
        Change("class", "Fine", "added", "in library"),
        Change("component", "mail", "removed"),
        Change("deployment node", "db server", "added"),
    ]
    assert change_marks(changes, "before") == {
        "class:Loan": "changed",
        "method:Catalog.search": "changed",
        "component:mail": "removed",
    }
    assert change_marks(changes, "after") == {
        "class:Lending": "changed",
        "method:Catalog.find": "changed",
        "class:Fine": "added",
        "deploy:db server": "added",
    }
    assert MARK_FILL["added"] != MARK_FILL["removed"]


def test_what_a_renamed_class_lost_is_marked_under_its_old_name_before():
    """Review of PR #20: the diff names a change inside a renamed class by its new name
    ("method Lending.return_book removed"); the diagram before draws the old one, so nothing
    in the class was red before."""
    old = example_design()
    renames = [
        Rename(kind="class", old="LoanService", new="Lending"),
        Rename(kind="method", old="LibraryRepository.find_book", new="LibraryRepository.get_book"),
    ]
    new = apply_renames(old, renames)
    lending = next(c for c in new.classes if c.name == "Lending")
    gone = lending.methods.pop()
    relation = lending.relations.pop()
    sc01 = new.scenarios[0]
    message = next(m for m in sc01.messages if m.call == "get_book")
    sc01.messages.remove(message)  # Lending → LibraryRepository.get_book
    changes = design_diff(old, new, renames)

    before = change_marks(changes, "before")
    assert before[f"method:LoanService.{gone.name}"] == "removed"
    assert before[f"relation:LoanService → {relation.target}"] == "removed"
    assert before["message:SC-01:LoanService → LibraryRepository.find_book"] == "removed"
    assert not any("Lending" in key or "get_book" in key for key in before)
    class_before = {a.key: a for a, _ in changed_diagrams(old, new, changes=changes)}["class"]
    assert MARK_TEXT["removed"] in class_before.puml
    assert change_marks(changes, "after") == {
        "class:Lending": "changed",
        "method:LibraryRepository.get_book": "changed",
    }


# ---------------------------------------------------------------- explain mode


@pytest.fixture
def library(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    return create("library")  # approved requirements, design + decisions


def explanation(answer_text, cited=(), covered=True, suggested=None) -> str:
    return json.dumps(
        {
            "answer": answer_text,
            "cited": list(cited),
            "covered_by_decision": covered,
            "suggested_decision": suggested,
        }
    )


def explain(ws, answers, tmp_path, message="Why is Loan a separate class?", element=None):
    import asyncio

    fake = ScriptedProvider({MODEL: [answer(a) for a in answers]})
    reply = asyncio.run(
        architect.explain(
            ws, lambda t: None, message, element=element, provider=managed(fake, tmp_path)
        )
    )
    return reply, fake


def test_explain_mode_cannot_change_anything():
    """Read-only: only lookup tools, and its answer has no place for a design."""
    tools = architect._explain_tools(None)
    assert {t.name for t in tools} == set(architect.READ_ONLY_TOOLS)
    fields = set(architect.ExplainResult.model_fields)
    assert "draft" not in fields and "design" not in fields


def test_why_is_answered_from_the_decisions(library, tmp_path):
    before = library.head()
    reply, fake = explain(
        library,
        [explanation("A book is lent many times (D-002, REQ-003-AC1).", ["D-002"])],
        tmp_path,
        element="class:Loan",
    )
    assert reply.text == "A book is lent many times (D-002, REQ-003-AC1)."
    prompt = prompts(fake)[0]
    assert "THE DEVELOPER SELECTED THIS ELEMENT (the message is about it): class:Loan" in prompt
    assert "D-002" in prompt and "Explain; change nothing." in prompt
    assert library.head() == before and library.list_proposals() == []


def test_invented_ids_are_sent_back_then_pointed_out(library, tmp_path):
    reply, fake = explain(
        library,
        [
            explanation("Loans have their own history, see D-042."),
            explanation("Loans have their own history, see D-042 and REQ-099."),
            explanation("Loans have their own history, see D-042 and REQ-099."),
        ],
        tmp_path,
    )
    assert "D-042 don't exist" in prompts(fake)[1]
    assert reply.text.endswith("(Note: D-042, REQ-099 don't exist in this project.)")


def test_a_missing_decision_is_offered_as_a_proposal(library, tmp_path):
    suggested = {
        "id": "D-NEW-1",
        "topic": "Flask as the web framework",
        "choice": "Flask",
        "alternatives": ["FastAPI"],
        "rationale": "Small, server-rendered pages.",
        "affected": ["component:web"],
    }
    reply, _ = explain(
        library,
        [
            explanation(
                "No recorded decision covers the framework; it follows from the web pages.",
                covered=False,
                suggested=suggested,
            )
        ],
        tmp_path,
        message="Why Flask?",
    )
    assert "I've proposed one (D-004 — Flask as the web framework)" in reply.text
    proposal = library.list_proposals()[0]
    assert proposal.label == "New decision: Flask as the web framework"
    library.accept_proposal(proposal.id)
    assert library.read_decisions().decisions[-1].id == "D-004"


def test_tool_lookups(library):
    import asyncio

    from agents.tool_context import ToolContext

    tools = {t.name: t for t in architect._explain_tools(library)}

    def call(name, element):
        context = ToolContext(context=None, tool_name=name, tool_call_id="1", tool_arguments="{}")
        return asyncio.run(tools[name].on_invoke_tool(context, json.dumps({"element": element})))

    assert "D-002 — Separate Loan class" in call("decisions_about", "class:Loan")
    assert "class:Loan --realizes--> UC-03" in call("trace_links", "class:Loan")
    assert (
        call("decisions_about", "class:Nothing") == "No recorded decision mentions class:Nothing."
    )


# ---------------------------------------------------------------- routing + alternatives


def test_alternative_becomes_a_labelled_proposal_and_discard_keeps_the_design(library, tmp_path):
    current = library.read_design()
    alternative = placeholder_design()
    text = json.dumps(alternative).replace('"UC-NEW-', '"UC-0')
    alternative = json.loads(text)
    alternative["scenarios"] = [
        {**s, "id": f"SC-0{n}"} for n, s in enumerate(alternative["scenarios"], 1)
    ]
    alternative["activities"] = [
        {**a, "id": f"ACT-0{n}"} for n, a in enumerate(alternative["activities"], 1)
    ]
    alternative["classes"][4]["attributes"].append({"name": "borrower", "type": "Member"})
    decisions = [d.model_dump(mode="json") for d in library.read_decisions().decisions]
    decisions.append(
        {"id": "D-NEW-1", "topic": "Borrower on Book", "choice": "x", "alternatives": ["Loan"],
         "rationale": "y", "affected": ["class:Book"]}
    )  # fmt: skip
    library_draft = {"design": alternative, "decisions": decisions, "renames": [], "deletions": []}
    reply, fake = run(
        library,
        [result("Without a separate history.", draft=library_draft)],
        tmp_path,
        developer_message="Show me an alternative",
        alternative=True,
        element="class:Loan",
    )
    assert "The developer asks for an ALTERNATIVE" in prompts(fake)[0]
    proposal = library.list_proposals()[0]
    assert proposal.label.startswith("Alternative: ")
    assert "proposed this alternative" in reply.text
    library.discard_proposal(proposal.id)
    assert library.read_design() == current


def test_a_placeholder_instead_of_an_explanation_is_sent_back(library, tmp_path):
    """Seen in a real run: the answer was literally "placeholder"."""
    reply, fake = explain(
        library,
        [explanation("placeholder"), explanation("A book is lent many times, see D-002.")],
        tmp_path,
    )
    assert "write the actual explanation" in prompts(fake)[1]
    assert reply.text == "A book is lent many times, see D-002."
    with pytest.raises(LLMError, match="didn't give an explanation"):
        explain(library, [explanation("placeholder")] * 3, tmp_path)


def test_an_alternative_must_record_its_reasons(library, tmp_path):
    current = library.read_design().model_dump(by_alias=True, mode="json", exclude_none=True)
    same_decisions = [d.model_dump(mode="json") for d in library.read_decisions().decisions]
    changed = json.loads(json.dumps(current))
    changed["classes"][4]["attributes"].append({"name": "borrower", "type": "Member"})
    updated = json.loads(json.dumps(same_decisions))
    updated[1]["choice"] = "Borrower fields on Book"
    updated[1]["alternatives"].append("A separate Loan class (current design)")
    unrecorded = {"design": changed, "decisions": same_decisions, "renames": [], "deletions": []}
    recorded = {"design": changed, "decisions": updated, "renames": [], "deletions": []}
    _, fake = run(
        library,
        [result("Alt.", draft=unrecorded), result("Alt.", draft=recorded)],
        tmp_path,
        developer_message="Show me an alternative",
        alternative=True,
    )
    assert architect.NO_DECISION_FOR_ALTERNATIVE in prompts(fake)[1]
    assert len(library.list_proposals()) == 1


def test_lookups_switch_off_after_the_budget(library):
    tools = architect._explain_tools(library)
    assert all(t.is_enabled() for t in tools)
    import asyncio

    from agents.tool_context import ToolContext

    context = ToolContext(context=None, tool_name="t", tool_call_id="1", tool_arguments="{}")
    for _ in range(architect.MAX_LOOKUPS):
        asyncio.run(tools[0].on_invoke_tool(context, json.dumps({"element": "UC-03"})))
    assert not any(t.is_enabled() for t in tools)


def test_a_suggested_decision_with_an_existing_id_gets_a_new_one(library, tmp_path):
    """Found in the step 9 check: "D-002" again crashed instead of becoming D-004."""
    suggested = {"id": "D-002", "topic": "Flask", "choice": "Flask", "alternatives": [],
                 "rationale": "Small.", "affected": []}  # fmt: skip
    explain(
        library,
        [
            explanation(
                "No recorded decision covers the choice of the web framework.",
                covered=False,
                suggested=suggested,
            )
        ],  # fmt: skip
        tmp_path,
        message="Why Flask?",
    )
    proposal = library.list_proposals()[0]
    library.accept_proposal(proposal.id)
    assert [d.id for d in library.read_decisions().decisions] == [
        "D-001",
        "D-002",
        "D-003",
        "D-004",
    ]
    assert library.read_decisions().decisions[1].topic == "Separate Loan class"  # untouched


def test_an_alternative_label_isnt_doubled(library, tmp_path):
    current = library.read_design().model_dump(by_alias=True, mode="json", exclude_none=True)
    current["classes"][4]["attributes"].append({"name": "x", "type": "int"})
    decisions = [d.model_dump(mode="json") for d in library.read_decisions().decisions]
    decisions[1]["choice"] = "changed"
    run(
        library,
        [
            result(
                "Alternative: Book gets x.",
                draft={"design": current, "decisions": decisions, "renames": [], "deletions": []},
            )
        ],  # fmt: skip
        tmp_path,
        developer_message="Show me an alternative",
        alternative=True,
    )
    assert library.list_proposals()[0].label == "Alternative: Book gets x."


def test_a_covering_decision_is_always_named(library, tmp_path):
    """Found in the step 11 browser check: "covered by a decision", but none was named."""
    text = "A book is lent many times, so each loan is its own record."
    reply, fake = explain(library, [explanation(text, ["D-002"])], tmp_path)
    assert fake.models[MODEL].calls == 1
    assert reply.text == f"{text}\n\nRecorded in D-002 (Separate Loan class)."

    reply, fake = explain(
        library,
        [explanation(text), explanation(f"{text} That is decision D-002.", ["D-002"])],
        tmp_path,
    )
    assert "Name it by its ID" in prompts(fake)[1]
    assert reply.text.endswith("That is decision D-002.")


def test_a_changed_relation_label_is_one_change_with_the_labels():
    """Found in the check after step 21: an added label showed as "relation A → B removed:
    dependency" and "relation A → B added: dependency", which looks like no change."""
    old, new = example_design(), example_design()
    relation = new.classes[1].relations[0]
    new.classes[1].relations[0] = relation.model_copy(update={"label": "calls"})
    found = texts(design_diff(old, new))
    before = repr(relation.label) if relation.label else "none"
    assert found == [f"relation Catalog → {relation.target} changed: label {before} → 'calls'"]
