"""Step 37: the API contract in the design (no AI, no Docker unless marked)."""

import asyncio
import json

import pytest
import yaml
from openapi_spec_validator import validate

from app.agents import api_contract
from app.core import api_smoke, drift
from app.core.deploy_check import SmokeCheck
from app.core.diagram_check import check, path_key, serves_pages
from app.core.diagrams import component_diagram
from app.core.ids import Rename, follow_renames
from app.core.llm import LLMError
from app.core.openapi import OPENAPI_FILE, openapi, render, schema_of
from app.core.schemas import DesignModel, Endpoint
from app.core.structure_check import compare_routes
from app.core.trace_view import requirement_chain
from app.core.workspace import Workspace, serialize
from app.languages.python import PythonAdapter
from app.tools.example import example_design
from tests.test_architect import _remember_prompts, prompts  # noqa: F401 (fixture)
from tests.test_drift import maintenance_project
from tests.test_llm import managed
from tests.test_llm_openrouter import ScriptedProvider, answer
from tests.test_requirements_agent import MODEL
from tests.test_sandbox import needs_docker

ENDPOINTS = [
    {"id": "API-01", "method": "GET", "path": "/books", "summary": "Search the catalogue",
     "response": "list[Book]", "component": "web", "use_case_ids": ["UC-05"],
     "handler": "LibraryController.search"},
    {"id": "API-02", "method": "POST", "path": "/books", "summary": "Add a book",
     "request": [{"name": "title", "type": "str"}, {"name": "author", "type": "str"}],
     "response": "Book", "errors": ["400 the title is empty"], "component": "web",
     "use_case_ids": ["UC-01"], "handler": "LibraryController.add_book"},
    {"id": "API-03", "method": "POST", "path": "/members", "summary": "Register a member",
     "request": [{"name": "name", "type": "str"}, {"name": "email", "type": "str"}],
     "response": "Member", "errors": ["409 the email is taken"], "component": "web",
     "use_case_ids": ["UC-02"], "handler": "LibraryController.register_member"},
    {"id": "API-04", "method": "POST", "path": "/loans", "summary": "Borrow a book",
     "request": [{"name": "member_id", "type": "int"}, {"name": "book_id", "type": "int"}],
     "response": "Loan", "errors": ["404 no such book", "409 Not available"],
     "component": "web", "use_case_ids": ["UC-03"], "handler": "LibraryController.borrow"},
    {"id": "API-05", "method": "POST", "path": "/loans/{loan_id}/return",
     "summary": "Return a book", "response": "Loan", "errors": ["404 no such loan"],
     "component": "web", "use_case_ids": ["UC-04"], "handler": "LibraryController.return_book"},
    # Step 49: the library is used in a browser (interface web), so its start page is in the
    # contract: the search page.
    {"id": "API-06", "method": "GET", "path": "/", "summary": "The start page: search",
     "response": "html", "component": "web", "use_case_ids": ["UC-05"],
     "handler": "LibraryController.search"},
]  # fmt: skip


def with_contract(endpoints=None) -> DesignModel:
    items = [Endpoint.model_validate(e) for e in (ENDPOINTS if endpoints is None else endpoints)]
    return DesignModel.with_contract(example_design().core(), items)


def kinds(design: DesignModel) -> list[str]:
    return [p.kind for p in check(design, None) if p.kind.startswith("endpoint_")]


# ---------------------------------------------------------------- the model and its IDs


def test_a_design_without_endpoints_is_saved_as_before():
    design = example_design()
    assert "endpoints" not in design.model_dump()
    assert "endpoints" not in serialize(design)["design/design.json"]
    assert OPENAPI_FILE not in serialize(design)


def test_endpoints_are_saved_with_the_design_and_their_ids_are_known():
    design = with_contract()
    assert "API-03" in design.all_ids()
    files = serialize(design)
    again = DesignModel.model_validate_json(files["design/design.json"])
    assert [e.id for e in again.endpoints] == [e["id"] for e in ENDPOINTS]
    assert OPENAPI_FILE in files
    assert again.core().model_dump() == example_design().model_dump()


@pytest.mark.parametrize(
    "change, error",
    [({"id": "EP-1"}, "API"), ({"path": "books"}, "not a path"), ({"method": "FETCH"}, "")],
)
def test_an_endpoint_needs_a_valid_id_path_and_method(change, error):
    with pytest.raises(ValueError, match=error):
        Endpoint.model_validate({**ENDPOINTS[0], **change})


def test_two_endpoints_cannot_share_an_id():
    with pytest.raises(ValueError, match="endpoint IDs"):
        with_contract([ENDPOINTS[0], {**ENDPOINTS[1], "id": "API-01"}])


def test_new_endpoints_get_real_ids_after_the_highest(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = maintenance_project()
    ws.write_design(with_contract(ENDPOINTS[:2]), author="environment")
    new = {**ENDPOINTS[2], "id": "API-NEW-1"}
    saved = Workspace(ws.root).apply_agent_output(with_contract([*ENDPOINTS[:2], new]))
    assert [e.id for e in saved.endpoints] == ["API-01", "API-02", "API-03"]


def test_a_renamed_handler_is_followed():
    endpoints = with_contract().endpoints
    moved = follow_renames(endpoints, [Rename(kind="class", old="LibraryController",
                                              new="WebController")])  # fmt: skip
    assert moved[0].handler == "WebController.search"
    moved = follow_renames(endpoints, [Rename(kind="method", old="LibraryController.search",
                                              new="LibraryController.find")])  # fmt: skip
    assert moved[0].handler == "LibraryController.find"
    assert moved[1].handler == "LibraryController.add_book"


# ---------------------------------------------------------------- the design check


def test_the_example_contract_has_no_problems():
    assert kinds(with_contract()) == []


def test_a_design_without_endpoints_gets_no_endpoint_problems():
    assert kinds(example_design()) == []


@pytest.mark.parametrize(
    "change, kind",
    [
        ({"component": "mobile"}, "endpoint_component"),
        ({"use_case_ids": []}, "endpoint_use_case"),
        ({"use_case_ids": ["UC-99"]}, "endpoint_use_case"),
        ({"handler": "LibraryController.fly"}, "endpoint_handler"),
        ({"path": "/books/"}, "endpoint_duplicate"),  # = GET /books
    ],
)
def test_the_design_check_finds_a_broken_endpoint(change, kind):
    broken = {**ENDPOINTS[0], "path": "/search", **change, "id": "API-09"}
    found = check(with_contract([*ENDPOINTS, broken]), None)
    assert [p.kind for p in found if p.kind.startswith("endpoint_")] == [kind]
    assert all(p.blocking for p in found if p.kind == kind)


# ---------------------------------------------------------------- step 49: page, stale contract


@pytest.mark.parametrize(
    "interface, pages",
    [
        ("web", True),
        ("Web", True),
        ("html pages", True),
        ("web (browser UI) and a REST API", True),
        ("web API", False),
        ("REST api", False),
        ("http", False),
        ("cli", False),
        (None, False),
    ],
)
def test_which_interfaces_are_used_in_a_browser(interface, pages):
    design = example_design()
    design.tech_stack.interface = interface
    assert serves_pages(design) is pages


def test_a_web_design_needs_its_start_page_in_the_contract():
    without = with_contract(ENDPOINTS[:5])
    found = [p for p in check(without, None) if p.kind == "endpoint_page"]
    assert [p.blocking for p in found] == [True]
    assert "GET / answering html" in found[0].message
    api_only = with_contract(ENDPOINTS[:5])
    api_only.tech_stack.interface = "web API"
    assert "endpoint_page" not in kinds(api_only)
    assert "endpoint_page" not in kinds(with_contract())


def test_a_contract_that_no_longer_fits_the_design_gets_warnings():
    # Karla's medium project (K2): a review fix added a method and changed a type, and the
    # contract stayed as it was. Here: a response type the design doesn't have, and an
    # actor's entry point that no endpoint leads to (API-05 now goes elsewhere).
    design = with_contract([
        {**ENDPOINTS[0], "response": "list[BookSummary]"},
        *ENDPOINTS[1:4],
        ENDPOINTS[5],
        {**ENDPOINTS[4], "handler": "LoanService.return_book", "response": "float"},
    ])  # fmt: skip
    found = {p.kind: p for p in check(design, None) if p.kind.startswith("endpoint_")}
    assert set(found) == {"endpoint_response", "endpoint_uncovered"}
    assert not any(p.blocking for p in found.values())
    assert "answers list[BookSummary], but the design has no class BookSummary" in (
        found["endpoint_response"].message
    )
    assert found["endpoint_uncovered"].message.startswith(
        "SC-02: Member calls LibraryController.return_book, but no endpoint leads to it"
    )
    assert "write it again in the Design tab (API)" in found["endpoint_uncovered"].message


def test_a_handler_returning_another_class_than_the_contract_says_is_a_warning():
    other = {**ENDPOINTS[3], "id": "API-07", "path": "/borrow", "handler": "LoanService.borrow",
             "response": "Book"}  # fmt: skip
    design = with_contract([*ENDPOINTS, other])
    found = [p for p in check(design, None) if p.kind == "endpoint_returns"]
    assert [p.message for p in found] == [
        "API-07 (POST /borrow) answers Book, but its handler LoanService.borrow returns Loan: "
        "the contract may be out of date: write it again in the Design tab (API)."
    ]


@pytest.mark.parametrize(
    "paths", [("/books/{id}", "/books/<int:book_id>", "/books/:bookId", "/books/{book_id}/")]
)
def test_path_parameters_are_compared_without_their_names(paths):
    assert len({path_key(p) for p in paths}) == 1
    assert path_key("/") == "/"
    assert path_key("/books/{id}") != path_key("/books")


def test_the_component_diagram_shows_the_provided_interface():
    source = component_diagram(with_contract())
    assert "HTTP API" in source and "API-05 POST /loans/{loan_id}/return" in source
    assert "HTTP API" not in component_diagram(example_design())


# ---------------------------------------------------------------- OpenAPI


def test_the_openapi_file_is_valid():
    document = yaml.safe_load(render(with_contract(), "Library"))
    validate(document)
    loans = document["paths"]["/loans"]["post"]
    assert set(loans["responses"]) == {"201", "404", "409"}
    assert loans["x-handler"] == "LibraryController.borrow"
    assert (
        document["paths"]["/loans/{loan_id}/return"]["post"]["parameters"][0]["name"] == "loan_id"
    )
    assert "Book" in document["components"]["schemas"]


def test_a_page_a_redirect_and_no_content_are_valid_too():
    endpoints = [
        {**ENDPOINTS[0], "response": "html"},
        {**ENDPOINTS[1], "response": "redirect"},
        {**ENDPOINTS[2], "response": "none", "errors": ["oops"]},
    ]
    document = openapi(with_contract(endpoints), "Library")
    validate(document)
    assert "text/html" in document["paths"]["/books"]["get"]["responses"]["200"]["content"]
    assert set(document["paths"]["/members"]["post"]["responses"]) == {"204", "default"}


@pytest.mark.parametrize(
    "text, schema",
    [
        ("int", {"type": "integer"}),
        ("list[Book]", {"type": "array", "items": {"$ref": "#/components/schemas/Book"}}),
        ("Optional[str]", {"type": "string", "nullable": True}),
        ("Book[]", {"type": "array", "items": {"$ref": "#/components/schemas/Book"}}),
        ("Whatever", {"type": "string"}),
    ],
)
def test_design_types_become_json_schemas(text, schema):
    assert schema_of(text, {"Book"}) == schema


# ---------------------------------------------------------------- routes in the code


def routes(tmp_path, files: dict[str, str], language="python"):
    from app.languages import adapter_for

    for name, text in files.items():
        (tmp_path / "src" / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "src" / name).write_text(text)
    return adapter_for(language).extract_structure(tmp_path / "src").route_infos


def test_flask_routes_are_read(tmp_path):
    found = routes(tmp_path, {"app.py": (
        "from flask import Flask\napp = Flask(__name__)\n\n"
        "@app.route('/books', methods=['GET', 'POST'])\ndef books():\n    pass\n\n"
        "@app.delete('/books/<int:book_id>')\ndef remove(book_id):\n    pass\n"
    )})  # fmt: skip
    assert {(m, r.path, r.function) for r in found for m in r.methods} == {
        ("GET", "/books", "books"), ("POST", "/books", "books"),
        ("DELETE", "/books/<int:book_id>", "remove"),
    }  # fmt: skip


def test_fastapi_routes_are_read(tmp_path):
    found = routes(tmp_path, {"main.py": (
        "from fastapi import APIRouter\nrouter = APIRouter()\n\n"
        "@router.get('/loans/{loan_id}')\nasync def show(loan_id: int):\n    pass\n\n"
        "@router.post('/loans')\ndef borrow():\n    pass\n"
    )})  # fmt: skip
    assert {(m, r.path, r.function) for r in found for m in r.methods} == {
        ("GET", "/loans/{loan_id}", "show"), ("POST", "/loans", "borrow"),
    }  # fmt: skip


def test_express_routes_are_read(tmp_path):
    found = routes(tmp_path, {"server.js": (
        "const express = require('express')\nconst app = express()\n"
        "app.get('/books/:id', (req, res) => res.json({}))\n"
        "app.post('/books', addBook)\n"
    )}, language="javascript")  # fmt: skip
    assert {(m, r.path) for r in found for m in r.methods} == {
        ("GET", "/books/:id"), ("POST", "/books"),
    }  # fmt: skip
    assert all(r.line > 0 and r.file == "server.js" for r in found)


def test_the_library_code_serves_exactly_its_contract():
    from tests.test_structure_check import CODE

    code = PythonAdapter().extract_structure(CODE / "src")
    assert compare_routes(with_contract(), code) == []
    assert compare_routes(example_design(), code) == []  # no contract: nothing to compare


def test_a_missing_and_an_extra_route_are_differences():
    from tests.test_structure_check import CODE

    code = PythonAdapter().extract_structure(CODE / "src")
    endpoints = [*ENDPOINTS[:4], {**ENDPOINTS[4], "path": "/loans/{loan_id}/give-back"}]
    found = {(d.kind, d.element) for d in compare_routes(with_contract(endpoints), code)}
    assert found == {
        ("endpoint_missing", "endpoint:API-05"),
        ("endpoint_extra", "route:POST /loans/<int:loan_id>/return"),
    }


@pytest.fixture
def contract_ws(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = maintenance_project()
    ws.write_design(with_contract(), author="environment", message="API contract")
    return Workspace(ws.root)


def test_a_removed_route_is_drift_both_ways(contract_ws):
    assert not [i for i in drift.detect(contract_ws).items if i.kind.startswith("endpoint_")]
    remove_members_route(contract_ws)
    items = [i for i in drift.detect(contract_ws).items if i.kind.startswith("endpoint_")]
    assert [(i.kind, i.element) for i in items] == [("endpoint_missing", "endpoint:API-03")]
    assert set(items[0].directions) == {"design", "code"}
    assert "POST /members" in items[0].message


def remove_members_route(ws: Workspace) -> None:
    main = ws.root / "src" / "main.py"
    text = main.read_text()
    start = text.index('    @app.post("/members")')
    main.write_text(text[:start] + text[text.index('    @app.post("/loans")\n') :])


def test_update_design_for_a_route_goes_to_the_contract_mode(contract_ws, tmp_path, monkeypatch):
    from app.core import llm
    from app.services import drift as drift_service

    remove_members_route(contract_ws)
    items = [i for i in drift.detect(contract_ws).items if i.kind.startswith("endpoint_")]
    kept = [e for e in ENDPOINTS if e["id"] != "API-03"]
    still_there = contract_answer(ENDPOINTS)
    fixed = contract_answer(kept, deletions=["API-03"])
    fake = ScriptedProvider({MODEL: [answer(still_there), answer(fixed)]})
    monkeypatch.setattr(llm, "_default_provider", managed(fake, tmp_path))
    job = drift_service.fix_job(contract_ws, "design", items)
    assert job.label == "Updating the API contract from the code"
    reply = asyncio.run(job.function(lambda text: None))
    assert "Still differs from the code: API-03 POST /members" in prompts(fake)[1]
    assert "for these differences only" in prompts(fake)[0]
    assert "5 endpoint(s)" in reply.text and "Still open" not in reply.text


def test_the_trace_runs_from_requirement_to_endpoint_to_handler(contract_ws):
    graph = contract_ws.trace()
    assert graph.kind("API-04") == "endpoint"
    chain = requirement_chain(contract_ws, "REQ-003")
    assert "API-04" in [item.id for item in chain["endpoints"]]
    assert "method:LibraryController.borrow" in [item.id for item in chain["methods"]]


# ---------------------------------------------------------------- the contract mode


def contract_answer(endpoints, deletions=(), message="Here is the contract.") -> str:
    return json.dumps({"message": message, "endpoints": endpoints, "deletions": list(deletions)})


def write(ws, answers, tmp_path, **kwargs):
    fake = ScriptedProvider({MODEL: [answer(a) for a in answers]})
    reply = asyncio.run(api_contract.write_contract(
        ws, lambda text: None, provider=managed(fake, tmp_path), **kwargs
    ))  # fmt: skip
    return reply, fake


def placeholders(endpoints):
    return [{**e, "id": f"API-NEW-{n}"} for n, e in enumerate(endpoints, 1)]


def test_the_contract_is_proposed_with_real_ids(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = maintenance_project()
    reply, fake = write(ws, [contract_answer(placeholders(ENDPOINTS))], tmp_path)
    assert "6 endpoint(s)" in reply.text
    proposal = ws.list_proposals()[0]
    proposed = DesignModel.model_validate_json(
        (proposal.path / "design" / "design.json").read_text()
    )
    assert [e.id for e in proposed.endpoints] == [e["id"] for e in ENDPOINTS]
    assert (proposal.path / OPENAPI_FILE).exists()
    assert ws.read_design().endpoints == []  # a proposal (R5), nothing saved yet
    prompt = prompts(fake)[0]
    assert "ROUTES IN THE CODE:\nGET / (main.py:33)\nGET /books (main.py:37)" in prompt
    assert "class LibraryController (component web):" in prompt


def test_a_broken_contract_is_sent_back_with_its_problems(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = maintenance_project()
    broken = placeholders([{**ENDPOINTS[0], "handler": "LibraryController.fly"}])
    good = placeholders(ENDPOINTS)
    reply, fake = write(ws, [contract_answer(broken), contract_answer(good)], tmp_path)
    second = prompts(fake)[1]
    assert "LibraryController.fly, which isn't a method" in second
    # Step 49: the start page, and the entry points of SC-01 and SC-02 without an endpoint.
    assert "no start page: add GET / answering html" in second
    assert "SC-01: Member calls LibraryController.borrow, but no endpoint leads to it" in second
    assert "6 endpoint(s)" in reply.text and "Still open" not in reply.text


def test_a_dropped_endpoint_is_refused(tmp_path, contract_ws):
    answers = [contract_answer(ENDPOINTS[:4])] * 2 + [contract_answer(ENDPOINTS)]
    reply, fake = write(contract_ws, answers, tmp_path)
    assert "You left out API-05" in prompts(fake)[1]
    assert "The contract stays as it is." in reply.text
    # The failure says why (step 48: Karla's duplicate endpoint IDs didn't).
    with pytest.raises(LLMError, match=r"couldn't be used \(You left out API-05"):
        write(contract_ws, [contract_answer(ENDPOINTS[:4])] * 3, tmp_path)


def test_a_deleted_endpoint_is_removed(tmp_path, contract_ws):
    reply, _ = write(contract_ws, [contract_answer(ENDPOINTS[1:], deletions=["API-01"])], tmp_path)
    assert "5 endpoint(s)" in reply.text


def test_a_command_line_design_needs_no_contract(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = maintenance_project()
    design = ws.read_design()
    design.tech_stack.interface = "cli"
    assert not api_contract.offers_http(design)


# ---------------------------------------------------------------- the smoke test


WEB = [SmokeCheck("app-server", "http", 8000, "/books")]


def test_every_endpoint_is_called_gets_first_with_example_values():
    planned = api_smoke.calls(with_contract(), WEB)
    order = ["API-01", "API-06", "API-02", "API-03", "API-04", "API-05"]
    assert [e.id for e, _ in planned] == order
    calls = [c for _, c in planned]
    assert calls[0] == {"method": "GET", "url": "http://app-server:8000/books"}
    assert calls[1] == {"method": "GET", "url": "http://app-server:8000/"}
    assert calls[3]["json"] == {"name": "Smoke test", "email": "smoke@example.com"}
    assert calls[4]["json"] == {"member_id": 1, "book_id": 1}
    assert calls[5]["url"] == "http://app-server:8000/loans/1/return"


def test_a_get_sends_its_fields_in_the_query_string():
    search = {**ENDPOINTS[0], "request": [{"name": "query", "type": "str"}]}
    planned = api_smoke.calls(with_contract([search]), WEB)
    assert planned[0][1] == {
        "method": "GET",
        "url": "http://app-server:8000/books?query=Smoke+test",
    }
    document = openapi(with_contract([search]), "Library")
    validate(document)
    (parameter,) = document["paths"]["/books"]["get"]["parameters"]
    assert parameter["in"] == "query" and "requestBody" not in document["paths"]["/books"]["get"]


def test_a_form_post_sends_a_form():
    planned = api_smoke.calls(with_contract([{**ENDPOINTS[1], "response": "redirect"}]), WEB)
    assert planned[0][1]["form"] == {"title": "Smoke test", "author": "Smoke test"}


def test_an_answer_below_500_passes_and_a_500_or_no_answer_fails():
    planned = api_smoke.calls(with_contract(ENDPOINTS[:3]), WEB)
    answers = [
        {"status": 200, "forms": [{"action": "/books", "fields": ["title"]}]},
        {"status": 500},
        {"status": None, "error": "connection refused"},
    ]
    result = api_smoke.step(planned, answers)
    assert not result["ok"]
    assert "API-02 POST /books answered 500" in result["detail"]
    assert "connection refused" in result["detail"]
    assert result["endpoints"][0]["forms"] and result["endpoints"][0]["ok"]
    assert api_smoke.step(planned, [{"status": 404}, {"status": 400}, {"status": 201}])["ok"]


@needs_docker
def test_the_smoke_test_calls_every_endpoint_and_finds_a_500(monkeypatch):
    from app.agents import devops
    from tests.test_devops import with_deployment

    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = with_deployment()
    ws.write_design(with_contract(), author="environment", message="API contract")
    result = devops.smoke_test(ws.root, ws.read_design())
    step = next(s for s in result["steps"] if s["step"].startswith("Every endpoint"))
    assert result["ok"] and step["ok"], result
    assert len(step["endpoints"]) == 6 and all(
        e["detail"].startswith("answered") for e in step["endpoints"]
    )

    controller = ws.root / "src" / "library_controller.py"
    text = controller.read_text()
    signature = "    def register_member(self, name: str, email: str) -> Response:\n"
    assert signature in text
    controller.write_text(
        text.replace(signature, signature + "        raise RuntimeError('broken')\n")
    )
    result = devops.smoke_test(ws.root, ws.read_design())
    step = next(s for s in result["steps"] if s["step"].startswith("Every endpoint"))
    assert not result["ok"] and not step["ok"]
    assert "API-03 POST /members answered 500" in step["detail"]


def test_a_test_may_verify_an_endpoint():
    """F9 (2026-12-10 run): the Test Engineer is told to tag system tests with the
    endpoint's ID (Verifies: API-01), and every such ID was reported as unknown."""
    from app.core.test_results import known_ids, traceability_problems
    from app.languages.base import TestInfo
    from app.tools.example import example_requirements

    design, requirements = with_contract(), example_requirements()
    assert {e.id for e in design.endpoints} <= known_ids(requirements, design)
    test = TestInfo(name="test_api_01", file="tests/system/test_api.py", line=1,
                    verifies=[design.endpoints[0].id, "REQ-001-AC1"])  # fmt: skip
    assert traceability_problems([test], requirements, design) == []
