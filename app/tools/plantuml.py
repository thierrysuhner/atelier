"""Render PlantUML to SVG (step 7). Used by the Design tab and the MCP server
(`app/tools/plantuml_mcp.py`), so agents and the UI render the same way.

Backends, in this order:
1. a PlantUML server, if PLANTUML_SERVER is set (e.g. http://localhost:8080, the
   Docker image plantuml/plantuml-server);
2. the local jar: PLANTUML_JAR or tools/plantuml.jar, run with Java (see README).

Without Graphviz (`dot`), PlantUML's built-in layout ("smetana") is used, so class
and component diagrams also render on machines without it.

Rendered SVGs are cached by content (cache/diagrams/), so a diagram that didn't
change is shown instantly.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app import config

TIMEOUT_SECONDS = 60
_DELIMITER = "@@@SE-ENVIRONMENT-END@@@"


@dataclass(frozen=True)
class RenderResult:
    svg: str | None = None
    error: str | None = None
    line: int | None = None  # 1-based line of the PlantUML source with the error

    @property
    def ok(self) -> bool:
        return self.svg is not None


class RendererUnavailable(RuntimeError):
    """No way to render (no server, no Java, or no jar); the message says how to fix it."""


# ---------------------------------------------------------------- backend


def jar_path() -> Path:
    return Path(os.getenv("PLANTUML_JAR", config.PROJECT_ROOT / "tools" / "plantuml.jar"))


def server_url() -> str | None:
    return os.getenv("PLANTUML_SERVER") or None


def _layout_options() -> list[str]:
    if os.getenv("GRAPHVIZ_DOT") or shutil.which("dot"):
        return []
    return ["-Playout=smetana"]


def backend() -> str:
    """'server', 'jar', or raises RendererUnavailable with a fix."""
    if server_url():
        return "server"
    if shutil.which("java") is None:
        raise RendererUnavailable(
            "Can't draw diagrams: Java isn't installed. Install Java, or start the PlantUML "
            "server (see README) and set PLANTUML_SERVER."
        )
    if not jar_path().exists():
        raise RendererUnavailable(
            f"Can't draw diagrams: {jar_path()} is missing. Download plantuml.jar into tools/ "
            "(see README), or set PLANTUML_SERVER."
        )
    return "jar"


# ---------------------------------------------------------------- cache


def cache_dir() -> Path:
    """Its own folder (not the LLM cache, which tests point at tests/llm_cache/)."""
    return Path(os.getenv("DIAGRAM_CACHE_DIR", config.PROJECT_ROOT / "cache" / "diagrams"))


def _cache_file(puml: str) -> Path:
    key = hashlib.sha256((puml + "|" + " ".join(_layout_options())).encode()).hexdigest()
    return cache_dir() / f"{key}.svg"


def _cached(puml: str) -> str | None:
    path = _cache_file(puml)
    return path.read_text(encoding="utf-8") if path.exists() else None


def _store(puml: str, svg: str) -> None:
    path = _cache_file(puml)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(svg, encoding="utf-8")


# ---------------------------------------------------------------- render


def _parse_error(stderr: str) -> tuple[str, int | None]:
    """PlantUML reports: ERROR / <0-based line> / <message>, not always first: Java may
    write a warning before it (a CI run lost the line that way, found in the review of PR #3)."""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    for index, line in enumerate(lines[:-2]):
        if line == "ERROR" and lines[index + 1].isdigit():
            return lines[index + 2], int(lines[index + 1]) + 1
    return (lines[-1] if lines else "PlantUML failed without a message."), None


def _run_jar(source: str, many: bool) -> subprocess.CompletedProcess:
    command = [
        "java",
        "-Djava.awt.headless=true",
        # No access to local files or the internet from inside a diagram: without it,
        # `!include ~/.ssh/...` in a source (e.g. sent by an agent through the MCP
        # tool) would put the file's content into the picture, and back to the AI.
        "-DPLANTUML_SECURITY_PROFILE=SANDBOX",
        "-jar",
        str(jar_path()),
        "-tsvg",
        "-pipe",
    ]
    command += _layout_options()
    if many:
        command += ["-pipedelimitor", _DELIMITER]
    try:
        return subprocess.run(
            command,
            input=source,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        raise RendererUnavailable(
            f"PlantUML didn't finish within {TIMEOUT_SECONDS} s. Try again, or simplify "
            "the diagram."
        ) from error


def _render_one_jar(puml: str) -> RenderResult:
    result = _run_jar(puml, many=False)
    if result.returncode == 0 and _is_diagram(result.stdout.lstrip()):
        return RenderResult(svg=result.stdout)
    error, line = _parse_error(result.stderr)
    return RenderResult(error=error, line=line)


def _render_server(puml: str) -> RenderResult:
    import httpx

    try:
        response = httpx.post(
            f"{server_url().rstrip('/')}/svg",
            content=puml.encode(),
            timeout=TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as error:
        raise RendererUnavailable(
            f"Can't reach the PlantUML server at {server_url()} ({error}). Is it running?"
        ) from error
    error = response.headers.get("X-PlantUML-Diagram-Error")
    if error:
        line = response.headers.get("X-PlantUML-Diagram-Error-Line")
        return RenderResult(error=error, line=int(line) if line and line.isdigit() else None)
    if response.status_code != 200:
        return RenderResult(error=f"The PlantUML server answered {response.status_code}.")
    return RenderResult(svg=response.text)


def render_many(sources: list[str]) -> list[RenderResult]:
    """Render several diagrams; cached ones are taken from the cache, the others are
    rendered with one Java start (much faster than one start per diagram)."""
    results: list[RenderResult | None] = [None] * len(sources)
    todo = []
    for index, puml in enumerate(sources):
        svg = _cached(puml)
        if svg is not None:
            results[index] = RenderResult(svg=svg)
        else:
            todo.append(index)
    if todo:
        if backend() == "server":
            fresh = [_render_server(sources[i]) for i in todo]
        else:
            fresh = _render_batch_jar([sources[i] for i in todo])
        for index, result in zip(todo, fresh, strict=True):
            if result.ok:
                _store(sources[index], result.svg)
            results[index] = result
    return results  # type: ignore[return-value]


def _render_batch_jar(sources: list[str]) -> list[RenderResult]:
    if len(sources) == 1:
        return [_render_one_jar(sources[0])]
    result = _run_jar("\n".join(sources), many=True)
    parts = [p.strip() for p in result.stdout.split(_DELIMITER)][: len(sources)]
    if len(parts) != len(sources):  # unexpected output: draw them one by one
        return [_render_one_jar(source) for source in sources]
    # A broken diagram comes back as an error picture (without a diagram type), and
    # the error message doesn't say which one: only those are drawn again, alone,
    # to get their message and line.
    return [
        RenderResult(svg=part) if _is_diagram(part) else _render_one_jar(source)
        for part, source in zip(parts, sources, strict=True)
    ]


def _is_diagram(svg: str) -> bool:
    return svg.startswith("<svg") and "data-diagram-type=" in svg[:500]


def render_svg(puml: str) -> RenderResult:
    return render_many([puml])[0]


def validate(puml: str) -> RenderResult:
    """Same as rendering (cached), so a valid diagram is ready to show afterwards."""
    return render_svg(puml)
