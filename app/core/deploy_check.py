"""Is the deployment consistent with the design, and did it really run? (P6, step 15)

The check needs no AI and no Docker: one compose service per deployment node with the
same name, each with that node's components, a smoke test, ports only on this machine,
and every setting listed in config.example. The approval also needs a passing smoke
test of exactly these files.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from app.core.phases import register_check
from app.core.schemas import DesignModel
from app.core.workspace import (
    CHANGELOG,
    PROJECT_FILE,
    PROPOSALS_DIR,
    WorkspaceError,
    artefact_of,
    write_atomically,
)

if TYPE_CHECKING:
    from app.core.workspace import Workspace

COMPOSE_FILE = "deploy/docker-compose.yml"
DOCKERFILE = "deploy/Dockerfile"
CONFIG_FILE = "config.example"
RUN_SCRIPT = "run.sh"
GUIDE = "RUNNING.md"
DOCKER_IGNORE = ".dockerignore"
REQUIRED = (DOCKERFILE, COMPOSE_FILE, CONFIG_FILE, RUN_SCRIPT, GUIDE, DOCKER_IGNORE)
# ./run.sh runs the compose file on the developer's machine, outside our sandbox.
UNSAFE_SETTINGS = (
    "privileged",
    "cap_add",
    "devices",
    "network_mode",
    "pid",
    "ipc",
    "userns_mode",
    "security_opt",
    "extra_hosts",
    "volumes_from",
    "cgroup_parent",
)
COMPONENTS_LABEL = "se-env.components"
SMOKE_LABEL = "se-env.smoke"
RESULT_FILE = "smoke-result.json"


@dataclass(frozen=True)
class DeployProblem:
    kind: str
    element: str
    message: str


@dataclass(frozen=True)
class SmokeCheck:
    service: str
    kind: str  # http | run
    port: int = 0
    path: str = "/"
    command: str = ""


MAX_SERVICE_NAME = 63  # one label of a host name: the smoke test reaches the service by it


def service_name(node: str) -> str:
    """Compose allows no spaces: "app server" is the service app-server. A name longer than
    a host name label is cut at a word and gets a short hash (found in the end-to-end check of
    the new UI: "Local machine (Python 3 / Flask app process with the SQLite file ...)" made a
    77-character service, and the smoke test couldn't reach it: "encoding with 'idna' codec
    failed")."""
    name = re.sub(r"[^a-z0-9]+", "-", node.lower()).strip("-")
    if len(name) <= MAX_SERVICE_NAME:
        return name
    digest = hashlib.sha256(name.encode()).hexdigest()[:6]
    head = name[: MAX_SERVICE_NAME - len(digest) - 1]
    if "-" in head:
        head = head[: head.rfind("-")]
    return f"{head.rstrip('-')}-{digest}"


def parse_smoke(service: str, label: str) -> SmokeCheck | None:
    """ "http:8000:/health", or "run:--help": arguments for the program's ENTRYPOINT."""
    text = str(label).strip()
    match = re.fullmatch(r"http:(\d{1,5}):(/\S*)", text)
    if match and 0 < int(match.group(1)) < 65536:
        return SmokeCheck(service, "http", port=int(match.group(1)), path=match.group(2))
    if text.startswith("run:") and text[4:].strip():
        return SmokeCheck(service, "run", command=text[4:].strip())
    return None


def _labels(service: dict[str, Any]) -> dict[str, str]:
    labels = service.get("labels") or {}
    if isinstance(labels, list):
        pairs = [str(item).split("=", 1) for item in labels]
        return {p[0]: p[1] for p in pairs if len(p) == 2}
    return {str(k): str(v) for k, v in labels.items()} if isinstance(labels, dict) else {}


def read_compose(folder: Path) -> dict[str, Any] | None:
    try:
        data = yaml.safe_load((Path(folder) / COMPOSE_FILE).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("services"), dict) else None


def smoke_checks(folder: Path) -> list[SmokeCheck]:
    data = read_compose(folder) or {"services": {}}
    found = []
    for name, service in data["services"].items():
        label = _labels(service or {}).get(SMOKE_LABEL) if isinstance(service, dict) else None
        check = parse_smoke(str(name), label) if label else None
        if check:
            found.append(check)
    return found


def _config_values(folder: Path) -> dict[str, str] | None:
    try:
        text = (Path(folder) / CONFIG_FILE).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    lines = [line.strip() for line in text.splitlines()]
    pairs = [line.split("=", 1) for line in lines if line and not line.startswith("#")]
    return {p[0].strip(): _value(p[1]) for p in pairs if len(p) == 2}


def _value(raw: str) -> str:
    """A setting's value as Docker Compose reads it: in quotes, what they hold; else without
    an inline comment (` #…`). Found in the review of PR #17: `KEY= # choose one` was taken
    for a value, while the service gets an empty key."""
    stripped = raw.strip()
    if len(stripped) >= 2 and stripped[0] in "'\"" and stripped[0] in stripped[1:]:
        return stripped[1 : stripped.index(stripped[0], 1)].strip()
    return re.split(r"\s#", raw, maxsplit=1)[0].strip()


def _config_keys(folder: Path) -> set[str] | None:
    values = _config_values(folder)
    return None if values is None else set(values)


_CREDENTIAL = re.compile(r"(^|_)(KEY|TOKEN|PASSWORD|SECRET)(_|$)", re.I)


def _optional_settings(folder: Path) -> set[str]:
    """Settings whose comment line just above says "optional": the program works without
    them (an outside service it switches off while the key is empty)."""
    try:
        lines = (Path(folder) / CONFIG_FILE).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return set()
    found = set()
    for above, line in zip(["", *lines], lines, strict=False):
        above, line = above.strip(), line.strip()
        if above.startswith("#") and re.search(r"\boptional\b", above, re.I):
            if "=" in line and not line.startswith("#"):
                found.add(line.split("=", 1)[0].strip())
    return found


def _with_defaults(compose: str) -> set[str]:
    """Settings the compose file gives a value of its own while they are empty: every
    reference to them is ${NAME:-value}. Found in the review of PR #17: such a key was
    reported as empty, though the service gets the default. (${NAME-value} doesn't count:
    an empty KEY= in the config is set, so Compose keeps it empty.)"""
    references = re.findall(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(:-)?([^}]*)\}", compose)
    given = {name for name, default, value in references if default and value.strip()}
    return given - {name for name, default, value in references if not (default and value.strip())}


def _empty_credentials(
    values: dict[str, str], used: set[str], optional: set[str] | frozenset[str] = frozenset()
) -> list[DeployProblem]:
    """Found in the comparison on Claude (2026-12-11): the first shop lead key was empty in
    config.example, so after ./run.sh nobody could call the API, and every system test got
    401. Only settings the compose file passes on. A key marked optional stays empty: found
    in the review of PR #17, where a placeholder would have switched on an outside service
    the program leaves off without its key."""
    return [
        DeployProblem(
            "setting_empty",
            name,
            f"{name} is empty in {CONFIG_FILE}, so ./run.sh starts a service that can't be "
            "used, and the system tests can't use it either. Give it a development value "
            f"(e.g. dev-{name.lower().replace('_', '-')}) and say in {GUIDE} to choose a real "
            "one. If the program works without it (an outside service it switches off while "
            "the key is empty), leave it empty and write a comment line just above it that "
            "starts with # optional.",
        )
        for name in sorted(used)
        if name in values and not values[name] and _CREDENTIAL.search(name) and name not in optional
    ]


def _port_is_local(entry: Any) -> bool:
    """A port without an address is open to the whole network, also a bare "8000"."""
    if isinstance(entry, dict):
        return entry.get("host_ip") == "127.0.0.1"
    return str(entry).startswith("127.0.0.1:")


def _reused_port_variables(services: dict[str, Any]) -> list[DeployProblem]:
    """If PORT=9123 also reached a program that listens on $PORT, the mapping 9123 -> 8000
    would point at a port nothing listens on."""
    found = []
    for name, service in services.items():
        if not isinstance(service, dict):
            continue
        outside: set[str] = set()
        for entry in service.get("ports") or []:
            text = str(entry.get("published", "")) if isinstance(entry, dict) else str(entry)
            host_part = text.rsplit(":", 1)[0] if not isinstance(entry, dict) else text
            outside |= set(re.findall(r"\$\{([A-Za-z_]\w*)", host_part))
        inside = json.dumps([service.get("environment"), service.get("command")])
        for variable in sorted(outside):
            if re.search(rf"\$\{{{variable}\b", inside):
                found.append(
                    DeployProblem(
                        "port_variable",
                        str(name),
                        f"Service {name}: {variable} is the port on this machine, so it must "
                        "not go into the container: changing it would break the mapping.",
                    )
                )
    return found


def _host_folder(volume: Any) -> str | None:
    """The folder of this machine a volume would mount, if it is outside the project."""
    if isinstance(volume, dict):
        source = str(volume.get("source", "")) if volume.get("type") == "bind" else ""
    else:
        source = str(volume).split(":", 1)[0] if ":" in str(volume) else ""
    return source if source.startswith(("/", "~", "$")) or source.startswith("../..") else None


def _build_problem(name: str, service: dict[str, Any], folder: Path) -> str | None:
    build = service.get("build")
    if build is None:
        return None
    if service.get("image"):
        return f"Service {name}: a built service has no image: key (it could replace one)."
    context = build if isinstance(build, str) else (build or {}).get("context", ".")
    root = folder.resolve()
    if "$" in str(context) or not (folder / "deploy" / str(context)).resolve().is_relative_to(root):
        return f"Service {name}: the build context must be inside the project."
    file = "" if isinstance(build, str) else str(build.get("dockerfile", ""))
    if file.startswith(("/", "~")) or ".." in Path(file).parts:
        return f"Service {name}: the Dockerfile must be inside the project."
    return None


def _sandbox_refusals(folder: Path, found: list[DeployProblem]) -> list[DeployProblem]:
    """What the smoke test's sandbox would refuse, with its own words (step 47), unless the
    check above already says the same."""
    # Imported here: the sandbox imports app.core, whose __init__ imports this module.
    from app.tools.sandbox import static_refusals

    said = {p.message for p in found}
    return [
        DeployProblem("sandbox", where, message)
        for where, message in static_refusals(folder / COMPOSE_FILE, folder)
        if message not in said
    ]


def _unsafe(services: dict[str, Any], folder: Path) -> list[DeployProblem]:
    found = []
    for name, service in services.items():
        if not isinstance(service, dict):
            continue
        problem = _build_problem(str(name), service, folder)
        if problem:
            found.append(DeployProblem("unsafe", str(name), problem))
        started = json.dumps([service.get("command"), service.get("entrypoint")])
        if re.search(r"time\.sleep|sleep (infinity|\d{3,})|tail -f /dev/null", started):
            found.append(
                DeployProblem(
                    "idle_service",
                    str(name),
                    f"Service {name} only waits. Every service must run a real part of the "
                    "program. If the design's node can't, the design needs changing.",
                )
            )
        for key in UNSAFE_SETTINGS:
            if service.get(key):
                found.append(
                    DeployProblem("unsafe", str(name), f"Service {name}: {key} isn't allowed.")
                )
        for volume in service.get("volumes") or []:
            source = _host_folder(volume)
            if source:
                found.append(
                    DeployProblem(
                        "unsafe",
                        str(name),
                        f"Service {name}: it may not mount {source} from this machine.",
                    )
                )
    return found


# What a design's tech stack says when the program keeps nothing between runs.
_NO_DATA = {"", "none", "no", "n/a", "na", "-", "in-memory", "in memory", "memory",
            "localstorage", "local storage", "browser", "browser storage"}  # fmt: skip


def keeps_data(design: DesignModel) -> bool:
    """Whether the design keeps data on the server (a database, or files it names)."""
    database = (design.tech_stack.database or "").strip().lower()
    return database not in _NO_DATA and not database.startswith(("none", "no "))


def _data_volumes(design: DesignModel, services: dict[str, Any]) -> list[DeployProblem]:
    """Karla's KS11 (and the small project again): a data volume for a game that keeps
    nothing. A volume only where the design keeps data."""
    if keeps_data(design):
        return []
    found = []
    for name, service in services.items():
        if not isinstance(service, dict):
            continue
        for volume in service.get("volumes") or []:
            if isinstance(volume, dict) and volume.get("type") == "tmpfs":
                continue
            shown = (
                volume.get("source") or volume.get("target") if isinstance(volume, dict) else volume
            )
            found.append(
                DeployProblem(
                    "volume_without_data",
                    str(name),
                    f"Service {name} mounts the volume {shown}, but the design keeps no data "
                    "(its tech stack names no database). Remove the volume; if the program "
                    "does keep files, the design must say so first.",
                )
            )
    return found


# A class-like name in a code span of the guide ("`GameRules`"): two capitalised parts.
_CLASS_LIKE = re.compile(r"`([A-Z][a-z]+(?:[A-Z][a-zA-Z0-9]*)+)`")
_TECH_WORDS = {"TypeScript", "JavaScript", "PostgreSQL", "MySQL", "MongoDB", "GitHub", "FastAPI",
               "NodeJS", "DevOps", "OpenAPI", "WebSocket", "LocalStorage", "SessionStorage",
               "MariaDB", "GraphQL", "NextJS", "VueJS", "SvelteKit", "DockerHub"}  # fmt: skip


# How the names of a program's parts end ("GameRules", "GameUI", "AppBootstrap").
_PART_SUFFIXES = {"Service", "Services", "Controller", "Manager", "Repository", "Repo", "Store",
                  "Handler", "Handlers", "Rules", "Engine", "View", "Views", "Model", "Models",
                  "UI", "Ui", "Bootstrap", "Component", "Module", "Logic", "State", "Api",
                  "API", "Client", "Server"}  # fmt: skip


def _parts(name: str) -> list[str]:
    """ "GameUI" -> ["Game", "UI"]."""
    return re.findall(r"[A-Z]+(?![a-z])|[A-Z][a-z0-9]*", name)


def _a_part_of_the_program(name: str, design_parts: set[str]) -> bool:
    """Whether the guide names it as a part of the program, not a tool it mentions (review
    of PR #13: `PowerShell`, `DockerDesktop` or `BrowserRouter` aren't the design's
    business): it shares a word with the design's names or ends like a program's part."""
    parts = _parts(name)
    return bool(set(parts) & design_parts) or parts[-1] in _PART_SUFFIXES


def _guide_names(design: DesignModel, folder: Path) -> list[DeployProblem]:
    """N8: the small project's RUNNING.md named GameRules, GameUI and AppBootstrap, which
    don't exist (the design has Game and GameView). The names it shows in code must be the
    design's."""
    path = folder / GUIDE
    if not path.is_file():
        return []
    known = {c.name for c in design.classes} | {a.name for a in design.actors}
    known |= {c.name for c in design.components} | {n.name for n in design.deployment_nodes}
    named = dict.fromkeys(_CLASS_LIKE.findall(path.read_text(encoding="utf-8", errors="replace")))
    parts = {part for name in known for part in _parts(name)}
    unknown = [
        n
        for n in named
        if n not in known and n not in _TECH_WORDS and _a_part_of_the_program(n, parts)
    ]
    if not unknown:
        return []
    return [
        DeployProblem(
            "guide_unknown_name",
            GUIDE,
            f"{GUIDE} names {', '.join(unknown)}, but the design has no such class (its "
            f"classes: {', '.join(c.name for c in design.classes) or 'none'}). Name only "
            "what exists.",
        )
    ]


# Files that are a program, not its deployment (a shell script that only starts it is fine).
PROGRAM_SUFFIXES = {".py", ".js", ".mjs", ".cjs", ".ts", ".mts", ".tsx", ".jsx", ".java",
                    ".go", ".rb", ".php", ".rs", ".cs", ".kt"}  # fmt: skip


def _program_code(design: DesignModel, folder: Path) -> list[DeployProblem]:
    """Found in the 2026-12-10 run (F8): the code's GET / answered 404, so DevOps wrote
    deploy/app.py, its own FastAPI app with /health around the code, and started that: the
    deployment ran code that never went through P4. Only a program without any server of
    its own (it runs in the browser) may get a file server here."""
    deploy = folder / "deploy"
    files = sorted(
        p.relative_to(folder).as_posix()
        for p in (deploy.rglob("*") if deploy.is_dir() else [])
        if p.is_file()
        and p.suffix.lower() in PROGRAM_SUFFIXES
        and p.relative_to(deploy).parts[0] != "cloud"
        and _a_program(p)
    )
    if not files or _runs_in_the_browser(design, folder):
        return []
    return [
        DeployProblem(
            "program_code",
            name,
            f"{name} is program code in the deployment: the image would run code that never "
            "went through the Code phase (P4) and its checks. Remove it and start the program "
            "from src/. If src/ lacks something the deployment needs (a route for the smoke "
            "test, a start command), that is a change of the code: say so instead.",
        )
        for name in files
    ]


# What makes a script in deploy/ a program rather than a helper: it serves requests, or it
# runs the project's code. A health check (slim images have no curl) or a gunicorn.conf.py
# does neither (review of PR #14: every such file was refused as program code).
_SERVES_OR_RUNS_SRC = re.compile(
    r"^\s*(?:from|import)\s+(?:fastapi|flask|starlette|django|aiohttp|bottle|tornado|"
    r"http\.server|socketserver|uvicorn|src)\b"
    # Not Node's http: a health check uses it as a client (http.get). Its server shows as
    # createServer( or .listen( (review of PR #14).
    r"|\b(?:require\(|from\s+|import\s+)['\"](?:express|fastify|koa|@hapi/hapi|"
    r"(?:\.\./|\./)*src/[^'\"]*)['\"]"
    r"|\bcreateServer\(|\.listen\(|\buvicorn\.run\(|\bapp\.run\(",
    re.MULTILINE,
)
_SCRIPT_SUFFIXES = {".py", ".js", ".mjs", ".cjs", ".ts", ".mts"}


def _a_program(path: Path) -> bool:
    if path.suffix.lower() not in _SCRIPT_SUFFIXES:
        return True  # can't tell what it does: the rule as it is
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True
    return bool(_SERVES_OR_RUNS_SRC.search(text))


def _runs_in_the_browser(design: DesignModel, folder: Path) -> bool:
    """A design with pages whose code declares no route: a static page and its scripts,
    which need a file server (seen in the small showcase: deploy/server.mjs)."""
    from app.core.diagram_check import serves_pages
    from app.languages import adapter_for
    from app.languages.generic import UnknownToolchain

    if not serves_pages(design):
        return False
    try:
        code = adapter_for(design.tech_stack.language).extract_structure(folder / "src")
    except (UnknownToolchain, OSError):
        return True  # can't tell: no complaint
    return not code.routes


def _relative_entrypoint(dockerfile: str) -> list[DeployProblem]:
    """Found in the 2026-12-10 run: RUNNING.md mounts the user's files and starts the
    command line program with -w /work, and ENTRYPOINT ["node", "src/main.js"] then looked
    for /work/src/main.js. The smoke test ran in the default folder, so it passed."""
    workdir = "/"
    found = []
    for line in dockerfile.splitlines():
        words = line.strip().split(None, 1)
        if len(words) < 2:
            continue
        instruction, rest = words[0].upper(), words[1].strip()
        if instruction == "FROM":
            workdir = "/"  # a new stage: the one before's WORKDIR is gone (review of PR #14)
        if instruction == "WORKDIR":
            workdir = rest if rest.startswith("/") else f"{workdir.rstrip('/')}/{rest}"
        if instruction != "ENTRYPOINT":
            continue
        try:
            parts = json.loads(rest) if rest.startswith("[") else rest.split()
        except ValueError:
            continue
        # The words of a shell string too (["sh", "-c", "node src/main.js"]): as one part
        # it was "/app/node src/main.js" (review of PR #14).
        words = [
            w.strip("'\"")
            for part in (parts[1:] if isinstance(parts, list) else [])
            if isinstance(part, str)
            for w in part.split()
        ]
        for part in words:
            if not part.startswith(("/", "-", "$")) and (
                "/" in part or re.search(r"\.(py|m?js|cjs|ts|jar)$", part)
            ):
                found.append(
                    DeployProblem(
                        "entrypoint_relative",
                        DOCKERFILE,
                        f"ENTRYPOINT starts {part} relative to the working directory, so a user "
                        "who runs it in another folder (-w, to reach their own files) gets "
                        f"'not found'. Use the absolute path: {workdir.rstrip('/')}/{part}.",
                    )
                )
    return found


def check(design: DesignModel, folder: Path) -> list[DeployProblem]:
    """Every way the deployment files differ from the design. Empty: they match."""
    folder = Path(folder)
    found = [
        DeployProblem("file_missing", name, f"{name} is missing.")
        for name in REQUIRED
        if not (folder / name).is_file()
    ]
    data = read_compose(folder)
    if data is None:
        if (folder / COMPOSE_FILE).is_file():
            found.append(
                DeployProblem("compose_invalid", COMPOSE_FILE, f"{COMPOSE_FILE} can't be read.")
            )
        return found
    services: dict[str, Any] = data["services"]
    found += _unsafe(services, folder)
    found += _data_volumes(design, services)
    found += _guide_names(design, folder)
    found += _sandbox_refusals(folder, found)
    ignore = folder / DOCKER_IGNORE
    if ignore.is_file() and not {".env", ".git"} <= set(ignore.read_text().split()):
        found.append(
            DeployProblem("ignore", DOCKER_IGNORE, f"{DOCKER_IGNORE} must exclude .env and .git.")
        )
    if (folder / f"{DOCKERFILE}.dockerignore").exists():
        found.append(
            DeployProblem(
                "ignore",
                DOCKERFILE,
                f"{DOCKERFILE}.dockerignore would replace the project's {DOCKER_IGNORE}.",
            )
        )
    wanted = {service_name(n.name): n for n in design.deployment_nodes}
    for name, node in wanted.items():
        service = services.get(name)
        if not isinstance(service, dict):
            found.append(
                DeployProblem(
                    "service_missing",
                    f"deploy:{node.name}",
                    f"Deployment node {node.name!r} has no compose service {name!r}.",
                )
            )
            continue
        listed = _labels(service).get(COMPONENTS_LABEL, "")
        have = {c.strip() for c in listed.split(",") if c.strip()}
        if have != set(node.runs):
            found.append(
                DeployProblem(
                    "components_differ",
                    f"deploy:{node.name}",
                    f"Service {name} should run {', '.join(sorted(node.runs)) or 'nothing'}, but "
                    f"its {COMPONENTS_LABEL} label says {', '.join(sorted(have)) or 'nothing'}.",
                )
            )
    for name in services:
        if name not in wanted:
            found.append(
                DeployProblem(
                    "service_extra",
                    str(name),
                    f"Service {name} isn't a deployment node of the design.",
                )
            )
    labels = [
        (name, _labels(s).get(SMOKE_LABEL)) for name, s in services.items() if isinstance(s, dict)
    ]
    if not any(label for _, label in labels):
        found.append(
            DeployProblem(
                "smoke_missing",
                COMPOSE_FILE,
                f"No service has a {SMOKE_LABEL} label, so nothing shows that it works.",
            )
        )
    for name, label in labels:
        if label and parse_smoke(str(name), label) is None:
            found.append(
                DeployProblem(
                    "smoke_invalid",
                    str(name),
                    f"Service {name}: {SMOKE_LABEL} must be http:<port>:/<path> or "
                    "run:<arguments>.",
                )
            )
    for name, service in services.items():
        for entry in (service.get("ports") or []) if isinstance(service, dict) else []:
            if not _port_is_local(entry):
                found.append(
                    DeployProblem(
                        "port_public",
                        str(name),
                        f"Service {name}: port {entry} must be published on 127.0.0.1 only.",
                    )
                )
    for name in (CONFIG_FILE, GUIDE):
        if (folder / "deploy" / name).exists():
            # Found in the 2026-12-09 run: "belongs in the project root" while the root's was
            # there already, so the agent kept editing it. Say which one goes (step 47).
            found.append(
                DeployProblem(
                    "misplaced",
                    f"deploy/{name}",
                    f"deploy/{name} must be removed: the project root's {name} is the one "
                    "that is used"
                    + ("." if (folder / name).exists() else " (write it there first)."),
                )
            )
    commands = [c for c in smoke_checks(folder) if c.kind == "run"]
    dockerfile = folder / DOCKERFILE
    if commands and dockerfile.is_file():
        text = dockerfile.read_text(encoding="utf-8", errors="replace")
        if not re.search(r"^\s*ENTRYPOINT\b", text, re.IGNORECASE | re.MULTILINE):
            found.append(
                DeployProblem(
                    "entrypoint_missing",
                    DOCKERFILE,
                    "A command line program needs an ENTRYPOINT: without it, the arguments "
                    "of ./run.sh replace the program.",
                )
            )
    if commands and dockerfile.is_file():
        found += _relative_entrypoint(dockerfile.read_text(encoding="utf-8", errors="replace"))
    found += _program_code(design, folder)
    found += _reused_port_variables(services)
    keys = _config_keys(folder)
    if keys is not None:
        text = (folder / COMPOSE_FILE).read_text(encoding="utf-8")
        used = set(re.findall(r"\$\{([A-Za-z_][A-Za-z0-9_]*)", text))
        for name in sorted(used - keys):
            found.append(
                DeployProblem("config_missing", name, f"{name} isn't listed in {CONFIG_FILE}.")
            )
        found += _empty_credentials(
            _config_values(folder) or {}, used - _with_defaults(text), _optional_settings(folder)
        )
        config = (folder / CONFIG_FILE).read_text(encoding="utf-8")
        if re.search(r"\bsk-[A-Za-z0-9_-]{8,}", config):
            found.append(
                DeployProblem("secret", CONFIG_FILE, f"{CONFIG_FILE} seems to contain a real key.")
            )
    from app.core import cloud  # step 30: prepared cloud files match the compose file

    found += [DeployProblem("cloud", "deploy/cloud", message) for message in cloud.check(folder)]
    return found


# ---------------------------------------------------------------- smoke test results


def fingerprint(ws: Workspace) -> str:
    """Identifies what a smoke test ran on: code and deployment files, and the API contract
    (step 37: the smoke test calls its endpoints; the file exists only with endpoints)."""
    digest = hashlib.sha256()
    for path in ws.all_files():
        if path == "design/openapi.yaml":
            pass
        elif path in (PROJECT_FILE, CHANGELOG, ".gitignore") or artefact_of(path) in (
            "requirements",
            "design",
            "tests",
        ):
            continue
        if path.startswith(("deploy/cloud/", ".github/")):  # the cloud files don't run here (30)
            continue
        digest.update(path.encode())
        try:
            digest.update((ws.root / path).read_bytes())
        except OSError:
            pass
    return digest.hexdigest()


def _result_path(ws: Workspace) -> Path:
    return ws.root / PROPOSALS_DIR / RESULT_FILE


def save_smoke(ws: Workspace, result: dict[str, Any]) -> dict[str, Any]:
    path = _result_path(ws)
    path.parent.mkdir(exist_ok=True)
    data = {
        **result,
        "fingerprint": fingerprint(ws),
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    write_atomically(path, json.dumps(data, indent=1, ensure_ascii=False))
    return data


def last_smoke(ws: Workspace) -> dict[str, Any] | None:
    try:
        return json.loads(_result_path(ws).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def smoke_is_current(ws: Workspace, result: dict[str, Any] | None = None) -> bool:
    result = result if result is not None else last_smoke(ws)
    return bool(result) and result.get("fingerprint") == fingerprint(ws)


def _approval_check(ws: Workspace) -> str | None:
    try:
        design = ws.read_design()
    except WorkspaceError as error:
        return str(error)
    if design is None or not ws.files_of("deployment"):
        return None
    problems = check(design, ws.root)
    if problems:
        return f"The deployment differs from the design in {len(problems)} place(s)."
    result = last_smoke(ws)
    if result is None:
        return "Run the smoke test first."
    if not smoke_is_current(ws, result):
        return "The code or the deployment changed since the last smoke test. Run it again."
    if not result.get("ok"):
        return "The last smoke test failed."
    from app.core import system_tests

    return system_tests.approval_problem(ws, design)  # step 28


register_check("deployment", _approval_check)
