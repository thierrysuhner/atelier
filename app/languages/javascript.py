"""The JavaScript / TypeScript adapter (step 19): reads code with tree-sitter, runs tests
with Vitest in Docker (node:22-slim), dependencies in package.json.

One adapter for both languages: TypeScript is JavaScript with types, and Node 22 runs
.ts files directly when they use only erasable syntax (no enums, no namespaces, no
parameter properties). The agents' instructions say "docstring" (they were written for
Python first): the language rules below say what that means here, so the instructions,
and the recorded answers of the Python projects, stay the same.
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

from tree_sitter import Node
from tree_sitter_language_pack import Error as ParserError
from tree_sitter_language_pack import get_parser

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
    TestResult,
    parse_junit,
    trace_tags,
)
from app.languages.mutants import Site, find_sites
from app.languages.quality import MARKER

BASE_IMAGE = "node:22-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb"
VITEST = "vitest@3.2.4"
FAST_CHECK = "fast-check@4.11.0"  # property tests (step 29)
# Step 38: ESLint with a fixed configuration; tsc for TypeScript (typescript-eslint needs
# TypeScript below 6.1).
ESLINT = "eslint@10.16.0 @eslint/js@10.0.1 globals@17.15.0"
TYPESCRIPT_TOOLS = "typescript-eslint@8.74.0 typescript@6.0.3"
ESLINT_CONFIG = ".se-eslint.config.mjs"
NPM = "npm install --ignore-scripts --no-audit --no-fund --loglevel=error"
_SKIPPED_FOLDERS = {"node_modules", "dist", "build", "coverage"}
_HTTP_VERBS = {"get", "post", "put", "patch", "delete"}
_CLASSES = {"class_declaration", "abstract_class_declaration", "class"}
_FUNCTIONS = {"arrow_function", "function_expression", "function", "function_declaration"}
# Lifecycle scripts run during npm install; the image is built with --ignore-scripts
# anyway, but a package.json that relies on them wouldn't work.
_LIFECYCLE = {"preinstall", "install", "postinstall", "prepare", "prepublish", "prepack"}
# Found in the 2026-12-10 run (F7): better-sqlite3 compiles its binding during npm install,
# which --ignore-scripts skips, so 56 of 58 tests failed with a missing binding (and the
# deployment's image would have failed the same way). These packages need native code;
# what works without it:
_SQLITE = "node:sqlite, which is built into Node 22 (import { DatabaseSync } from 'node:sqlite')"
NATIVE_PACKAGES = {
    "better-sqlite3": _SQLITE,
    "sqlite3": _SQLITE,
    "bcrypt": "bcryptjs, or scrypt from node:crypto",
    "argon2": "scrypt from node:crypto",
    "sodium-native": "node:crypto",
    "node-sass": "sass",
    "pg-native": "pg alone",
    "sharp": "no image processing, or a package written in plain JavaScript",
    "canvas": "no server-side drawing, or a package written in plain JavaScript",
    "bufferutil": "nothing: ws works without it",
    "utf-8-validate": "nothing: ws works without it",
}
NODE_VERSION = "22.23"  # BASE_IMAGE's version: node:sqlite works there without a flag
# Our setup file's line for a test that starts (written at once, past Vitest's batches).
TRACE_FOLDER = ".atelier-vitest"
_STARTED = re.compile(r"^ATELIER-STARTED (\S+) > (.+?)\s*$", re.MULTILINE)
_STARTED_SETUP = """import { writeSync } from 'node:fs';
import { beforeEach } from 'vitest';

// Atelier: each test as it starts, written at once (Vitest reports in batches, and a test
// that loops keeps the last batch back). After the time limit it tells which test ran.
beforeEach((context) => {
  const names = [];
  for (let suite = context.task.suite; suite && suite !== context.task.file; suite = suite.suite) {
    names.unshift(suite.name);
  }
  names.push(context.task.name);
  writeSync(2, `ATELIER-STARTED ${context.task.file.name} > ${names.join(' > ')}\\n`);
});
"""
_OWN_CONFIG = re.compile(r"^vite(st)?\.config\.[cm]?[jt]s$")
# Vitest's verbose line for a test that ended: "✓ tests/a.test.js > [describe > ]name 3ms"
# (the name with its describe blocks, as extract_tests gives it).
_ENDED = re.compile(r"^\s*[✓×↓]\s+(\S+)\s+>\s+(.+?)(?:\s+\d+ms)?\s*$", re.MULTILINE)
_PACKAGE_NAME = re.compile(r"(@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*")
_ONE = r"(\^|~|>=|<=|>|<|=)?\s*(\d+|x|X)(\.(\d+|x|X|\*)){0,2}([-+][0-9A-Za-z.-]+)?"
_VERSION = re.compile(rf"latest|\*|{_ONE}(\s+{_ONE})*(\s*\|\|\s*{_ONE}(\s+{_ONE})*)*")
_ALLOWED_KEYS = {
    "name", "version", "private", "type", "description", "main", "license",
    "dependencies", "devDependencies", "scripts", "engines",
}  # fmt: skip


def native_package_problem(name: str) -> str:
    return (
        f"{name} compiles native code when it is installed, but packages are installed "
        "without install scripts (--ignore-scripts), so it would fail when it is loaded. "
        f"Use {NATIVE_PACKAGES[name]} instead."
    )


def kebab_case(name: str) -> str:
    """LoanService -> loan-service (the usual file name for a class in JS/TS)."""
    name = re.sub(r"(.)([A-Z][a-z]+)", r"\1-\2", name.strip())
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", name)
    return re.sub(r"[^a-zA-Z0-9]+", "-", name).strip("-").lower() or "module"


def _text(node: Node | None) -> str:
    return node.text.decode("utf-8", "replace") if node is not None and node.text else ""


def _line(node: Node) -> int:
    return node.start_point[0] + 1


def _type(node: Node | None) -> str | None:
    """': Book | null' -> 'Book | null' (a TypeScript type annotation)."""
    text = _text(node).strip()
    return text[1:].strip() if text.startswith(":") else (text or None)


def _class_type(text: str | None) -> str | None:
    """LibraryRepository from 'LibraryRepository' or 'LibraryRepository | null'."""
    if not text:
        return None
    names = [p.strip() for p in text.split("|") if p.strip() not in ("null", "undefined", "")]
    if len(names) == 1 and re.fullmatch(r"[A-Za-z_$][\w$]*", names[0]):
        return names[0]
    return None


def _string(node: Node | None) -> str | None:
    if node is None or node.type not in ("string", "template_string"):
        return None
    return _text(node)[1:-1]


def _comments_before(node: Node) -> str:
    """The comments right before a declaration (its JSDoc), also before `export`."""
    target = node
    if node.parent is not None and node.parent.type == "export_statement":
        target = node.parent
    found = []
    current = target.prev_sibling
    while current is not None and current.type == "comment":
        found.append(_text(current))
        current = current.prev_sibling
    return "\n".join(reversed(found))


def _method_name(node: Node) -> str:
    """Private methods (#x, `private x`) start with _, like Python's private helpers, so the
    structure check treats them the same."""
    name_node = node.child_by_field_name("name")
    name = _text(name_node)
    if name.startswith("#"):
        return "_" + name[1:]
    modifier = next((c for c in node.children if c.type == "accessibility_modifier"), None)
    if modifier is not None and _text(modifier) in ("private", "protected"):
        return "_" + name
    return name


def _parameter(node: Node) -> tuple[Param | None, bool]:
    """(the parameter, whether it is a TypeScript parameter property)."""
    if node.type == "identifier":
        return Param(_text(node)), False
    if node.type == "assignment_pattern":
        return Param(_text(node.child_by_field_name("left"))), False
    if node.type == "rest_pattern":
        inner = node.named_children[0] if node.named_children else None
        return Param(_text(inner)), False
    if node.type in ("required_parameter", "optional_parameter"):
        pattern = node.child_by_field_name("pattern")
        if pattern is None or pattern.type == "this":
            return None, False
        if pattern.type == "rest_pattern" and pattern.named_children:
            pattern = pattern.named_children[0]
        prop = any(c.type in ("accessibility_modifier", "readonly") for c in node.children)
        return Param(_text(pattern), _type(node.child_by_field_name("type"))), prop
    return None, False


def _parameters(function: Node) -> tuple[list[Param], list[Param]]:
    """(all parameters, the TypeScript parameter properties among them)."""
    node = function.child_by_field_name("parameters")
    params, properties = [], []
    for child in node.named_children if node is not None else []:
        param, prop = _parameter(child)
        if param is not None and param.name:
            params.append(param)
            if prop:
                properties.append(param)
    return params, properties


def _this_member(node: Node | None) -> str | None:
    """ "repo" for this.repo, otherwise None."""
    if node is not None and node.type == "member_expression":
        owner = node.child_by_field_name("object")
        if owner is not None and owner.type == "this":
            return _text(node.child_by_field_name("property")).lstrip("#")
    return None


def _async_properties(root: Node) -> list[int]:
    """The lines of fc.property calls whose property (the last argument) is an async
    function. Found in the review of PR #16: a regex took an async helper inside a sync
    property, or the word in a comment, for one."""
    lines = []
    for node in _walk(root):
        if node.type != "call_expression" or _text(node.child_by_field_name("function")) != (
            "fc.property"
        ):
            continue
        arguments = node.child_by_field_name("arguments")
        last = arguments.named_children[-1] if arguments and arguments.named_children else None
        if last is not None and last.type in ("arrow_function", "function_expression", "function"):
            if any(child.type == "async" for child in last.children):
                lines.append(_line(node))
    return lines


def _walk(node: Node, stop: set[str] = frozenset()):
    """All nodes below `node`, not entering nested classes or functions in `stop`."""
    for child in node.children:
        yield child
        if child.type not in stop:
            yield from _walk(child, stop)


_NESTED = {*_CLASSES}


class _Reader:
    def __init__(self, typescript: bool) -> None:
        self.parser = get_parser("typescript" if typescript else "javascript")
        # .tsx (TypeScript with JSX, e.g. React) needs its own grammar (step 19 check).
        self.tsx = get_parser("tsx") if typescript else self.parser

    def _parse(self, path: Path, source: bytes):
        return (self.tsx if path.suffix in (".tsx", ".jsx") else self.parser).parse(source)

    def read_file(self, path: Path, relative: str, structure: CodeStructure) -> None:
        try:
            source = path.read_bytes()
        except OSError as error:
            structure.problems.append(f"{relative}: can't be read ({error.strerror})")
            return
        tree = self._parse(path, source)
        if tree.root_node.has_error:
            structure.problems.append(f"{relative}: syntax error, the result may be incomplete")
        for node in _walk(tree.root_node):
            if node.type in _CLASSES and node.child_by_field_name("name") is not None:
                structure.classes.append(self._read_class(node, relative))
            elif node.type == "interface_declaration":
                structure.classes.append(self._read_interface(node, relative))
        for statement in tree.root_node.named_children:
            declaration = statement.child_by_field_name("declaration") or statement
            if declaration.type == "function_declaration":
                params, _ = _parameters(declaration)
                structure.functions.append(
                    FunctionInfo(
                        _text(declaration.child_by_field_name("name")),
                        relative,
                        _line(declaration),
                        params,
                        _type(declaration.child_by_field_name("return_type")),
                    )
                )
        routes = self._routes(tree.root_node, relative)
        structure.route_infos += routes
        structure.routes += [str(r) for r in routes]
        structure.shared_state += self._shared_state(tree.root_node, relative)

    def _route_calls(self, root: Node):
        """app.get('/books', ...), router.post(...): (node, method, path, arguments)."""
        for node in _walk(root):
            if node.type != "call_expression":
                continue
            called = node.child_by_field_name("function")
            if called is None or called.type != "member_expression":
                continue
            verb = _text(called.child_by_field_name("property"))
            arguments = node.child_by_field_name("arguments")
            first = arguments.named_children[0] if arguments and arguments.named_children else None
            path = _string(first)
            if verb not in (*_HTTP_VERBS, "all") or not path or not path.startswith("/"):
                continue
            yield node, verb.upper() if verb != "all" else "ANY", path, arguments

    def _routes(self, root: Node, file: str) -> list[RouteInfo]:
        """What a test client can call."""
        return [
            RouteInfo([method], path, file, _line(node))
            for node, method, path, _ in self._route_calls(root)
        ]

    def _shared_state(self, root: Node, file: str) -> list[SharedState]:
        """Step 49 (K5): a route callback that assigns a module-level let or var: one value
        for every visitor, not one per request."""
        variables: set[str] = set()
        functions: dict[str, Node] = {}
        for statement in root.named_children:
            declaration = statement.child_by_field_name("declaration") or statement
            if declaration.type == "function_declaration":
                functions[_text(declaration.child_by_field_name("name"))] = declaration
            if declaration.type == "variable_declaration" or (
                declaration.type == "lexical_declaration" and _text(declaration).startswith("let")
            ):
                for item in declaration.named_children:
                    name = (
                        item.child_by_field_name("name")
                        if item.type == "variable_declarator"
                        else None
                    )
                    if name is not None and name.type == "identifier":
                        variables.add(_text(name))
        if not variables:
            return []
        found = []
        for _, method, path, arguments in self._route_calls(root):
            for argument in arguments.named_children[1:]:
                target = (
                    functions.get(_text(argument)) if argument.type == "identifier" else argument
                )
                if target is None or target.type not in _FUNCTIONS:
                    continue
                for node in _walk(target):
                    left = (
                        node.child_by_field_name("left")
                        if node.type == "assignment_expression"
                        else None
                    )
                    if left is not None and left.type == "identifier" and _text(left) in variables:
                        handler = f"the handler of {method} {path}"
                        found.append(SharedState(file, _line(node), handler, _text(left)))
        return found

    def _read_class(self, node: Node, file: str) -> ClassInfo:
        info = ClassInfo(_text(node.child_by_field_name("name")), file, _line(node))
        parent = node.parent
        while parent is not None:
            if parent.type in (*_CLASSES, "function_declaration", "arrow_function",
                               "method_definition", "function_expression"):  # fmt: skip
                info.top_level = False
                break
            parent = parent.parent
        info.tags = trace_tags(_comments_before(node))
        body = node.child_by_field_name("body")
        attributes: dict[str, Attribute] = {}
        methods: list[tuple[Node, MethodInfo]] = []
        for member in body.named_children if body is not None else []:
            if member.type in ("field_definition", "public_field_definition"):
                name_node = member.child_by_field_name("property") or member.child_by_field_name(
                    "name"
                )
                name = _text(name_node).lstrip("#")
                if name:
                    kind = _type(member.child_by_field_name("type"))
                    attributes.setdefault(name, Attribute(name, kind, _line(member)))
            elif member.type == "method_definition":
                params, properties = _parameters(member)
                name = _method_name(member)
                for prop in properties:  # constructor(private repo: Repo)
                    attributes.setdefault(prop.name, Attribute(prop.name, prop.type, _line(member)))
                method = MethodInfo(
                    name,
                    _line(member),
                    params,
                    tags=trace_tags(_comments_before(member)),
                    returns=_type(member.child_by_field_name("return_type")),
                )
                methods.append((member, method))
        for member, method in methods:  # this.x = ... (in the constructor or elsewhere)
            self._this_attributes(member, attributes, {p.name: p.type for p in method.params})
        info.attributes = list(attributes.values())
        kinds = {a.name: _class_type(a.type) for a in info.attributes}
        for member, method in methods:
            method.calls = self._calls(member, kinds, info.name)
        info.methods = [m for _, m in methods]
        return info

    def _read_interface(self, node: Node, file: str) -> ClassInfo:
        """A TypeScript interface: the design's classes of kind interface."""
        info = ClassInfo(_text(node.child_by_field_name("name")), file, _line(node))
        info.tags = trace_tags(_comments_before(node))
        body = node.child_by_field_name("body")
        for member in body.named_children if body is not None else []:
            if member.type == "method_signature":
                params, _ = _parameters(member)
                info.methods.append(
                    MethodInfo(
                        _text(member.child_by_field_name("name")),
                        _line(member),
                        params,
                        tags=trace_tags(_comments_before(member)),
                        returns=_type(member.child_by_field_name("return_type")),
                    )
                )
            elif member.type == "property_signature":
                name = _text(member.child_by_field_name("name"))
                info.attributes.append(
                    Attribute(name, _type(member.child_by_field_name("type")), _line(member))
                )
        return info

    @staticmethod
    def _this_attributes(
        method: Node, attributes: dict[str, Attribute], params: dict[str, str | None]
    ) -> None:
        body = method.child_by_field_name("body")
        if body is None:
            return
        for node in _walk(body, _NESTED):
            if node.type != "assignment_expression":
                continue
            name = _this_member(node.child_by_field_name("left"))
            if not name:
                continue
            right = node.child_by_field_name("right")
            kind = None
            if right is not None and right.type == "identifier":
                kind = params.get(_text(right))
            elif right is not None and right.type == "new_expression":
                constructor = right.child_by_field_name("constructor")
                kind = _text(constructor) if constructor is not None else None
            known = attributes.get(name)
            if known is None:
                attributes[name] = Attribute(name, kind, _line(node))
            elif known.type is None:
                known.type = kind

    def _calls(self, method: Node, kinds: dict[str, str | None], owner: str) -> list[Call]:
        body = method.child_by_field_name("body")
        if body is None:
            return []
        variables = self._variables(method, body)
        calls = []
        for node in _walk(body, _NESTED):
            if node.type == "new_expression":  # new Chore(...): a call of its constructor
                constructor = node.child_by_field_name("constructor")
                if constructor is not None and constructor.type == "identifier":
                    name = _text(constructor)
                    calls.append(Call(name, "constructor", _line(node), name, via="class"))
                continue
            if node.type != "call_expression":
                continue
            called = node.child_by_field_name("function")
            if called is None or called.type != "member_expression":
                continue
            name = _text(called.child_by_field_name("property")).lstrip("#")
            target_node = called.child_by_field_name("object")
            line = _line(node)
            attribute = _this_member(target_node)
            if attribute:  # this.repo.save()
                calls.append(Call(attribute, name, line, kinds.get(attribute)))
            elif target_node is not None and target_node.type == "this":  # this.helper()
                calls.append(Call("this", name, line, owner, via="self"))
            elif target_node is not None and target_node.type == "identifier":
                target = _text(target_node)
                if target[:1].isupper():  # Book.create()
                    calls.append(Call(target, name, line, target, via="class"))
                elif target in variables:
                    kind, origin = variables[target]
                    calls.append(
                        Call(target, name, line, _class_type(kind), via="variable", origin=origin)
                    )
        return sorted(calls, key=lambda c: (c.line, c.target, c.method))

    @staticmethod
    def _variables(method: Node, body: Node) -> dict[str, tuple[str | None, str | None]]:
        params, _ = _parameters(method)
        found: dict[str, tuple[str | None, str | None]] = {p.name: (p.type, None) for p in params}
        for node in _walk(body, _NESTED):
            if node.type != "variable_declarator":
                continue
            name = _text(node.child_by_field_name("name"))
            kind = _type(node.child_by_field_name("type"))
            origin = None
            value = node.child_by_field_name("value")
            if value is not None and value.type == "await_expression" and value.named_children:
                value = value.named_children[0]
            if value is not None and value.type == "new_expression" and kind is None:
                kind = _text(value.child_by_field_name("constructor")) or None
            if value is not None and value.type == "call_expression":
                called = value.child_by_field_name("function")
                if called is not None and called.type == "member_expression":
                    attribute = _this_member(called.child_by_field_name("object"))
                    method_name = _text(called.child_by_field_name("property"))
                    owner = called.child_by_field_name("object")
                    if attribute:
                        origin = f"{attribute}.{method_name}"
                    elif owner is not None and owner.type == "this":
                        origin = f"self.{method_name}"
            before = found.get(name, (None, None))
            found[name] = (before[0] or kind, before[1] or origin)
        return found

    def read_tests(self, path: Path, relative: str) -> list[TestInfo]:
        """test('test_uc01_add_book', () => { // Verifies: REQ-001-AC1 ... })"""
        try:
            tree = self._parse(path, path.read_bytes())
        except OSError:
            return []
        found: list[TestInfo] = []
        for node in _walk(tree.root_node):
            if node.type != "call_expression":
                continue
            called = node.child_by_field_name("function")
            if called is None or _text(called) not in ("test", "it"):
                continue
            arguments = node.child_by_field_name("arguments")
            items = arguments.named_children if arguments is not None else []
            name = _string(items[0]) if items else None
            if not name:
                continue
            body = items[1] if len(items) > 1 else None
            code = _text(body)
            # Inside describe('Loans', ...), Vitest reports "Loans > name" (step 19 check).
            name = " > ".join([*_groups(node), name])
            found.append(
                TestInfo(
                    name,
                    relative,
                    _line(node),
                    trace_tags(code, "Verifies"),
                    bool(re.search(r"\bexpect\s*\(|\bassert\b|\bfc\.assert\s*\(", code)),
                    is_property=bool(_PROPERTY.search(code)),
                    source=_text(node),
                )
            )
        return found


_PROPERTY = re.compile(r"\bfc\.(?:assert|property|asyncProperty)\s*\(")  # fast-check (step 29)


def _groups(node: Node) -> list[str]:
    """The names of the describe() blocks a test is in, outermost first."""
    found = []
    current = node.parent
    while current is not None:
        if current.type == "call_expression":
            called = current.child_by_field_name("function")
            arguments = current.child_by_field_name("arguments")
            items = arguments.named_children if arguments is not None else []
            if called is not None and _text(called) == "describe" and items:
                name = _string(items[0])
                if name:
                    found.append(name)
        current = current.parent
    return list(reversed(found))


class JavaScriptAdapter(LanguageAdapter):
    def __init__(self, typescript: bool = False) -> None:
        self.typescript = typescript
        self.name = "typescript" if typescript else "javascript"
        self.extension = ".ts" if typescript else ".js"
        self.file_extensions = (".ts", ".mts", ".tsx") if typescript else (".js", ".mjs", ".jsx")
        # Vitest runs .js tests in a TypeScript project too (found in the large end-to-end
        # test: the system tests were .js, weren't read, and were removed as test-less).
        js_tests = (".js", ".mjs", ".jsx") if typescript else ()
        self.test_extensions = self.file_extensions + js_tests

    # ------------------------------------------------------------ layout and rules

    def project_layout(self, design: DesignModel) -> dict[str, str]:
        layout: dict[str, list[str]] = {}
        for item in design.classes:
            layout.setdefault(f"src/{kebab_case(item.name)}{self.extension}", []).append(item.name)
        result = {path: f"class {', '.join(names)}" for path, names in layout.items()}
        main = f"src/main{self.extension}"
        if design.tech_stack.interface and main not in result:
            result[main] = "connects the classes and starts the program"
        result[self.dependency_file()] = 'the project\'s dependencies, with "type": "module"'
        return result

    def coding_hints(self) -> str:
        language = "TypeScript" if self.typescript else "JavaScript"
        types = (
            " Use only types Node can strip: no enums, no namespaces, and no parameter "
            "properties (write the field and assign it in the constructor)."
            if self.typescript
            else ""
        )
        return (
            f'{language} on Node.js {NODE_VERSION} with ES modules. package.json must have "type": '
            '"module"; write it with set_dependencies (as JSON), also if there are no '
            "dependencies. Packages are installed without install scripts, so none that "
            "compiles native code (better-sqlite3, sqlite3, bcrypt): for SQLite use the "
            "built-in node:sqlite (import { DatabaseSync } from 'node:sqlite'; no flag "
            f"needed on Node {NODE_VERSION}). One file per class, exported: export class "
            "LoanService. Import "
            f"with relative paths and the file extension: import {{ Book }} from "
            f"'./book{self.extension}'.{types} What the instructions call a docstring is "
            "a JSDoc comment right before the class or method: /** Implements: UC-03, "
            "SC-01, REQ-003-AC1 */. The constructor is free; private helpers start with _ or "
            "#. Errors named in a contract are classes: export class NotAvailable extends "
            "Error. Importing a file must not start a server or open files: in src/main"
            f"{self.extension}, start only when it is the program being run: import "
            "{ fileURLToPath } from 'node:url'; if (process.argv[1] === "
            "fileURLToPath(import.meta.url)) { ... }."
        )

    def test_hints(self) -> str:
        return (
            f"Vitest. Test files are tests/<name>.test{self.extension}; import {{ test, "
            "expect } from 'vitest'. Write each test at the top level (no describe): "
            "test('test_uc03_borrow_available_book', () => { ... }), the name as in the "
            "rules. What the rules call a docstring is a comment on the first line of the "
            "test's body: // Verifies: REQ-003-AC1, SC-01. Import the code with relative "
            f"paths and the extension: import {{ Catalog }} from '../src/catalog"
            f"{self.extension}'. Use a fresh temporary folder for anything written to disk "
            "(fs.mkdtempSync(path.join(os.tmpdir(), 'x-'))). Tests run without network. For "
            'a web app, test it with supertest: put {"type": "module", '
            '"dependencies": {"supertest": "^7.0.0"}} in tests/package.json.'
        )

    def deploy_hints(self) -> str:
        start = f"node src/main{self.extension}"
        return (
            f"Base image node:22-slim (Node {NODE_VERSION}; node:sqlite needs no flag). Copy "
            "package.json and run npm install --omit=dev "
            f"--ignore-scripts before copying src/, so the layer is reused. Start with {start}"
            f"{' (Node 22 runs TypeScript files directly)' if self.typescript else ''}. Run "
            "as the existing non-root user node. A web server must listen on 0.0.0.0. Keep "
            "data in a folder that is a named volume and that the user node owns."
        )

    def dependency_file(self) -> str:
        return "package.json"

    def extra_dependency_file(self) -> str:
        return "tests/package.json"

    def dependency_problem(self, text: str) -> str | None:
        """A package.json written by an agent: named packages from the npm registry only
        (no URLs, git, or local paths) and no install scripts."""
        try:
            data = json.loads(text)
        except ValueError as error:
            return f"package.json must be valid JSON: {error}"
        if not isinstance(data, dict):
            return "package.json must be a JSON object."
        unknown = sorted(set(data) - _ALLOWED_KEYS)
        if unknown:
            return f"These package.json fields aren't allowed: {', '.join(unknown)}."
        scripts = data.get("scripts") or {}
        if not isinstance(scripts, dict) or set(scripts) & _LIFECYCLE:
            return f"Install scripts ({', '.join(sorted(_LIFECYCLE))}) aren't allowed."
        for field in ("dependencies", "devDependencies"):
            packages = data.get(field) or {}
            if not isinstance(packages, dict):
                return f"{field} must be an object of package names and versions."
            for name, version in packages.items():
                if not _PACKAGE_NAME.fullmatch(name):
                    return f"{name!r} isn't a package name from the npm registry."
                if not isinstance(version, str) or not _VERSION.fullmatch(version.strip()):
                    return f"{name}: {version!r} isn't allowed. Use a version like ^4.19.2."
                if name in NATIVE_PACKAGES:
                    return native_package_problem(name)
        return None

    # ------------------------------------------------------------ Docker

    def docker_base_image(self) -> str:
        return BASE_IMAGE

    def install_command(self) -> str:
        return (
            f"if [ -f package.json ]; then {NPM}; fi && "
            f"{NPM} --no-save {VITEST} {FAST_CHECK} {ESLINT}"
            f"{' ' + TYPESCRIPT_TOOLS if self.typescript else ''} && "
            f"if [ -f tests/package.json ]; then (cd tests && {NPM}); fi"
        )

    def test_command(self) -> str:
        # The exclude is relative to --dir: 'tests/system/**' excluded nothing, so the system
        # tests ran here too, without the deployment (found in the end-to-end check).
        # The verbose reporter names each test as it ends, and our setup file (see
        # prepare_test_copy) each test as it starts: Vitest writes an empty report when it
        # is stopped, so after the time limit only these lines tell where the run stood
        # (found in the 2026-12-10 run: an endless loop, and no hint where).
        config = f"{TRACE_FOLDER}/vitest.config.mjs"
        return (
            f"npx --no-install vitest run $([ -f {config} ] && echo --config {config}) "
            "--dir tests --exclude 'system/**' "
            "--reporter=junit --reporter=verbose --outputFile.junit=reports/junit.xml"
        )

    def prepare_test_copy(self, copy: Path) -> None:
        if any(_OWN_CONFIG.match(p.name) for p in copy.iterdir()):
            return  # ours would replace it: no start lines, the run is as the project has it
        folder = copy / TRACE_FOLDER
        folder.mkdir(exist_ok=True)
        (folder / "started.mjs").write_text(_STARTED_SETUP, encoding="utf-8")
        (folder / "vitest.config.mjs").write_text(
            f"export default {{ test: {{ setupFiles: ['./{TRACE_FOLDER}/started.mjs'] }} }};\n",
            encoding="utf-8",
        )

    def unfinished_tests(self, output: str, tests: list[TestInfo]) -> dict[str, str | None]:
        # Vitest reports the tests that ended in batches, and a test looping in plain code
        # blocks its worker before the batch leaves: in the 2026-12-10 run 28 tests were
        # reported and 35 had started. The start lines are written at once, and a file's
        # tests run one after the other, so its last start is the test that was running.
        ended: dict[str, list[str]] = {}
        for match in _ENDED.finditer(output):
            ended.setdefault(match.group(1), []).append(match.group(2))
        started: dict[str, list[str]] = {}
        for match in _STARTED.finditer(output):
            started.setdefault(match.group(1), []).append(match.group(2))
        found: dict[str, str | None] = {}
        for file in sorted({t.file for t in tests}):
            done = ended.get(file, [])
            last = (started.get(file) or [None])[-1]
            # First the test that started and never ended: a test.each runs one test many
            # times, and the count of its cases hid the stuck test (review of PR #14).
            if last is not None and last not in done:
                found[file] = last
            elif len(done) < sum(1 for t in tests if t.file == file):
                found[file] = None
        return found

    def mutation_sites(self, src_dir: Path) -> list[Site]:
        spec = mutants.TYPESCRIPT if self.typescript else mutants.JAVASCRIPT
        return find_sites(src_dir, spec, self.file_extensions)

    def mutation_test_command(self, tests: list[TestInfo]) -> str | None:
        # Vitest selects files by path and tests by a pattern on their names; the pattern uses
        # each test's own name (the describe blocks before it are joined differently).
        files = " ".join(shlex.quote(f) for f in sorted({t.file for t in tests}))
        # Escaped for a JavaScript RegExp (Python's re.escape also escapes spaces, which a
        # pattern with the u flag rejects).
        names = "|".join(
            re.sub(r"[.*+?^${}()|\[\]\\/]", r"\\\g<0>", t.name.split(" > ")[-1]) for t in tests
        )
        return (
            "npx --no-install vitest run --dir tests --exclude 'system/**' --bail=1 "
            f"--reporter=dot {files} -t {shlex.quote(names)}"
        )

    def test_mistakes(self, tests_dir: Path) -> list[str]:
        """fc.property with an async function: fast-check doesn't wait for it, so the
        property fails at its first value with no error ("Counterexample: [0]"). Found in
        the ski-app run (2026-12-11): the Bug Fixer looked only at the code, six times."""
        found = []
        reader = self._reader()
        if reader is None:
            return []
        for path in sorted(Path(tests_dir).rglob("*")):
            if path.suffix not in self.file_extensions or "node_modules" in path.parts:
                continue
            try:
                tree = reader._parse(path, path.read_bytes())
            except OSError:
                continue
            for line in _async_properties(tree.root_node):
                found.append(
                    f"{path.relative_to(Path(tests_dir).parent).as_posix()}:{line}: fc.property "
                    "gets an async function, which fast-check doesn't wait for, so the property "
                    "fails at its first value. Use fc.asyncProperty, and await fc.assert."
                )
        return found

    def property_hints(self) -> str:
        return (
            "Use fast-check: import fc from 'fast-check'; fc.assert(fc.property(fc.integer({ "
            "min: 0, max: 365 }), (days) => { expect(...) }), { seed: 42, numRuns: 100 }). "
            "Always pass that seed and numRuns, so a run replays."
        )

    def system_test_command(self) -> str:
        return (
            "npx --no-install vitest run --dir tests/system --reporter=junit "
            "--outputFile=reports/junit.xml"
        )

    def system_test_hints(self) -> str:
        return (
            "Vitest with the built-in fetch. Read the address with "
            "process.env.SYSTEM_BASE_URL. Import nothing from src/: it isn't there."
        )

    def eslint_config(self, folder: Path) -> str:
        """Errors and likely bugs (ESLint's recommended rules, typescript-eslint's for .ts),
        no style. A package without "type": "module" is CommonJS."""
        try:
            package = json.loads((Path(folder) / "package.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            package = {}
        kind = (
            "module"
            if isinstance(package, dict) and package.get("type") == "module"
            else "commonjs"
        )
        lines = ['import js from "@eslint/js";', 'import globals from "globals";']
        if self.typescript:
            lines.append('import tseslint from "typescript-eslint";')
        lines += [
            "export default [",
            '  { files: ["src/**/*.{js,mjs,cjs,jsx}"], ...js.configs.recommended,',
            f'    languageOptions: {{ sourceType: "{kind}", ecmaVersion: "latest", '
            "globals: { ...globals.node } } },",
        ]
        if self.typescript:
            lines.append(
                "  ...tseslint.configs.recommended.map((c) => "
                '({ ...c, files: ["src/**/*.{ts,mts,cts,tsx}"] })),'
            )
        lines.append("];")
        return "\n".join(lines) + "\n"

    def quality_command(self, folder: Path) -> str:
        config = shlex.quote(self.eslint_config(folder))
        command = (
            f"printf %s {config} > {ESLINT_CONFIG}; "
            f"echo; echo '{MARKER}eslint'; "
            f"npx --no-install eslint -c {ESLINT_CONFIG} --format json src; "
        )
        if self.typescript:
            # A project's own tsconfig.json counts; without one, the settings Node's type
            # stripping needs (imports name the .ts file).
            command += (
                f"echo; echo '{MARKER}tsc'; if [ -f tsconfig.json ]; then "
                "npx --no-install tsc --noEmit --pretty false -p tsconfig.json; else "
                "npx --no-install tsc --noEmit --pretty false --allowImportingTsExtensions "
                "--module nodenext --moduleResolution nodenext --target es2023 --skipLibCheck "
                "$(find src -name '*.ts' -o -name '*.mts' -o -name '*.tsx'); fi; "
            )
        return command + "true"

    def import_check(self) -> str:
        # The file comes in an environment variable, not as an argument: as
        # process.argv[1], main.js would think it is the program being run and start its
        # server (found in step 19: the check hung until its timeout).
        return (
            'cd src && for f in *.js *.mjs *.ts *.mts; do [ -f "$f" ] || continue; '
            'MODULE="$PWD/$f" node --disable-warning=ExperimentalWarning --input-type=module '
            "-e 'await import(process.env.MODULE)' || exit 1; done"
        )

    def parse_results(self, junit_xml: str) -> list[TestResult]:
        """Vitest names the test file in `classname`; the results then carry it, like
        pytest's, so a result finds its test."""
        import xml.etree.ElementTree as ElementTree

        results = parse_junit(junit_xml)  # checks size and entities first
        text = re.sub(r"^\s*<\?xml[^>]*\?>", "", junit_xml)
        cases = list(ElementTree.fromstring(text).iter("testcase"))
        for result, case in zip(results, cases, strict=False):
            if result.file is None:
                result.file = case.get("classname") or None
        return results

    # ------------------------------------------------------------ reading code

    def _reader(self) -> _Reader | None:
        try:
            return _Reader(self.typescript)
        except ParserError:
            return None

    def _files(self, folder: Path, test_files: bool) -> list[Path]:
        found = []
        for path in sorted(folder.rglob("*")):
            relative = path.relative_to(folder)
            extensions = self.test_extensions if test_files else self.file_extensions
            if path.is_symlink() or not path.is_file() or path.suffix not in extensions:
                continue
            if set(relative.parts[:-1]) & _SKIPPED_FOLDERS or any(
                p.startswith(".") for p in relative.parts[:-1]
            ):
                continue
            is_test = re.search(r"\.(test|spec)\.[mc]?[jt]sx?$", path.name) is not None
            if is_test == test_files:
                found.append(path)
        return found

    def extract_structure(self, src_dir: Path) -> CodeStructure:
        src_dir = Path(src_dir)
        if not src_dir.is_dir():
            return CodeStructure()
        reader = self._reader()
        if reader is None:  # the parser is downloaded once, on first use
            return CodeStructure(
                supported=False,
                note=f"The {self.name} parser couldn't be loaded (it needs internet the first "
                "time), so drift detection and the structure check are off.",
            )
        structure = CodeStructure()
        for path in self._files(src_dir, test_files=False):
            reader.read_file(path, path.relative_to(src_dir).as_posix(), structure)
        return structure

    def extract_tests(self, tests_dir: Path) -> list[TestInfo]:
        tests_dir = Path(tests_dir)
        reader = self._reader() if tests_dir.is_dir() else None
        if reader is None:
            return []
        found: list[TestInfo] = []
        for path in self._files(tests_dir, test_files=True):
            found += reader.read_tests(path, path.relative_to(tests_dir.parent).as_posix())
        return found
