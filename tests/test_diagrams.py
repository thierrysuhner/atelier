"""Step 7: UML diagrams generated from the design model (PlantUML)."""

import pytest

from app.core import diagrams
from app.core.schemas import DesignModel
from app.tools import plantuml
from app.tools.example import example_design


def renderer_available() -> bool:
    try:
        plantuml.backend()
        return True
    except plantuml.RendererUnavailable:
        return False


needs_renderer = pytest.mark.skipif(
    not renderer_available(), reason="needs Java and tools/plantuml.jar (see README)"
)


@pytest.fixture
def model() -> DesignModel:
    return example_design()


def test_every_diagram_type_is_generated(model):
    found = diagrams.all_diagrams(model)
    assert [d.kind for d in found] == [
        "use_case",
        "class",
        "sequence",
        "sequence",
        "activity",
        "activity",
        "component",
        "deployment",
    ]
    assert [d.key for d in found if d.kind == "sequence"] == ["sequence_SC-01", "sequence_SC-02"]
    for diagram in found:
        assert diagram.puml.startswith("@startuml\n") and diagram.puml.endswith("@enduml\n")


def test_ids_are_kept_so_elements_can_be_traced_back(model):
    use_case = diagrams.use_case_diagram(model)
    assert 'usecase "Borrow book\\n<size:10>UC-03</size>" as UC_03' in use_case
    assert "A_member -- UC_03" in use_case  # UML: a plain line, not an arrow
    assert "note right of UC_05 : <size:10>REQ-005, 006</size>" in use_case  # it covers
    sequence = diagrams.sequence_diagram(model, model.scenarios[0])
    assert "title SC-01: Successful borrow (UC-03)" in sequence
    assert 'actor "Member" as p_Member' in sequence  # the actor, not the class Member
    assert "p_LibraryController -> p_LoanService : borrow(member_id, book_id)" in sequence


def test_class_diagram_shows_members_relations_and_components(model):
    text = diagrams.class_diagram(model)
    assert 'package "library" as pkg_library {' in text
    assert "  +borrow(member_id: int, book_id: int): Loan" in text
    assert "LoanService ..> Loan : creates" in text
    assert "Loan --> Book : of" in text


def test_activity_diagram_has_branches_and_loops(model):
    nested = diagrams.activity_diagram(model.activities[0])
    assert nested.count("if (") == 2 and nested.count("endif") == 2
    loop = diagrams.activity_diagram(model.activities[1])
    assert "while (more books to check?) is (yes)" in loop and "endwhile (no)" in loop


def test_component_and_deployment_diagrams(model):
    components = diagrams.component_diagram(model)
    assert "comp_web ..> if_library_API : use" in components
    assert "comp_library -- if_library_API" in components
    # Left to right, so a component's interfaces stack and their names can't overlap
    # (found by using the new UI).
    assert "left to right direction" in components
    deployment = diagrams.deployment_diagram(model)
    assert 'node "app server" as node_app_server {' in deployment
    assert "comp_library ..> comp_storage : storage API" in deployment


def test_special_characters_dont_break_the_source():
    model = DesignModel.model_validate(
        {
            "tech_stack": {"language": "python"},
            "actors": [{"id": "A-user", "name": 'The "user"'}],
            "use_cases": [
                {"id": "UC-01", "name": 'Say "hi"', "actors": ["A-user"], "requirement_ids": []}
            ],
            "classes": [
                {
                    "name": "Order Item",
                    "methods": [{"name": "add", "params": [{"name": "x", "type": "list[int]"}]}],
                    "relations": [{"type": "association", "target": "Missing"}],
                }
            ],
            "activities": [
                {
                    "id": "ACT-01",
                    "use_case_id": "UC-01",
                    "steps": ["Step; with semicolon", {"if": "x (y) ok", "then": ["a"]}],
                }
            ],
        }
    )
    found = {d.key: d.puml for d in diagrams.all_diagrams(model)}
    assert "actor \"The 'user'\" as A_user" in found["use_case"]
    assert 'class "Order Item" as Order_Item {' in found["class"]
    assert "Missing" not in found["class"]  # PlantUML would invent the missing class
    assert ":Step, with semicolon;" in found["activity_ACT-01"]
    assert "if (x [y] ok?) then (yes)" in found["activity_ACT-01"]


def test_generation_is_deterministic(model):
    first = [d.puml for d in diagrams.all_diagrams(model)]
    assert first == [d.puml for d in diagrams.all_diagrams(example_design())]


@needs_renderer
def test_every_diagram_of_the_example_renders(model):
    results = plantuml.render_many([d.puml for d in diagrams.all_diagrams(model)])
    assert all(r.ok for r in results), [r.error for r in results if not r.ok]
    assert all(r.svg.lstrip().startswith("<svg") for r in results)


@needs_renderer
def test_tricky_names_render_too():
    test_special_characters_dont_break_the_source()  # the asserts above
    model = DesignModel.model_validate(
        {
            "tech_stack": {"language": "python"},
            "classes": [{"name": "Order Item", "component": "shop core"}],
            "components": [{"name": "shop core", "provides": ["REST (v1)"]}],
            "deployment_nodes": [{"name": "web server #1", "runs": ["shop core"]}],
            "activities": [
                {
                    "id": "ACT-01",
                    "use_case_id": "UC-01",
                    "steps": ["Step; one", {"while": "items (left)", "do": ["Take one"]}],
                }
            ],
        }
    )
    results = plantuml.render_many([d.puml for d in diagrams.all_diagrams(model)])
    assert all(r.ok for r in results), [r.error for r in results if not r.ok]


# ---------------------------------------------------------------- found in the step 7 check


def test_similar_names_get_different_aliases():
    """Found in the check: "Order Item" and "Order_Item" both became Order_Item, and
    PlantUML silently drew them as one class."""
    model = DesignModel.model_validate(
        {
            "tech_stack": {"language": "python"},
            "classes": [
                {
                    "name": "Order Item",
                    "relations": [{"type": "association", "target": "Order_Item"}],
                },
                {"name": "Order_Item"},
            ],
            "components": [{"name": "app server"}, {"name": "app-server"}],
        }
    )
    text = diagrams.class_diagram(model)
    assert 'class "Order Item" as Order_Item {' in text
    assert 'class "Order_Item" as Order_Item_2 {' in text
    assert "Order_Item --> Order_Item_2" in text
    components = diagrams.component_diagram(model)
    assert "as comp_app_server\n" in components and "as comp_app_server_2\n" in components


def test_a_component_on_several_nodes_is_drawn_on_each():
    model = DesignModel.model_validate(
        {
            "tech_stack": {"language": "python"},
            "components": [
                {"name": "web", "requires": ["api"]},
                {"name": "api", "provides": ["api"]},
            ],
            "deployment_nodes": [
                {"name": "server 1", "runs": ["web", "api"]},
                {"name": "server 2", "runs": ["web", "api"]},
            ],
        }
    )
    text = diagrams.deployment_diagram(model)
    assert text.count('component "web"') == 2 and text.count('component "api"') == 2
    # Each web talks to the api on its own server.
    assert "comp_web ..> comp_api : api" in text
    assert "comp_web_server_2 ..> comp_api_server_2 : api" in text


def test_text_from_the_model_cant_add_plantuml_commands():
    """Found in the check: a line break in a name put `!include <file>` on its own
    line, and the file's content appeared in the class diagram."""
    evil = "x\n!include /etc/hosts\n"
    model = DesignModel.model_validate(
        {
            "tech_stack": {"language": "python"},
            "actors": [{"id": "A-user", "name": evil}],
            "use_cases": [
                {"id": "UC-01", "name": evil, "actors": ["A-user"], "requirement_ids": [evil]}
            ],
            "classes": [
                {
                    "name": "A",
                    "attributes": [{"name": evil, "type": evil}],
                    "methods": [
                        {"name": evil, "params": [{"name": evil, "type": evil}], "returns": evil}
                    ],
                    "relations": [{"type": "association", "target": "B", "label": evil}],
                    "component": evil,
                },
                {"name": "B"},
            ],
            "components": [{"name": evil, "provides": [evil], "requires": [evil]}],
            "deployment_nodes": [{"name": evil, "runs": [evil]}],
            "scenarios": [
                {
                    "id": "SC-01",
                    "use_case_id": "UC-01",
                    "name": evil,
                    "messages": [{"from": evil, "to": "A", "call": evil}],
                }
            ],
            "activities": [{"id": "ACT-01", "use_case_id": "UC-01", "name": evil, "steps": [evil]}],
        }
    )
    for diagram in diagrams.all_diagrams(model, system=evil):
        for line in diagram.puml.splitlines():
            assert not line.strip().startswith("!"), (diagram.key, line)


def test_use_case_diagram_names_the_system_and_conditions_get_one_question_mark(model):
    assert 'rectangle "library" {' in diagrams.all_diagrams(model, system="library")[0].puml
    model.activities[0].steps[1].if_ = "book is on loan?"
    assert "if (book is on loan?) then" in diagrams.activity_diagram(model.activities[0])


@needs_renderer
def test_a_scenario_without_messages_still_renders():
    """Found in the check: PlantUML refused it with a confusing "Syntax Error"."""
    model = DesignModel.model_validate(
        {
            "tech_stack": {"language": "python"},
            "scenarios": [{"id": "SC-01", "use_case_id": "UC-01", "name": "x", "messages": []}],
        }
    )
    assert plantuml.render_svg(diagrams.sequence_diagram(model, model.scenarios[0])).ok


# Step 60: a mark on each kind of element, as a change review draws it.
MARKS = {
    "actor:A-member": "added",
    "UC-01": "changed",
    "class:Catalog": "added",
    "method:LoanService.borrow": "changed",
    "attribute:LoanService.loan_days": "removed",
    "relation:Catalog → LibraryRepository": "added",
    "relation:LibraryController → Catalog": "removed",
    "message:SC-01:Member → LibraryController.borrow": "added",
    "component:web": "changed",
    "deploy:app server": "added",
}


def test_marks_color_each_kind_of_element(model):
    drawn = {d.key: d.puml for d in diagrams.all_diagrams(model, marks=MARKS)}
    fill, text = diagrams.MARK_FILL, diagrams.MARK_TEXT
    assert f"as A_member {fill['added']}" in drawn["use_case"]
    assert f"as UC_01 {fill['changed']}" in drawn["use_case"]
    assert f'"Catalog" as Catalog {fill["added"]}' in drawn["class"]
    assert f'"LoanService" as LoanService {diagrams.MARK_PART}' in drawn["class"]
    assert f"<color:{text['removed']}>loan_days: int</color>" in drawn["class"]
    assert f"Catalog -[{text['added']},thickness=2]-> LibraryRepository" in drawn["class"]
    # A dependency stays dashed (bold would draw it solid).
    assert f"LibraryController .[{text['removed']},thickness=2].> Catalog" in drawn["class"]
    assert f"-[{text['added']},bold]>" in drawn["sequence_SC-01"]
    assert f"as comp_web {fill['changed']}" in drawn["component"]
    assert f"as node_app_server {fill['added']}" in drawn["deployment"]
    # Without marks, nothing is colored.
    plain = "\n".join(d.puml for d in diagrams.all_diagrams(model))
    assert not any(color in plain for color in (*fill.values(), *text.values()))


@needs_renderer
def test_every_diagram_with_marks_renders(model):
    results = plantuml.render_many([d.puml for d in diagrams.all_diagrams(model, marks=MARKS)])
    assert all(r.ok for r in results), [r.error for r in results if not r.ok]


def test_the_legend_has_the_diagrams_colors():
    """The UI's legend and change lists (frontend/src/lib/change-colors.ts) show the colors
    the diagrams are drawn in."""
    from pathlib import Path

    legend = Path(__file__).parents[1] / "frontend/src/lib/change-colors.ts"
    text = legend.read_text(encoding="utf-8")
    for kind, color in diagrams.MARK_FILL.items():
        assert f"{kind}: '{color}'" in text


# ---------------------------------------------------------------- step 61: less to read


def test_an_attribute_the_arrows_show_isnt_listed_again():
    """UML draws an association end as an attribute or as an arrow, not both: in the
    study-room demo, ten attributes like "booking_service: BookingService" repeated arrows."""
    model = DesignModel.model_validate(
        {
            "tech_stack": {"language": "python"},
            "classes": [
                {
                    "name": "Shop",
                    "attributes": [
                        {"name": "service", "type": "OrderService"},
                        {"name": "items", "type": "list[Item]"},
                        {"name": "owner", "type": "Person | None"},
                        {"name": "base", "type": "Base"},
                        {"name": "name", "type": "str"},
                    ],
                    "relations": [
                        {"type": "association", "target": "OrderService"},
                        {"type": "aggregation", "target": "Item"},
                        {"type": "inheritance", "target": "Base"},
                    ],
                },
                {"name": "OrderService"},
                {"name": "Item"},
                {"name": "Person"},
                {"name": "Base"},
            ],
        }
    )
    text = diagrams.class_diagram(model)
    assert "service: OrderService" not in text and "items: list[Item]" not in text
    assert "Shop --> OrderService" in text and "Shop o-- Item" in text
    assert "+owner: Person | None" in text  # no arrow to Person: the attribute is all there is
    assert "+base: Base" in text  # inheritance doesn't stand for an attribute
    assert "+name: str" in text
    # A change that touches the attribute still shows it, in its color (step 60).
    marked = diagrams.class_diagram(model, marks={"attribute:Shop.service": "added"})
    assert "service: OrderService" in marked
    # An agent reads every detail, as its recorded answers did.
    full = diagrams.class_diagram(model, compact=False)
    assert "+service: OrderService" in full and "+items: list[Item]" in full


def _shop(attributes, relations):
    return DesignModel.model_validate(
        {
            "tech_stack": {"language": "python"},
            "classes": [
                {"name": "Shop", "attributes": attributes, "relations": relations},
                {"name": "AuditLog"},
                {"name": "User"},
                {"name": "OrderService"},
            ],
        }
    )


def test_a_dependency_doesnt_hide_an_attribute():
    """Review of PR #25: a dependency means "uses", not "has". Shop holds an AuditLog and
    also depends on it: the field stays, next to the dashed arrow."""
    model = _shop(
        [{"name": "audit", "type": "AuditLog"}], [{"type": "dependency", "target": "AuditLog"}]
    )
    text = diagrams.class_diagram(model)
    assert "+audit: AuditLog" in text and "Shop ..> AuditLog" in text


def test_one_arrow_hides_one_attribute():
    """Review of PR #25: one association to User stood for both created_by and cancelled_by,
    so the second reference was gone from the picture."""
    one = _shop(
        [{"name": "created_by", "type": "User"}, {"name": "cancelled_by", "type": "User | None"}],
        [{"type": "association", "target": "User"}],
    )
    text = diagrams.class_diagram(one)
    assert "created_by: User" not in text and "+cancelled_by: User | None" in text
    two = one.model_copy(deep=True)
    two.classes[0].relations.append(two.classes[0].relations[0].model_copy())
    text = diagrams.class_diagram(two)
    assert "created_by" not in text and "cancelled_by" not in text


def test_an_attribute_kept_while_its_arrow_changes_looks_the_same_on_both_sides():
    """Review of PR #25: a proposal removes the association Shop -> OrderService and keeps
    service: OrderService. Before, the red arrow hid the attribute; after, it appeared as if
    new but not colored. An arrow a change marks doesn't hide an attribute (step 60)."""
    kept = [{"name": "service", "type": "OrderService"}]
    before = _shop(kept, [{"type": "association", "target": "OrderService"}])
    after = _shop(kept, [])
    left = diagrams.class_diagram(before, marks={"relation:Shop → OrderService": "removed"})
    right = diagrams.class_diagram(after, marks={})
    assert "+service: OrderService" in left and "+service: OrderService" in right
    # the other way round: an arrow the change adds
    added = diagrams.class_diagram(before, marks={"relation:Shop → OrderService": "added"})
    assert "+service: OrderService" in added
    # without a change, the arrow stands for the attribute as before
    assert "service: OrderService" not in diagrams.class_diagram(before)


def test_agents_read_the_diagrams_as_before(model):
    """The Architect's diagram_source and the MCP server give agents every detail: their
    input stays what it was when their answers were recorded (tests/test_drift_recorded.py
    failed when the Architect got the compact class diagram)."""
    full = {d.key: d.puml for d in diagrams.all_diagrams(model, compact=False)}
    assert "note right of UC_05 : REQ-005, REQ-006" in full["use_case"]
    shown = {d.key: d.puml for d in diagrams.all_diagrams(model)}
    assert "note right of UC_05 : <size:10>REQ-005, 006</size>" in shown["use_case"]


def test_a_change_to_an_attribute_the_arrows_show_still_counts():
    """The compact class diagram doesn't list the attribute; which diagrams a change
    touches is still decided on every detail."""
    from app.core.design_diff import changed_diagrams, design_diff

    def shop(attribute: str) -> DesignModel:
        return DesignModel.model_validate(
            {
                "tech_stack": {"language": "python"},
                "classes": [
                    {
                        "name": "Shop",
                        "attributes": [{"name": attribute, "type": "OrderService"}],
                        "relations": [{"type": "association", "target": "OrderService"}],
                    },
                    {"name": "OrderService"},
                ],
            }
        )

    old, new = shop("service"), shop("orders")
    assert diagrams.class_diagram(old) == diagrams.class_diagram(new)  # the same picture
    pairs = changed_diagrams(old, new, changes=design_diff(old, new))
    assert [(a.key, b.key) for a, b in pairs] == [("class", "class")]
    assert "orders: OrderService" in pairs[0][1].puml  # in its color, the change shows it


def test_the_requirements_of_a_use_case_are_listed_short():
    short = diagrams._requirement_list
    ids = ["REQ-003", "REQ-001", "REQ-002", "REQ-014", "REQ-004", "REQ-016", "REQ-017"]
    assert short(ids) == "REQ-001–004, 014, 016, 017"
    assert short(["REQ-009", "REQ-013", "REQ-012", "REQ-015"]) == "REQ-009, 012, 013, 015"
    assert short(["REQ-002", "REQ-002", "NFR-1"]) == "REQ-002, NFR-1"
    assert short(["NFR-1"]) == "NFR-1"
