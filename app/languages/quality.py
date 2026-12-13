"""Step 38: the linter's and the type checker's reports, read into one list of findings.

The tools run in the test image (no network, R10) and print their reports between
markers; each language adapter knows its tools. Only what fails at run time for sure is
an *error*: a name that doesn't exist, a method or attribute that doesn't exist, a call
with the wrong arguments, a module that can't be found, a syntax error. Errors go back to
the Developer and block the approval of the code. Everything else (an unused import, a
type annotation that doesn't match, `raise` without `from`) is a *warning*: shown, never
blocking. Measured on the showcases and the workspaces before choosing: code that works
and passes its tests had dozens of type-annotation findings and no errors of these kinds.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal

Severity = Literal["error", "warning"]
MARKER = "@@se-env "  # "@@se-env ruff" starts ruff's report in the output
MAX_FINDINGS = 200

# ruff: syntax errors, undefined names, impossible comparisons, return/yield outside a
# function, and pylint's errors.
RUFF_ERRORS = ("E9", "F63", "F7", "F82", "PLE")
PYRIGHT_ERRORS = {
    "reportUndefinedVariable",
    "reportAttributeAccessIssue",
    "reportCallIssue",
    "reportMissingImports",
    "reportAbstractUsage",
}
ESLINT_ERRORS = {
    "no-undef",
    "no-const-assign",
    "no-dupe-keys",
    "no-dupe-class-members",
    "no-func-assign",
    "no-import-assign",
    "no-this-before-super",
    "getter-return",
    "no-obj-calls",
    "no-new-native-nonconstructor",
}
# tsc: cannot find name / module, no such property, wrong number of arguments, not
# callable, abstract class created; TS1xxx are syntax errors.
TSC_ERRORS = {"TS2304", "TS2552", "TS2307", "TS2339", "TS2551", "TS2554", "TS2555", "TS2349",
              "TS2511", "TS2588"}  # fmt: skip


@dataclass(frozen=True)
class Finding:
    tool: str  # ruff | pyright | eslint | tsc
    file: str  # relative to the project: src/loan_service.py
    line: int
    code: str  # F821, reportCallIssue, no-undef, TS2304
    message: str
    severity: Severity

    @property
    def key(self) -> str:
        """The same finding after edits elsewhere in the file (no line number)."""
        return f"{self.file}: {self.code} {self.message}"

    def text(self) -> str:
        return f"{self.file}:{self.line}: {self.message} ({self.tool} {self.code})"

    def to_dict(self) -> dict[str, Any]:
        return {**self.__dict__, "text": self.text(), "key": self.key}


def sections(output: str) -> dict[str, str]:
    """The output, split at the markers: {"ruff": "...", "pyright": "..."}."""
    found: dict[str, str] = {}
    current: str | None = None
    for line in output.splitlines(keepends=True):
        if line.startswith(MARKER):
            current = line[len(MARKER) :].strip()
            found[current] = ""
        elif current:
            found[current] += line
    return found


def _relative(path: str) -> str:
    path = path.replace("\\", "/")
    return path.split("/workspace/", 1)[-1].removeprefix("./")


def _json(text: str) -> Any:
    text = text.strip()
    start = min((i for i in (text.find("["), text.find("{")) if i >= 0), default=-1)
    if start < 0:
        return None
    try:
        return json.loads(text[start:])
    except ValueError:
        return None


def parse_ruff(text: str) -> list[Finding]:
    found = []
    for item in _json(text) or []:
        code = item.get("code") or "syntax"
        error = code == "syntax" or code.startswith(RUFF_ERRORS)
        found.append(Finding("ruff", _relative(item.get("filename", "")),
                             int((item.get("location") or {}).get("row") or 0), code,
                             str(item.get("message", "")).strip(),
                             "error" if error else "warning"))  # fmt: skip
    return found


def parse_pyright(text: str) -> list[Finding]:
    data = _json(text)
    found = []
    for item in (data or {}).get("generalDiagnostics", []) if isinstance(data, dict) else []:
        if item.get("severity") not in ("error", "warning"):
            continue  # information
        rule = item.get("rule") or ""
        # A diagnostic without a rule is a syntax error or an unreadable file.
        error = item.get("severity") == "error" and (rule in PYRIGHT_ERRORS or not rule)
        message = str(item.get("message", "")).split("\n", 1)[0].strip()
        line = int(((item.get("range") or {}).get("start") or {}).get("line", -1)) + 1
        found.append(Finding("pyright", _relative(item.get("file", "")), line,
                             rule or "syntax", message,
                             "error" if error else "warning"))  # fmt: skip
    return found


def parse_eslint(text: str) -> list[Finding]:
    found = []
    for file in _json(text) or []:
        for item in file.get("messages", []):
            rule = item.get("ruleId") or "syntax"
            error = bool(item.get("fatal")) or rule in ESLINT_ERRORS
            found.append(Finding("eslint", _relative(file.get("filePath", "")),
                                 int(item.get("line") or 0), rule,
                                 str(item.get("message", "")).strip(),
                                 "error" if error else "warning"))  # fmt: skip
    return found


_TSC = re.compile(r"^(?P<file>[^\s(][^(]*)\((?P<line>\d+),\d+\): (?:error|warning) "
                  r"(?P<code>TS\d+): (?P<message>.*)$")  # fmt: skip


def parse_tsc(text: str) -> list[Finding]:
    found = []
    for line in text.splitlines():
        match = _TSC.match(line.strip())
        if not match:
            continue
        code = match["code"]
        error = code in TSC_ERRORS or code.startswith("TS1")
        severity: Severity = "error" if error else "warning"
        found.append(Finding("tsc", _relative(match["file"]), int(match["line"]), code,
                             match["message"].strip(), severity))  # fmt: skip
    return found


SAME_AS_LINTER = {"reportUndefinedVariable", "TS2304"}
PARSERS = {"ruff": parse_ruff, "pyright": parse_pyright, "eslint": parse_eslint, "tsc": parse_tsc}


def parse(output: str) -> tuple[list[Finding], list[str]]:
    """The findings of every tool in the output, errors first; and the tools whose report
    couldn't be read (a tool that crashed or wasn't installed)."""
    findings: list[Finding] = []
    unread: list[str] = []
    for tool, text in sections(output).items():
        parser = PARSERS.get(tool)
        if parser is None:
            continue
        if tool != "tsc" and _json(text) is None:
            unread.append(tool)
            continue
        findings += parser(text)
    # The same undefined name, once from the linter and once from the type checker.
    named = {(f.file, f.line) for f in findings if f.code in ("F821", "no-undef")}
    findings = [
        f for f in findings
        if not (f.code in SAME_AS_LINTER and (f.file, f.line) in named)
    ]  # fmt: skip
    unique = list(dict.fromkeys(findings))
    unique.sort(key=lambda f: (f.severity != "error", f.file, f.line))
    return unique[:MAX_FINDINGS], unread
