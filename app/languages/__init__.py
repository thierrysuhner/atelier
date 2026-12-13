"""Language adapters (step 12): how code in a language is laid out, read, and tested.

Languages in SUPPORTED have a full adapter. A design in another language can still be
made and run through the generic adapter, but the later phases are limited for it (no
drift detection, no structured test results unless its framework writes a report).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.languages.base import LanguageAdapter

SUPPORTED = ("python", "javascript", "typescript")

LIMITS = (
    "Code, tests, and deployment can still be generated, but drift detection and "
    "structured test results aren't available for it."
)


def supported_languages() -> list[str]:
    return list(SUPPORTED)


def base_name(language: str) -> str:
    """The language's name without versions or extras: "Python 3.12" -> "python"."""
    match = re.match(r"[a-z+#]+", language.strip().lower())
    name = match.group(0) if match else ""
    aliases = {
        "python3": "python",
        "py": "python",
        "js": "javascript",
        "node": "javascript",
        "nodejs": "javascript",
        "ts": "typescript",
    }
    return aliases.get(name, name)


def is_supported(language: str) -> bool:
    return base_name(language) in SUPPORTED


def runnable_languages() -> list[str]:
    """The languages whose code and tests can run here: an image and a test command. The
    fully supported ones first."""
    from app.languages.generic import TOOLCHAINS

    return [*SUPPORTED, *sorted(set(TOOLCHAINS) - set(SUPPORTED))]


def is_runnable(language: str) -> bool:
    return base_name(language) in runnable_languages()


# Languages and frameworks an agent may suggest that can't run here (no image, no test
# command). Found in the ski-app run (2026-12-11): "Flutter (Dart)" was a suggested answer,
# and the tests failed only in P5: "No test command or Docker image is known for dart".
_NOT_RUNNABLE = re.compile(
    r"(?<![\w-])(?:kotlin|dart|flutter|swift|swiftui|objective-c|c#|c\+\+|\.net|dotnet|php|"
    r"scala|elixir|erlang|haskell|clojure|perl|lua|julia|groovy|f#|ocaml|delphi|cobol|"
    r"fortran|zig|nim|crystal|unity|xamarin|maui|android studio)(?![\w-])",
    re.IGNORECASE,
)
_RUNNABLE_NAME = re.compile(
    r"(?<![\w-])(?:python|typescript|javascript|node(?:\.js)?|go|golang|java|ruby|rust)(?![\w-])",
    re.IGNORECASE,
)


_ABOUT_STACK = re.compile(
    r"language|stack|framework|platform|technolog|runtime|\bapp\b|mobile|native", re.IGNORECASE
)


def runnable_answers(answers: list[str], question: str = "") -> list[str]:
    """Suggested answers without the languages that can't run here; one that names a
    runnable language too stays ("React Native (TypeScript)"). Only for a question about
    the language or stack: found in the review of PR #16, "Swift delivery" or "Unity
    pricing" were dropped from questions about something else."""
    if question and not _ABOUT_STACK.search(question):
        return answers
    return [a for a in answers if not _NOT_RUNNABLE.search(a) or _RUNNABLE_NAME.search(a)]


def adapter_for(language: str) -> LanguageAdapter:
    """The full adapter for this language, or the generic one. (Imported here because
    the adapters use the design schemas, and the core uses this module.)"""
    if base_name(language) == "python":
        from app.languages.python import PythonAdapter

        return PythonAdapter()
    if base_name(language) in ("javascript", "typescript"):  # step 19
        from app.languages.javascript import JavaScriptAdapter

        return JavaScriptAdapter(typescript=base_name(language) == "typescript")
    from app.languages.generic import GenericAdapter

    return GenericAdapter(language)


def limitation(language: str) -> str | None:
    """A note for the developer if `language` has no full adapter, else None."""
    if is_supported(language):
        return None
    return f"{language} isn't fully supported yet (supported: {', '.join(SUPPORTED)}). {LIMITS}"
