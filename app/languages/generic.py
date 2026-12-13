"""Partial support for languages without a full adapter (step 12).

Code and tests still run in Docker. There is no structure reading, so drift detection
and the structure check are off (with a visible note). Results come from a JUnit report
if the framework writes one, otherwise only from the exit code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from app.core.schemas import DesignModel, TechStack
from app.languages.base import CodeStructure, LanguageAdapter


@dataclass(frozen=True)
class Toolchain:
    image: str
    dependency_file: str
    install: str
    test: str
    extensions: tuple[str, ...]


TOOLCHAINS = {
    "javascript": Toolchain(
        "node:22-slim", "package.json", "npm install", "npm test", (".js", ".mjs")
    ),
    "typescript": Toolchain("node:22-slim", "package.json", "npm install", "npm test", (".ts",)),
    "java": Toolchain(
        "maven:3-eclipse-temurin-21",
        "pom.xml",
        "mvn -q dependency:go-offline",
        "mvn -q -o test",
        (".java",),
    ),
    "go": Toolchain("golang:1.23", "go.mod", "go mod download", "go test ./...", (".go",)),
    "rust": Toolchain(
        "rust:1-slim",
        "Cargo.toml",
        "mkdir -p src && touch src/lib.rs && cargo fetch && rm -rf src",  # needs a target
        "cargo test",
        (".rs",),
    ),
    "ruby": Toolchain("ruby:3-slim", "Gemfile", "bundle install", "bundle exec rspec", (".rb",)),
}


# How the test command names a failing test in its output (found in the 2026-12-11 night
# check: a Go run said only "exit code 1" although `go test` named the test).
FAILING_LINE = {
    "go": re.compile(r"^\s*--- FAIL: (\S+)", re.MULTILINE),
    "rust": re.compile(r"^test (\S+) \.\.\. FAILED$", re.MULTILINE),
}


_ALIASES = {
    "js": "javascript",
    "node": "javascript",
    "nodejs": "javascript",
    "ts": "typescript",
    "golang": "go",
}


class UnknownToolchain(ValueError):
    """No test command or image is known for this language."""


class GenericAdapter(LanguageAdapter):
    requires_report = False  # without a JUnit report, only the exit code counts

    def __init__(self, tech_stack: TechStack | str):
        language = tech_stack if isinstance(tech_stack, str) else tech_stack.language
        from app.languages import base_name  # the registry imports this module

        name = base_name(language) or language.strip().lower()
        self.name = _ALIASES.get(name, name)
        self.language = language
        self.toolchain = TOOLCHAINS.get(self.name)
        self.file_extensions = self.toolchain.extensions if self.toolchain else ()

    def _known(self) -> Toolchain:
        if self.toolchain is None:
            raise UnknownToolchain(
                f"No test command or Docker image is known for {self.language}. "
                f"Known: python, {', '.join(sorted(TOOLCHAINS))}."
            )
        return self.toolchain

    def project_layout(self, design: DesignModel) -> dict[str, str]:
        """Without a full adapter the Developer chooses the file names; only `src/` is fixed."""
        result = {"src/": f"classes: {', '.join(c.name for c in design.classes)}"}
        if self.toolchain:
            result[self.toolchain.dependency_file] = "the project's dependencies"
        return result

    def extract_structure(self, src_dir: Path) -> CodeStructure:
        return CodeStructure(
            supported=False,
            note=(
                f"Reading the code's structure isn't supported for {self.language}, so drift "
                "detection and the structure check are off."
            ),
        )

    def test_command(self) -> str:
        return self._known().test

    def failing_in_log(self, output: str) -> list[str]:
        pattern = FAILING_LINE.get(self.name)
        return list(dict.fromkeys(pattern.findall(output))) if pattern else []

    def install_command(self) -> str:
        known = self._known()
        return f"if [ -f {known.dependency_file} ]; then {known.install}; fi"

    def docker_base_image(self) -> str:
        return self._known().image

    def dependency_file(self) -> str:
        return self._known().dependency_file
