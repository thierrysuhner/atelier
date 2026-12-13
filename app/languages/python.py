"""The Python adapter (step 12): reads code with tree-sitter, runs tests with pytest."""

from __future__ import annotations

import ast
import json
import keyword
import re
import shlex
import sys
import warnings
from pathlib import Path

from tree_sitter import Node, Query, QueryCursor
from tree_sitter_language_pack import Error as ParserError
from tree_sitter_language_pack import get_language, get_parser

from app.core.schemas import DesignModel
from app.languages import mutants
from app.languages.base import (
    Attribute,
    Call,
    ClassInfo,
    CodeStructure,
    FunctionInfo,
    LanguageAdapter,
    MethodInfo,
    Param,
    RouteInfo,
    SharedState,
    TestInfo,
    trace_tags,
)
from app.languages.mutants import Site, find_sites
from app.languages.quality import MARKER

BASE_IMAGE = (
    "python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b"
)
PYTEST = "pytest==9.2.0"
HYPOTHESIS = "hypothesis==6.170.27"
# Step 38: the linter and the type checker (pyright brings Node, and loads its own program
# while the image is built: the checks run without network).
RUFF = "ruff==0.17.6"
PYRIGHT = "pyright[nodejs]==1.1.414"
RUFF_RULES = "E9,F,B,PLE"
PYRIGHT_CONFIG_FILE = ".se-pyright.json"  # errors and likely bugs, no style
PYRIGHT_CONFIG = {  # in the container's copy of the project, next to src/
    "include": ["src"],
    "extraPaths": ["src"],
    "pythonVersion": "3.12",
    "typeCheckingMode": "basic",
}
# Step 29: property tests replay in the sandbox: no random seed (derandomize), at most 30
# examples (found in step 31: 100 examples of a test with a Flask client and SQLite brought a
# run near the time limit, and whether it finished depended on the machine's load), no
# deadline (a slow container isn't a failure), nothing kept between runs.
_PROFILE = (
    "from hypothesis import settings\\n"
    "settings.register_profile('se-env', derandomize=True, max_examples=30, deadline=None,"
    " database=None)\\n"
    "settings.load_profile('se-env')\\n"
)
_SKIPPED_FOLDERS = {"__pycache__", ".venv", "venv", "node_modules"}

# self.x = ..., self.x: T = ... (also inside tuples: self.a, self.b = ...)
_SELF_ASSIGNMENTS = """
(assignment
  left: [
    (attribute object: (identifier) @object attribute: (identifier) @name)
    (pattern_list (attribute object: (identifier) @object attribute: (identifier) @name))
    (tuple_pattern (attribute object: (identifier) @object attribute: (identifier) @name))
  ])
"""
# self.repo.save(...) and Book.create(...)
_CALLS = """
(call function: (attribute
  object: (attribute object: (identifier) @object attribute: (identifier) @target)
  attribute: (identifier) @method)) @call
(call function: (attribute
  object: (identifier) @target
  attribute: (identifier) @method)) @call
"""


_REQUIREMENT = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9,._-]+\])?"
    r"(\s*(==|>=|<=|~=|!=|<|>)\s*[0-9A-Za-z.*+!-]+(\s*,\s*(==|>=|<=|~=|!=|<|>)\s*[0-9A-Za-z.*+!-]+)*)?"
)

_HTTP_VERBS = {"get", "post", "put", "patch", "delete"}
_ROUTE_VERBS = {*_HTTP_VERBS, "route", "add_url_rule", "add_api_route"}

# Variables of a method: x = ..., x: T = ..., for x in ...
_LOCALS = """
(assignment left: (identifier) @name) @assigned
(for_statement left: (identifier) @name)
"""


def snake_case(name: str) -> str:
    """LoanService -> loan_service, HTTPServer -> http_server."""
    name = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name.strip())
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    return re.sub(r"\W+", "_", name).strip("_").lower()


def module_name(class_name: str) -> str:
    """The file name for a class. `email.py` next to the code would hide Python's own
    email module and break libraries, and `class.py` can't be imported at all."""
    name = snake_case(class_name) or "module"
    if keyword.iskeyword(name) or name in sys.stdlib_module_names:
        return f"{name}_module"
    return name


def _in_nested_class(node: Node, function: Node) -> bool:
    """Inside a class defined within this method: it belongs to that class."""
    current = node.parent
    while current is not None and current != function:
        if current.type == "class_definition":
            return True
        current = current.parent
    return False


def _text(node: Node | None) -> str:
    return node.text.decode("utf-8", "replace") if node is not None and node.text else ""


def _line(node: Node) -> int:
    return node.start_point[0] + 1


def _decorated(call: Node) -> str | None:
    """The function a route decorator (@app.get(...)) sits on."""
    decorator = call.parent
    if decorator is None or decorator.type != "decorator":
        return None
    definition = decorator.parent.child_by_field_name("definition") if decorator.parent else None
    return _text(definition.child_by_field_name("name")) if definition is not None else None


def _nodes(node: Node):
    """All nodes below `node`."""
    for child in node.children:
        yield child
        yield from _nodes(child)


def _shared_state(root: Node, file: str, routes: list[RouteInfo]) -> list[SharedState]:
    """Step 49 (K5): a route function that sets a variable it declares global (or nonlocal,
    in an app factory): one value for every visitor, not one per request."""
    handlers = {r.function for r in routes if r.function}
    found = []
    for node in _nodes(root):
        body = node.child_by_field_name("body") if node.type == "function_definition" else None
        name = _text(node.child_by_field_name("name"))
        if body is None or name not in handlers:
            continue
        declared = {
            _text(child)
            for statement in _nodes(body)
            if statement.type in ("global_statement", "nonlocal_statement")
            for child in statement.named_children
            if child.type == "identifier"
        }
        for statement in _nodes(body):
            # `count += 1` sets it too (review of PR #13).
            sets = statement.type in ("assignment", "augmented_assignment")
            left = statement.child_by_field_name("left") if sets else None
            if left is not None and left.type == "identifier" and _text(left) in declared:
                found.append(SharedState(file, _line(statement), f"{name}()", _text(left)))
    return found


def _definition(node: Node) -> Node:
    """The class or function itself, also when it has decorators."""
    if node.type == "decorated_definition":
        return node.child_by_field_name("definition") or node
    return node


def _parameter(node: Node) -> Param | None:
    if node.type == "identifier":
        return Param(_text(node))
    if node.type in ("list_splat_pattern", "dictionary_splat_pattern"):
        return Param(_text(node))
    if node.type == "default_parameter":
        return Param(_text(node.child_by_field_name("name")))
    if node.type == "typed_default_parameter":
        kind = _text(node.child_by_field_name("type"))
        return Param(_text(node.child_by_field_name("name")), kind or None)
    if node.type == "typed_parameter":
        kind = _text(node.child_by_field_name("type")) or None
        inner = node.named_children[0] if node.named_children else None
        return Param(_text(inner), kind) if inner is not None else None
    return None  # the bare * and / separators


def _parameters(function: Node) -> list[Param]:
    node = function.child_by_field_name("parameters")
    found = [_parameter(child) for child in node.named_children] if node is not None else []
    return [p for p in found if p is not None]


def _without_receiver(params: list[Param], function: Node) -> list[Param]:
    """Drops self / cls, but not the first parameter of a @staticmethod."""
    parent = function.parent
    if parent is not None and parent.type == "decorated_definition":
        for child in parent.children:
            if child.type == "decorator" and _text(child).strip() == "@staticmethod":
                return params
    return params[1:] if params and params[0].name in ("self", "cls") else params


def _class_type(text: str | None) -> str | None:
    """LibraryRepository from 'LibraryRepository' or 'LibraryRepository | None'."""
    if not text:
        return None
    parts = [p.strip().strip("'\"") for p in re.split(r"[|]", text)]
    names = [p for p in parts if p and p != "None"]
    if len(names) == 1 and re.fullmatch(r"[A-Za-z_]\w*", names[0]):
        return names[0]
    optional = re.fullmatch(r"(?:typing\.)?Optional\[\s*([A-Za-z_]\w*)\s*\]", text.strip())
    return optional.group(1) if optional else None


def _self_call(called: Node | None) -> str | None:
    """ "repo.find" for self.repo.find, "self.find" for self.find, otherwise None."""
    if called is None or called.type != "attribute":
        return None
    method = _text(called.child_by_field_name("attribute"))
    owner = called.child_by_field_name("object")
    if owner is not None and owner.type == "identifier" and _text(owner) == "self":
        return f"self.{method}"
    if owner is not None and owner.type == "attribute":
        base = owner.child_by_field_name("object")
        if base is not None and _text(base) == "self":
            return f"{_text(owner.child_by_field_name('attribute'))}.{method}"
    return None


def _test_info(function: Node, name: str, file: str) -> TestInfo:
    body = function.child_by_field_name("body")
    code = _text(body)
    parent = function.parent
    decorated = parent is not None and parent.type == "decorated_definition"
    decorators = _text(parent) if decorated else ""
    decorators = decorators[: max(0, decorators.find("def "))]
    return TestInfo(
        name,
        file,
        _line(function),
        trace_tags(_docstring(body), "Verifies"),
        bool(re.search(r"\bassert\b|\braises\(|\bassert_\w+\(|\bself\.assert\w+\(", code)),
        is_property=bool(re.search(r"@(?:hypothesis\.)?given\b", decorators)),
        source=_text(parent) if decorated else _text(function),
    )


def _docstring(body: Node | None) -> str:
    if body is None or not body.named_children:
        return ""
    first = body.named_children[0]
    if first.type == "expression_statement" and first.named_children:
        first = first.named_children[0]
    return _text(first) if first.type in ("string", "concatenated_string") else ""


def _python_syntax_error(source: bytes) -> str | None:
    """What Python itself says, without running anything. Found in the step 16 check: a
    method indented wrongly isn't an error for tree-sitter, which then read the methods
    as missing, but Python can't run the file."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ast.parse(source)
    except SyntaxError as error:
        return f"syntax error on line {error.lineno} ({error.msg})"
    except ValueError:  # e.g. a null byte
        return "syntax error"
    return None


class _Reader:
    def __init__(self) -> None:
        language = get_language("python")
        self.parser = get_parser("python")
        self.classes = Query(language, "(class_definition) @class")
        self.assignments = Query(language, _SELF_ASSIGNMENTS)
        self.calls = Query(language, _CALLS)
        self.locals = Query(language, _LOCALS)
        self.route_calls = Query(language, "(call function: (attribute)) @call")

    def read_file(self, path: Path, relative: str, structure: CodeStructure) -> None:
        try:
            source = path.read_bytes()
        except OSError as error:
            structure.problems.append(f"{relative}: can't be read ({error.strerror})")
            return
        tree = self.parser.parse(source)
        if tree.root_node.has_error:
            structure.problems.append(f"{relative}: syntax error, the result may be incomplete")
        else:
            problem = _python_syntax_error(source)
            if problem:
                structure.problems.append(f"{relative}: {problem}, the result may be incomplete")
        found = QueryCursor(self.classes).captures(tree.root_node).get("class", [])
        for node in sorted(found, key=lambda n: n.start_byte):
            structure.classes.append(self._read_class(node, relative))
        for statement in tree.root_node.named_children:
            function = _definition(statement)
            if function.type == "function_definition":
                structure.functions.append(
                    FunctionInfo(
                        _text(function.child_by_field_name("name")),
                        relative,
                        _line(function),
                        _parameters(function),
                        _text(function.child_by_field_name("return_type")) or None,
                    )
                )
        routes = self._routes(tree.root_node, relative)
        structure.route_infos += routes
        structure.routes += [str(r) for r in routes]
        structure.shared_state += _shared_state(tree.root_node, relative, routes)

    def _routes(self, root: Node, file: str) -> list[RouteInfo]:
        """The web routes the code declares: what a test client can call."""
        found = []
        calls = QueryCursor(self.route_calls).captures(root).get("call", [])
        for node in sorted(calls, key=lambda n: n.start_byte):
            called = node.child_by_field_name("function")
            verb = _text(called.child_by_field_name("attribute")) if called is not None else ""
            arguments = node.child_by_field_name("arguments")
            first = arguments.named_children[0] if arguments and arguments.named_children else None
            if verb not in _ROUTE_VERBS or first is None or first.type != "string":
                continue
            path = _text(first).strip("\"'")
            if not path.startswith("/"):
                continue
            methods = re.findall(r"[\"'](GET|POST|PUT|PATCH|DELETE)[\"']", _text(arguments))
            names = methods or ([verb.upper()] if verb in _HTTP_VERBS else ["GET"])
            found.append(RouteInfo(names, path, file, _line(node), _decorated(node)))
        return found

    def read_tests(self, path: Path, relative: str) -> list[TestInfo]:
        try:
            tree = self.parser.parse(path.read_bytes())
        except OSError:
            return []
        found: list[TestInfo] = []
        for statement in tree.root_node.named_children:
            definition = _definition(statement)
            name = _text(definition.child_by_field_name("name"))
            if definition.type == "function_definition" and name.startswith("test"):
                found.append(_test_info(definition, name, relative))
            elif definition.type == "class_definition" and name.startswith("Test"):
                body = definition.child_by_field_name("body")
                for member in body.named_children if body is not None else []:
                    method = _definition(member)
                    title = _text(method.child_by_field_name("name"))
                    if method.type == "function_definition" and title.startswith("test"):
                        found.append(_test_info(method, f"{name}::{title}", relative))
        return found

    def _read_class(self, node: Node, file: str) -> ClassInfo:
        info = ClassInfo(_text(node.child_by_field_name("name")), file, _line(node))
        parent = node.parent
        while parent is not None:
            if parent.type in ("class_definition", "function_definition"):
                info.top_level = False
                break
            parent = parent.parent
        body = node.child_by_field_name("body")
        info.tags = trace_tags(_docstring(body))
        functions = []
        attributes: dict[str, Attribute] = {}
        for statement in body.named_children if body is not None else []:
            definition = _definition(statement)
            if definition.type == "function_definition":
                functions.append(definition)
            elif statement.type in ("assignment", "expression_statement"):
                self._class_field(statement, attributes)
        parameter_types: dict[str, str | None] = {}
        for function in functions:
            params = _without_receiver(_parameters(function), function)
            parameter_types.update({p.name: p.type for p in params if p.type})
            self._self_attributes(function, attributes, {p.name: p.type for p in params})
            info.methods.append(
                MethodInfo(
                    _text(function.child_by_field_name("name")),
                    _line(function),
                    params,
                    tags=trace_tags(_docstring(function.child_by_field_name("body"))),
                    returns=_text(function.child_by_field_name("return_type")) or None,
                )
            )
        info.attributes = list(attributes.values())
        kinds = {a.name: _class_type(a.type) for a in info.attributes}
        for function, method in zip(functions, info.methods, strict=True):
            method.calls = self._calls(function, kinds, info.name)
        return info

    @staticmethod
    def _class_field(statement: Node, attributes: dict[str, Attribute]) -> None:
        """title: str = "" in a class body (dataclasses, plain class attributes)."""
        children = [statement] if statement.type == "assignment" else statement.named_children
        for child in children:
            if child.type != "assignment":
                continue
            left = child.child_by_field_name("left")
            if left is not None and left.type == "identifier":
                kind = _text(child.child_by_field_name("type")) or None
                attributes.setdefault(_text(left), Attribute(_text(left), kind, _line(child)))

    def _self_attributes(
        self, function: Node, attributes: dict[str, Attribute], params: dict[str, str | None]
    ) -> None:
        body = function.child_by_field_name("body")
        if body is None:
            return
        for _, capture in QueryCursor(self.assignments).matches(body):
            for owner, name in zip(capture["object"], capture["name"], strict=True):
                if _text(owner) != "self" or _in_nested_class(name, function):
                    continue
                assignment = name.parent
                while assignment is not None and assignment.type != "assignment":
                    assignment = assignment.parent
                kind = self._assigned_type(assignment, name, params)
                known = attributes.get(_text(name))
                if known is None:
                    attributes[_text(name)] = Attribute(_text(name), kind, _line(name))
                elif known.type is None:
                    known.type = kind

    @staticmethod
    def _assigned_type(
        assignment: Node | None, name: Node, params: dict[str, str | None]
    ) -> str | None:
        """The type written next to it, of the parameter it comes from, or of Class()."""
        if assignment is None:
            return None
        annotated = _text(assignment.child_by_field_name("type"))
        if annotated:
            return annotated
        left = assignment.child_by_field_name("left")
        if left is None or left.type != "attribute" or left.end_byte != name.end_byte:
            return None  # in a tuple: the value isn't clear
        right = assignment.child_by_field_name("right")
        if right is None:
            return None
        if right.type == "identifier":
            return params.get(_text(right))
        if right.type == "call":
            called = right.child_by_field_name("function")
            if called is not None and called.type == "identifier" and _text(called)[:1].isupper():
                return _text(called)
        return None

    def _calls(self, function: Node, kinds: dict[str, str | None], owner: str) -> list[Call]:
        body = function.child_by_field_name("body")
        if body is None:
            return []
        calls = []
        variables = self._variables(function, body)
        for _, capture in QueryCursor(self.calls).matches(body):
            target = _text(capture["target"][0])
            method = _text(capture["method"][0])
            line = _line(capture["call"][0])
            if _in_nested_class(capture["call"][0], function):
                continue
            if "object" in capture:  # self.repo.save()
                if _text(capture["object"][0]) == "self":
                    calls.append(Call(target, method, line, kinds.get(target)))
            elif target == "self":  # self.helper(): a message to itself in a scenario
                calls.append(Call(target, method, line, owner, via="self"))
            elif target[:1].isupper():  # Book.create()
                calls.append(Call(target, method, line, target, via="class"))
            elif target in variables:  # loan = ...; loan.close()
                kind, origin = variables[target]
                calls.append(
                    Call(target, method, line, _class_type(kind), via="variable", origin=origin)
                )
        return sorted(calls, key=lambda c: (c.line, c.target, c.method))

    def _variables(self, function: Node, body: Node) -> dict[str, tuple[str | None, str | None]]:
        """The method's parameters and variables: (type if the code shows it, where the
        value comes from if it is the result of a call on self)."""
        found: dict[str, tuple[str | None, str | None]] = {
            p.name: (p.type, None) for p in _parameters(function) if p.name not in ("self", "cls")
        }
        for _, capture in QueryCursor(self.locals).matches(body):
            name = _text(capture["name"][0])
            kind, origin = None, None
            if "assigned" in capture:
                assignment = capture["assigned"][0]
                kind = _text(assignment.child_by_field_name("type")) or None
                right = assignment.child_by_field_name("right")
                if right is not None and right.type == "await" and right.named_children:
                    right = right.named_children[0]
                if right is not None and right.type == "call":
                    called = right.child_by_field_name("function")
                    if called is not None and called.type == "identifier" and kind is None:
                        kind = _text(called) if _text(called)[:1].isupper() else None
                    origin = _self_call(called)
            before = found.get(name, (None, None))
            found[name] = (before[0] or kind, before[1] or origin)
        return found


class PythonAdapter(LanguageAdapter):
    name = "python"
    file_extensions = (".py",)
    reports_when_interrupted = True  # pytest writes junit.xml on KeyboardInterrupt

    def project_layout(self, design: DesignModel) -> dict[str, str]:
        layout: dict[str, list[str]] = {}
        for item in design.classes:
            layout.setdefault(f"src/{module_name(item.name)}.py", []).append(item.name)
        result = {path: f"class {', '.join(names)}" for path, names in layout.items()}
        if design.tech_stack.interface and "src/main.py" not in result:
            result["src/main.py"] = "connects the classes and starts the program"
        result[self.dependency_file()] = "the project's dependencies"
        return result

    def dependency_problem(self, text: str) -> str | None:
        """Only named packages from the normal index: no URLs, paths, or pip options."""
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if line and not _REQUIREMENT.fullmatch(line):
                return f"{line!r} isn't allowed. Use only: package or package==version."
        return None

    def import_check(self) -> str:
        return 'cd src && for f in *.py; do python -c "import ${f%.py}" || exit 1; done'

    def quality_command(self, folder: Path) -> str:
        config = shlex.quote(json.dumps(PYRIGHT_CONFIG))
        return (
            f"printf %s {config} > {PYRIGHT_CONFIG_FILE}; "
            f"echo; echo '{MARKER}ruff'; ruff check --isolated --no-cache --output-format json "
            f"--select {RUFF_RULES} --target-version py312 src; "
            f"echo; echo '{MARKER}pyright'; pyright -p {PYRIGHT_CONFIG_FILE} --outputjson; true"
        )

    def coding_hints(self) -> str:
        return (
            "Python 3.12. The folder src/ is on the import path, so modules import each other "
            "by file name (from loan_service import LoanService). No packages and no "
            "__init__.py. Put each docstring first in its class or method. Importing a module "
            "must not open files or connections: do that in a function or at startup, and "
            "create folders you write to. Plain data classes "
            "may be dataclasses. Constructors (__init__) are free, and so are private helpers "
            "starting with _. Exception classes named in a contract go in the module that "
            "raises them."
        )

    def extract_structure(self, src_dir: Path) -> CodeStructure:
        src_dir = Path(src_dir)
        structure = CodeStructure()
        if not src_dir.is_dir():
            return structure
        try:
            reader = _Reader()
        except ParserError as error:  # the parser is downloaded once, on first use
            return CodeStructure(
                supported=False,
                note=(
                    "The Python parser couldn't be loaded (it needs internet the first time), "
                    f"so drift detection and the structure check are off: {error}"
                ),
            )
        for path in sorted(src_dir.rglob("*.py")):
            relative = path.relative_to(src_dir)
            if path.is_symlink() or not path.is_file():  # never read outside the folder
                continue
            folders = relative.parts[:-1]
            if set(folders) & _SKIPPED_FOLDERS or any(f.startswith(".") for f in folders):
                continue
            reader.read_file(path, relative.as_posix(), structure)
        return structure

    def extract_tests(self, tests_dir: Path) -> list[TestInfo]:
        tests_dir = Path(tests_dir)
        if not tests_dir.is_dir():
            return []
        try:
            reader = _Reader()
        except ParserError:
            return []
        found: list[TestInfo] = []
        for path in sorted(tests_dir.rglob("*.py")):
            if path.is_symlink() or not path.is_file():
                continue
            if not (path.name.startswith("test_") or path.name.endswith("_test.py")):
                continue
            relative = path.relative_to(tests_dir.parent).as_posix()
            found += reader.read_tests(path, relative)
        return found

    def extra_dependency_file(self) -> str:
        return "tests/requirements.txt"

    def deploy_hints(self) -> str:
        return (
            "Base image python:3.12-slim. Copy requirements.txt and run pip install before "
            "copying src/, so the layer is reused. Set PYTHONPATH to the folder with the "
            "modules: they import each other by file name. Run as a non-root user. A web "
            "server must listen on 0.0.0.0. Keep data in a folder that is a named volume "
            "and that the non-root user owns."
        )

    def test_hints(self) -> str:
        return (
            "pytest. src/ is on the import path, so import by file name (from loan_service "
            "import LoanService). Use tmp_path for anything written to disk, so tests don't "
            "share data. Tests run without network. A test-only package (for example httpx, "
            "which FastAPI's TestClient needs) goes in tests/requirements.txt, one package "
            "per line. Flask's test client needs nothing extra."
        )

    def test_command(self) -> str:
        # xunit1: the report then names each test's file. pythonpath: the layout's src/.
        # tests/system needs the running deployment (step 28), tests/browser a browser too
        # (step 39): their own run.
        return (
            "python -m pytest --junitxml=reports/junit.xml -o junit_family=xunit1 "
            "-o pythonpath=src -p no:cacheprovider -p se_env_hypothesis -q "
            "--ignore=tests/system --ignore=tests/browser"
        )

    def mutation_sites(self, src_dir: Path) -> list[Site]:
        return find_sites(src_dir, mutants.PYTHON, (".py",))

    def mutation_test_command(self, tests: list[TestInfo]) -> str | None:
        # The tests' node IDs (tests/test_x.py::TestA::test_b); -x: the first failure is enough.
        ids = " ".join(shlex.quote(f"{t.file}::{t.name}") for t in tests)
        return (
            "python -m pytest -x -q -o pythonpath=src -p no:cacheprovider -p se_env_hypothesis "
            f"--ignore=tests/system --ignore=tests/browser {ids}"
        )

    def property_hints(self) -> str:
        return (
            "Use Hypothesis: from hypothesis import given, strategies as st; @given(days=st."
            "integers(min_value=0, max_value=365)) above the test, and assert the rule for "
            "every generated input. Don't set seeds or max_examples: the sandbox replays them. "
            "Build fresh objects inside the test (fixtures aren't reset between examples). "
            "Hypothesis is installed in the sandbox: don't list it in tests/requirements.txt."
        )

    def system_test_command(self) -> str:
        # confcutdir: a conftest.py above tests/system would import the code, which isn't
        # in the container.
        return (
            "python -m pytest tests/system --junitxml=reports/junit.xml -o junit_family=xunit1 "
            "-p no:cacheprovider -q --confcutdir=tests/system"
        )

    def system_test_hints(self) -> str:
        return (
            "pytest, with urllib.request from the standard library (or httpx, listed in "
            "tests/requirements.txt). Read the address with os.environ['SYSTEM_BASE_URL']. "
            "Send forms as application/x-www-form-urlencoded and JSON as application/json, as "
            "the routes expect. urllib raises HTTPError for 4xx/5xx answers: catch it to "
            "check the status."
        )

    def install_command(self) -> str:
        file = self.dependency_file()
        return (
            "pip install --no-cache-dir --disable-pip-version-check "
            f"{PYTEST} {HYPOTHESIS} {RUFF} {shlex.quote(PYRIGHT)} && "
            "pyright --version > /dev/null && "
            f"printf {shlex.quote(_PROFILE)} > "
            "\"$(python -c 'import site; print(site.getsitepackages()[0])')"
            '/se_env_hypothesis.py" && '
            f"if [ -f {file} ]; then "
            f"pip install --no-cache-dir --disable-pip-version-check -r {file}; fi && "
            "if [ -f tests/requirements.txt ]; then "
            "pip install --no-cache-dir --disable-pip-version-check -r tests/requirements.txt; fi"
        )

    def interrupted_test(self, output: str) -> str | None:
        # pytest ends with "/workspace/tests/test_x.py:4: KeyboardInterrupt" (checked in Docker).
        found = re.findall(
            r"^(?:/workspace/)?(\S+?\.py):(\d+): KeyboardInterrupt\s*$", output, re.M
        )
        return f"{found[-1][0]} at line {found[-1][1]}" if found else None

    def stopped_early(self, output: str) -> bool:
        # pytest.exit() or a stop option: the report only has the tests that ran.
        return bool(
            re.search(r"^!{3,} .*(Exit|Interrupted|stopping after).* !{3,}\s*$", output, re.M)
        )

    def docker_base_image(self) -> str:
        return BASE_IMAGE

    def dependency_file(self) -> str:
        return "requirements.txt"
