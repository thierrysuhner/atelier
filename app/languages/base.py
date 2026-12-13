"""What the environment needs to know about a programming language (step 12).

An adapter says where code goes, how to read its structure, and how to run its tests
in Docker. Everything language-specific stays behind this interface, so the phases
work the same for every language.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ElementTree
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from app.core.schemas import DesignModel
from app.languages.mutants import Site

MAX_MESSAGE_CHARS = 2000
MAX_REPORT_BYTES = 5_000_000


@dataclass
class Param:
    name: str
    type: str | None = None


@dataclass
class Attribute:
    name: str
    type: str | None = None
    line: int = 0


@dataclass
class Call:
    target: str  # as written: "repo" in self.repo.save(), "Book" in Book.create()
    method: str
    line: int
    target_type: str | None = None  # the class, if the code shows it
    via: str = "attribute"  # attribute (self.x.m) | self | class (Book.m) | variable
    origin: str | None = None  # a variable's source: "repo.find" for x = self.repo.find()


@dataclass
class MethodInfo:
    name: str
    line: int
    params: list[Param] = field(default_factory=list)
    calls: list[Call] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)  # from "Implements: UC-01, SC-01, ..."
    returns: str | None = None


@dataclass
class ClassInfo:
    name: str
    file: str  # relative to the folder that was read
    line: int
    attributes: list[Attribute] = field(default_factory=list)
    methods: list[MethodInfo] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    top_level: bool = True  # False: defined inside a class or function (e.g. class Meta)


@dataclass
class FunctionInfo:
    """A function outside any class, e.g. create_app()."""

    name: str
    file: str
    line: int
    params: list[Param] = field(default_factory=list)
    returns: str | None = None


@dataclass
class TestInfo:
    """One test found in the test files (not a test class for pytest)."""

    __test__ = False

    name: str  # test_x, or TestClass::test_x
    file: str  # relative to the project: tests/test_x.py
    line: int
    verifies: list[str] = field(default_factory=list)  # from "Verifies: REQ-001-AC1, SC-01"
    checks: bool = True  # it contains an assertion
    is_property: bool = False  # a property-based test (Hypothesis, fast-check; step 29)
    # Step 50: the test's own text (decorators included), to compare it with a proposal's.
    source: str = field(default="", compare=False, repr=False)

    @property
    def id(self) -> str:
        return f"test:{self.file}::{self.name}"


@dataclass
class RouteInfo:
    """A web route the code declares (step 37: compared with the design's endpoints)."""

    methods: list[str]  # GET, POST, ...; ANY for Express's app.all
    path: str  # as written: /books/<int:book_id>, /books/:id, /books/{book_id}
    file: str
    line: int
    function: str | None = None  # the decorated function (Python), if there is one

    def __str__(self) -> str:
        return f"{', '.join(self.methods)} {self.path} ({self.file}:{self.line})"


@dataclass(frozen=True)
class SharedState:
    """Step 49 (K5): a web handler that sets a module-level variable, so every visitor
    shares it (Karla's large project: after one admin logged in, everyone was that admin)."""

    file: str
    line: int
    handler: str  # "login()" or "the handler of POST /login"
    name: str


@dataclass
class CodeStructure:
    classes: list[ClassInfo] = field(default_factory=list)
    functions: list[FunctionInfo] = field(default_factory=list)
    routes: list[str] = field(default_factory=list)  # e.g. "POST /books (main.py:12)"
    route_infos: list[RouteInfo] = field(default_factory=list)  # the same, as data
    shared_state: list[SharedState] = field(default_factory=list)  # step 49
    supported: bool = True  # False: drift detection and the structure check are off
    note: str | None = None
    problems: list[str] = field(default_factory=list)  # e.g. files with syntax errors


@dataclass
class TestResult:
    __test__ = False  # not a test class for pytest

    name: str
    file: str | None
    status: str  # passed | failed | error | skipped
    message: str | None = None
    duration: float = 0.0
    counterexample: str | None = None  # a property's smallest failing input (step 29)


class ReportError(ValueError):
    """A test report that can't be read."""


class LanguageAdapter(ABC):
    name: str
    file_extensions: tuple[str, ...] = ()
    test_extensions: tuple[str, ...] = ()  # the test files it reads; () means file_extensions
    # A run without a report is an error (a test could end the process with exit code 0).
    requires_report = True
    # The framework still writes its report when it gets SIGINT (the sandbox's time limit).
    reports_when_interrupted = False

    @abstractmethod
    def project_layout(self, design: DesignModel) -> dict[str, str]:
        """Where each class goes: {path: purpose}."""

    @abstractmethod
    def extract_structure(self, src_dir: Path) -> CodeStructure:
        """Classes, attributes, methods, and calls found in the code."""

    @abstractmethod
    def test_command(self) -> str:
        """Runs the tests and, if the framework can, writes reports/junit.xml."""

    @abstractmethod
    def install_command(self) -> str:
        """Installs the test tools and the dependency file while building the test image."""

    @abstractmethod
    def docker_base_image(self) -> str: ...

    @abstractmethod
    def dependency_file(self) -> str: ...

    def parse_results(self, junit_xml: str) -> list[TestResult]:
        return parse_junit(junit_xml)

    def extract_tests(self, tests_dir: Path) -> list[TestInfo]:
        """The tests in this folder (empty if the language has no test reading)."""
        return []

    def interrupted_test(self, output: str) -> str | None:
        """The test that was running when the run was interrupted, from its output."""
        return None

    def failing_in_log(self, output: str) -> list[str]:
        """Without a report: the failing tests the framework names in its output."""
        return []

    def test_mistakes(self, tests_dir: Path) -> list[str]:
        """Mistakes in the tests that no run explains: "file:line: what and how to fix".
        Empty if the language has no such check."""
        return []

    def property_hints(self) -> str:
        """How to write a property-based test in this language (step 29); "" if none."""
        return ""

    def system_test_command(self) -> str | None:
        """Runs only tests/system (step 28) and writes reports/junit.xml; None: this language
        has no system tests. The container has tests/system only, never src/."""
        return None

    def system_test_hints(self) -> str:
        """How a system test reaches the running software in this language (step 28)."""
        return ""

    def deploy_hints(self) -> str:
        """Language-specific rules for the DevOps agent."""
        return ""

    def test_hints(self) -> str:
        """Language-specific rules for the Test Engineer."""
        return ""

    def extra_dependency_file(self) -> str | None:
        """A second dependency file for test-only tools (e.g. a test client)."""
        return None

    def dependency_problem(self, text: str) -> str | None:
        """What's wrong with this dependency file, written by an agent (None: fine)."""
        return None

    def import_check(self) -> str | None:
        """A command that fails if the code can't even be loaded (None: not available)."""
        return None

    def quality_command(self, folder: Path) -> str | None:
        """Step 38: runs the linter and the type checker on src/ in the test image (no
        network) and prints each report after a marker line (app.languages.quality).
        None: this language has neither."""
        return None

    def coding_hints(self) -> str:
        """Language-specific rules for the Developer agent."""
        return ""

    def mutation_sites(self, src_dir: Path) -> list[Site]:
        """Where the code can be changed for mutation testing (step 35); [] if this language
        has no rules."""
        return []

    def mutation_test_command(self, tests: list[TestInfo]) -> str | None:
        """Runs only these tests, stops at the first failure, and writes no report (step 35).
        None: no mutation testing for this language."""
        return None

    def stopped_early(self, output: str) -> bool:
        """The framework ended the run before all tests ran (its report looks complete)."""
        return False

    def prepare_test_copy(self, copy: Path) -> None:
        """Before the tests run in a copy of the project: files only the run needs (none by
        default). The project itself never sees them."""
        return None

    def unfinished_tests(self, output: str, tests: list[TestInfo]) -> dict[str, str | None]:
        """After a run that hit the time limit: each test file whose tests didn't all end,
        with the test it was running then, or None when that isn't known. Read from the
        output; empty when the output doesn't show it."""
        return {}


def trace_tags(text: str, word: str = "Implements") -> list[str]:
    """The IDs in a docstring's "Implements: UC-01, SC-01, REQ-001-AC1" line."""
    tags: list[str] = []
    for line in re.findall(rf"{word}:\s*([^\n]+)", text):
        tags += re.findall(r"\b[A-Z]+-\d+(?:-AC\d+)?\b", line)
    return list(dict.fromkeys(tags))


def _number(text: str | None) -> float:
    try:
        return float(text or 0)
    except ValueError:
        return 0.0


def _test_name(case: ElementTree.Element, file: str | None) -> str:
    """test_a, or TestClass::test_a for a test inside a class."""
    name = case.get("name", "?")
    classname = case.get("classname") or ""
    if file:
        module = re.sub(r"\.[^./]+$", "", file).replace("/", ".")
        if classname.startswith(f"{module}."):
            return f"{classname[len(module) + 1 :].replace('.', '::')}::{name}"
    return name


def parse_junit(junit_xml: str) -> list[TestResult]:
    """Test results from a JUnit XML report. The report comes from generated code, so
    it is treated as untrusted: limited in size and without XML entities."""
    if len(junit_xml.encode("utf-8", "replace")) > MAX_REPORT_BYTES:
        raise ReportError("The test report is too large to read.")
    if re.search(r"<!(DOCTYPE|ENTITY)", junit_xml, re.IGNORECASE):
        raise ReportError("The test report contains XML declarations that aren't allowed.")
    # An encoding declaration can't be parsed from text that is already decoded.
    text = re.sub(r"^\s*<\?xml[^>]*\?>", "", junit_xml)
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as error:
        raise ReportError(f"The test report can't be read: {error}") from error
    results = []
    for case in root.iter("testcase"):
        status, message = "passed", None
        for tag, outcome in (("error", "error"), ("failure", "failed"), ("skipped", "skipped")):
            found = case.find(tag)
            if found is not None:
                status = outcome
                message = (found.get("message") or found.text or "").strip()
                if message == "collection failure":  # the reason is only in the report's text
                    reason = re.findall(r"^E\s+(.+)$", found.text or "", re.MULTILINE)
                    message = f"{message}: {' '.join(reason[-2:])}" if reason else message
                # Object addresses ("object at 0xffffa469d730") differ on every run; the
                # agents' input would then differ too, and recorded answers never replay
                # (found in step 17).
                message = re.sub(r"\b0x[0-9a-fA-F]{6,}\b", "0x…", message)[:MAX_MESSAGE_CHARS]
                break
        file = case.get("file")
        found_example = None
        if status in ("failed", "error"):
            failure = case.find("failure") if status == "failed" else case.find("error")
            if failure is not None:
                found_example = counterexample(
                    f"{failure.get('message') or ''}\n{failure.text or ''}"
                )
        results.append(
            TestResult(
                name=_test_name(case, file),
                file=file,
                status=status,
                message=message or None,
                duration=_number(case.get("time")),
                counterexample=found_example,
            )
        )
    return results


_HYPOTHESIS = re.compile(r"(?:Falsifying example|Failing test case):\s*(\w+)\(")  # old, new wording
_FAST_CHECK = re.compile(r"Counterexample:\s*(.+)")


def counterexample(text: str) -> str | None:
    """A failing property's smallest input, from Hypothesis ("Falsifying example:
    test_fee(\n    days=1,\n)") or fast-check ("Counterexample: [1]"). Lines of pytest's
    report start with "E   "; that's taken off."""
    lines = [re.sub(r"^E\s{1,4}", "", line) for line in (text or "").splitlines()]
    joined = "\n".join(lines)
    found = _HYPOTHESIS.search(joined)
    if found:
        rest = joined[found.end() :]
        depth, end = 1, None
        for index, char in enumerate(rest):
            depth += {"(": 1, ")": -1}.get(char, 0)
            if depth == 0:
                end = index
                break
        inner = rest[:end] if end is not None else rest.split("\n\n")[0]
        arguments = ", ".join(a.strip().rstrip(",") for a in inner.splitlines() if a.strip())
        return " ".join(arguments.split())[:500] or "(no arguments)"
    found = _FAST_CHECK.search(joined)
    if found:
        return found.group(1).strip()[:500]
    return None
