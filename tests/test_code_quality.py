"""Step 38: the linter and the type checker on the generated code."""

import json
import shutil
from pathlib import Path

import pytest

from app.agents import developer
from app.core import code_quality
from app.core.phases import PhaseController
from app.core.schemas import DesignModel
from app.core.workspace import Workspace, WorkspaceError
from app.languages import adapter_for
from app.languages.javascript import JavaScriptAdapter
from app.languages.python import PythonAdapter
from app.languages.quality import (
    MARKER,
    Finding,
    parse,
    parse_eslint,
    parse_pyright,
    parse_ruff,
    parse_tsc,
)
from app.services import artefacts as artefacts_service
from tests.test_architect import _remember_prompts, prompts  # noqa: F401 (fixture)
from tests.test_developer import calls, needs_npx, run, write_all
from tests.test_developer import ws as developer_ws  # noqa: F401 (fixture)
from tests.test_llm_openrouter import answer
from tests.test_sandbox import needs_docker
from tests.test_test_engineer import project

RUFF = json.dumps([
    {"code": "F821", "filename": "/workspace/src/loan.py", "location": {"row": 25, "column": 12},
     "message": "Undefined name `total`"},
    {"code": "F401", "filename": "/workspace/src/loan.py", "location": {"row": 1, "column": 8},
     "message": "`os` imported but unused"},
    {"code": None, "filename": "/workspace/src/book.py", "location": {"row": 3, "column": 1},
     "message": "SyntaxError: Expected an expression"},
])  # fmt: skip
PYRIGHT = json.dumps({"generalDiagnostics": [
    {"file": "/workspace/src/loan.py", "severity": "error", "rule": "reportCallIssue",
     "message": "Expected 0 positional arguments", "range": {"start": {"line": 28}}},
    {"file": "/workspace/src/loan.py", "severity": "error", "rule": "reportReturnType",
     "message": 'Type "Book | None" is not assignable to return type "Book"\n  more',
     "range": {"start": {"line": 9}}},
    {"file": "/workspace/src/loan.py", "severity": "error", "rule": "reportUndefinedVariable",
     "message": '"total" is not defined', "range": {"start": {"line": 24}}},
    {"file": "/workspace/src/loan.py", "severity": "information", "message": "fyi",
     "range": {"start": {"line": 1}}},
]})  # fmt: skip
ESLINT = json.dumps([{"filePath": "/workspace/src/a.js", "messages": [
    {"ruleId": "no-undef", "severity": 2, "line": 2, "message": "'thing' is not defined."},
    {"ruleId": "no-unused-vars", "severity": 2, "line": 1, "message": "'fs' is unused."},
    {"ruleId": None, "fatal": True, "severity": 2, "line": 7, "message": "Parsing error"},
]}])  # fmt: skip
TSC = """src/task.ts(66,10): error TS2304: Cannot find name 'notDefined'.
src/task.ts(12,3): error TS2322: Type 'string' is not assignable to type 'number'.
src/main.ts(1,1): error TS1005: ';' expected.
something else
"""


@pytest.fixture(autouse=True)
def _no_import_check(monkeypatch):
    monkeypatch.setattr(developer, "_import_problem", lambda ws, folder, adapter: None)


def output(**reports: str) -> str:
    return "".join(f"\n{MARKER}{tool}\n{text}" for tool, text in reports.items())


# ---------------------------------------------------------------- reading the reports


def test_ruff_errors_are_only_what_fails_at_run_time():
    found = {(f.code, f.line, f.severity) for f in parse_ruff(RUFF)}
    assert found == {("F821", 25, "error"), ("F401", 1, "warning"), ("syntax", 3, "error")}
    assert parse_ruff(RUFF)[0].file == "src/loan.py"


def test_pyright_type_annotations_are_warnings_and_wrong_calls_errors():
    found = {(f.code, f.line, f.severity) for f in parse_pyright(PYRIGHT)}
    assert found == {
        ("reportCallIssue", 29, "error"), ("reportReturnType", 10, "warning"),
        ("reportUndefinedVariable", 25, "error"),
    }  # fmt: skip
    returns = next(f for f in parse_pyright(PYRIGHT) if f.code == "reportReturnType")
    assert returns.message == 'Type "Book | None" is not assignable to return type "Book"'


def test_eslint_and_tsc_reports_are_read():
    assert {(f.code, f.severity) for f in parse_eslint(ESLINT)} == {
        ("no-undef", "error"), ("no-unused-vars", "warning"), ("syntax", "error"),
    }  # fmt: skip
    assert [(f.file, f.line, f.code, f.severity) for f in parse_tsc(TSC)] == [
        ("src/task.ts", 66, "TS2304", "error"), ("src/task.ts", 12, "TS2322", "warning"),
        ("src/main.ts", 1, "TS1005", "error"),
    ]  # fmt: skip


def test_the_tools_reports_are_split_errors_first_and_an_undefined_name_counted_once():
    findings, unread = parse(output(ruff=RUFF, pyright=PYRIGHT))
    assert unread == []
    assert [f.severity for f in findings] == ["error"] * 3 + ["warning"] * 2
    assert "reportUndefinedVariable" not in {f.code for f in findings}  # ruff's F821 is enough
    text = next(f for f in findings if f.code == "F821").text()
    assert text == "src/loan.py:25: Undefined name `total` (ruff F821)"


def test_a_tool_without_a_report_is_named():
    findings, unread = parse(output(ruff="[]", pyright="Error: node not found"))
    assert findings == [] and unread == ["pyright"]


def test_a_finding_keeps_its_key_when_lines_move():
    a = Finding("ruff", "src/a.py", 3, "F821", "Undefined name `x`", "error")
    assert a.key == Finding("ruff", "src/a.py", 9, "F821", "Undefined name `x`", "error").key


# ---------------------------------------------------------------- the adapters


def test_each_adapter_has_its_tools_or_none(tmp_path):
    python = PythonAdapter()
    assert "ruff==" in python.install_command() and "pyright" in python.install_command()
    assert f"{MARKER}ruff" in python.quality_command(tmp_path)
    assert f"{MARKER}pyright" in python.quality_command(tmp_path)
    script = JavaScriptAdapter().quality_command(tmp_path)
    assert f"{MARKER}eslint" in script and "tsc" not in script
    assert f"{MARKER}tsc" in JavaScriptAdapter(typescript=True).quality_command(tmp_path)
    assert "typescript@" in JavaScriptAdapter(typescript=True).install_command()
    assert adapter_for("cobol").quality_command(tmp_path) is None


def test_eslint_reads_module_or_commonjs_from_the_package(tmp_path):
    assert 'sourceType: "commonjs"' in JavaScriptAdapter().eslint_config(tmp_path)
    (tmp_path / "package.json").write_text('{"type": "module"}')
    assert 'sourceType: "module"' in JavaScriptAdapter().eslint_config(tmp_path)


# ---------------------------------------------------------------- results and the approval


def report(*findings: Finding) -> code_quality.Report:
    return code_quality.Report(True, list(findings))


UNDEFINED = Finding("ruff", "src/loan.py", 25, "F821", "Undefined name `total`", "error")
UNUSED = Finding("ruff", "src/loan.py", 1, "F401", "`os` imported but unused", "warning")


@pytest.fixture
def code_ws(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    return project("library", phase="code")


def test_a_result_is_current_until_the_code_changes(code_ws):
    design = code_ws.read_design()
    code_quality.remember(code_ws, code_ws.root, design, report(UNDEFINED, UNUSED))
    assert code_quality.open_errors(code_ws) == [UNDEFINED]
    (code_ws.root / "src" / "loan.py").write_text("# edited by hand\n")
    assert code_quality.current(code_ws) is None and code_quality.open_errors(code_ws) is None


def test_an_open_error_blocks_the_approval_until_it_is_accepted_with_a_reason(code_ws):
    code_quality.remember(code_ws, code_ws.root, code_ws.read_design(), report(UNDEFINED))
    ok, reason = PhaseController(code_ws).can_approve("code")
    assert not ok and "linter or type checker finds 1 error(s)" in reason
    with pytest.raises(WorkspaceError, match="Say why"):
        code_quality.accept(code_ws, " ")
    assert code_quality.accept(code_ws, "total comes from a plugin at run time") == 1
    assert PhaseController(code_ws).can_approve("code")[0]


def test_warnings_never_block(code_ws):
    code_quality.remember(code_ws, code_ws.root, code_ws.read_design(), report(UNUSED))
    assert PhaseController(code_ws).can_approve("code")[0]


def test_approving_checks_old_code_first(code_ws, monkeypatch):
    monkeypatch.setattr(code_quality, "run_tools", lambda folder, design: report(UNDEFINED))
    notices = artefacts_service.approve(code_ws, "code")
    assert notices[0].kind == "error" and "1 error(s)" in notices[0].text
    assert code_quality.current(code_ws) is not None


def test_without_docker_the_approval_goes_ahead(code_ws):
    notices = artefacts_service.approve(code_ws, "code")  # run_tools can't run in tests
    assert notices[0].kind == "success"


# ---------------------------------------------------------------- the Bug Fixer


def test_a_bug_fixer_patch_that_adds_an_error_is_sent_back(code_ws, monkeypatch):
    from app.agents import bug_fixer
    from app.core.structure_check import check_folder
    from app.tools import sandbox
    from tests.test_test_engineer import passed

    monkeypatch.setattr(sandbox, "run_tests", lambda folder: passed())
    design = code_ws.read_design()
    old = Finding("ruff", "src/book.py", 3, "F821", "Undefined name `isbn`", "error")
    code_quality.remember(code_ws, code_ws.root, design, report(old))  # before the patch
    session = bug_fixer._FixSession(
        code_ws, code_ws.root, design, code_ws.read_requirements(),
        "tests/test_library.py::test_uc01_add_book", {},
        {d.message for d in check_folder(code_ws.root, design)}, set(),
    )  # fmt: skip
    monkeypatch.setattr(code_quality, "run_tools", lambda folder, design: report(old))
    assert session.check("code_bug") is None  # the error it had before is left alone
    monkeypatch.setattr(code_quality, "run_tools", lambda folder, design: report(old, UNDEFINED))
    refused = session.check("code_bug")
    assert refused and "adds lint or type errors" in refused and "total" in refused


# ---------------------------------------------------------------- the Developer


def tidy(ws: Workspace):
    """The model's step: book.py with one more comment line."""
    text = (ws.root / "src" / "book.py").read_text(encoding="utf-8")
    return calls(("write_file", {"path": "/project/src/book.py", "content": text + "# tidy\n"}))


@needs_npx
def test_the_developer_gets_the_errors_in_its_next_round(developer_ws, tmp_path, monkeypatch):  # noqa: F811
    results = iter([report(UNDEFINED, UNUSED), report(UNUSED)])
    monkeypatch.setattr(code_quality, "run_tools", lambda folder, design: next(results))
    reply, fake = run(developer_ws, [write_all(), answer("Done."), answer("Fixed it.")], tmp_path)
    last = prompts(fake)[-1]
    assert "THE LINTER AND TYPE CHECKER FIND THESE ERRORS" in last
    assert "/project/src/loan.py:25: Undefined name `total` (ruff F821)" in last
    assert "imported but unused" not in last  # a warning isn't sent back
    assert "no new errors and 1 warning(s)" in reply.text
    assert code_quality.open_errors(Workspace(developer_ws.root)) == []  # its result is kept


@needs_npx
def test_errors_the_code_had_before_are_left_alone(developer_ws, tmp_path, monkeypatch):  # noqa: F811
    run(developer_ws, [write_all(), answer("Done.")], tmp_path)  # the first code
    ws = Workspace(developer_ws.root)
    code_quality.remember(ws, ws.root, ws.read_design(), report(UNDEFINED))
    monkeypatch.setattr(code_quality, "run_tools", lambda folder, design: report(UNDEFINED))
    edit = tidy(ws)
    reply, fake = run(ws, [edit, answer("Changed it.")], tmp_path, developer_message="Tidy up.")
    assert not any("LINTER AND TYPE CHECKER" in p for p in prompts(fake))  # an old error
    assert "no new errors" in reply.text


@needs_npx
def test_fix_them_asks_for_the_old_errors_too(developer_ws, tmp_path, monkeypatch):  # noqa: F811
    run(developer_ws, [write_all(), answer("Done.")], tmp_path)
    ws = Workspace(developer_ws.root)
    code_quality.remember(ws, ws.root, ws.read_design(), report(UNDEFINED))
    results = iter([report(UNDEFINED), report()])
    monkeypatch.setattr(code_quality, "run_tools", lambda folder, design: next(results))
    edit = tidy(ws)
    reply, fake = run(ws, [edit, answer("Looked."), answer("Fixed.")], tmp_path,
                      developer_message="Fix these errors.", fix_quality=True)  # fmt: skip
    assert "Undefined name `total`" in prompts(fake)[-1]


# ---------------------------------------------------------------- real tools (Docker)


def _workspace(name: str, language: str, files: dict[str, str]) -> tuple[Workspace, DesignModel]:
    ws = Workspace.create(name)
    for path, text in files.items():
        (ws.root / path).parent.mkdir(parents=True, exist_ok=True)
        (ws.root / path).write_text(text, encoding="utf-8")
    design = DesignModel.model_validate({"tech_stack": {"language": language}})
    (ws.root / "design").mkdir(exist_ok=True)
    (ws.root / "design" / "design.json").write_text(design.model_dump_json())
    return ws, design


@pytest.mark.real_quality_check
@needs_docker
def test_ruff_and_pyright_find_an_undefined_name_and_a_wrong_call(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = project("library", phase="code")
    loan = ws.root / "src" / "loan.py"
    lines = len(loan.read_text().splitlines())
    loan.write_text(loan.read_text() + "\n\ndef broken():\n    return total + 1\n\n\n"
                    "def calls_it():\n    return broken(42)\n")  # fmt: skip
    result = code_quality.check(ws)
    errors = {(f.code, f.line) for f in result.errors}
    assert errors == {("F821", lines + 4), ("reportCallIssue", lines + 8)}, result
    assert code_quality.open_errors(ws) and result.note is None


@pytest.mark.real_quality_check
@needs_docker
def test_eslint_finds_an_undefined_name_in_javascript(monkeypatch):
    ws, design = _workspace("js-lint", "javascript", {
        "package.json": '{"name": "x", "version": "1.0.0"}',
        "src/a.js": "const fs = require('fs');\nfunction f(a) { return thing + a; }\n"
                    "module.exports = { f };\n",
    })  # fmt: skip
    result = code_quality.run_tools(ws.root, design)
    assert [(f.code, f.line) for f in result.errors] == [("no-undef", 2)], result
    assert [f.code for f in result.warnings] == ["no-unused-vars"]


@pytest.mark.real_quality_check
@needs_docker
def test_tsc_finds_an_undefined_name_in_typescript(monkeypatch):
    ws, design = _workspace("ts-lint", "typescript", {
        "package.json": '{"name": "x", "version": "1.0.0", "type": "module"}',
        "src/task.ts": "export function total(a: number): number {\n  return missing + a;\n}\n",
        "src/main.ts": "import { total } from './task.ts';\nconsole.log(total(1));\n",
    })  # fmt: skip
    result = code_quality.run_tools(ws.root, design)
    assert [(f.tool, f.code, f.file, f.line) for f in result.errors] == [
        ("tsc", "TS2304", "src/task.ts", 2)
    ], result


@pytest.mark.real_quality_check
@needs_docker
def test_the_library_example_has_no_errors(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = project("library", phase="code")
    result = code_quality.check(ws)
    assert result.ran and result.errors == [], result
    shutil.rmtree(ws.root / "src")
    assert "no code" in code_quality.run_tools(ws.root, ws.read_design()).note


@pytest.mark.real_quality_check
def test_without_a_linter_nothing_runs(tmp_path):
    design = DesignModel.model_validate({"tech_stack": {"language": "cobol"}})
    assert "no linter" in code_quality.run_tools(Path(tmp_path), design).note
