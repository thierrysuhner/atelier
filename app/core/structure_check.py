"""Does the code match the approved design? (P4, step 13)

The PDF asks that "the classes in the class diagram appear in the code" and that "the
interactions in the sequence diagrams are visible in the calls". This check compares
the design model with the structure read from the code, without any AI:

- classes, attributes, methods, and parameters, in both directions;
- for each scenario message A -> B : m, a method of A calls m on something of type B
  (a message from an actor is an entry point: B.m must exist as a public method);
- the trace tag ("Implements: UC-03, SC-01, REQ-003-AC1") of every class and method.

The approval of the code depends on it (R1): the check must pass, or the developer
accepts the listed differences, which is saved as a note.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.core.phases import register_check
from app.core.schemas import ClassDef, DesignModel
from app.core.workspace import PROPOSALS_DIR, WorkspaceError, write_atomically
from app.languages.base import ClassInfo, CodeStructure

if TYPE_CHECKING:
    from app.core.workspace import Workspace

ACCEPTED_FILE = "code-accepted-differences.json"  # runtime data, next to the proposals


@dataclass(frozen=True)
class Difference:
    kind: str
    element: str
    message: str
    scenario: str | None = None


# ---------------------------------------------------------------- trace tags


def expected_tags(design: DesignModel) -> dict[str, list[str]]:
    """What each class and method must name in its "Implements:" line. A method with
    neither a scenario nor a contract has no fixed tag: see `tag_choices`."""
    covering: dict[str, list[str]] = {}
    for use_case in design.use_cases:
        for requirement in use_case.requirement_ids:
            covering.setdefault(requirement, []).append(use_case.id)
    tags: dict[str, list[str]] = {}
    for item in design.classes:
        tags[f"class:{item.name}"] = list(item.use_case_ids)
        for method in item.methods:
            scenarios = [
                s
                for s in design.scenarios
                if any(m.to == item.name and m.call == method.name for m in s.messages)
            ]
            criteria = method.contract.acceptance_criteria if method.contract else []
            use_cases = [s.use_case_id for s in scenarios]
            for criterion in criteria:
                use_cases += covering.get(criterion.rsplit("-AC", 1)[0], [])
            ids = [*use_cases, *(s.id for s in scenarios), *criteria]
            tags[f"method:{item.name}.{method.name}"] = list(dict.fromkeys(ids))
    return tags


def tag_choices(design: DesignModel) -> dict[str, list[str]]:
    """For a method without a fixed tag: at least one of its class's use cases."""
    fixed = expected_tags(design)
    return {
        f"method:{c.name}.{m.name}": list(c.use_case_ids)
        for c in design.classes
        for m in c.methods
        if not fixed[f"method:{c.name}.{m.name}"]
    }


def _known_ids(design: DesignModel) -> set[str]:
    known = {u.id for u in design.use_cases} | {s.id for s in design.scenarios}
    known |= {a.id for a in design.activities}
    for use_case in design.use_cases:
        known |= set(use_case.requirement_ids)
    for item in design.classes:
        for method in item.methods:
            if method.contract:
                known |= set(method.contract.acceptance_criteria)
                known |= {c.rsplit("-AC", 1)[0] for c in method.contract.acceptance_criteria}
    return known


# ---------------------------------------------------------------- compare


CONSTRUCTORS = {"constructor", "__init__", "new"}


def _same_call(made: str, wanted: str) -> bool:
    """A scenario message to "constructor" is `new X()` in JS/TS (found in the step 19
    check: no code could satisfy it, so the Developer contorted the code)."""
    return made == wanted or (made in CONSTRUCTORS and wanted in CONSTRUCTORS)


def _is_public(name: str) -> bool:
    return not name.startswith("_") and name != "constructor"  # JS/TS (step 19)


def _names(type_text: str | None) -> set[str]:
    """Every name in a type: Repo | None, list[Book], Optional[Repo]."""
    return set(re.findall(r"[A-Za-z_]\w*", type_text or ""))


def _error_classes(design: DesignModel) -> set[str]:
    """Exceptions a contract names, such as NotAvailable: they belong in the code."""
    found: set[str] = set()
    for item in design.classes:
        for method in item.methods:
            for text in method.contract.errors if method.contract else []:
                found |= set(re.findall(r"\b[A-Z]\w*", text))
    return found


def _family(design: DesignModel) -> dict[str, set[str]]:
    """Each class with its parents and children: a call on an interface reaches them."""
    family = {c.name: {c.name} for c in design.classes}
    for item in design.classes:
        for relation in item.relations:
            if relation.type in ("inheritance", "realization") and relation.target in family:
                family[item.name].add(relation.target)
                family[relation.target].add(item.name)
    return family


def _compare_class(item: ClassDef, code: ClassInfo, tags, known, choices) -> list[Difference]:
    found: list[Difference] = []
    methods = {m.name: m for m in code.methods}
    attributes = {a.name for a in code.attributes}
    wanted = {m.name for m in item.methods}
    drawn = {a.name for a in item.attributes}
    for attribute in item.attributes:
        if attribute.name not in attributes and attribute.name not in methods:  # a @property
            element = f"attribute:{item.name}.{attribute.name}"
            found.append(
                Difference(
                    "attribute_missing",
                    element,
                    f"Attribute {item.name}.{attribute.name} is in the design but not the code.",
                )
            )
    for method in item.methods:
        element = f"method:{item.name}.{method.name}"
        written = methods.get(method.name)
        if written is None:
            found.append(
                Difference(
                    "method_missing",
                    element,
                    f"Method {item.name}.{method.name} is in the design but not the code.",
                )
            )
            continue
        design_params = [p.name for p in method.params]
        code_params = [p.name.lstrip("*") for p in written.params]
        if design_params != code_params:
            found.append(
                Difference(
                    "parameters_differ",
                    element,
                    f"{item.name}.{method.name}: the parameters differ: design "
                    f"({', '.join(design_params)}), code ({', '.join(code_params)}).",
                )
            )
        found += _compare_tags(element, f"{item.name}.{method.name}", written.tags, tags, known)
        options = choices.get(element)
        if options and not set(options) & set(written.tags):
            found.append(
                Difference(
                    "tag_missing",
                    element,
                    f"{item.name}.{method.name}: the trace tag needs one of {', '.join(options)}.",
                )
            )
    for name in methods:
        if _is_public(name) and name not in wanted and name not in drawn:
            found.append(
                Difference(
                    "method_extra",
                    f"method:{item.name}.{name}",
                    f"Method {item.name}.{name} is in the code but not the design.",
                )
            )
    found += _compare_tags(f"class:{item.name}", item.name, code.tags, tags, known)
    return found


def _compare_tags(element: str, name: str, written, tags, known) -> list[Difference]:
    found = []
    missing = [t for t in tags.get(element, []) if t not in written]
    if missing:
        found.append(
            Difference("tag_missing", element, f"{name}: the trace tag lacks {', '.join(missing)}.")
        )
    unknown = [t for t in written if t not in known]
    if unknown:
        found.append(
            Difference(
                "tag_unknown",
                element,
                f"{name}: the trace tag names IDs that aren't in the design: {', '.join(unknown)}.",
            )
        )
    return found


def _returned_type(origin: str, design_class: ClassDef, in_design) -> set[str]:
    """What a variable holds if it comes from self.repo.find(): the design's return type."""
    owner, method = origin.split(".", 1)
    if owner == "self":
        owners = [design_class]
    else:
        attribute = next((a for a in design_class.attributes if a.name == owner), None)
        kinds = _names(attribute.type) if attribute else set()
        owners = [in_design[k] for k in kinds if k in in_design]
    for item in owners:
        for candidate in item.methods:
            if candidate.name == method:
                return _names(candidate.returns) - {"None", "Optional"}
    return set()


def class_named(attribute: str, classes) -> str | None:
    """The class an attribute is named after: deckService, _deck_service and #deckService
    are a DeckService; deckRepo and repository a DeckRepository if no other class's name
    starts or ends that way. Any other name tells no class (an unknown attribute)."""
    key = _plain(attribute)
    names = {c: _plain(c) for c in classes}
    exact = [c for c, name in names.items() if name == key]
    if exact:
        return exact[0]
    near = [c for c, name in names.items() if name.startswith(key) or name.endswith(key)]
    return near[0] if len(key) >= 4 and len(near) == 1 else None


def _plain(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _running(sender: ClassInfo, asked: set[str]):
    """The methods running in this scenario: what the class was asked to do, and the
    helpers those call on self. Found in the step 13 check: looking at the whole class,
    return_book "called" save_loan because borrow did. Without any: the whole class."""
    methods = {m.name: m for m in sender.methods}
    pending = [n for n in asked if n in methods]
    if not pending:
        return sender.methods
    seen: set[str] = set()
    while pending:
        name = pending.pop()
        if name not in seen:
            seen.add(name)
            pending += [
                c.method for c in methods[name].calls if c.via == "self" and c.method in methods
            ]
    return [methods[n] for n in seen]


def _calls_it(
    sender: ClassInfo,
    design_class: ClassDef,
    target: str,
    call: str,
    family,
    in_design,
    asked: set[str],
) -> bool:
    """Does a method running in this scenario call `call` on something of type `target`?"""
    wanted = family.get(target, {target})
    attribute_types = {a.name: _names(a.type) for a in design_class.attributes}
    for method in _running(sender, asked):
        for made in method.calls:
            if not _same_call(made.method, call):
                continue
            if made.via == "self":
                types = {sender.name}
            elif made.via == "attribute":
                types = attribute_types.get(made.target) or _names(made.target_type)
                if not types and (named := class_named(made.target, in_design)):
                    # F5 (2026-12-10 run): this.deckService.listDecks() in JS, where the
                    # attribute has no type and the design only a relation, was "never
                    # called" (a local alias passed). Its name tells the class.
                    types = {named}
            else:
                types = _names(made.target_type)
                if not types and made.origin:
                    types = _returned_type(made.origin, design_class, in_design)
                if not types:  # a variable whose type nothing shows: benefit of the doubt
                    return True
            if types & wanted:
                return True
    return False


def _compare_scenarios(design: DesignModel, classes: dict[str, ClassInfo]) -> list[Difference]:
    found: list[Difference] = []
    actors = {a.name for a in design.actors}
    in_design = {c.name: c for c in design.classes}
    family = _family(design)
    for scenario in design.scenarios:
        current: dict[str, str] = {}  # the method each class was last asked to run
        asked: dict[str, set[str]] = {}  # all it was asked to run so far
        for message in scenario.messages:
            sender, receiver, call = message.from_, message.to, message.call
            if receiver in classes:
                if sender in actors:
                    if call not in {
                        m.name for m in classes[receiver].methods if _is_public(m.name)
                    }:
                        found.append(
                            Difference(
                                "entry_missing",
                                scenario.id,
                                f"{scenario.id}: {sender} calls {receiver}.{call}, but the code "
                                "has no such public method.",
                                scenario.id,
                            )
                        )
                elif sender in classes and sender in in_design:
                    if not _calls_it(
                        classes[sender],
                        in_design[sender],
                        receiver,
                        call,
                        family,
                        in_design,
                        asked.get(sender, set()),
                    ):
                        who = f"{sender}.{current[sender]}" if sender in current else sender
                        found.append(
                            Difference(
                                "call_missing",
                                scenario.id,
                                f"{scenario.id}: {who} never calls {receiver}.{call}.",
                                scenario.id,
                            )
                        )
            current[receiver] = call
            asked.setdefault(receiver, set()).add(call)
    return found


def compare(design: DesignModel, code: CodeStructure) -> list[Difference]:
    """Every difference between the design and the code. Empty: they match. A language
    without structure reading has nothing to compare (the UI shows a note)."""
    if not code.supported:
        return []
    found = [Difference("syntax", p.split(":", 1)[0], p) for p in code.problems]
    classes: dict[str, ClassInfo] = {}
    for item in sorted(code.classes, key=lambda c: not c.top_level):  # top-level ones first
        classes.setdefault(item.name, item)
    tags, known, choices = expected_tags(design), _known_ids(design), tag_choices(design)
    wanted = {c.name for c in design.classes}
    for item in design.classes:
        if item.name in classes:
            found += _compare_class(item, classes[item.name], tags, known, choices)
        else:
            found.append(
                Difference(
                    "class_missing",
                    f"class:{item.name}",
                    f"Class {item.name} is in the design but not the code.",
                )
            )
    allowed = _error_classes(design)
    for name, item in classes.items():
        # A class inside a class or function (Django's Meta, ...) is a detail of that one.
        if name not in wanted and name not in allowed and _is_public(name) and item.top_level:
            found.append(
                Difference(
                    "class_extra",
                    f"class:{name}",
                    f"Class {name} is in the code but not the design.",
                )
            )
    return (
        found
        + _compare_scenarios(design, classes)
        + compare_routes(design, code)
        + _shared_state(code)
    )


def _shared_state(code: CodeStructure) -> list[Difference]:
    """Step 49 (K5): web handlers that set a module-level variable."""
    found, seen = [], set()
    for state in code.shared_state:
        if (state.file, state.handler, state.name) in seen:
            continue
        seen.add((state.file, state.handler, state.name))
        found.append(
            Difference(
                "shared_state",
                f"state:{state.file}:{state.name}",
                f"{state.file}:{state.line}: {state.handler} sets the module-level "
                f"{state.name}. Every visitor shares it, so one visitor's state (who is signed "
                "in, say) becomes everyone's. Keep it per visitor: in the session or the "
                "request.",
            )
        )
    return found


# ---------------------------------------------------------------- the API contract


def compare_routes(design: DesignModel, code: CodeStructure) -> list[Difference]:
    """Step 37: the design's endpoints against the routes the code declares, by method and
    path (parameters blanked: /books/{id} = /books/<int:id> = /books/:id). Only for a
    design with endpoints: older designs have none, and every route would be "extra"."""
    from app.core.diagram_check import is_start_page, path_key, serves_pages

    endpoints = getattr(design, "endpoints", [])
    if not endpoints or not code.supported:
        return []
    pages = serves_pages(design)
    served: dict[tuple[str, str], str] = {}
    for route in code.route_infos:
        for method in route.methods:
            served.setdefault((method, path_key(route.path)), f"{route.file}:{route.line}")
    wanted = {(e.method, path_key(e.path)) for e in endpoints}
    found = []
    for endpoint in endpoints:
        key = (endpoint.method, path_key(endpoint.path))
        if is_start_page(endpoint) and not code.route_infos:
            continue  # a page without a server (a static index.html): missing_page decides
        if key not in served and ("ANY", key[1]) not in served:
            found.append(
                Difference(
                    "endpoint_missing",
                    f"endpoint:{endpoint.id}",
                    f"{endpoint.id} {endpoint.route} is in the design, but no route in the "
                    f"code serves it (handler {endpoint.handler}).",
                )
            )
    for (method, path), where in served.items():
        if method in ("HEAD", "OPTIONS"):
            continue
        matched = (method, path) in wanted or (
            method == "ANY" and any(p == path for _, p in wanted)
        )
        if not matched and pages and path == "/" and method in ("GET", "ANY"):
            # Karla's showcases (K1): the start page counted as "extra" and the Developer
            # was asked to delete it. The design check reports the contract without it.
            continue
        if not matched:
            route = next(r for r in code.route_infos if path_key(r.path) == path)
            found.append(
                Difference(
                    "endpoint_extra",
                    f"route:{method} {route.path}",
                    f"The code serves {method} {route.path} ({where}), which isn't in the "
                    "design's API contract.",
                )
            )
    return found


# ---------------------------------------------------------------- a project's code


def read_structure(folder: Path, design: DesignModel) -> CodeStructure:
    from app.languages import adapter_for

    return adapter_for(design.tech_stack.language).extract_structure(Path(folder) / "src")


def check_folder(folder: Path, design: DesignModel) -> list[Difference]:
    code = read_structure(folder, design)
    folder = Path(folder)
    return (
        compare(design, code)
        + unreachable(folder, design, code)
        + missing_page(folder, design, code)
        + stack_differences(folder, design, code)
    )


# ---------------------------------------------------------------- the page and the stack


def missing_page(folder: Path, design: DesignModel, code: CodeStructure) -> list[Difference]:
    """Step 49 (K10): a design whose interface is web needs a page at /: a route that
    answers GET / or a static index.html. Every first code draft of Karla's three showcases
    lacked it, and each needed a chat round."""
    from app.core.diagram_check import path_key, serves_pages

    if not code.supported or not serves_pages(design):
        return []
    if any(path_key(r.path) == "/" and {"GET", "ANY"} & set(r.methods) for r in code.route_infos):
        return []
    src = folder / "src"
    if src.is_dir() and any(p.is_file() for p in src.rglob("index.html")):
        return []
    return [
        Difference(
            "page_missing",
            "page:/",
            "The design's interface is web, but nothing serves the page at /: no route "
            "answers GET / and there is no index.html in src/. Add the page a browser opens.",
        )
    ]


# Step 49 (K11): what shows that the code uses the design's database server or framework:
# one of these packages in the dependency file or in an import. Names the check doesn't
# know aren't checked, and neither is SQLite: it is a file inside the program, needs no
# server, and Python has it built in (our own example keeps its data in memory although
# its design says SQLite, "in this small example").
_STACK = {
    "database": [
        (("postgres",), "PostgreSQL",
         ("psycopg", "psycopg2", "asyncpg", "pg8000", "pg", "postgres", "pg-promise")),
        (("mysql", "mariadb"), "MySQL or MariaDB",
         ("pymysql", "mysqlclient", "MySQLdb", "mysql", "aiomysql", "mysql2", "mariadb")),
        (("mongo",), "MongoDB", ("pymongo", "motor", "mongodb", "mongoose")),
        (("redis",), "Redis", ("redis", "ioredis")),
    ],
    "framework": [
        (("flask",), "Flask", ("flask",)),
        (("fastapi",), "FastAPI", ("fastapi",)),
        (("django",), "Django", ("django",)),
        (("express",), "Express", ("express",)),
    ],
}  # fmt: skip
_IMPORT_LINE = re.compile(r"^\s*(import|from)\b.*$|^.*\brequire\s*\(.*$", re.MULTILINE)


def stack_differences(folder: Path, design: DesignModel, code: CodeStructure) -> list[Difference]:
    """Step 49 (K11): the design's database and framework against the code's dependencies
    and imports. Karla's large project: the design said PostgreSQL (D-002), the code kept
    JSON files, and nothing noticed."""
    from app.languages import adapter_for
    from app.languages.generic import UnknownToolchain

    if not code.supported:
        return []
    adapter = adapter_for(design.tech_stack.language)
    try:
        dependency_file = adapter.dependency_file()
    except UnknownToolchain:
        return []
    dependencies = folder / dependency_file
    texts = (
        [dependencies.read_text(encoding="utf-8", errors="replace")]
        if dependencies.is_file()
        else []
    )
    src = folder / "src"
    for path in sorted(src.rglob("*")) if src.is_dir() else []:
        if path.suffix in adapter.file_extensions and path.is_file() and not path.is_symlink():
            text = path.read_text(encoding="utf-8", errors="replace")
            texts += [m.group(0) for m in _IMPORT_LINE.finditer(text)]
    evidence = "\n".join(texts)
    found = []
    for key, choices in _STACK.items():
        chosen = (getattr(design.tech_stack, key) or "").lower()
        for words, label, packages in choices:
            if not any(word in chosen for word in words):
                continue
            if not any(
                re.search(rf"(?<![\w.@/-]){re.escape(p)}(?!\w)", evidence, re.IGNORECASE)
                for p in packages
            ):
                found.append(
                    Difference(
                        "stack_differs",
                        f"stack:{key}",
                        f"The design's tech stack names the {key} "
                        f"{getattr(design.tech_stack, key)}, but the code doesn't use it: no "
                        f"{label} package in {dependency_file} and no import of one in src/.",
                    )
                )
            break
    return found


def _calls_to_others(design: DesignModel, code: CodeStructure, cls: str, call: str) -> int:
    """Calls of a same-named method of ANOTHER class (LibraryController.return_book calls
    self.loans.return_book): they don't reach `cls`."""
    others = {c.name for c in design.classes if any(m.name == call for m in c.methods)} - {cls}
    in_design = {c.name: c for c in design.classes}
    count = 0
    for item in code.classes:
        design_class = in_design.get(item.name)
        types_of = {a.name: _names(a.type) for a in design_class.attributes} if design_class else {}
        for method in item.methods:
            for made in method.calls:
                if made.method != call:
                    continue
                if made.via == "self":
                    types = {item.name}
                elif made.via == "attribute":
                    types = types_of.get(made.target) or _names(made.target_type)
                    if not types and (named := class_named(made.target, in_design)):
                        types = {named}
                else:
                    types = _names(made.target_type)
                if types and types <= others:
                    count += 1
    return count


# Decorators that don't hand a method to a framework: the method still needs a caller.
_PLAIN_DECORATORS = re.compile(
    r"@(staticmethod|classmethod|property|abstractmethod|override|cached_property|"
    r"functools\.\w+|\w+\.setter)\b"
)


def _framework_dispatched(folder: Path, cls: str, call: str, code: CodeStructure) -> bool:
    """A method with a decorator (NestJS @Post(), a route or command decorator) is called
    by its framework, which no source line shows. Found in the review of the larger
    showcase: every controller method of a decorator framework was reported."""
    for item in code.classes:
        if item.name != cls:
            continue
        method = next((m for m in item.methods if m.name == call), None)
        path = next((p for p in (folder / "src" / item.file, folder / item.file) if p.is_file()),
                    None)  # fmt: skip
        if method is None or path is None:
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        # Its first line may be the decorator itself (TypeScript), or the decorators are
        # right above it, a closing ")" ending one that spans several lines.
        first = lines[method.line - 1].strip() if method.line <= len(lines) else ""
        above = [
            line.strip()
            for line in reversed(lines[max(0, method.line - 13) : method.line - 1])
            if line.strip() and not line.strip().startswith(("#", "//", "*", "/*"))
        ]
        if first.startswith("@") and not _PLAIN_DECORATORS.match(first):
            return True
        inside = False  # inside a decorator over several lines
        for text in above:
            if text.startswith("@"):
                if not _PLAIN_DECORATORS.match(text):
                    return True
                inside = False
            elif text.startswith((")", "]", "}")) and not inside:
                inside = True
            elif not inside:
                break
            elif text.endswith((":", ";", "{", "}")):
                break
    return False


def unreachable(folder: Path, design: DesignModel, code: CodeStructure) -> list[Difference]:
    """Methods an actor calls in a scenario (the program's entry points) that nothing in the
    program calls: no route, command, or handler reaches them. Found in the check after
    step 21: create_driver_token existed and its tests passed (they call it directly), but
    no route led to it, so a dispatcher could never use it."""
    if not code.supported:
        return []
    from app.languages import adapter_for

    actors = {a.name for a in design.actors}
    entries: dict[tuple[str, str], tuple[str, str]] = {}
    for scenario in design.scenarios:
        for message in scenario.messages:
            if message.from_ in actors:
                entries.setdefault((message.to, message.call), (scenario.id, message.from_))
    # Only public methods: a scenario entry to __init__ or a private method is reported once,
    # as "entry_missing" (review of the larger showcase: it was reported twice).
    have = {c.name: {m.name for m in c.methods if _is_public(m.name)} for c in code.classes}
    if not any(call in have.get(cls, set()) for cls, call in entries):
        return []
    suffixes = adapter_for(design.tech_stack.language).file_extensions
    src = folder / "src"
    text = "\n".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in sorted(src.rglob("*"))
        if path.suffix in suffixes and path.is_file() and not path.is_symlink()
    )
    found = []
    for (cls, call), (scenario, actor) in entries.items():
        if call not in have.get(cls, set()):
            continue  # missing altogether: "entry_missing" says so
        if _framework_dispatched(folder, cls, call, code):
            continue
        # "#?": a JS private call (this.#returnBook()) counts too, as _calls_to_others
        # subtracts it (review of the larger showcase).
        mentioned = len(re.findall(rf"\.\s*#?{re.escape(call)}\b", text))
        if mentioned <= _calls_to_others(design, code, cls, call):
            found.append(
                Difference(
                    "entry_unreachable",
                    f"method:{cls}.{call}",
                    f"{scenario}: {actor} calls {cls}.{call}, but nothing in the program calls "
                    "it: no route, command, or handler leads to it.",
                    scenario,
                )
            )
    return found


def _accepted_path(ws: Workspace) -> Path:
    return ws.root / PROPOSALS_DIR / ACCEPTED_FILE


def accepted_differences(ws: Workspace) -> dict[str, Any]:
    """What the developer accepted, for the design that is approved now: a new design
    approval is a new decision, so the old acceptance doesn't carry over."""
    nothing: dict[str, Any] = {"differences": [], "note": ""}
    try:
        data = json.loads(_accepted_path(ws).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return nothing
    if data.get("design") != ws.load_state().approved_commits.get("design"):
        return nothing
    return data


# A line number in a message ("src/app.py:12: …", "(src/routes.ts:40)") moves with every
# edit above it; an accepted difference is still the same one (step 51, KS4).
_LINE_NUMBER = re.compile(r"(\.[A-Za-z0-9]{1,6}):\d+(?::\d+)?")


def difference_key(message: str) -> str:
    """A difference's message without its line numbers: what an acceptance is matched by."""
    return _LINE_NUMBER.sub(r"\1", message)


def accepted_keys(ws: Workspace) -> set[str]:
    """The accepted differences, matched without their line numbers (`difference_key`)."""
    return {difference_key(m) for m in accepted_differences(ws)["differences"]}


def is_accepted(difference: Difference, keys: set[str]) -> bool:
    """A syntax error is never accepted: the file wouldn't run."""
    return difference.kind != "syntax" and difference_key(difference.message) in keys


def accept_differences(ws: Workspace, differences: list[Difference], note: str = "") -> None:
    """The developer accepts these differences for the approval (saved as a note)."""
    path = _accepted_path(ws)
    path.parent.mkdir(exist_ok=True)
    data = {
        "differences": [d.message for d in differences if d.kind != "syntax"],
        "note": note.strip(),
        "design": ws.load_state().approved_commits.get("design"),
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    write_atomically(path, json.dumps(data, indent=2, ensure_ascii=False))


def open_differences(ws: Workspace) -> list[Difference]:
    """The differences the developer hasn't accepted. A file that can't even be parsed
    can't be accepted: it wouldn't run."""
    design = ws.read_design()
    if design is None:
        return []
    accepted = accepted_keys(ws)
    return [d for d in check_folder(ws.root, design) if not is_accepted(d, accepted)]


def _approval_check(ws: Workspace) -> str | None:
    try:
        left = open_differences(ws)
    except WorkspaceError as error:
        return str(error)
    if not left:
        return None
    return (
        f"The code differs from the design in {len(left)} place(s). Fix them, or accept "
        "them in the Code tab."
    )


register_check("code", _approval_check)
