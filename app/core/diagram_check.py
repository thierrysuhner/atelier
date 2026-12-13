"""Deterministic consistency check of the design (P3, C7 "UML diagrams are correct").

All diagrams come from one model, so they can't show different things; this check
finds what the model itself gets wrong: a sequence diagram calling a method that
doesn't exist, a requirement no use case covers, a class in no component, ...

Blocking problems stop the approval of the design; warnings don't.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import replace

from app.core.contradictions import design_conflicts
from app.core.phases import register_check
from app.core.requirements_check import Problem
from app.core.schemas import ActivityStep, DesignModel, IfStep, LoopStep, RequirementsDoc


def check(model: DesignModel | None, requirements: RequirementsDoc | None) -> list[Problem]:
    if model is None:
        return [Problem("no_design", "", "There is no design yet.", blocking=True)]
    problems: list[Problem] = []
    problems += _use_cases(model, requirements)
    problems += _classes(model)
    problems += _scenarios(model)
    problems += _activities(model)
    problems += _deployment(model)
    problems += _contracts(model, requirements)
    problems += _contract_conflicts(model, requirements)
    problems += _scope(model, requirements)
    problems += _endpoints(model)
    problems += _names(model)
    problems += _runtime(model)
    problems += _language(model)
    classes = {c.name for c in model.classes}
    return [replace(p, diagram=_diagram_of(p, classes)) for p in problems]


_DIAGRAM_OF_KIND = {
    "uc_no_requirement": "use_case",
    "unknown_requirement": "use_case",
    "uc_no_actor": "use_case",
    "unknown_actor": "use_case",
    "uncovered_requirement": "use_case",
    "embedded_database_node": "deployment",
    "code_on_database_server": "deployment",
    "database_server_missing": "deployment",
    "duplicate": "use_case",
    "unknown_class": "class",
    "no_component": "class",
    "class_is_node": "class",
    "empty_class": "class",
    "criterion_without_contract": "class",
    "contract_conflict": "class",
    "narrow_scope": "use_case",
    "endpoint_component": "component",
    "endpoint_use_case": "component",
    "endpoint_handler": "component",
    "endpoint_duplicate": "component",
    "endpoint_page": "component",
    "endpoint_response": "component",
    "endpoint_returns": "component",
    "endpoint_uncovered": "component",
    "unknown_criterion": "class",
    "unknown_participant": "sequence",
    "unknown_method": "sequence",
    "actor_and_class": "sequence",
    "empty_branch": "activity",
    "empty_component": "component",
    "unprovided_interface": "component",
    "not_deployed": "deployment",
    "native_package": "deployment",
    "node_flag": "deployment",
}


def _diagram_of(problem: Problem, classes: set[str]) -> str:
    """The diagram a problem shows up in (the Design tab lists it there)."""
    if problem.element.startswith("SC-"):
        return "sequence"
    if problem.element.startswith("ACT-"):
        return "activity"
    if problem.kind in ("unknown_use_case", "unknown_component"):
        return "class" if problem.element in classes else "deployment"
    return _DIAGRAM_OF_KIND.get(problem.kind, "")


def blocking_problem(model: DesignModel | None, requirements: RequirementsDoc | None) -> str | None:
    for problem in check(model, requirements):
        if problem.blocking:
            return problem.message
    return None


def _problem(kind: str, element: str, message: str, blocking: bool = True) -> Problem:
    return Problem(kind, element, message, blocking)


# ---------------------------------------------------------------- use cases


def _use_cases(model: DesignModel, requirements: RequirementsDoc | None) -> list[Problem]:
    problems = []
    actor_ids = {a.id for a in model.actors}
    requirement_ids = {r.id for r in requirements.requirements} if requirements else None
    for uc in model.use_cases:
        if not uc.requirement_ids:
            problems.append(_problem("uc_no_requirement", uc.id, f"{uc.id} covers no requirement."))
        for rid in uc.requirement_ids:
            if requirement_ids is not None and rid not in requirement_ids:
                problems.append(
                    _problem(
                        "unknown_requirement", uc.id, f"{uc.id} covers {rid}, which doesn't exist."
                    )
                )
        if not uc.actors:
            problems.append(
                _problem("uc_no_actor", uc.id, f"{uc.id} has no actor.", blocking=False)
            )
        for actor in uc.actors:
            if actor not in actor_ids:
                problems.append(
                    _problem(
                        "unknown_actor", uc.id, f"{uc.id} names actor {actor}, which doesn't exist."
                    )
                )
    if requirements:
        covered = {rid for uc in model.use_cases for rid in uc.requirement_ids}
        for req in requirements.requirements:
            if req.id not in covered:
                must = req.priority == "must"
                problems.append(
                    _problem(
                        "uncovered_requirement",
                        req.id,
                        f"{req.id} ({req.priority}) is covered by no use case.",
                        blocking=must,
                    )
                )
    return problems


# ---------------------------------------------------------------- classes


def _classes(model: DesignModel) -> list[Problem]:
    problems = []
    names = {c.name for c in model.classes}
    components = {c.name for c in model.components}
    use_cases = {u.id for u in model.use_cases}
    nodes = {n.name.lower() for n in model.deployment_nodes}
    for cls in model.classes:
        for relation in cls.relations:
            if relation.target not in names:
                problems.append(
                    _problem(
                        "unknown_class",
                        cls.name,
                        f"{cls.name} has a {relation.type} to {relation.target}, "
                        "which isn't a class.",
                    )
                )
        if not cls.component:
            problems.append(
                _problem("no_component", cls.name, f"{cls.name} belongs to no component.")
            )
        elif cls.component not in components:
            problems.append(
                _problem(
                    "unknown_component",
                    cls.name,
                    f"{cls.name} belongs to component {cls.component}, which doesn't exist.",
                )
            )
        if cls.name.lower() in nodes:
            # Seen after the provider switch: the deployment node "local" became a class.
            problems.append(
                _problem(
                    "class_is_node",
                    cls.name,
                    f"{cls.name} has the name of a deployment node. Is it really a class?",
                    blocking=False,
                )
            )
        elif cls.kind != "enum" and not cls.attributes and not cls.methods:
            problems.append(
                _problem(
                    "empty_class",
                    cls.name,
                    f"{cls.name} has no attributes and no methods.",
                    blocking=False,
                )
            )
        for uc in cls.use_case_ids:
            if uc not in use_cases:
                problems.append(
                    _problem(
                        "unknown_use_case", cls.name, f"{cls.name} names {uc}, which doesn't exist."
                    )
                )
    return problems


# ---------------------------------------------------------------- scenarios + activities


def _knows(caller, target: str) -> bool:
    """Whether the class diagram lets `caller` reach `target`: a relation, or an
    attribute or parameter of that type (e.g. `repository: LibraryRepository`)."""
    if any(r.target == target for r in caller.relations):
        return True
    types = [a.type for a in caller.attributes]
    types += [p.type for m in caller.methods for p in m.params]
    return any(re.search(rf"\b{re.escape(target)}\b", t) for t in types)


def _scenarios(model: DesignModel) -> list[Problem]:
    problems = []
    classes = {c.name: c for c in model.classes}
    actors = {a.name for a in model.actors}
    actor_ids = {a.name: a.id for a in model.actors}
    use_cases = {u.id: u for u in model.use_cases}
    for scenario in model.scenarios:
        if scenario.use_case_id not in use_cases:
            problems.append(
                _problem(
                    "unknown_use_case",
                    scenario.id,
                    f"{scenario.id} belongs to {scenario.use_case_id}, which doesn't exist.",
                )
            )
        if not scenario.messages:
            problems.append(_problem("empty", scenario.id, f"{scenario.id} has no messages."))
        for n, message in enumerate(scenario.messages, start=1):
            where = f"{scenario.id} step {n}"
            if message.from_ not in classes and message.from_ not in actors:
                problems.append(
                    _problem(
                        "unknown_participant",
                        scenario.id,
                        f"{where}: {message.from_} is neither a class nor an actor.",
                    )
                )
            target = classes.get(message.to)
            if target is None:
                problems.append(
                    _problem(
                        "unknown_participant",
                        scenario.id,
                        f"{where}: {message.to} is not a class (calls go to classes).",
                    )
                )
            elif message.call not in {m.name for m in target.methods}:
                problems.append(
                    _problem(
                        "unknown_method",
                        scenario.id,
                        f"{where} calls {message.to}.{message.call}, which doesn't exist.",
                    )
                )
            # Consistency between the diagrams (P3), and the calls the code will make (P4).
            caller = classes.get(message.from_)
            if (
                caller is not None
                and target is not None
                and message.from_ not in actors
                and caller is not target
                and not _knows(caller, message.to)
            ):
                problems.append(
                    _problem(
                        "call_without_relation",
                        scenario.id,
                        f"{where}: {message.from_} calls {message.to}, but the class diagram "
                        f"has no relation from {message.from_} to {message.to}.",
                        blocking=False,
                    )
                )
            use_case = use_cases.get(scenario.use_case_id)
            if (
                message.from_ in actors
                and use_case is not None
                and actor_ids[message.from_] not in use_case.actors
            ):
                problems.append(
                    _problem(
                        "actor_not_in_use_case",
                        scenario.id,
                        f"{where}: {message.from_} isn't an actor of {use_case.id}.",
                        blocking=False,
                    )
                )
    return problems


def _count_steps(steps: list[ActivityStep]) -> int:
    total = 0
    for step in steps:
        total += 1
        if isinstance(step, IfStep):
            total += _count_steps(step.then) + _count_steps(step.else_)
        elif isinstance(step, LoopStep):
            total += _count_steps(step.do)
    return total


def _empty_branches(steps: list[ActivityStep]) -> bool:
    for step in steps:
        if isinstance(step, IfStep) and (not step.then or _empty_branches(step.then + step.else_)):
            return True
        if isinstance(step, LoopStep) and (not step.do or _empty_branches(step.do)):
            return True
    return False


def _activities(model: DesignModel) -> list[Problem]:
    problems = []
    use_cases = {u.id for u in model.use_cases}
    for activity in model.activities:
        if activity.use_case_id not in use_cases:
            problems.append(
                _problem(
                    "unknown_use_case",
                    activity.id,
                    f"{activity.id} belongs to {activity.use_case_id}, which doesn't exist.",
                )
            )
        if _count_steps(activity.steps) == 0:
            problems.append(_problem("empty", activity.id, f"{activity.id} has no steps."))
        elif _empty_branches(activity.steps):
            # Seen in step 3: the model wrote a whole if/else into one condition.
            problems.append(
                _problem(
                    "empty_branch",
                    activity.id,
                    f"{activity.id} has an if or loop with no steps inside.",
                    blocking=False,
                )
            )
    return problems


# ---------------------------------------------------------------- deployment


_EMBEDDED_DATABASE = re.compile(r"sqlite|json|csv|\bfiles?\b|in[- ]memory|duckdb", re.I)
_DATA_NODE = re.compile(r"sqlite|database|\bdb\b|json|csv|\bfile\b|\bdisk\b|storage", re.I)


def _embedded_database_nodes(model: DesignModel) -> list[Problem]:
    """SQLite or a JSON file runs inside the program. Seen in a real run: drawn as its own
    node, it made the deployment invent a container that only sleeps."""
    database = model.tech_stack.database or ""
    if not _EMBEDDED_DATABASE.search(database) or len(model.deployment_nodes) < 2:
        return []
    return [
        _problem(
            "embedded_database_node",
            node.name,
            f"{node.name}: {database} runs inside the program, so it isn't a deployment node of "
            "its own. Put its components on the node of the program that uses it.",
        )
        for node in model.deployment_nodes
        if _DATA_NODE.search(node.name)
    ]


_SERVER_DATABASE = re.compile(
    r"postgre|mysql|maria|mongo|redis|sql ?server|oracle|cassandra|couch|elastic", re.I
)
_SERVER_NODE = re.compile(r"database|\bdb\b|" + _SERVER_DATABASE.pattern, re.I)


def _code_on_database_servers(model: DesignModel) -> list[Problem]:
    """Found in the check after step 21: with PostgreSQL, the storage component (our
    repository classes) was put on the database server node, but that code runs inside
    the program that talks to the database. The server itself runs none of our code."""
    if not _SERVER_DATABASE.search(model.tech_stack.database or ""):
        return []
    return [
        _problem(
            "code_on_database_server",
            node.name,
            f"{node.name} is the database server, which runs none of our code: "
            f"{', '.join(node.runs)} run(s) inside the program that talks to the database. "
            "Put them on the program's node and leave this node with runs: [].",
        )
        for node in model.deployment_nodes
        if node.runs and _SERVER_NODE.search(node.name) and len(model.deployment_nodes) > 1
    ]


def server_database(model: DesignModel) -> str | None:
    """The tech stack's database if it is a server of its own (PostgreSQL, MySQL, …): it
    needs its own node, and the unit tests' container doesn't have it. None otherwise."""
    database = model.tech_stack.database or ""
    return database if _SERVER_DATABASE.search(database) else None


def _is_server_of(node_name: str, database: str) -> bool:
    """A node for this database: it names the same server, or names none and says
    "database" or "db". Found in the review of PR #17: with PostgreSQL, a node "Redis cache"
    is no PostgreSQL server, nor is "Redis cache database"."""
    # The first server named is the database; another one in the text is beside it
    # (review of PR #17: "PostgreSQL (Redis as cache)" took a Redis node for PostgreSQL).
    main = _SERVER_DATABASE.search(database)
    named = {name.lower().replace(" ", "") for name in _SERVER_DATABASE.findall(node_name)}
    if re.search(r"\bpg\b", node_name, re.I):  # the usual short name of PostgreSQL
        named.add("postgre")
    if named:
        return main is not None and main.group(0).lower().replace(" ", "") in named
    return bool(re.search(r"database|\bdb\b", node_name, re.I))


def _missing_database_server(model: DesignModel) -> list[Problem]:
    """Found in the comparison on Claude (2026-12-11): bike-parts-api had PostgreSQL but one
    node only, so DevOps could start no database (no service may be added to the design's
    nodes) and put PostgreSQL into the program's container."""
    database = server_database(model)
    if not database or not model.deployment_nodes:
        return []
    if any(_is_server_of(node.name, database) for node in model.deployment_nodes):
        return []
    return [
        _problem(
            "database_server_missing",
            "deployment",
            f"{database} runs as a server of its own, but no deployment node is that server, "
            "so the deployment would start none and the program has nothing to connect to. "
            f'Add a node for it (for example "{database} database server", runs: []).',
        )
    ]


def _deployment(model: DesignModel) -> list[Problem]:
    problems = _embedded_database_nodes(model) + _code_on_database_servers(model)
    problems += _missing_database_server(model)
    components = {c.name for c in model.components}
    deployed: set[str] = set()
    for node in model.deployment_nodes:
        for component in node.runs:
            if component not in components:
                problems.append(
                    _problem(
                        "unknown_component",
                        node.name,
                        f"Node {node.name} runs {component}, which isn't a component.",
                    )
                )
            deployed.add(component)
    used = {c.component for c in model.classes}
    for component in model.components:
        if component.name not in deployed:
            problems.append(
                _problem(
                    "not_deployed",
                    component.name,
                    f"Component {component.name} runs on no deployment node.",
                )
            )
        if component.name not in used:
            problems.append(
                _problem(
                    "empty_component",
                    component.name,
                    f"Component {component.name} contains no class.",
                    blocking=False,
                )
            )
    provided = {i for c in model.components for i in c.provides}
    for component in model.components:
        for interface in component.requires:
            if interface not in provided:
                problems.append(
                    _problem(
                        "unprovided_interface",
                        component.name,
                        f"Component {component.name} requires {interface}, which no component "
                        "provides.",
                        blocking=False,
                    )
                )
    return problems


# ---------------------------------------------------------------- contracts


def _contracts(model: DesignModel, requirements: RequirementsDoc | None) -> list[Problem]:
    """Every acceptance criterion must reach the code through a method contract (R4)."""
    problems = []
    referenced: dict[str, list[str]] = {}
    for cls in model.classes:
        for method in cls.methods:
            if method.contract:
                for criterion in method.contract.acceptance_criteria:
                    referenced.setdefault(criterion, []).append(f"{cls.name}.{method.name}")
    if requirements is None:
        return problems
    known = {c.id: r for r in requirements.requirements for c in r.acceptance_criteria}
    for criterion, methods in sorted(referenced.items()):
        if criterion not in known:
            problems.append(
                _problem(
                    "unknown_criterion",
                    methods[0],
                    f"The contract of {methods[0]} names {criterion}, which doesn't exist.",
                )
            )
    # In scope = a must requirement, or one a use case covers. Its criteria must reach
    # the code (step 8: approval needs every criterion in a contract). A should/could
    # requirement no use case covers is deliberately left out: a warning only.
    covered = {r for uc in model.use_cases for r in uc.requirement_ids}
    for criterion, req in known.items():
        if criterion not in referenced:
            problems.append(
                _problem(
                    "criterion_without_contract",
                    criterion,
                    f"{criterion} is in no method contract, so the code won't know about it.",
                    blocking=req.priority == "must" or req.id in covered,
                )
            )
    return problems


def _contract_conflicts(model: DesignModel, requirements: RequirementsDoc | None) -> list[Problem]:
    """Step 36: contracts that can't all hold, with each other or with the criteria (Z3)."""
    problems = []
    for conflict in design_conflicts(requirements, model):
        method = next(s.source for s in conflict.statements if "(" in s.source)
        problems.append(
            _problem("contract_conflict", method.split(" (")[0], conflict.message(), False)
        )
    return problems


# "every page", "all actions", "each request": a requirement meant for the whole system.
_EVERYWHERE = re.compile(
    r"\b(?:every|all|each|any)\s+(?:\w+\s+)?(?P<what>pages?|actions?|requests?|endpoints?|"
    r"screens?|changes?|operations?|use cases?|forms?|inputs?|calls?|routes?|views?|"
    r"accesse?s?|users?|data)\b",
    re.IGNORECASE,
)


def _scope(model: DesignModel, requirements: RequirementsDoc | None) -> list[Problem]:
    """Step 36: a non-functional requirement that says it applies everywhere ("all pages need
    a login") but is linked to only one use case of several. Linked to none is already
    "covered by no use case"."""
    if requirements is None or len(model.use_cases) < 3:
        return []
    problems = []
    for req in requirements.requirements:
        if req.type != "non-functional":
            continue
        linked = [uc.id for uc in model.use_cases if req.id in uc.requirement_ids]
        found = _EVERYWHERE.search(f"{req.title}. {req.description}")
        if found and len(linked) == 1:
            problems.append(
                _problem(
                    "narrow_scope",
                    req.id,
                    f'{req.id} applies to "{found.group(0)}", but only {linked[0]} covers it. '
                    "Link the other use cases it applies to.",
                    blocking=False,
                )
            )
    return problems


# ---------------------------------------------------------------- the API contract


# ---------------------------------------------------------------- the runtime

# "Single local user, no login" and "offers no registration, sign-in, or user accounts"
# (the whole-project flow's to-do list) name no sign-in: a "no" counts to the end of its
# sentence, unless "but", "except", "only", or "however" comes first.
_NEGATION = re.compile(r"\b(no|without|not|never|nor)\b", re.IGNORECASE)
_TURN = re.compile(r"[.;:!?]|\b(but|except|only|however)\b", re.IGNORECASE)


def negated(text: str, start: int) -> bool:
    """A "no", "without", ... before `start` in the same part of the sentence."""
    window = text[max(0, start - 80) : start]
    negations = list(_NEGATION.finditer(window))
    return bool(negations) and not _TURN.search(window[negations[-1].end() :])


# Package names that are also everyday words of a tech stack ("a page with an HTML canvas",
# review of PR #14): only package.json can tell them, and its check does.
_COMMON_WORDS = {"canvas", "sharp"}


def _language(model: DesignModel) -> list[Problem]:
    """A language whose code and tests can't run here stops the design. Found in the
    ski-app run (2026-12-11): Dart went through P1–P4, and the tests failed only in P5."""
    from app.languages import is_runnable, runnable_languages

    language = model.tech_stack.language.strip()
    if not language or is_runnable(language):
        return []
    return [
        _problem(
            "unrunnable_language",
            "tech_stack",
            f"{language} can't be built or tested here: there is no image or test command for "
            f"it. Choose one of {', '.join(runnable_languages())} (the first three are fully "
            "supported) and record it in the tech stack decision.",
        )
    ]


def _runtime(model: DesignModel) -> list[Problem]:
    """What the tech stack asks of Node that Atelier's Node can't do or doesn't need.
    Found in the 2026-12-10 run (F7): the design chose better-sqlite3, whose native
    binding is never built (packages are installed without install scripts), and then
    asked for --experimental-sqlite, which Node 22.23 doesn't need."""
    from app.languages import base_name
    from app.languages.javascript import NATIVE_PACKAGES, NODE_VERSION

    if base_name(model.tech_stack.language) not in ("javascript", "typescript"):
        return []
    stack = model.tech_stack
    text = " ".join(filter(None, (stack.framework, stack.database, stack.interface)))
    problems = []
    for name, instead in NATIVE_PACKAGES.items():
        if name in _COMMON_WORDS:
            continue
        found = re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text, re.IGNORECASE)
        if found and not negated(text, found.start()):
            problems.append(
                _problem(
                    "native_package",
                    "tech_stack",
                    f"The tech stack names {name}, which compiles native code when it is "
                    "installed; Atelier installs packages without install scripts, so it would "
                    f"fail when it is loaded. Use {instead} instead.",
                )
            )
    if "--experimental-sqlite" in text:
        problems.append(
            _problem(
                "node_flag",
                "tech_stack",
                f"The tech stack asks for --experimental-sqlite, but Atelier runs Node "
                f"{NODE_VERSION}, where node:sqlite works without a flag: leave it out.",
                blocking=False,
            )
        )
    return problems


def path_key(path: str) -> str:
    """A path with its parameters blanked, the same for /books/{id}, /books/<int:id> (Flask)
    and /books/:id (Express)."""
    path = re.sub(r"\{[^}]*\}|<[^>]*>|:[A-Za-z_]\w*", "{}", path.strip())
    return path.rstrip("/") or "/"


# Step 49 (K1): an interface people use in a browser. "web" alone counts; "web API" or
# "REST" counts only when a browser, a page, or a UI is named too.
_PAGE_WORDS = {"web", "html", "browser", "page", "pages", "website", "webapp", "ui", "gui",
               "frontend"}  # fmt: skip
_UI_WORDS = _PAGE_WORDS - {"web"}
_API_WORDS = {"api", "rest", "json", "http"}


def serves_pages(model: DesignModel) -> bool:
    """Step 49 (K1, K10): the design's interface is a browser page, so the program must
    serve one at /: the contract has GET / answering html, and the code serves it."""
    words = set(re.findall(r"[a-z]+", (model.tech_stack.interface or "").lower()))
    if not words & _PAGE_WORDS:
        return False
    return bool(words & _UI_WORDS) or not words & _API_WORDS


def is_start_page(endpoint) -> bool:
    return (
        endpoint.method == "GET"
        and path_key(endpoint.path) == "/"
        and endpoint.response.strip().lower() == "html"
    )


def _endpoints(model: DesignModel) -> list[Problem]:
    """Step 37: every endpoint belongs to a component and a use case, its handler exists,
    and no two share a method and path. Step 49: a web design has its start page in the
    contract, and the contract still fits the design after a change. Nothing for a design
    without endpoints."""
    endpoints = getattr(model, "endpoints", [])
    if not endpoints:
        return []
    problems = []
    components = {c.name for c in model.components}
    use_cases = {u.id for u in model.use_cases}
    methods = {f"{c.name}.{m.name}" for c in model.classes for m in c.methods}
    seen: dict[tuple[str, str], str] = {}
    for endpoint in endpoints:
        where = f"{endpoint.id} ({endpoint.route})"
        if endpoint.component not in components:
            problems.append(_problem("endpoint_component", endpoint.id,
                                     f"{where} belongs to component {endpoint.component!r}, "
                                     "which doesn't exist."))  # fmt: skip
        if not endpoint.use_case_ids:
            problems.append(_problem("endpoint_use_case", endpoint.id,
                                     f"{where} serves no use case."))  # fmt: skip
        for uc in endpoint.use_case_ids:
            if uc not in use_cases:
                problems.append(_problem("endpoint_use_case", endpoint.id,
                                         f"{where} names {uc}, which doesn't exist."))  # fmt: skip
        if endpoint.handler not in methods:
            problems.append(_problem("endpoint_handler", endpoint.id,
                                     f"{where} is served by {endpoint.handler}, which isn't a "
                                     "method in the design."))  # fmt: skip
        key = (endpoint.method, path_key(endpoint.path))
        if key in seen:
            problems.append(_problem("endpoint_duplicate", endpoint.id,
                                     f"{endpoint.id} and {seen[key]} are both "
                                     f"{endpoint.route}."))  # fmt: skip
        seen.setdefault(key, endpoint.id)
    if serves_pages(model) and not any(is_start_page(e) for e in endpoints):
        # Karla's showcases (K1): the contract had only the JSON endpoints, so the code's
        # start page was "extra" and the structure check asked to delete it.
        problems.append(_problem("endpoint_page", "",
                                 "The interface is web, but the API contract has no start "
                                 "page: add GET / answering html (the page a browser opens "
                                 "first)."))  # fmt: skip
    return problems + _stale_contract(model)


# Capitalized names in a response that aren't classes of the design but aren't wrong.
_GENERIC_TYPES = {
    "List", "Dict", "Optional", "Any", "Set", "Tuple", "Union", "None", "True", "False",
    "String", "Number", "Boolean", "Array", "Record", "Promise", "Object", "Map", "Date",
    "DateTime", "Datetime", "Decimal", "UUID", "JSON",
}  # fmt: skip
_STALE = "the contract may be out of date: write it again in the Design tab (API)."


def _stale_contract(model: DesignModel) -> list[Problem]:
    """Step 49 (K2): a design fix changed a method, a type, or added an entry point, and
    the contract stayed as it was (the Architect keeps the endpoints when it changes the
    design). Warnings: the Reviewer and the contract mode see them."""
    problems = []
    classes = {c.name for c in model.classes}
    returns = {f"{c.name}.{m.name}": m.returns or "" for c in model.classes for m in c.methods}
    for endpoint in model.endpoints:
        response = endpoint.response.strip()
        if response.lower() in ("html", "redirect", "none", ""):
            continue
        named = set(re.findall(r"[A-Za-z_]\w*", response))
        unknown = sorted(n for n in named if n[:1].isupper() and n not in classes | _GENERIC_TYPES)
        if unknown:
            problems.append(_problem("endpoint_response", endpoint.id,
                                     f"{endpoint.id} ({endpoint.route}) answers {response}, but "
                                     f"the design has no class {', '.join(unknown)}: {_STALE}",
                                     blocking=False))  # fmt: skip
            continue
        wanted = named & classes
        given = set(re.findall(r"[A-Za-z_]\w*", returns.get(endpoint.handler, ""))) & classes
        if wanted and given and not wanted & given:
            problems.append(_problem("endpoint_returns", endpoint.id,
                                     f"{endpoint.id} ({endpoint.route}) answers {response}, but "
                                     f"its handler {endpoint.handler} returns "
                                     f"{returns[endpoint.handler]}: {_STALE}",
                                     blocking=False))  # fmt: skip
    served = {e.handler for e in model.endpoints}
    owners = {h.split(".", 1)[0] for h in served}
    actors = {a.name for a in model.actors}
    reported: set[str] = set()
    for scenario in model.scenarios:
        for message in scenario.messages:
            handler = f"{message.to}.{message.call}"
            if (message.from_ in actors and message.to in owners and handler not in served
                    and handler in returns and handler not in reported):  # fmt: skip
                reported.add(handler)
                problems.append(_problem("endpoint_uncovered", f"method:{handler}",
                                         f"{scenario.id}: {message.from_} calls {handler}, but "
                                         f"no endpoint leads to it: {_STALE}",
                                         blocking=False))  # fmt: skip
    return problems


# ---------------------------------------------------------------- names


def _names(model: DesignModel) -> list[Problem]:
    """Duplicates the schema allows but the diagrams can't show clearly."""
    problems = []
    for name, count in Counter(u.name.lower() for u in model.use_cases).items():
        if count > 1:
            problems.append(_problem("duplicate", name, f"Two use cases are called '{name}'."))
    for name, count in Counter(a.name for a in model.actors).items():
        if count > 1:
            problems.append(_problem("duplicate", name, f"Two actors are called '{name}'."))
    classes = {c.name for c in model.classes}
    for actor in model.actors:
        if actor.name in classes:  # common: a Member uses the system, and it stores Members
            problems.append(
                _problem(
                    "actor_and_class",
                    actor.name,
                    f"'{actor.name}' is both an actor and a class; in sequence diagrams it "
                    "means the actor.",
                    blocking=False,
                )
            )
    return problems


# ---------------------------------------------------------------- approval


def _approval_check(ws) -> str | None:
    from app.core.workspace import WorkspaceError

    try:
        return blocking_problem(ws.read_design(), ws.read_requirements()) or review_problem(ws)
    except WorkspaceError as error:  # a broken file blocks approval with a clear reason
        return str(error)


NOT_REVIEWED = "The Design Reviewer hasn't reviewed this version of the design yet"


def review_problem(ws) -> str | None:
    """P3 is part of the standard flow (2026-12-11): found in the ski-app run, the design
    was approved and the code written before anyone ran the review. Approved only after a
    review of this version, with no high finding left open (fixed or ignored). Only in the
    design phase: a later change of the design is a change plan, whose proposals the Design
    Reviewer checks one by one, and a whole change approves in a preview without this file."""
    from app import config
    from app.agents import reviewer

    design = ws.read_design()
    if design is None or not config.design_review_required():
        return None
    if ws.load_state().phase != "design":
        return None
    review = reviewer.current_review(ws)
    if review is None or review["fingerprint"] != reviewer.design_fingerprint(design):
        return f"{NOT_REVIEWED}: review it in P3 (Refinement) first."
    high = [f for f in review["findings"] if f["severity"] == "high"]
    if high:
        return (
            f"{len(high)} high finding(s) of the Design Reviewer are still open: fix or ignore "
            "them in P3 (Refinement) first."
        )
    return None


register_check("design", _approval_check)
