"""Step 12: the language adapters (no Docker needed)."""

import json
from pathlib import Path

import pytest

from app.core.schemas import ClassDef, DesignModel, TechStack
from app.languages import adapter_for, python
from app.languages.base import ReportError, parse_junit
from app.languages.generic import GenericAdapter, UnknownToolchain
from app.languages.python import PythonAdapter, module_name, snake_case

FIXTURES = Path(__file__).parent / "fixtures"
SMALL = FIXTURES / "pyproject_small" / "src"


@pytest.fixture
def structure():
    return PythonAdapter().extract_structure(SMALL)


def by_name(items, name):
    return next(item for item in items if item.name == name)


def test_classes_are_found_with_file_and_line(structure):
    found = {(c.name, c.file, c.line) for c in structure.classes}
    assert found == {
        ("LoanRepository", "loan_repository.py", 4),
        ("LoanService", "loan_service.py", 6),
    }
    assert structure.supported and structure.problems == []


def test_methods_have_lines_and_parameters_without_self(structure):
    service = by_name(structure.classes, "LoanService")
    assert [(m.name, m.line) for m in service.methods] == [
        ("__init__", 7),
        ("borrow", 11),
        ("describe", 17),  # the def line, not the decorator's
    ]
    borrow = by_name(service.methods, "borrow")
    assert [(p.name, p.type) for p in borrow.params] == [("loan_id", "int"), ("title", "str")]
    init = by_name(service.methods, "__init__")
    assert [(p.name, p.type) for p in init.params] == [("repo", "LoanRepository"), ("limit", "int")]
    describe = by_name(service.methods, "describe")
    assert [p.name for p in describe.params] == ["title"]  # a static method keeps its first


def test_attributes_and_their_types(structure):
    service = by_name(structure.classes, "LoanService")
    assert [(a.name, a.type, a.line) for a in service.attributes] == [
        ("repo", "LoanRepository", 8),
        ("limit", "int", 9),
    ]
    repository = by_name(structure.classes, "LoanRepository")
    assert [(a.name, a.type) for a in repository.attributes] == [("loans", "dict[int, str]")]


def test_calls_on_attributes_have_line_and_class(structure):
    borrow = by_name(by_name(structure.classes, "LoanService").methods, "borrow")
    assert [(c.target, c.method, c.line, c.target_type) for c in borrow.calls] == [
        ("repo", "count", 12, "LoanRepository"),
        ("repo", "save", 14, "LoanRepository"),
    ]


def read(tmp_path, code):
    (tmp_path / "code.py").write_text(code, encoding="utf-8")
    return PythonAdapter().extract_structure(tmp_path)


def test_static_calls_and_things_that_are_not_calls_on_classes(tmp_path):
    structure = read(
        tmp_path,
        "import json\n"
        "class A:\n"
        "    def f(self, other):\n"
        "        Book.create(1)\n"
        "        json.dumps({})\n"
        "        other.repo.save()\n"
        "        self.helper()\n",
    )
    calls = structure.classes[0].methods[0].calls
    assert [(c.target, c.method, c.target_type) for c in calls] == [
        ("Book", "create", "Book"),
        ("self", "helper", "A"),  # a scenario can show a message to itself
    ]


def test_dataclass_fields_tuples_and_created_objects(tmp_path):
    structure = read(
        tmp_path,
        "@dataclass\n"
        "class Book:\n"
        "    title: str\n"
        "    pages: int = 0\n"
        "class S:\n"
        "    def __init__(self):\n"
        "        self.a, self.b = 1, 2\n"
        "        self.repo = Repo()\n"
        "        self.other: 'Repo | None' = None\n"
        "    async def run(self, *items, key=1, **extra):\n"
        "        await self.repo.load()\n",
    )
    book, service = structure.classes
    assert (book.line, [a.name for a in book.attributes]) == (2, ["title", "pages"])
    kinds = {a.name: a.type for a in service.attributes}
    assert set(kinds) == {"a", "b", "repo", "other"} and kinds["repo"] == "Repo"
    run = by_name(service.methods, "run")
    assert [p.name for p in run.params] == ["*items", "key", "**extra"]
    assert run.calls[0].target_type == "Repo"


def test_an_error_only_python_sees_is_reported(tmp_path):
    """Found in step 16: tree-sitter read a wrongly indented method without an error, so
    the methods seemed to be missing from the code."""
    (tmp_path / "shop.py").write_text(
        "class Shop:\n    def __init__(self):\n        self.x = 1\n\n  def total(self):\n"
        "        return 0\n"
    )
    problems = PythonAdapter().extract_structure(tmp_path).problems
    assert problems == ["shop.py: syntax error on line 5 (unindent does not match any outer "
                        "indentation level), the result may be incomplete"]  # fmt: skip


def test_broken_and_outside_files(tmp_path):
    (tmp_path / "broken.py").write_text("class A:\n    def f(self\n", encoding="utf-8")
    outside = tmp_path.parent / "outside_secret.py"
    outside.write_text("class Secret: pass\n", encoding="utf-8")
    (tmp_path / "link.py").symlink_to(outside)
    structure = PythonAdapter().extract_structure(tmp_path)
    assert any("broken.py" in p for p in structure.problems)
    assert "Secret" not in {c.name for c in structure.classes}


def test_a_missing_folder_is_an_empty_structure(tmp_path):
    assert PythonAdapter().extract_structure(tmp_path / "none").classes == []


def test_a_parser_that_cannot_be_loaded_is_a_visible_note(tmp_path, monkeypatch):
    def offline(language):
        raise python.ParserError("no internet")

    monkeypatch.setattr(python, "get_language", offline)
    (tmp_path / "a.py").write_text("class A: pass\n", encoding="utf-8")
    structure = PythonAdapter().extract_structure(tmp_path)
    assert not structure.supported and "needs internet" in structure.note


@pytest.mark.parametrize(
    ("name", "expected"),
    [("LoanService", "loan_service"), ("HTTPServer", "http_server"), ("Book", "book")],
)
def test_file_names(name, expected):
    assert snake_case(name) == expected


def test_layout_has_a_module_for_each_class():
    design = DesignModel.model_validate(json.loads((FIXTURES / "library_design.json").read_text()))
    layout = PythonAdapter().project_layout(design)
    assert layout["src/loan_service.py"] == "class LoanService"
    assert "requirements.txt" in layout
    assert len([p for p in layout if p.startswith("src/")]) == len(design.classes) + 1
    assert "starts the program" in layout["src/main.py"]  # the design has an interface


def test_python_commands():
    adapter = PythonAdapter()
    assert "--junitxml=reports/junit.xml" in adapter.test_command()
    assert adapter.docker_base_image().startswith("python:3.12-slim@sha256:")
    assert adapter.dependency_file() == "requirements.txt"


def test_object_addresses_in_failures_are_the_same_every_run():
    """Found in step 17: "object at 0xffffa469d730" changed per run, so the Bug Fixer's
    input changed and its recorded answer never replayed."""
    results = parse_junit(
        '<testsuites><testsuite><testcase classname="t" name="test_a" file="tests/t.py">'
        '<failure message="where f = &lt;repo.Repo object at 0xffffa469d730&gt;.f"/>'
        "</testcase></testsuite></testsuites>"
    )
    assert results[0].message == "where f = <repo.Repo object at 0x…>.f"


def test_junit_results():
    results = parse_junit(
        '<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite>'
        '<testcase classname="tests.test_a" name="test_ok" file="tests/test_a.py" time="0.5"/>'
        '<testcase classname="tests.test_a.TestX" name="test_bad" file="tests/test_a.py">'
        '<failure message="assert 1 == 2">trace</failure></testcase>'
        '<testcase classname="tests.test_a" name="test_err"><error message="boom"/></testcase>'
        '<testcase classname="tests.test_a" name="test_skip"><skipped message="no"/></testcase>'
        "</testsuite></testsuites>"
    )
    assert [(r.name, r.status) for r in results] == [
        ("test_ok", "passed"),
        ("TestX::test_bad", "failed"),
        ("test_err", "error"),
        ("test_skip", "skipped"),
    ]
    assert results[0].duration == 0.5 and results[1].message == "assert 1 == 2"


@pytest.mark.parametrize(
    "report",
    [
        '<!DOCTYPE x [<!ENTITY a "aaaa">]><testsuite>&a;</testsuite>',
        "not xml",
        "<testsuite>" + "x" * 5_000_001 + "</testsuite>",
    ],
)
def test_a_dangerous_or_broken_report_is_refused(report):
    with pytest.raises(ReportError):
        parse_junit(report)


@pytest.mark.parametrize("language", ["Python 3.12", "python", "py"])
def test_python_gets_the_full_adapter(language):
    assert isinstance(adapter_for(language), PythonAdapter)


def test_other_languages_get_partial_support_with_a_note(tmp_path):
    adapter = adapter_for("Java 21")  # JavaScript/TypeScript have a full adapter (step 19)
    assert isinstance(adapter, GenericAdapter)
    structure = adapter.extract_structure(tmp_path)
    assert not structure.supported and "drift detection" in structure.note
    assert adapter.docker_base_image().startswith("maven:")
    assert "pom.xml" in adapter.install_command()


def test_an_unknown_language_says_so():
    adapter = adapter_for("cobol")
    assert not adapter.extract_structure(Path(".")).supported
    with pytest.raises(UnknownToolchain, match="cobol"):
        adapter.test_command()


def test_a_class_inside_a_method_keeps_its_own_attributes_and_calls(tmp_path):
    structure = read(
        tmp_path,
        "class A:\n"
        "    def f(self):\n"
        "        self.mine = 1\n"
        "        class Inner:\n"
        "            def g(self):\n"
        "                self.value = 1\n"
        "                self.repo.save()\n",
    )
    outer, inner = structure.classes
    assert [a.name for a in outer.attributes] == ["mine"] and outer.methods[0].calls == []
    assert [a.name for a in inner.attributes] == ["value"]
    assert [c.method for c in inner.methods[0].calls] == ["save"]


def test_hidden_folders_are_not_read(tmp_path):
    (tmp_path / ".proposals" / "p1").mkdir(parents=True)
    (tmp_path / ".proposals" / "p1" / "copy.py").write_text("class Copy: pass\n")
    (tmp_path / "real.py").write_text("class Real: pass\n")
    assert [c.name for c in PythonAdapter().extract_structure(tmp_path).classes] == ["Real"]


@pytest.mark.parametrize(
    ("name", "file"),
    [
        ("Email", "email_module"),  # would hide Python's email module
        ("Queue", "queue_module"),
        ("Calendar", "calendar_module"),
        ("Class", "class_module"),  # `import class` is a syntax error
        ("Import", "import_module"),
        ("LoanService", "loan_service"),
    ],
)
def test_file_names_never_hide_python_modules(name, file):
    assert module_name(name) == file
    design = DesignModel(tech_stack=TechStack(language="python"), classes=[ClassDef(name=name)])
    assert f"src/{file}.py" in PythonAdapter().project_layout(design)


@pytest.mark.parametrize(
    ("language", "name"),
    [("golang", "go"), ("Go 1.23", "go"), ("Rust", "rust"), ("Ruby 3", "ruby")],
)
def test_common_language_names_find_their_toolchain(language, name):
    adapter = adapter_for(language)
    assert adapter.name == name and adapter.toolchain is not None


@pytest.mark.parametrize(
    ("output", "stopped"),
    [
        ("!!!!!!!! _pytest.outcomes.Exit: done !!!!!!!!\n2 passed", True),
        ("!!!!! stopping after 1 failures !!!!!\n", True),
        ("!!!! Interrupted: 1 error during collection !!!!\n", True),
        ("2 passed in 0.01s\n", False),
        ("print('!!! important !!!')\n", False),
    ],
)
def test_a_run_that_stopped_early_is_recognised(output, stopped):
    assert PythonAdapter().stopped_early(output) is stopped
