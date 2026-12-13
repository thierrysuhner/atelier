"""Where the code can be changed for mutation testing (step 35), found with tree-sitter.

A mutant is one small change that a test should notice: a comparison at a boundary, an
arithmetic or a logical operator, a constant off by one, a negated condition, a return
value replaced by an empty one, or a call left out. The rules are fixed (no model), so a
run finds the same mutants every time, and each one changes exactly one place.

Only the bodies of functions and methods are changed, never a name, a signature, a
default value, or a docstring, so the structure check sees no difference.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from tree_sitter import Node, Parser
from tree_sitter_language_pack import Error as ParserError
from tree_sitter_language_pack import get_parser

MAX_FILE_BYTES = 500_000  # a generated file larger than this is skipped
_SKIPPED_FOLDERS = {"__pycache__", ".venv", "venv", "node_modules"}


@dataclass(frozen=True)
class Site:
    """One place in a file and what it becomes."""

    file: str  # relative to the folder that was read
    function: str  # "LoanService.return_book", or "create_app" outside a class
    line: int
    start: int  # byte offsets in the file
    end: int
    old: str
    new: str
    rule: str  # comparison | arithmetic | logical | constant | condition | return | call

    @property
    def description(self) -> str:
        """In words, for the developer and the Test Engineer (never the code around it)."""
        return {
            "comparison": f"the comparison `{self.old}` became `{self.new}`",
            "arithmetic": f"the operator `{self.old}` became `{self.new}`",
            "logical": f"`{self.old}` became `{self.new}`",
            "constant": f"the constant {self.old} became {self.new}",
            "condition": "a condition was negated",
            "return": f"a return value became `{self.new}`",
            "call": "a call was left out",
        }[self.rule]


# ---------------------------------------------------------------- the rules per language


@dataclass(frozen=True)
class _Spec:
    grammar: str
    comparisons: dict[str, str]
    arithmetic: dict[str, str]
    logical: dict[str, str]
    binary_nodes: frozenset[str]  # nodes whose operator is changed
    number: str  # the node type of a number
    conditions: frozenset[str]  # statements whose condition can be negated
    empty_value: str  # what a return value becomes
    empty_statement: str  # what a left-out call becomes
    statement_calls: frozenset[str]  # a call used as a statement


PYTHON = _Spec(
    grammar="python",
    comparisons={
        "<": "<=",
        "<=": "<",
        ">": ">=",
        ">=": ">",
        "==": "!=",
        "!=": "==",
        "in": "not in",
        "not in": "in",
        "is": "is not",
        "is not": "is",
    },  # fmt: skip
    arithmetic={
        "+": "-",
        "-": "+",
        "*": "/",
        "/": "*",
        "//": "*",
        "%": "//",
        "+=": "-=",
        "-=": "+=",
    },  # fmt: skip
    logical={"and": "or", "or": "and"},
    binary_nodes=frozenset(
        {"comparison_operator", "binary_operator", "boolean_operator", "augmented_assignment"}
    ),  # fmt: skip
    number="integer",
    conditions=frozenset({"if_statement", "elif_clause", "while_statement"}),
    empty_value="None",
    empty_statement="pass",
    statement_calls=frozenset({"call", "await"}),
)

JAVASCRIPT = _Spec(
    grammar="javascript",
    comparisons={
        "<": "<=",
        "<=": "<",
        ">": ">=",
        ">=": ">",
        "===": "!==",
        "!==": "===",
        "==": "!=",
        "!=": "==",
    },  # fmt: skip
    arithmetic={"+": "-", "-": "+", "*": "/", "/": "*", "%": "*", "+=": "-=", "-=": "+="},
    logical={"&&": "||", "||": "&&"},
    binary_nodes=frozenset({"binary_expression", "augmented_assignment_expression"}),
    number="number",
    conditions=frozenset({"if_statement", "while_statement"}),
    empty_value="undefined",
    empty_statement=";",
    statement_calls=frozenset({"call_expression", "await_expression"}),
)

TYPESCRIPT = _Spec(**{**JAVASCRIPT.__dict__, "grammar": "typescript"})


_TEXT_NODES = frozenset({"string", "concatenated_string", "template_string"})


def _text(node: Node | None) -> str:
    return node.text.decode("utf-8", "replace") if node is not None and node.text else ""


def _walk(node: Node) -> Iterator[Node]:
    for child in node.children:
        yield child
        yield from _walk(child)


class _Finder:
    def __init__(self, spec: _Spec) -> None:
        self.spec = spec
        self.parser: Parser = get_parser(spec.grammar)
        self.tsx = get_parser("tsx") if spec.grammar == "typescript" else self.parser

    def parse(self, path: Path, source: bytes):
        return (self.tsx if path.suffix in (".tsx", ".jsx") else self.parser).parse(source)

    # ------------------------------------------------------------ functions and their bodies

    def functions(self, root: Node) -> Iterator[tuple[str, Node]]:
        """(name, body) of every function and method, nested ones inside their owner."""
        yield from self._functions(root, None)

    def _functions(self, node: Node, owner: str | None) -> Iterator[tuple[str, Node]]:
        for child in node.children:
            kind = child.type
            if kind in ("class_definition", "class_declaration", "class"):
                name = _text(child.child_by_field_name("name")) or owner or "?"
                yield from self._functions(child, name)
                continue
            body = None
            name = ""
            if kind in ("function_definition", "function_declaration", "method_definition",
                        "generator_function_declaration"):  # fmt: skip
                name = _text(child.child_by_field_name("name"))
                body = child.child_by_field_name("body")
            elif kind == "variable_declarator" and owner is None:  # const h = (a) => {...}
                value = child.child_by_field_name("value")
                if value is not None and value.type in ("arrow_function", "function_expression",
                                                        "function"):  # fmt: skip
                    name = _text(child.child_by_field_name("name"))
                    body = value.child_by_field_name("body")
            if body is not None and name:
                yield (f"{owner}.{name}" if owner else name), body
                continue  # functions inside it are part of it
            yield from self._functions(child, owner)

    # ------------------------------------------------------------ the sites in one body

    def sites(self, body: Node) -> Iterator[tuple[Node, str, str]]:
        """(node, new text, rule) for every change this body allows."""
        spec = self.spec
        for node in _walk(body):
            kind = node.type
            if kind in spec.binary_nodes:
                for operator in node.children:
                    if operator.is_named and operator.type not in ("not in", "is not"):
                        continue
                    text = _text(operator)
                    if text in ("+", "+=") and self._joins_text(node):
                        continue  # "a" - "b" only crashes, which every test notices
                    for table, rule in ((spec.comparisons, "comparison"),
                                        (spec.arithmetic, "arithmetic"),
                                        (spec.logical, "logical")):  # fmt: skip
                        if text in table:
                            yield operator, table[text], rule
                            break
            elif kind == spec.number and re.fullmatch(r"\d+", _text(node)):
                if not self._in_index_or_default(node):
                    yield node, str(int(_text(node)) + 1), "constant"
            elif kind in spec.conditions:
                condition = node.child_by_field_name("condition")
                if condition is not None:
                    text = _text(condition)
                    if spec is PYTHON:
                        yield condition, f"not ({text})", "condition"
                    elif condition.type == "parenthesized_expression":
                        yield condition, f"(!{text})", "condition"
            elif kind == "return_statement":
                values = [c for c in node.named_children if c.type != "comment"]
                if values and _text(values[0]) not in (spec.empty_value, "None", "null"):
                    yield values[0], spec.empty_value, "return"
            elif self._is_call_statement(node):
                yield node, spec.empty_statement, "call"

    def _is_call_statement(self, node: Node) -> bool:
        """A call whose result is not used: self.repo.save(x), await this.log(x);"""
        spec = self.spec
        if spec is PYTHON:
            # Older grammars wrap a statement in expression_statement, newer ones don't.
            if node.type == "expression_statement" and len(node.named_children) == 1:
                inner = node.named_children[0]
            elif node.type in spec.statement_calls and node.parent is not None:
                if node.parent.type != "block":
                    return False
                inner = node
            else:
                return False
            if inner.type == "await" and inner.named_children:
                inner = inner.named_children[0]
            return inner.type == "call"
        if node.type != "expression_statement" or not node.named_children:
            return False
        inner = node.named_children[0]
        if inner.type == "await_expression" and inner.named_children:
            inner = inner.named_children[0]
        return inner.type == "call_expression"

    @staticmethod
    def _joins_text(node: Node) -> bool:
        """A + that joins text: one side is a string, or itself joins text."""
        for side in node.named_children:
            if side.type in _TEXT_NODES:
                return True
            if side.type == node.type and _Finder._joins_text(side):
                return True
            if side.type in ("call", "call_expression"):
                called = _text(side.child_by_field_name("function"))
                if called in ("str", "String", "repr", "format"):
                    return True
        return False

    @staticmethod
    def _in_index_or_default(node: Node) -> bool:
        """x[0] and range(1): changing them mostly makes the program crash at once, which every
        test notices (a mutant that tells nothing)."""
        parent = node.parent
        return parent is not None and parent.type in ("subscript", "subscript_expression",
                                                      "slice")  # fmt: skip


# ---------------------------------------------------------------- reading a folder


def _valid(spec: _Spec, finder: _Finder, path: Path, source: bytes) -> bool:
    """The mutant still parses: one that doesn't would be caught by any test."""
    if finder.parse(path, source).root_node.has_error:
        return False
    if spec is PYTHON:
        try:
            ast.parse(source)
        except SyntaxError:
            return False
    return True


def find_sites(src_dir: Path, spec: _Spec, extensions: tuple[str, ...]) -> list[Site]:
    """Every change the rules allow in the code below `src_dir`, in file order."""
    src_dir = Path(src_dir)
    if not src_dir.is_dir():
        return []
    try:
        finder = _Finder(spec)
    except ParserError:
        return []
    found: list[Site] = []
    for path in sorted(src_dir.rglob("*")):
        relative = path.relative_to(src_dir)
        if (
            path.is_symlink()
            or not path.is_file()
            or path.suffix not in extensions
            or set(relative.parts[:-1]) & _SKIPPED_FOLDERS
            or any(p.startswith(".") for p in relative.parts)
            or re.search(r"\.(test|spec)\.[mc]?[jt]sx?$", path.name)
        ):
            continue
        try:
            source = path.read_bytes()
        except OSError:
            continue
        if len(source) > MAX_FILE_BYTES:
            continue
        tree = finder.parse(path, source)
        if tree.root_node.has_error:
            continue  # the structure check reports the file
        seen: set[tuple[int, int, str]] = set()
        for function, body in finder.functions(tree.root_node):
            for node, new, rule in finder.sites(body):
                key = (node.start_byte, node.end_byte, new)
                if key in seen:
                    continue
                seen.add(key)
                mutated = source[: node.start_byte] + new.encode() + source[node.end_byte :]
                if not _valid(spec, finder, path, mutated):
                    continue
                found.append(
                    Site(
                        file=relative.as_posix(),
                        function=function,
                        line=node.start_point[0] + 1,
                        start=node.start_byte,
                        end=node.end_byte,
                        old=_text(node),
                        new=new,
                        rule=rule,
                    )
                )
    return found


def apply(source: bytes, site: Site) -> bytes:
    """The file with this one change. Raises ValueError if the file isn't the one the site
    was found in."""
    if source[site.start : site.end].decode("utf-8", "replace") != site.old:
        raise ValueError(f"{site.file} changed since the mutants were made.")
    return source[: site.start] + site.new.encode() + source[site.end :]
