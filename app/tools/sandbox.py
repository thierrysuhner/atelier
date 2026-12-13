"""Runs generated code and tests in Docker, never on the developer's machine (R10).

What protects the machine:
- Only a filtered copy of the project goes in: no .git (its hooks would run on the
  host), no .env, no chat or state files, no links pointing outside.
- Test and command containers have no network, no capabilities, and limits on memory,
  CPU, processes, and time.
- Docker gets a minimal environment, so the API key can't reach a container, a build,
  or a compose file (`${OPENROUTER_API_KEY}`).
- Compose files are written by an agent, so only known-safe settings are accepted.
  They run on an isolated network, without internet or a way to this machine.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import queue
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from app import config
from app.core.workspace import PROPOSALS_DIR, RUNTIME_FILES
from app.languages import adapter_for
from app.languages.base import MAX_REPORT_BYTES, LanguageAdapter, ReportError, TestResult
from app.languages.generic import UnknownToolchain

LABEL = "se-env.sandbox=1"
MEMORY = "1g"
CPUS = "1"
PIDS = "256"
COMMAND_TIMEOUT = 60
BUILD_TIMEOUT = 300
COMPOSE_TIMEOUT = 300
MAX_OUTPUT = 20_000
MAX_FILES = 20_000
MAX_COPY_BYTES = 200_000_000
MAX_COMPOSE_BYTES = 200_000
MAX_FILE_BYTES = 1_073_741_824  # one file a container may write
MAX_DISK_BYTES = 2_000_000_000  # all files of one container (checked every 2 s)
NETWORK = "sandbox"
ENV_EXAMPLE = "config.example"
PROBE_IMAGE = (
    "python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b"
)
_HTTP_PROBE = (
    "import http.client, json, sys, urllib.parse as u\n"
    "p = u.urlsplit(sys.argv[1])\n"
    "c = http.client.HTTPConnection(p.hostname, p.port, timeout=5)\n"
    "c.request('GET', (p.path or '/') + ('?' + p.query if p.query else ''))\n"
    "r = c.getresponse()\n"
    "print(json.dumps({'status': r.status, 'body': r.read(600).decode('utf-8', 'replace')}))\n"
)

# Step 37: every endpoint of the API contract, one after the other, in one container.
# A page's forms are listed (action, method, field names) for the agent of step 39.
_HTTP_CALLS = r"""
import http.client, json, sys, urllib.parse as u
from html.parser import HTMLParser

class Forms(HTMLParser):
    def __init__(self):
        super().__init__(); self.forms = []
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.forms.append({"action": a.get("action") or "", "method": (a.get("method")
                               or "get").upper(), "fields": []})
        elif tag in ("input", "select", "textarea") and self.forms and a.get("name"):
            self.forms[-1]["fields"].append(a["name"])

out = []
for call in json.loads(sys.argv[1]):
    p = u.urlsplit(call["url"])
    headers, body = {}, None
    if call.get("json") is not None:
        body = json.dumps(call["json"]).encode(); headers["Content-Type"] = "application/json"
    elif call.get("form") is not None:
        body = u.urlencode(call["form"]).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    try:
        c = http.client.HTTPConnection(p.hostname, p.port, timeout=8)
        target = (p.path or "/") + ("?" + p.query if p.query else "")
        c.request(call["method"], target, body, headers)
        r = c.getresponse()
        kind = r.getheader("Content-Type") or ""
        text = r.read(200000).decode("utf-8", "replace")
        item = {"status": r.status, "type": kind.split(";")[0], "body": text[:300]}
        if "html" in kind:
            parser = Forms(); parser.feed(text); item["forms"] = parser.forms
    except Exception as error:
        item = {"status": None, "error": f"{type(error).__name__}: {error}"[:200]}
    out.append(item)
print(json.dumps(out))
"""

NOT_RUNNING = "Docker isn't running, please start Docker Desktop."
NOT_INSTALLED = "Docker isn't installed. Please install Docker Desktop."
DISK_FULL = "Stopped: the code wrote too much data to disk (limit: 1 GB per file, 2 GB in all)."

# What Docker itself needs. Everything else, above all the API key, stays out.
_DOCKER_ENVIRONMENT = (
    "PATH",
    "HOME",
    "TMPDIR",
    "DOCKER_HOST",
    "DOCKER_CONFIG",
    "DOCKER_CONTEXT",
    "DOCKER_CERT_PATH",
    "DOCKER_TLS_VERIFY",
)
_SKIPPED_FOLDERS = {
    ".git",
    PROPOSALS_DIR,
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
    ".pytest_cache",
}
_COMPOSE_FILES = ("compose.yaml", "compose.yml", "docker-compose.yml", "docker-compose.yaml")
_SERVICE_KEYS = {
    "build",
    "command",
    "depends_on",
    "entrypoint",
    "environment",
    "expose",
    "healthcheck",
    "hostname",
    "image",
    "init",
    "labels",
    "networks",
    "platform",
    "ports",
    "pull_policy",
    "read_only",
    "stdin_open",
    "stop_grace_period",
    "stop_signal",
    "tmpfs",
    "tty",
    "user",
    "volumes",
    "working_dir",
}
_REPLACED_KEYS = {"container_name", "deploy", "env_file", "restart"}  # handled by us
_BUILD_KEYS = {"context", "dockerfile", "args", "target"}


class SandboxError(RuntimeError):
    """The sandbox can't do this; the message is for the developer or the agent."""


class DockerUnavailable(SandboxError):
    pass


# ---------------------------------------------------------------- running docker


@dataclass
class _Output:
    code: int | None
    raw: bytes
    error: bytes
    timed_out: bool = False

    @property
    def stdout(self) -> str:
        return self.raw.decode("utf-8", "replace")

    @property
    def stderr(self) -> str:
        return self.error.decode("utf-8", "replace")

    @property
    def log(self) -> str:
        return (self.stdout + self.stderr)[-MAX_OUTPUT:]


def _environment() -> dict[str, str]:
    return {k: os.environ[k] for k in _DOCKER_ENVIRONMENT if k in os.environ}


def _docker(
    *args: str, timeout: float, cwd: Path | None = None, limit: int = MAX_OUTPUT
) -> _Output:
    """Runs docker with a time limit, keeping only the end of very long output."""

    def drain(stream, sink: bytearray) -> None:
        for chunk in iter(lambda: stream.read(65536), b""):
            sink.extend(chunk)
            if len(sink) > limit:
                del sink[:-limit]

    try:
        process = subprocess.Popen(
            ["docker", *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_environment(),
            cwd=cwd,
        )
    except FileNotFoundError as error:
        raise DockerUnavailable(NOT_INSTALLED) from error
    out, err = bytearray(), bytearray()
    readers = [
        threading.Thread(target=drain, args=(process.stdout, out), daemon=True),
        threading.Thread(target=drain, args=(process.stderr, err), daemon=True),
    ]
    for reader in readers:
        reader.start()
    timed_out = False
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        process.kill()
        process.wait()
    for reader in readers:
        reader.join(timeout=5)
    return _Output(process.returncode, bytes(out), bytes(err), timed_out)


def require_docker() -> None:
    if shutil.which("docker", path=os.environ.get("PATH")) is None:
        raise DockerUnavailable(NOT_INSTALLED)
    result = _docker("info", "--format", "{{.ServerVersion}}", timeout=15)
    if result.timed_out or result.code != 0:
        raise DockerUnavailable(NOT_RUNNING)


# ---------------------------------------------------------------- the project's copy


PREVIEW_DIR = "whole"  # step 41: a whole change prepared in a copy of the project


def project_folder(path: str | Path) -> Path:
    """Only a project in the workspaces folder, or one of its proposals; or the preview of a
    whole change (`<project>/.proposals/whole/<project>`, step 41) and its proposals."""
    base = config.workspaces_dir().expanduser().resolve()
    folder = Path(path).expanduser().resolve()
    refused = SandboxError(f"{path} isn't a project or proposal folder.")
    try:
        parts = folder.relative_to(base).parts
    except ValueError:
        raise refused from None
    if not parts or not (base / parts[0] / ".git").is_dir():
        raise refused
    preview = (PROPOSALS_DIR, PREVIEW_DIR, parts[0])
    if parts[1:4] == preview and base.joinpath(*parts[:4], ".git").is_dir():
        parts = parts[3:]  # the preview is a project of its own (a clone)
    if len(parts) == 1 and (folder / ".git").is_dir():
        return folder
    if len(parts) == 3 and parts[1] == PROPOSALS_DIR and (folder / ".git").exists():
        return folder
    raise refused


def _is_secret(name: str) -> bool:
    name = name.casefold()  # on macOS, .ENV is the same file as .env
    return name == ".env" or (name.startswith(".env.") and name != ".env.example")


# Not in a deployment's copy: no image is built from the requirements (R4). Found in the
# review of PR #18: DevOps writes the Dockerfile and the compose file and reads the smoke
# test's log, so from a copy with them it could still read what its files can't.
NOT_DEPLOYED = ("requirements",)


def clean_copy(folder: Path, target: Path, leave_out: tuple[str, ...] = ()) -> None:
    """Copies what the code needs, and nothing that could harm or leak (see the top).
    `leave_out`: folders of the project root that this copy doesn't need either."""
    count = size = 0
    for current, folders, files in os.walk(folder, followlinks=False):
        here = Path(current)
        relative = here.relative_to(folder)
        folders[:] = [
            f
            for f in folders
            if f.casefold() not in _SKIPPED_FOLDERS
            and not _is_secret(f)
            and not (
                relative == Path(".")
                and f.casefold() in ("reports", *(n.casefold() for n in leave_out))
            )
        ]
        (target / relative).mkdir(parents=True, exist_ok=True)
        for name in [*files, *[f for f in folders if (here / f).is_symlink()]]:
            source = here / name
            if _is_secret(name) or name.casefold() == ".git":
                continue
            if relative == Path(".") and name.casefold() in RUNTIME_FILES:
                continue
            destination = target / relative / name
            if source.is_symlink():
                pointed = (here / os.readlink(source)).resolve()
                if not os.path.isabs(os.readlink(source)) and pointed.is_relative_to(folder):
                    destination.symlink_to(os.readlink(source))
                continue
            if not source.is_file():  # pipes, sockets, ...
                continue
            count += 1
            size += source.stat().st_size
            if count > MAX_FILES or size > MAX_COPY_BYTES:
                raise SandboxError("The project is too large to run in the sandbox.")
            shutil.copy2(source, destination)
        folders[:] = [f for f in folders if not (here / f).is_symlink()]


def _language(folder: Path) -> str:
    design = folder / "design" / "design.json"
    if design.is_file():
        try:
            language = json.loads(design.read_text(encoding="utf-8"))["tech_stack"]["language"]
        except (ValueError, KeyError, TypeError) as error:
            raise SandboxError("design/design.json can't be read.") from error
        if not isinstance(language, str) or not language.strip():
            raise SandboxError("design/design.json doesn't name a language.")
        return language
    if any((folder / "src").rglob("*.py")) or any(folder.glob("*.py")):
        return "python"
    if (folder / "package.json").is_file():  # a JS/TS project without a design (step 19)
        return "typescript" if any((folder / "src").rglob("*.ts")) else "javascript"
    raise SandboxError("The project has no design that says which language it uses.")


def _adapter(folder: Path) -> LanguageAdapter:
    return adapter_for(_language(folder))


def _test_image_inputs(
    adapter: LanguageAdapter, copy: Path
) -> tuple[str, Path, bytes | None, str | None, bytes | None]:
    """The test image's tag and what goes into it: the dependency file(s). The tag changes
    only when they or the toolchain change."""
    try:
        file = copy / adapter.dependency_file()
        recipe = f"{adapter.docker_base_image()}\n{adapter.install_command()}\n".encode()
    except UnknownToolchain as error:
        raise SandboxError(str(error)) from error
    content = file.read_bytes() if file.is_file() and not file.is_symlink() else None
    extra_name = adapter.extra_dependency_file()
    extra_file = copy / extra_name if extra_name else None
    extra = (
        extra_file.read_bytes()
        if extra_file and extra_file.is_file() and not extra_file.is_symlink()
        else None
    )
    digest = hashlib.sha256(recipe + (content or b"") + b"\0" + (extra or b"")).hexdigest()[:20]
    return f"se-sandbox-test:{digest}", file, content, extra_name, extra


def test_image_tag(folder: Path) -> str | None:
    """The test image a project needs now (step 46: the Gardener keeps it), or None."""
    try:
        return _test_image_inputs(_adapter(folder), folder)[0]
    except (SandboxError, UnknownToolchain, OSError):
        return None


def _image_for(adapter: LanguageAdapter, copy: Path) -> str:
    """An image with the test tools and dependencies, reused while they stay the same.
    Only the dependency file goes into the build."""
    tag, file, content, extra_name, extra = _test_image_inputs(adapter, copy)
    if extra_name and extra is not None:
        problem = adapter.dependency_problem(extra.decode("utf-8", "replace"))
        if problem:
            raise SandboxError(f"{extra_name}: {problem}")
    if _docker("image", "inspect", tag, timeout=20).code == 0:
        return tag
    with tempfile.TemporaryDirectory(prefix="se-build-") as context:
        lines = [f"FROM {adapter.docker_base_image()}", "WORKDIR /workspace"]
        if content is not None:
            (Path(context) / file.name).write_bytes(content)
            lines.append(f"COPY {file.name} ./")
        if extra is not None:
            target = Path(context) / extra_name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(extra)
            lines.append(f"COPY {extra_name} {extra_name}")
        lines.append(f"RUN {adapter.install_command()}")
        (Path(context) / "Dockerfile").write_text("\n".join(lines) + "\n", encoding="utf-8")
        built = _docker("build", "-q", "-t", tag, "--label", LABEL, context, timeout=BUILD_TIMEOUT)
    if built.timed_out:
        raise SandboxError(f"Installing the dependencies took over {BUILD_TIMEOUT} s.")
    if built.code != 0:
        raise SandboxError(f"Installing the dependencies failed:\n{built.log[-3000:]}")
    return tag


def _container_args(
    name: str,
    image: str,
    command: str,
    network: str = "none",
    environment: dict[str, str] | None = None,
    reset_entrypoint: bool = False,
    memory: str = MEMORY,
    pids: str = PIDS,
) -> list[str]:
    """network: "none", or a run's isolated network (system tests, step 28).
    reset_entrypoint: for a tool's image that starts the tool itself (actionlint, step 30).
    memory, pids: more for a browser (step 39)."""
    variables = [part for k, v in (environment or {}).items() for part in ("--env", f"{k}={v}")]
    if reset_entrypoint:
        variables += ["--entrypoint", ""]
    return [
        "create",
        "--name",
        name,
        "--label",
        LABEL,
        "--network",
        network,
        *variables,
        "--memory",
        memory,
        "--memory-swap",
        memory,
        "--cpus",
        CPUS,
        "--pids-limit",
        pids,
        "--ulimit",
        f"fsize={MAX_FILE_BYTES}",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--workdir",
        "/workspace",
        image,
        "sh",
        "-c",
        command,
    ]


class _DiskWatch(threading.Thread):
    """Docker has no disk limit here, and one endless log would fill the disk that all
    of the developer's containers share (measured: 1.5 GB in under 2 s)."""

    def __init__(self, container: str):
        super().__init__(daemon=True)
        self.container = container
        self.done = threading.Event()
        self.exceeded = False

    def run(self) -> None:
        while not self.done.wait(2):
            size = _docker(
                "container", "inspect", "--size", "--format", "{{.SizeRw}}", self.container,
                timeout=10,
            ).stdout.strip()  # fmt: skip
            if size.isdigit() and int(size) > MAX_DISK_BYTES:
                self.exceeded = True
                _docker("kill", self.container, timeout=15)
                return


def _execute(
    image: str,
    copy: Path,
    command: str,
    timeout: float,
    keep,
    network: str = "none",
    environment: dict[str, str] | None = None,
    reset_entrypoint: bool = False,
    memory: str = MEMORY,
    pids: str = PIDS,
) -> dict[str, Any]:
    """Runs one command in a fresh container. `keep(name)` reads results before removal.
    The files are copied in, so no folder of this machine is mounted at all."""
    name = f"se-sandbox-{uuid.uuid4().hex[:12]}"
    arguments = _container_args(
        name, image, command, network, environment, reset_entrypoint, memory, pids
    )
    created = _docker(*arguments, timeout=30)
    if created.code != 0:
        raise SandboxError(f"The container couldn't be created:\n{created.log[-2000:]}")
    try:
        copied = _docker("cp", f"{copy}/.", f"{name}:/workspace", timeout=60)
        if copied.code != 0:
            raise SandboxError(f"The files couldn't be copied:\n{copied.log[-2000:]}")
        disk = _DiskWatch(name)
        disk.start()
        started = time.monotonic()
        try:
            run = _docker("start", "-a", name, timeout=timeout)
        finally:
            disk.done.set()
        seconds = time.monotonic() - started
        if run.timed_out:
            _docker("kill", name, timeout=15)
        state = _docker(
            "inspect", "-f", "{{.State.ExitCode}} {{.State.OOMKilled}}", name, timeout=15
        ).stdout.split()
        if not state:  # the container is gone: most likely Docker stopped during the run
            require_docker()
        exit_code = int(state[0]) if state and state[0].lstrip("-").isdigit() else run.code
        return {
            "exit_code": None if run.timed_out else exit_code,
            "stdout": run.stdout[-MAX_OUTPUT:],
            "stderr": run.stderr[-MAX_OUTPUT:],
            "timed_out": run.timed_out,
            "out_of_memory": len(state) > 1 and state[1] == "true",
            "disk_full": disk.exceeded or exit_code == 153,  # 153: the file size limit
            "kept": keep(name) if keep else None,
            "seconds": seconds,
        }
    finally:
        _docker("rm", "-f", name, timeout=30)


def _report(name: str) -> str | None:
    """reports/junit.xml from the container."""
    return _container_file(name, "reports/junit.xml")


def _container_file(name: str, relative: str) -> str | None:
    """A file from the container's /workspace, as a tar stream: a link in there is not
    followed, so generated code can't make us read a file of this machine."""
    result = _docker(
        "cp",
        f"{name}:/workspace/{relative}",
        "-",
        timeout=30,
        limit=MAX_REPORT_BYTES + 4096,
    )
    if result.code != 0:
        return None
    try:
        with tarfile.open(fileobj=io.BytesIO(result.raw)) as archive:
            member = archive.next()
            if member is None or not member.isfile() or member.size > MAX_REPORT_BYTES:
                return None
            data = archive.extractfile(member)
            return data.read().decode("utf-8", "replace") if data else None
    except tarfile.TarError:
        return None


# ---------------------------------------------------------------- tests and commands


def run_tests(path: str | Path, timeout: float | None = None) -> dict[str, Any]:
    """Runs the project's tests in a container and returns structured results."""
    timeout = timeout or config.test_timeout()
    folder = project_folder(path)
    require_docker()
    adapter = _adapter(folder)
    with tempfile.TemporaryDirectory(prefix="se-sandbox-") as temporary:
        copy = Path(temporary)
        clean_copy(folder, copy)
        image = _image_for(adapter, copy)
        adapter.prepare_test_copy(copy)
        command = f"mkdir -p reports && {_time_limited(adapter, adapter.test_command(), timeout)}"
        run = _execute(image, copy, command, timeout, _report)
        unfinished = _unfinished(adapter, run, copy) if run["timed_out"] else {}
    return _test_summary(adapter, run, timeout, unfinished)


def _unfinished(adapter: LanguageAdapter, run: dict, copy: Path) -> dict[str, str | None]:
    """Where the tests stood when the time was up. Only from a whole log: with its start
    cut off, tests that ended would look unfinished."""
    if len(run["stdout"]) >= MAX_OUTPUT * 0.95:
        return {}
    try:
        tests = adapter.extract_tests(copy / "tests")
    except (OSError, ValueError):
        return {}
    tests = [t for t in tests if not t.file.startswith("tests/system/")]
    return adapter.unfinished_tests(run["stdout"] + run["stderr"], tests)


def _where_it_stood(unfinished: dict[str, str | None]) -> str:
    known = [f"{file} was running {test}" for file, test in unfinished.items() if test]
    others = [file for file, test in unfinished.items() if not test]
    parts = known + (
        [f"{', '.join(others)} didn't get through all {_their(others)} tests"] if others else []
    )
    where = (
        "the test that was running (or in the code it calls)"
        if known
        else "these tests (or in the code they call)"
    )
    return (
        f" Where the run stood: {'; '.join(parts)}. Look for a loop in {where} whose end "
        "condition never holds."
    )


def _their(files: list[str]) -> str:
    return "their" if len(files) > 1 else "its"


# ---------------------------------------------------------------- mutation testing (step 35)

MUTATION_DIR = ".se-mutants"
MUTATION_REPORT = "reports/mutation.txt"
ORIGINAL = ".se-original"  # suffix of a folder's unchanged copy during a mutation run


@dataclass(frozen=True)
class MutantRun:
    """One mutant to try: the whole file with its change, and the tests to run on it."""

    id: str
    file: str  # relative to the project, e.g. src/loan_service.py
    source: bytes
    command: str


def mutation_script(mutants: list[MutantRun], baseline: str | None, limit: int) -> str:
    """The script the container runs. Each mutant: its file in place, its tests with a time
    limit, the exit code noted, the original file back. Bytecode is never written: a
    mutant of the same size in the same second would otherwise run the cached original."""
    lines = [
        "export PYTHONDONTWRITEBYTECODE=1",
        "mkdir -p reports",
        f": > {MUTATION_REPORT}",
    ]
    if baseline is not None:
        lines += [
            "start=$(date +%s)",
            f"sh -c {shlex.quote(baseline)} > /dev/null 2>&1",
            "code=$?",
            f'echo "baseline $code $(( $(date +%s) - start ))" >> {MUTATION_REPORT}',
            '[ "$code" -eq 0 ] || exit 0',
        ]
    # The copied files belong to this machine's user, and the container has no capability
    # to write them: each changed folder is moved aside and copied back, so the copy is
    # the container's own. The moved folder keeps the originals.
    folders = sorted({m.file.split("/")[0] for m in mutants})
    for folder in folders:
        name = shlex.quote(folder)
        lines.append(f"mv {name} {shlex.quote(folder + ORIGINAL)} && cp -R "
                     f"{shlex.quote(folder + ORIGINAL)} {name} || exit 3")  # fmt: skip
    for mutant in mutants:
        top, _, rest = mutant.file.partition("/")
        file = shlex.quote(mutant.file)
        lines += [
            f"cp {MUTATION_DIR}/{mutant.id} {file}",
            f"timeout -k 5 {limit} sh -c {shlex.quote(mutant.command)} > /dev/null 2>&1",
            f'echo "{mutant.id} $?" >> {MUTATION_REPORT}',
            f"cp {shlex.quote(f'{top}{ORIGINAL}/{rest}')} {file}",
        ]
    return "\n".join(lines) + "\n"


def read_mutation_report(text: str | None) -> dict[str, Any]:
    """{"baseline": (exit code, seconds) or None, "codes": {mutant id: exit code}}."""
    baseline, codes = None, {}
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0] == "baseline" and all(p.isdigit() for p in parts[1:]):
            baseline = (int(parts[1]), int(parts[2]))
        elif len(parts) == 2 and re.fullmatch(r"M-\d+", parts[0]) and parts[1].isdigit():
            codes[parts[0]] = int(parts[1])
    return {"baseline": baseline, "codes": codes}


def run_mutants(
    path: str | Path,
    mutants: list[MutantRun],
    *,
    baseline: str | None = None,
    limit: int = 60,
    timeout: float | None = None,
) -> dict[str, Any]:
    """Runs the mutants' tests in one container (R10: no network, the usual limits).
    baseline: a command run first on the unchanged code; if it fails, no mutant runs.
    limit: seconds per mutant. Returns the report and whether the container hit its time."""
    folder = project_folder(path)
    require_docker()
    adapter = _adapter(folder)
    timeout = timeout or (config.test_timeout() + len(mutants) * (limit + 6))
    with tempfile.TemporaryDirectory(prefix="se-sandbox-") as temporary:
        copy = Path(temporary)
        clean_copy(folder, copy)
        image = _image_for(adapter, copy)
        (copy / MUTATION_DIR).mkdir()
        for mutant in mutants:
            if not (copy / mutant.file).is_file():
                raise SandboxError(f"{mutant.file} isn't in the project any more.")
            (copy / MUTATION_DIR / mutant.id).write_bytes(mutant.source)
        (copy / MUTATION_DIR / "run.sh").write_text(
            mutation_script(mutants, baseline, limit), encoding="utf-8"
        )
        run = _execute(
            image, copy, f"sh {MUTATION_DIR}/run.sh", timeout,
            lambda name: _container_file(name, MUTATION_REPORT),
        )  # fmt: skip
    found = read_mutation_report(run["kept"])
    return {
        **found,
        "timed_out": run["timed_out"],
        "problem": (
            DISK_FULL
            if run["disk_full"]
            else f"The run used more than {MEMORY} of memory."
            if run["out_of_memory"]
            else None
        ),
        "log": (run["stdout"] + run["stderr"])[-4000:],
    }


INTERRUPTED = 124  # the exit code of `timeout` when the time was up
KILLED = 137  # ... and when the run didn't stop after the interrupt (`-k`)
REPORT_TIME = 15  # seconds left after the interrupt, to write the report


def _time_limited(adapter: LanguageAdapter, command: str, timeout: float) -> str:
    """Found in the physio-practice test: 123 tests took longer than the limit, the
    container was killed and the run showed no results at all. A framework that writes
    its report when interrupted (pytest) gets an interrupt shortly before the limit, so
    the tests that finished are still listed."""
    if not adapter.reports_when_interrupted or timeout <= 2 * REPORT_TIME:
        return command
    return f"timeout -s INT -k 10 {int(timeout - REPORT_TIME)} {command}"


def _test_summary(
    adapter: LanguageAdapter,
    run: dict,
    timeout: float,
    unfinished: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    log = (run["stdout"] + run["stderr"])[-MAX_OUTPUT:]
    result: dict[str, Any] = {
        "ok": False,
        "status": "error",
        "tests": [],
        "passed": 0,
        "failed": 0,
        "errors": 0,
        "skipped": 0,
        "structured": False,
        "exit_code": run["exit_code"],
        "message": "",
        "log": log,
    }
    if run["timed_out"]:
        result["status"] = "timeout"
        result["message"] = (
            f"The tests were stopped after {timeout:g} s. A test may be stuck in an endless loop, "
            "or the tests take longer than that."
        )
        if unfinished:
            result["unfinished"] = unfinished
            result["message"] += _where_it_stood(unfinished)
            # Found in the 2026-12-10 run: "the run never ends" went to the Test Engineer
            # for "a test that shows the bug", which can't read the code and waited 240 s on
            # each run; the test that was running shows it. It is a failing test.
            result["tests"] = [
                asdict(
                    TestResult(
                        test,
                        file,
                        "error",
                        f"It didn't end: the run was stopped after {timeout:g} s while this "
                        "test ran. An endless loop, or a wait that never ends, in the test or "
                        "in the code it calls.",
                    )
                )
                for file, test in unfinished.items()
                if test
            ]
            result["errors"] = len(result["tests"])
        return result
    if run["out_of_memory"]:
        result["message"] = f"The tests were stopped: they used more than {MEMORY} of memory."
        return result
    if run["disk_full"]:
        result["message"] = DISK_FULL
        return result
    if _was_interrupted(adapter, run, timeout):
        return _interrupted_summary(adapter, run, timeout, result)
    tests = []
    if run["kept"] is not None:
        try:
            tests = adapter.parse_results(run["kept"])
            result["structured"] = True
        except ReportError as error:
            result["message"] = str(error)
            return result
    elif adapter.requires_report:
        result["message"] = "The test run ended without a report, so its result can't be trusted."
        return result
    result["tests"] = [asdict(t) for t in tests]
    for key, status in (
        ("passed", "passed"),
        ("failed", "failed"),
        ("errors", "error"),
        ("skipped", "skipped"),
    ):
        result[key] = sum(1 for t in tests if t.status == status)
    if result["structured"] and not tests and result["exit_code"] in (0, 5):
        result["status"] = "no_tests"
        result["message"] = "No tests were found."
    elif result["failed"] or result["errors"]:
        result["status"] = "failed"
        result["message"] = (
            f"{result['passed']} passed, {result['failed']} failed, {result['errors']} errors."
        )
    elif result["exit_code"] != 0:
        result["message"] = f"The test command ended with exit code {result['exit_code']}."
        named = [] if result["structured"] else adapter.failing_in_log(log)
        if named:
            shown = ", ".join(named[:5]) + (
                f", and {len(named) - 5} more" if len(named) > 5 else ""
            )
            result["message"] += f" Failing: {shown}."
    elif adapter.stopped_early(log):
        result["message"] = "The test run was stopped early, so not all tests ran."
    elif result["structured"] and not result["passed"]:
        result["status"] = "no_tests"
        result["message"] = f"All {result['skipped']} tests were skipped, so nothing was checked."
    else:
        result["ok"] = True
        result["status"] = "passed"
        result["message"] = (
            f"{result['passed']} passed, {result['skipped']} skipped."
            if result["structured"]
            else "The test command succeeded (no detailed report for this language)."
        )
    return result


def _was_interrupted(adapter: LanguageAdapter, run: dict, timeout: float) -> bool:
    """The time limit of _time_limited ended the run: 124 after the interrupt, or 137 when
    the run didn't stop within 10 s of it and was killed (review of PR #10; a 137 from
    anything else comes before the limit)."""
    if not adapter.reports_when_interrupted:
        return False
    if run["exit_code"] == INTERRUPTED:
        return True
    return run["exit_code"] == KILLED and run.get("seconds", 0) >= timeout - REPORT_TIME


def _interrupted_summary(
    adapter: LanguageAdapter, run: dict, timeout: float, result: dict[str, Any]
) -> dict[str, Any]:
    """The tests that finished before the time was up, and the one that was running."""
    result["status"] = "timeout"
    tests = []
    if run["kept"] is not None:
        try:
            tests = [t for t in adapter.parse_results(run["kept"]) if t.name != "?"]
            result["structured"] = True
        except ReportError:
            tests = []
    result["tests"] = [asdict(t) for t in tests]
    for key, status in (("passed", "passed"), ("failed", "failed"), ("errors", "error"),
                        ("skipped", "skipped")):  # fmt: skip
        result[key] = sum(1 for t in tests if t.status == status)
    running = adapter.interrupted_test(result["log"])
    where = f", in {running}" if running else ""
    if tests:
        done = (
            f" Before that: {result['passed']} passed, {result['failed']} failed, "
            f"{result['errors']} errors; the tests after it didn't run."
        )
    elif run["exit_code"] == KILLED:
        done = " They didn't stop when asked, so no results could be read."
    else:
        done = " No test had finished by then."
    stopped = timeout - REPORT_TIME  # when the interrupt came (review of PR #10)
    result["message"] = (
        f"The tests were stopped after {stopped:g} s (the limit is {timeout:g} s){where}.{done}"
    )
    return result


SYSTEM_DIR = "tests/system"
BROWSER_DIR = "tests/browser"  # step 39: pytest + Playwright, whatever the project's language
BROWSER_TEST_COMMAND = (
    "python -m pytest tests/browser --junitxml=reports/junit.xml -o junit_family=xunit1 "
    "-p no:cacheprovider -q --confcutdir=tests/browser --browser chromium"
)


def has_browser_tests(folder: Path) -> bool:
    found = Path(folder) / BROWSER_DIR
    return found.is_dir() and any(found.rglob("test_*.py"))


def system_name(folder: Path) -> str:
    """The compose project of a system test run: not the smoke test's, not a run's."""
    return f"se-system-{hashlib.sha256(str(folder).encode()).hexdigest()[:12]}"


def system_variable(service: str) -> str:
    """SYSTEM_URL_APP_SERVER for the service app-server."""
    return "SYSTEM_URL_" + re.sub(r"[^A-Za-z0-9]+", "_", service).strip("_").upper()


def run_system_tests(
    path: str | Path,
    targets: list[tuple[str, int]],
    timeout: float | None = None,
    services: list[str] | None = None,
) -> dict[str, Any]:
    """Step 28: starts the deployment on its isolated network (like the smoke test), then
    runs tests/system in a test container on that network. The container gets only the
    system tests (never src/), and each web service's address in SYSTEM_URL_<SERVICE>
    (SYSTEM_BASE_URL: the first). Everything is removed afterwards."""
    timeout = timeout or config.test_timeout()
    folder = project_folder(path)
    require_docker()
    adapter = _adapter(folder)
    command = adapter.system_test_command()
    system = (folder / SYSTEM_DIR).is_dir()
    browser = has_browser_tests(folder)
    if command is None and system and not browser:
        raise SandboxError(f"System tests aren't available for {adapter.name}.")
    if not system and not browser:
        raise SandboxError("There are no system tests (tests/system) yet.")
    if not targets:
        raise SandboxError(
            "System tests need a web service in the deployment. A command line program is "
            "checked by the smoke test."
        )
    environment = {system_variable(s): f"http://{s}:{p}" for s, p in targets}
    environment["SYSTEM_BASE_URL"] = f"http://{targets[0][0]}:{targets[0][1]}"
    with tempfile.TemporaryDirectory(prefix="se-sandbox-") as temporary:
        copy = Path(temporary) / "project"
        clean_copy(folder, copy)
        run_system = system and command is not None
        if run_system:  # test tools and dependencies, as for unit tests
            image = _image_for(adapter, copy)
            tests = Path(temporary) / "system"
            shutil.copytree(copy / SYSTEM_DIR, tests / SYSTEM_DIR, symlinks=True)
            for extra in (adapter.extra_dependency_file(), "package.json"):
                if extra and (copy / extra).is_file() and not (copy / extra).is_symlink():
                    (tests / extra).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(copy / extra, tests / extra)
        if browser:
            browser_tests = Path(temporary) / "browser"
            shutil.copytree(copy / BROWSER_DIR, browser_tests / BROWSER_DIR, symlinks=True)
            browser_image_tag = browser_image()
        name = system_name(folder)
        started = compose_up(folder, project=name, services=services)
        if not started["ok"]:
            return {
                **_test_summary(adapter, _nothing_ran(), timeout),
                "status": "error",
                "message": f"The deployment didn't start: {started['error']}",
                "log": started["log"],
            }
        try:
            results = []
            if run_system:
                run = _execute(
                    image, tests,
                    f"mkdir -p reports && {_time_limited(adapter, command, timeout)}",
                    timeout, _report,
                    network=f"{name}_{NETWORK}", environment=environment,
                )  # fmt: skip
                results.append(_test_summary(adapter, run, timeout))
            if browser:  # step 39: the same deployment, through a browser
                python = adapter_for("python")
                command_line = _time_limited(python, BROWSER_TEST_COMMAND, timeout)
                run = _execute(
                    browser_image_tag, browser_tests, f"mkdir -p reports && {command_line}",
                    timeout, _report, network=f"{name}_{NETWORK}", environment=environment,
                    memory=BROWSER_MEMORY, pids=BROWSER_PIDS,
                )  # fmt: skip
                results.append(_test_summary(python, run, timeout))
            crashes = {
                service: info["crash"]
                for service, info in service_report(folder, project=name).items()
                if info["crash"]
            }
            logs = _docker("compose", "-p", name, "logs", "--no-color", "--tail", "80", timeout=20)
        finally:
            _compose_cleanup(name, _compose_folder(name))
    result = merge_runs(results)
    result["services"] = {"targets": [list(t) for t in targets], "crashes": crashes}
    result["service_log"] = logs.log[-MAX_OUTPUT // 2 :]
    return result


def run_system_tests_remote(
    path: str | Path, urls: dict[str, str], timeout: float | None = None
) -> dict[str, Any]:
    """Step 45: the system tests against a deployment in the cloud (`urls`: service →
    https address). The one container with a network here: it needs the internet to reach
    the address. It gets the system tests and nothing else (never src/, no credentials, no
    API key), with the usual limits."""
    timeout = timeout or config.test_timeout()
    if not urls:
        raise SandboxError("The deployment has no web address to test.")
    https = {s: u for s, u in urls.items() if u.startswith("https://")}
    if len(https) != len(urls):
        raise SandboxError("Only https addresses of the deployment are tested.")
    folder = project_folder(path)
    adapter = _adapter(folder)
    command = adapter.system_test_command()
    if command is None or not (folder / SYSTEM_DIR).is_dir():
        raise SandboxError("There are no system tests (tests/system) to run against it.")
    require_docker()
    environment = {system_variable(s): u.rstrip("/") for s, u in https.items()}
    environment["SYSTEM_BASE_URL"] = next(iter(https.values())).rstrip("/")
    with tempfile.TemporaryDirectory(prefix="se-sandbox-") as temporary:
        copy = Path(temporary) / "project"
        clean_copy(folder, copy)
        image = _image_for(adapter, copy)
        tests = Path(temporary) / "system"
        shutil.copytree(copy / SYSTEM_DIR, tests / SYSTEM_DIR, symlinks=True)
        extra = adapter.extra_dependency_file()
        if extra and (copy / extra).is_file() and not (copy / extra).is_symlink():
            (tests / extra).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(copy / extra, tests / extra)
        run = _execute(
            image, tests, f"mkdir -p reports && {_time_limited(adapter, command, timeout)}",
            timeout, _report, network="bridge", environment=environment,
        )  # fmt: skip
    result = _test_summary(adapter, run, timeout)
    result["against"] = environment["SYSTEM_BASE_URL"]
    return result


def merge_runs(results: list[dict[str, Any]]) -> dict[str, Any]:
    """The system tests' and the browser tests' runs as one run (step 39)."""
    if len(results) == 1:
        return results[0]
    first = results[0]
    merged = {**first, "tests": [t for r in results for t in r["tests"]]}
    for key in ("passed", "failed", "errors", "skipped"):
        merged[key] = sum(r[key] for r in results)
    merged["structured"] = all(r["structured"] for r in results)
    merged["ok"] = all(r["ok"] for r in results)
    statuses = [r["status"] for r in results]
    if merged["ok"]:
        merged["status"] = "passed"
    elif "failed" in statuses and all(s in ("passed", "failed") for s in statuses):
        merged["status"] = "failed"
    else:
        merged["status"] = next(s for s in statuses if s not in ("passed", "failed"))
    names = ("System tests", "Browser tests")
    merged["message"] = " ".join(
        f"{n}: {r['message']}" for n, r in zip(names, results, strict=False)
    )
    merged["log"] = "\n".join(f"--- {n}\n{r['log']}" for n, r in zip(names, results, strict=False))
    merged["exit_code"] = next(
        (r["exit_code"] for r in results if r["exit_code"]), first["exit_code"]
    )
    return merged


_PAGE_PROBE = (
    "import http.client, json, sys, urllib.parse as u\n"
    "found = []\n"
    "for url in sys.argv[1:]:\n"
    "    p = u.urlsplit(url)\n"
    "    try:\n"
    "        c = http.client.HTTPConnection(p.hostname, p.port, timeout=5)\n"
    "        c.request('GET', p.path or '/', headers={'Accept': 'text/html,*/*'})\n"
    "        r = c.getresponse()\n"
    "        kind = r.getheader('Content-Type', '')\n"
    "        body = r.read(6000).decode('utf-8', 'replace')\n"
    "        found.append({'url': url, 'status': r.status, 'type': kind, 'body': body})\n"
    "    except Exception as e:\n"
    "        found.append({'url': url, 'status': None, 'error': type(e).__name__})\n"
    "print(json.dumps(found))\n"
)


def fetch_pages(
    path: str | Path,
    targets: list[tuple[str, int]],
    paths: list[str],
    services: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Step 28: what the running software shows on these GET paths (each web service), as a
    browser would see it: the system tests' writer sees the forms and fields, not the code.
    The deployment starts on its isolated network and is removed afterwards."""
    folder = project_folder(path)
    require_docker()
    name = system_name(folder)
    started = compose_up(folder, project=name, services=services)
    if not started["ok"]:
        raise SandboxError(f"The deployment didn't start: {started['error']}")
    try:
        urls = [f"http://{s}:{p}{page}" for s, p in targets for page in paths]
        answer = _docker(
            "run", "--rm", "--label", LABEL, "--network", f"{name}_{NETWORK}",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only",
            "--memory", "128m", "--pids-limit", "32", PROBE_IMAGE,
            "python", "-c", _PAGE_PROBE, *urls,
            timeout=60,
        )  # fmt: skip
    finally:
        _compose_cleanup(name, _compose_folder(name))
    try:
        return json.loads(answer.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return []


def _nothing_ran() -> dict[str, Any]:
    return {"stdout": "", "stderr": "", "exit_code": None, "timed_out": False,
            "out_of_memory": False, "disk_full": False, "kept": None, "seconds": 0}  # fmt: skip


def run_command(path: str | Path, cmd: str, timeout: float = COMMAND_TIMEOUT) -> dict[str, Any]:
    """Runs a command in the project's image, without network."""
    folder = project_folder(path)
    require_docker()
    adapter = _adapter(folder)
    with tempfile.TemporaryDirectory(prefix="se-sandbox-") as temporary:
        copy = Path(temporary)
        clean_copy(folder, copy)
        run = _execute(_image_for(adapter, copy), copy, cmd, timeout, None)
    return {
        "ok": run["exit_code"] == 0,
        "exit_code": run["exit_code"],
        "stdout": run["stdout"],
        "stderr": run["stderr"],
        "timed_out": run["timed_out"],
        **({"error": DISK_FULL} if run["disk_full"] else {}),
    }


# ---------------------------------------------------------------- images


def _check_dockerfile(path: Path) -> None:
    """`# syntax=` would load and run a build tool named by the generated file."""
    text = path.read_text(encoding="utf-8", errors="replace")
    if re.search(r"^\s*#\s*syntax\s*=", text, re.IGNORECASE | re.MULTILINE):
        raise SandboxError(f"{path.name}: a '# syntax=' line isn't allowed in the sandbox.")


def _inside(path: Path, root: Path) -> bool:
    return path.resolve().is_relative_to(root.resolve())


def static_refusals(compose: Path, root: Path) -> list[tuple[str, str]]:
    """What the sandbox will refuse in this compose file and its Dockerfiles, found without
    Docker, as (service or file, message) with the sandbox's own words. The deploy check
    shows them before the smoke test (step 47: found in the 2026-12-09 run, a `# syntax=`
    line passed the check and failed only in the smoke test)."""
    found: list[tuple[str, str]] = []
    try:
        _check_source(compose, root)
    except SandboxError as error:
        found.append((compose.name, str(error)))
    try:
        data = yaml.safe_load(compose.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return found
    services = data.get("services") if isinstance(data, dict) else None
    for name, service in (services or {}).items() if isinstance(services, dict) else []:
        if not isinstance(service, dict):
            continue
        build = service.get("build")
        if isinstance(build, (str, dict)):
            settings = {"context": build} if isinstance(build, str) else build
            context = compose.parent / str(settings.get("context") or ".")
            file = context / str(settings.get("dockerfile") or "Dockerfile")
            if _inside(file, root) and file.is_file():
                try:
                    _check_dockerfile(file)
                except SandboxError as error:
                    found.append((str(name), f"Service {name}: {error}"))
            args = settings.get("args") or {}
            names = args if isinstance(args, dict) else [str(a).split("=", 1)[0] for a in args]
            if any(str(k).upper().startswith("BUILDKIT_") for k in names):
                found.append(
                    (str(name), f"Service {name}: BUILDKIT_ build arguments aren't allowed.")
                )
        for volume in service.get("volumes") or []:
            if isinstance(volume, dict):
                bind = volume.get("type") == "bind"
                writable = not volume.get("read_only")
            else:
                parts = str(volume).split(":")
                bind = len(parts) > 1 and parts[0].startswith((".", "/", "~", "$"))
                writable = len(parts) < 3 or "ro" not in parts[2].split(",")
            if bind and writable:
                found.append(
                    (
                        str(name),
                        f"Service {name}: a project folder can only be mounted read-only "
                        "(add :ro). Use a named volume for data.",
                    )
                )
    return found


def build_image(path: str | Path, dockerfile: str | None = None) -> dict[str, Any]:
    """Builds the project's Dockerfile (in the root or deploy/)."""
    folder = project_folder(path)
    require_docker()
    with tempfile.TemporaryDirectory(prefix="se-sandbox-") as temporary:
        copy = Path(temporary)
        clean_copy(folder, copy, leave_out=NOT_DEPLOYED)
        names = [dockerfile] if dockerfile else ["Dockerfile", "deploy/Dockerfile"]
        file = next((copy / n for n in names if (copy / n).is_file()), None)
        if file is None or not _inside(file, copy):
            raise SandboxError("There is no Dockerfile in the project.")
        _check_dockerfile(file)
        tag = build_image_tag(folder)
        built = _docker(
            "build",
            "-t",
            tag,
            "--label",
            LABEL,
            "-f",
            str(file),
            str(copy),
            timeout=BUILD_TIMEOUT,
        )
    if built.timed_out:
        return {"ok": False, "log": built.log, "error": f"Build stopped after {BUILD_TIMEOUT} s."}
    return {"ok": built.code == 0, "image": tag if built.code == 0 else None, "log": built.log}


# ---------------------------------------------------------------- compose


def build_image_tag(folder: Path) -> str:
    """The image `build_image` makes of a project or proposal folder."""
    return f"se-sandbox-build:{hashlib.sha256(str(folder).encode()).hexdigest()[:16]}"


def _compose_name(folder: Path) -> str:
    return f"se-sandbox-{hashlib.sha256(str(folder).encode()).hexdigest()[:12]}"


def _compose_folder(name: str) -> Path:
    base = Path(tempfile.gettempdir()).resolve() / f"se-sandbox-{os.getuid()}"
    base.mkdir(mode=0o700, exist_ok=True)
    if base.is_symlink() or base.stat().st_uid != os.getuid():
        raise SandboxError(f"{base} doesn't belong to this user.")
    return base / name


def _find_compose(copy: Path) -> Path:
    for folder in (copy, copy / "deploy"):
        for name in _COMPOSE_FILES:
            if (folder / name).is_file():
                return folder / name
    raise SandboxError("There is no compose file in the project.")


def _check_source(file: Path, copy: Path) -> None:
    """Before Compose reads it: nothing may pull in files from outside the project."""
    if file.stat().st_size > MAX_COMPOSE_BYTES:
        raise SandboxError("The compose file is too large.")
    try:
        data = yaml.safe_load(file.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise SandboxError(f"The compose file can't be read: {error}") from error
    if not isinstance(data, dict) or not isinstance(data.get("services"), dict):
        raise SandboxError("The compose file has no services.")
    unknown = {k for k in data if not str(k).startswith("x-")} - {
        "name",
        "version",
        "services",
        "volumes",
        "networks",
    }
    if unknown:
        raise SandboxError(f"Not allowed in the sandbox: {', '.join(sorted(unknown))}.")
    for name, service in data["services"].items():
        if not isinstance(service, dict):
            raise SandboxError(f"Service {name} isn't valid.")
        if "extends" in service:
            raise SandboxError(f"Service {name}: 'extends' isn't allowed in the sandbox.")
        files = service.get("env_file") or []
        for item in files if isinstance(files, list) else [files]:
            value = item.get("path") if isinstance(item, dict) else item
            if not isinstance(value, str) or "$" in value or not _inside(file.parent / value, copy):
                raise SandboxError(f"Service {name}: env_file must be inside the project.")


def _check_build(service: str, build: Any, copy: Path) -> None:
    if not isinstance(build, dict):
        raise SandboxError(f"Service {service}: its build settings aren't valid.")
    unknown = {k for k, v in build.items() if v and k not in _BUILD_KEYS}
    if unknown:
        raise SandboxError(f"Service {service}: build {', '.join(sorted(unknown))} isn't allowed.")
    context = Path(str(build.get("context", "")))
    if not context.is_absolute() or not _inside(context, copy):
        raise SandboxError(f"Service {service}: the build context must be inside the project.")
    file = context / str(build.get("dockerfile") or "Dockerfile")
    if not _inside(file, copy):
        raise SandboxError(f"Service {service}: the Dockerfile must be inside the project.")
    if file.is_file():
        _check_dockerfile(file)
    if any(str(k).upper().startswith("BUILDKIT_") for k in (build.get("args") or {})):
        raise SandboxError(f"Service {service}: BUILDKIT_ build arguments aren't allowed.")


def _check_volumes(service: str, volumes: list[dict], copy: Path) -> None:
    for volume in volumes:
        kind = volume.get("type")
        if kind == "bind":
            if not _inside(Path(str(volume.get("source", ""))), copy):
                raise SandboxError(
                    f"Service {service}: it may only mount folders inside the project."
                )
            # A writable folder could get a link that the next container's mount follows.
            if not volume.get("read_only"):
                raise SandboxError(
                    f"Service {service}: a project folder can only be mounted read-only "
                    "(add :ro). Use a named volume for data."
                )
        elif kind not in ("volume", "tmpfs"):
            raise SandboxError(f"Service {service}: volume type {kind} isn't allowed.")


def secure_compose(data: dict[str, Any], copy: Path) -> dict[str, Any]:
    """The resolved compose configuration with only known-safe settings, our limits, and
    one isolated network. Anything unknown is refused."""
    for name, network in (data.get("networks") or {}).items():
        extra = {k for k, v in (network or {}).items() if v and k not in ("name", "driver")}
        if extra or (network or {}).get("driver", "bridge") != "bridge":
            raise SandboxError(f"Network {name}: only plain bridge networks are allowed.")
    for name, volume in (data.get("volumes") or {}).items():
        if {k for k, v in (volume or {}).items() if v and k != "name"}:
            raise SandboxError(f"Volume {name}: only plain named volumes are allowed.")
    services = {}
    for name, service in data.get("services", {}).items():
        refused = {
            key
            for key, value in service.items()
            if value not in (None, False, [], {}, "")
            and key not in _SERVICE_KEYS
            and key not in _REPLACED_KEYS
            and not key.startswith("x-")
        }
        if refused:
            raise SandboxError(
                f"Service {name}: not allowed in the sandbox: {', '.join(sorted(refused))}."
            )
        secured = {k: v for k, v in service.items() if k in _SERVICE_KEYS}
        if "build" in secured:
            _check_build(name, secured["build"], copy)
        _check_volumes(name, secured.get("volumes") or [], copy)
        # An isolated network instead of published ports: no internet, no way to this
        # machine, and no clash with a port the developer is using.
        secured.pop("ports", None)
        if "build" in secured:  # never built under a name that may be a real local image
            secured.pop("image", None)
        secured["networks"] = {NETWORK: None}
        labels = dict(secured.get("labels") or {})
        labels["se-env.sandbox"] = "1"
        secured.update(
            labels=labels,
            mem_limit=MEMORY,
            memswap_limit=MEMORY,
            cpus=float(CPUS),
            pids_limit=int(PIDS),
            security_opt=["no-new-privileges:true"],
            restart="no",
        )
        services[name] = secured
    kept = {k: v for k, v in data.items() if not k.startswith("x-")}
    return {**kept, "services": services, "networks": {NETWORK: {"internal": True}}}


def _env_file_args(copy: Path, name: str = ENV_EXAMPLE) -> list[str]:
    """config.example gives the compose file its values. It can't steer Docker itself."""
    file = copy / name
    if not file.is_file() or file.is_symlink():
        return []
    for line in file.read_text(encoding="utf-8", errors="replace").splitlines():
        key = line.split("=", 1)[0].strip().upper()
        if key.startswith(("COMPOSE_", "DOCKER_", "BUILDKIT")):
            raise SandboxError(f"{ENV_EXAMPLE}: {key} isn't allowed.")
    return ["--env-file", str(file)]


def _prepare_compose(
    folder: Path, name: str | None = None, settings: dict[str, str] | None = None
) -> tuple[str, Path, list[str]]:
    """A filtered copy with the checked configuration: (project, copy, compose command).
    `name`: another compose project than the smoke test's (a run, step 26). `settings`:
    values for keys of config.example, for this run only (never the environment's .env)."""
    name = name or _compose_name(folder)
    copy = _compose_folder(name)
    _docker("compose", "-p", name, "down", "-v", "--remove-orphans", timeout=60)
    shutil.rmtree(copy, ignore_errors=True)
    copy.mkdir(parents=True)
    try:
        clean_copy(folder, copy, leave_out=NOT_DEPLOYED)
        file = _find_compose(copy)
        _check_source(file, copy)
        env_file = _write_settings(copy, settings) if settings else ENV_EXAMPLE
        resolved = _docker(
            "compose", *_env_file_args(copy, env_file), "-p", name, "-f", str(file), "config",
            "--format", "json", timeout=30, cwd=copy, limit=MAX_COMPOSE_BYTES * 5,
        )  # fmt: skip
        if resolved.code != 0:
            raise SandboxError(f"The compose file isn't valid:\n{resolved.stderr[-2000:]}")
        secured = secure_compose(json.loads(resolved.stdout), copy)
        final = copy / ".sandbox-compose.json"
        final.write_text(json.dumps(secured), encoding="utf-8")
    except Exception:
        _compose_cleanup(name, copy)  # nothing stays behind after a failed start
        raise
    command = ["compose", "-p", name, "-f", str(final), "--project-directory", str(file.parent)]
    return name, copy, command


RUN_SETTINGS = ".run-settings.env"


def config_keys(folder: Path) -> list[tuple[str, str]]:
    """(key, example value) of config.example: what a run can be given (step 26)."""
    file = Path(folder) / ENV_EXAMPLE
    if not file.is_file() or file.is_symlink():
        return []
    found = []
    for line in file.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.strip() and not line.lstrip().startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            found.append((key.strip(), value.strip()))
    return found


def _write_settings(copy: Path, settings: dict[str, str]) -> str:
    """config.example with the developer's values for this run. Only its own keys, one line
    each (no line breaks that could add another setting)."""
    known = dict(config_keys(copy))
    unknown = sorted(set(settings) - set(known))
    if unknown:
        raise SandboxError(f"Not a setting of {ENV_EXAMPLE}: {', '.join(unknown)}.")
    lines = []
    for key, value in {**known, **settings}.items():
        text = str(value)
        if "\n" in text or "\r" in text:
            raise SandboxError(f"{key}: a setting is one line.")
        lines.append(f"{key}={text}")
    (copy / RUN_SETTINGS).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return RUN_SETTINGS


def compose_up(
    path: str | Path,
    timeout: float = COMPOSE_TIMEOUT,
    services: list[str] | None = None,
    project: str | None = None,
) -> dict[str, Any]:
    """Starts the project's compose file on an isolated network and waits until its
    services are up (only these services, if given). If that fails, everything is taken
    down again. project: another compose project than the smoke test's (step 28)."""
    folder = project_folder(path)
    require_docker()
    name, copy, command = _prepare_compose(folder, project)
    try:
        started = _docker(
            *command, "up", "-d", "--build", "--wait",
            "--wait-timeout", str(int(max(timeout - 30, 10))), *(services or []),
            timeout=timeout, cwd=copy,
        )  # fmt: skip
    except Exception:
        _compose_cleanup(name, copy)
        raise
    if started.code != 0 or started.timed_out:
        logs = _docker("compose", "-p", name, "logs", "--no-color", "--tail", "60", timeout=20)
        _compose_cleanup(name, copy)
        reason = "It took too long to start." if started.timed_out else "It didn't start."
        return {"ok": False, "error": reason, "log": (started.log + logs.log)[-MAX_OUTPUT:]}
    return {"ok": True, "services": sorted(_running_services(name)), "log": started.log}


def compose_run(
    path: str | Path, service: str, cmd: str, timeout: float = COMMAND_TIMEOUT
) -> dict[str, Any]:
    """Runs one command in a service of the compose file (for command line programs),
    on the isolated network, and removes everything afterwards."""
    folder = project_folder(path)
    require_docker()
    try:
        arguments = shlex.split(cmd)
    except ValueError as error:
        raise SandboxError(f"The command can't be read: {error}") from error
    if not arguments:
        raise SandboxError("There is no command to run.")
    name, copy, command = _prepare_compose(folder)
    try:
        built = _docker(*command, "build", service, timeout=BUILD_TIMEOUT, cwd=copy)
        if built.code != 0 or built.timed_out:
            return {
                "ok": False,
                "exit_code": built.code,
                "stdout": "",
                "stderr": built.log,
                "timed_out": built.timed_out,
            }
        run = _docker(*command, "run", "--rm", "-T", service, *arguments, timeout=timeout, cwd=copy)
    finally:
        _compose_cleanup(name, copy)
    return {
        "ok": run.code == 0 and not run.timed_out,
        "exit_code": None if run.timed_out else run.code,
        "stdout": run.stdout[-MAX_OUTPUT:],
        "stderr": run.stderr[-MAX_OUTPUT:],
        "timed_out": run.timed_out,
    }


def _compose_cleanup(name: str, copy: Path) -> dict[str, Any]:
    down = _docker(
        "compose", "-p", name, "down", "-v", "--remove-orphans", "--rmi", "local",
        "--timeout", "5", timeout=90,
    )  # fmt: skip
    shutil.rmtree(copy, ignore_errors=True)
    return {"ok": down.code == 0, "log": down.log}


def compose_down(path: str | Path) -> dict[str, Any]:
    folder = project_folder(path)
    require_docker()
    name = _compose_name(folder)
    return _compose_cleanup(name, _compose_folder(name))


# A crash in a log: Python's traceback, or a Node stack line ("    at f (file.js:3:5)").
_CRASH = re.compile(r"Traceback \(most recent call last\)|^\s+at .+:\d+:\d+\)?$", re.M)


_EXCEPTION_LINE = re.compile(r"^[A-Za-z_][\w.]*(Error|Exception|Unavailable|Exit)\w*: ")

# A crash that only says something outside the project can't be reached: the smoke network
# has no internet and no host by design, so a mail server or an outside API never answers.
_NETWORK_ERROR = re.compile(
    r"ConnectionRefused|ConnectionError|ConnectTimeout|gaierror|SMTPConnectError|"
    r"Connection refused|Name or service not known|name resolution|Network is unreachable|"
    r"No route to host|ECONNREFUSED|ENOTFOUND|EAI_AGAIN|ETIMEDOUT|ENETUNREACH",
    re.IGNORECASE,
)


def service_report(
    path: str | Path, settle: float = 0.0, project: str | None = None
) -> dict[str, dict[str, Any]]:
    """For a started project: each service's state and the crash in its log, if any. Found
    in the check after step 21: a worker service logged "relation parcel does not exist" at
    start, but the smoke test only asked the web service for a page and passed.
    settle: seconds to wait first, so a service that fails a few seconds after its start
    (its first loop, its first query) is caught too (found in the review of the larger
    showcase). "network": the crash only says something couldn't be reached."""
    folder = project_folder(path)
    name = project or _compose_name(folder)
    if settle > 0:
        time.sleep(settle)
    listed = _docker(
        "ps", "-a",
        "--filter", f"label=com.docker.compose.project={name}",
        "--filter", f"label={LABEL}",
        "--format", '{{.ID}}\t{{.Label "com.docker.compose.service"}}\t{{.State}}',
        timeout=15,
    )  # fmt: skip
    report: dict[str, dict[str, Any]] = {}
    for line in listed.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        container, service, state = parts
        logs = _docker("logs", "--tail", "300", container, timeout=20).log
        crash = _CRASH.search(logs)
        last = ""
        if crash:
            after = [x for x in logs[crash.start() :].splitlines() if x.strip()]
            named = [x.strip() for x in after if _EXCEPTION_LINE.match(x)]  # "db.Error: …"
            plain = [x.strip() for x in after if not x.startswith((" ", "\t"))]
            last = (named or plain or after)[-1]
        report[service] = {
            "state": state,
            "crash": last[:300] if crash else None,
            "network": bool(crash and _NETWORK_ERROR.search(last)),
        }
    return report


def _running_services(project: str) -> set[str]:
    listed = _docker(
        "ps",
        "--filter", f"label=com.docker.compose.project={project}",
        "--filter", f"label={LABEL}",
        "--format", '{{.Label "com.docker.compose.service"}}',
        timeout=15,
    )  # fmt: skip
    return {line.strip() for line in listed.stdout.splitlines() if line.strip()}


def http_check(path: str | Path, url: str, expect_status: int = 200) -> dict[str, Any]:
    """Requests a page of a running service of this project, from inside its isolated
    network (http://<service>:<port>/...). Nothing else can be reached this way."""
    refused = {
        "ok": False,
        "status": None,
        "error": "Only http://<running service>:<port>/ is allowed.",
    }
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return refused
    if parts.scheme != "http" or not host or port is None or parts.username or parts.password:
        return refused
    folder = project_folder(path)
    require_docker()
    name = _compose_name(folder)
    if host not in _running_services(name):
        return {"ok": False, "status": None, "error": f"{host} isn't a running service."}
    answer = _docker(
        "run", "--rm", "--label", LABEL, "--network", f"{name}_{NETWORK}",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only",
        "--memory", "128m", "--pids-limit", "32", PROBE_IMAGE,
        "python", "-c", _HTTP_PROBE, url,
        timeout=20,
    )  # fmt: skip
    try:
        data = json.loads(answer.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        reason = answer.stderr.strip().splitlines()[-1:] or ["no answer"]
        return {"ok": False, "status": None, "error": f"No answer: {reason[0][:200]}"}
    return {
        "ok": data["status"] == expect_status,
        "status": data["status"],
        "body_excerpt": data["body"][:500],
    }


def http_calls(path: str | Path, calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Step 37: requests to running services of this project, from inside its isolated
    network, in one probe container: [{method, url, json | form}] -> [{status, type, body,
    forms} or {status: None, error}]. Only http://<running service>:<port>/ is allowed."""
    folder = project_folder(path)
    require_docker()
    name = _compose_name(folder)
    running = _running_services(name)
    for call in calls:
        parts = urlsplit(call["url"])
        wrong = parts.scheme != "http" or parts.hostname not in running or parts.port is None
        if wrong or parts.username or parts.password or call["method"] not in HTTP_VERBS:
            raise SandboxError(f"Not a request to a running service: {call['url']}")
    answer = _docker(
        "run", "--rm", "--label", LABEL, "--network", f"{name}_{NETWORK}",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only",
        "--memory", "128m", "--pids-limit", "32", PROBE_IMAGE,
        "python", "-c", _HTTP_CALLS, json.dumps(calls),
        timeout=20 + 10 * len(calls),
    )  # fmt: skip
    try:
        found = json.loads(answer.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        reason = answer.stderr.strip().splitlines()[-1:] or ["no answer"]
        found = [{"status": None, "error": f"No answer: {reason[0][:200]}"}] * len(calls)
    return found


HTTP_VERBS = ("GET", "POST", "PUT", "PATCH", "DELETE")


# ---------------------------------------------------------------- a browser (step 39)

PLAYWRIGHT_IMAGE = (
    "mcr.microsoft.com/playwright/python:v1.65.3-noble"
    "@sha256:480ed4660a817474a498c4d4f8cd58871a6d4354e57aa048d8ed53c3f2cc17f6"
)
PLAYWRIGHT_VERSION = "1.65.3"  # the image's browsers are made for this version of the package
# pytest and its Playwright plugin for the browser tests (installed once, while the image is
# built; the tests run without network like every other test). Playwright itself is pinned:
# the image holds only the browsers, and the plugin pulled the newest package, which wants
# other ones (found in CI on 2026-12-11: 1.66.0, a day old, looked for Chromium build 1259).
_BROWSER_RECIPE = (
    f"FROM {PLAYWRIGHT_IMAGE}\n"
    "RUN pip install --no-cache-dir --disable-pip-version-check --break-system-packages "
    f"playwright=={PLAYWRIGHT_VERSION} pytest==9.2.0 pytest-playwright==0.10.0\n"
)
_BROWSER_DRIVER = (Path(__file__).with_name("browser_driver.py")).read_text(encoding="utf-8")
BROWSER_MEMORY = "1500m"  # Chromium with one page
BROWSER_PIDS = "512"  # Chromium's processes and threads
BROWSER_START = 60  # seconds until the browser is ready


def _browser_tag() -> str:
    return f"se-sandbox-browser:{hashlib.sha256(_BROWSER_RECIPE.encode()).hexdigest()[:16]}"


def browser_image() -> str:
    """The Playwright image with pytest (built once)."""
    tag = _browser_tag()
    if _docker("image", "inspect", tag, timeout=20).code == 0:
        return tag
    with tempfile.TemporaryDirectory(prefix="se-build-") as context:
        (Path(context) / "Dockerfile").write_text(_BROWSER_RECIPE, encoding="utf-8")
        built = _docker("build", "-q", "-t", tag, "--label", LABEL, context, timeout=BUILD_TIMEOUT)
    if built.code != 0 or built.timed_out:
        raise SandboxError(f"The browser image couldn't be built:\n{built.log[-2000:]}")
    return tag


def gateway_address(project: str, index: int = 0) -> str:
    """The gateway of a run as a container on the run's network sees it: the browser goes
    through it, so what it does is recorded like what the developer does (step 27)."""
    return f"http://{_gateway(project)}:{GATEWAY_FIRST_PORT + index}"


class Browser:
    """A Chromium in the Playwright image, on a run's isolated network only (it reaches the
    gateway and the services, nothing else). One command at a time: `call({"do": ...})`."""

    def __init__(self, project: str, base_url: str, timeout: float = BROWSER_START) -> None:
        require_docker()
        image = browser_image()
        self.name = f"se-browser-{uuid.uuid4().hex[:12]}"
        command = docker_command(
            "run", "-i", "--rm", "--name", self.name, "--label", LABEL,
            "--label", f"se-env.run={project}", "--network", f"{project}_{NETWORK}",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--memory", BROWSER_MEMORY, "--memory-swap", BROWSER_MEMORY, "--cpus", CPUS,
            "--pids-limit", BROWSER_PIDS, "--shm-size", "256m", "--user", "pwuser",
            image, "python", "-u", "-c", _BROWSER_DRIVER, base_url,
        )  # fmt: skip
        self.process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_environment(),
            text=True,
            errors="replace",
        )
        self._lines: queue.Queue[str | None] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        ready = self._next(timeout)
        if not ready or not ready.get("ready"):
            error = self._stderr()
            self.close()
            raise SandboxError(f"The browser didn't start: {error or 'no answer'}")

    def _read(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            self._lines.put(line)
        self._lines.put(None)

    def _next(self, timeout: float) -> dict[str, Any] | None:
        deadline = time.monotonic() + timeout
        while True:
            try:
                line = self._lines.get(timeout=max(deadline - time.monotonic(), 0.01))
            except queue.Empty:
                return None
            if line is None:
                return None
            try:
                answer = json.loads(line)
            except ValueError:
                continue  # Playwright's own messages
            if isinstance(answer, dict):
                return answer

    def _stderr(self) -> str:
        if self.process.poll() is None or self.process.stderr is None:
            return ""
        return self.process.stderr.read()[-500:].strip()

    def call(self, command: dict[str, Any], timeout: float = 40) -> dict[str, Any]:
        if self.process.poll() is not None or self.process.stdin is None:
            raise SandboxError("The browser has stopped.")
        self.process.stdin.write(json.dumps(command) + "\n")
        self.process.stdin.flush()
        answer = self._next(timeout)
        if answer is None:
            self.close()
            raise SandboxError("The browser didn't answer in time and was stopped.")
        return answer

    def close(self) -> None:
        try:
            if self.process.stdin:
                self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(10)
        except subprocess.TimeoutExpired:
            self.process.kill()
        _docker("rm", "-f", self.name, timeout=30)

    def __enter__(self) -> Browser:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


# ---------------------------------------------------------------- running it (step 26)

GATEWAY_FIRST_PORT = 9000
GATEWAY_TIMEOUT = 30  # until the gateway listens
LISTEN_TIMEOUT = 30  # until the services behind it do
# The gateway's program (step 27: HTTP-aware, with the request log and the recorder) and the
# recorder it adds to pages. Both run in the gateway container, never on this computer.
_GATEWAY_PROGRAM = (Path(__file__).with_name("gateway_proxy.py")).read_text(encoding="utf-8")
_RECORDER = (Path(__file__).with_name("recorder.js")).read_bytes()
# Kept for the step 26 test of the plain forwarding: the gateway passes requests through.
_FORWARDER = _GATEWAY_PROGRAM


def run_name(folder: Path) -> str:
    """A run's compose project: not the smoke test's, which takes its own down first."""
    return f"se-run-{hashlib.sha256(str(folder).encode()).hexdigest()[:12]}"


def _gateway(name: str) -> str:
    return f"{name}-gateway"


def gateway_arguments(name: str, targets: list[tuple[str, int]], record: bool = True) -> list[str]:
    """`docker run` for the gateway: one port per (service, port) target, published on
    127.0.0.1 only (a free port each), with the sandbox's limits. `record`: its pages get
    the recorder (step 27)."""
    ports, specs = [], []
    for index, (service, port) in enumerate(targets):
        listen = GATEWAY_FIRST_PORT + index
        ports += ["-p", f"127.0.0.1::{listen}"]
        specs.append(f"{listen}={service}:{port}")
    return [
        "run", "-d", "--name", _gateway(name), "--label", LABEL,
        "--label", f"se-env.run={name}",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only",
        "--memory", "64m", "--pids-limit", "64", *ports,
        PROBE_IMAGE, "python", "-c", _GATEWAY_PROGRAM,
        *(["--recorder", base64.b64encode(_RECORDER).decode()] if record else []), *specs,
    ]  # fmt: skip


def _published(name: str) -> dict[int, int]:
    """The gateway's container port -> its port on 127.0.0.1."""
    listed = _docker("port", _gateway(name), timeout=15)
    found = {}
    for line in listed.stdout.splitlines():  # "9000/tcp -> 127.0.0.1:55123"
        match = re.match(r"(\d+)/tcp -> 127\.0\.0\.1:(\d+)", line.strip())
        if match:
            found[int(match.group(1))] = int(match.group(2))
    return found


# Runs in the gateway container: which services don't accept connections in time.
_LISTENING_PROGRAM = (
    "import json, socket, sys, time\n"
    "end = time.monotonic() + float(sys.argv[1])\n"
    "left = sys.argv[2:]\n"
    "while True:\n"
    "    for target in list(left):\n"
    "        host, port = target.rsplit(':', 1)\n"
    "        try:\n"
    "            socket.create_connection((host, int(port)), 2).close()\n"
    "            left.remove(target)\n"
    "        except OSError:\n"
    "            pass\n"
    "    if not left or time.monotonic() > end:\n"
    "        break\n"
    "    time.sleep(0.2)\n"
    "print(json.dumps(left))\n"
)


def _gateway_is_ready(name: str, timeout: float) -> bool:
    """Waits until the gateway listens (it prints "ready"). `docker run -d` returns before
    that, and the first request was reset (found in CI: "Connection reset by peer")."""
    deadline = time.monotonic() + timeout
    while True:
        # Asked before the log is read: a gateway that ended meanwhile is seen next time.
        alive = _docker("inspect", "-f", "{{.State.Running}}", _gateway(name), timeout=15)
        logs = _docker("logs", _gateway(name), timeout=15)
        if alive.stdout.strip() != "true":
            return False  # it ended, or Stop removed it
        if "ready" in logs.stdout.splitlines():
            return True
        if time.monotonic() > deadline:
            return False
        time.sleep(0.1)


def _not_listening(name: str, targets: list[tuple[str, int]], timeout: float) -> list[str]:
    """The targets ("service:port") that don't accept connections in time. A compose service
    without a health check counts as up as soon as its container runs, before its program
    listens: the gateway then answered 502. Only a connection, no request: nothing of it is
    in the recorded session."""
    asked = _docker(
        "exec", _gateway(name), "python", "-c", _LISTENING_PROGRAM, str(timeout),
        *(f"{service}:{port}" for service, port in targets),
        timeout=timeout + 10 * len(targets) + 15,
    )  # fmt: skip
    try:
        return [str(t) for t in json.loads(asked.stdout)]
    except ValueError:
        return []  # Stop removed the gateway meanwhile: nothing to say about the services


def run_up(
    path: str | Path,
    targets: list[tuple[str, int]],
    services: list[str] | None = None,
    settings: dict[str, str] | None = None,
    timeout: float = COMPOSE_TIMEOUT,
) -> dict[str, Any]:
    """Starts the deployment to use it (step 26): like the smoke test (isolated network,
    limits, no API key), but it keeps running until `run_down`. `targets`: the (service,
    port) pairs the developer opens; each gets a port on 127.0.0.1 through the gateway.
    `services`: only these (command line programs are run in a terminal instead)."""
    folder = project_folder(path)
    require_docker()
    name = run_name(folder)
    _docker("rm", "-f", _gateway(name), timeout=30)
    name, copy, command = _prepare_compose(folder, name, settings)
    try:
        if services != []:  # nothing to start for a project of command line programs only
            started = _docker(
                *command, "up", "-d", "--build", "--wait",
                "--wait-timeout", str(int(max(timeout - 30, 10))), *(services or []),
                timeout=timeout, cwd=copy,
            )  # fmt: skip
            if started.code != 0 or started.timed_out:
                logs = _docker("compose", "-p", name, "logs", "--no-color", "--tail", "60",
                               timeout=20)  # fmt: skip
                run_down(folder)
                reason = "It took too long to start." if started.timed_out else "It didn't start."
                return {"ok": False, "error": reason,
                        "log": (started.log + logs.log)[-MAX_OUTPUT:]}  # fmt: skip
        else:
            built = _docker(*command, "build", timeout=BUILD_TIMEOUT, cwd=copy)
            if built.code != 0 or built.timed_out:
                run_down(folder)
                return {"ok": False, "error": "It didn't build.", "log": built.log}
        endpoints, silent = [], []
        if targets:
            gateway = _docker(*gateway_arguments(name, targets), timeout=120)
            joined = _docker("network", "connect", f"{name}_{NETWORK}", _gateway(name), timeout=30)
            if gateway.code != 0 or joined.code != 0:
                run_down(folder)
                return {"ok": False, "error": "The way in from this computer didn't start.",
                        "log": (gateway.log + joined.log)[-MAX_OUTPUT:]}  # fmt: skip
            if not _gateway_is_ready(name, GATEWAY_TIMEOUT):
                logs = _docker("logs", "--tail", "60", _gateway(name), timeout=15)
                run_down(folder)
                return {"ok": False, "error": "The way in from this computer didn't get ready.",
                        "log": logs.log[-MAX_OUTPUT:]}  # fmt: skip
            silent = _not_listening(name, targets, LISTEN_TIMEOUT)
            published = _published(name)
            for index, (service, port) in enumerate(targets):
                local = published.get(GATEWAY_FIRST_PORT + index)
                if local:  # gateway_index: the Explorer's way in (step 39)
                    endpoints.append({"service": service, "port": port, "local_port": local,
                                      "gateway_index": index})  # fmt: skip
    except Exception:
        run_down(folder)
        raise
    return {
        "ok": True, "project": name, "command": command, "endpoints": endpoints,
        "silent": silent,
    }  # fmt: skip


def run_down(path: str | Path) -> dict[str, Any]:
    """Stops a run and removes everything it made (containers, network, volumes, images)."""
    folder = project_folder(path)
    name = run_name(folder)
    _docker("rm", "-f", _gateway(name), timeout=30)
    return _compose_cleanup(name, _compose_folder(name))


def run_leftovers() -> list[str]:
    """Containers of runs (e.g. after the environment was killed): removed at its start."""
    listed = _docker(
        "ps", "-a", "--filter", f"label={LABEL}", "--format",
        '{{.ID}}\t{{.Label "com.docker.compose.project"}}\t{{.Label "se-env.run"}}',
        timeout=15,
    )  # fmt: skip
    found = set()
    for line in listed.stdout.splitlines():
        parts = (line.split("\t") + ["", ""])[:3]
        project = parts[1] or parts[2]
        if project.startswith(("se-run-", "se-system-")):  # a run, or system tests (28)
            found.add(project)
    return sorted(found)


def remove_run(name: str) -> None:
    """Removes a run's containers by its compose project name (see run_leftovers)."""
    _docker("rm", "-f", _gateway(name), timeout=30)
    _compose_cleanup(name, _compose_folder(name))


def container_of(project: str, service: str) -> str | None:
    listed = _docker(
        "ps", "-a", "-q",
        "--filter", f"label=com.docker.compose.project={project}",
        "--filter", f"label=com.docker.compose.service={service}",
        timeout=15,
    )  # fmt: skip
    ids = listed.stdout.split()
    return ids[0] if ids else None


def docker_command(*args: str) -> list[str]:
    """The full command line for a streaming docker call (logs -f, compose run -i), with
    the same environment rules (no API key)."""
    return ["docker", *args]


def docker_environment() -> dict[str, str]:
    return _environment()


# ---------------------------------------------------------------- cloud files (step 30)

AZURE_CLI_IMAGE = "mcr.microsoft.com/azure-cli:2.93.0"
ACTIONLINT_IMAGE = "rhysd/actionlint:1.7.12"
_BICEP_RECIPE = (
    f"FROM {AZURE_CLI_IMAGE}\n"
    "RUN az bicep install && az config set bicep.check_version=False "
    "core.collect_telemetry=False\n"
)


def _bicep_tag() -> str:
    return f"se-sandbox-bicep:{hashlib.sha256(_BICEP_RECIPE.encode()).hexdigest()[:16]}"


def _bicep_image() -> str:
    """The Azure CLI with Bicep installed (downloaded once, while the image is built); the
    lint itself runs without network."""
    tag = _bicep_tag()
    if _docker("image", "inspect", tag, timeout=20).code == 0:
        return tag
    with tempfile.TemporaryDirectory(prefix="se-build-") as context:
        (Path(context) / "Dockerfile").write_text(_BICEP_RECIPE, encoding="utf-8")
        built = _docker("build", "-q", "-t", tag, "--label", LABEL, context, timeout=BUILD_TIMEOUT)
    if built.code != 0 or built.timed_out:
        raise SandboxError(f"The Bicep image couldn't be built:\n{built.log[-2000:]}")
    return tag


def lint_cloud(path: str | Path) -> dict[str, Any]:
    """Step 30: the prepared cloud files, checked offline: `bicep build` for Azure, and
    actionlint for the GitHub workflows. No account, no network for the files."""
    folder = project_folder(path)
    require_docker()
    found: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="se-sandbox-") as temporary:
        copy = Path(temporary)
        clean_copy(folder, copy)
        infra = copy / "deploy" / "cloud" / "azure" / "infra" / "main.bicep"
        if infra.is_file():
            run = _execute(
                _bicep_image(), copy,
                "az bicep build --file deploy/cloud/azure/infra/main.bicep --stdout > /dev/null",
                COMMAND_TIMEOUT * 2, None,
            )  # fmt: skip
            found["bicep"] = {"ok": run["exit_code"] == 0,
                              "log": (run["stderr"] + run["stdout"])[-4000:]}  # fmt: skip
        if (copy / ".github" / "workflows").is_dir():
            pulled = _docker("image", "inspect", ACTIONLINT_IMAGE, timeout=20)
            if pulled.code != 0:
                pulled = _docker("pull", "-q", ACTIONLINT_IMAGE, timeout=BUILD_TIMEOUT)
                if pulled.code != 0:
                    raise SandboxError(f"actionlint couldn't be loaded:\n{pulled.log[-1000:]}")
            # The files by name: actionlint looks for a git repository otherwise.
            command = "actionlint -no-color .github/workflows/*.y*ml"
            run = _execute(ACTIONLINT_IMAGE, copy, command, COMMAND_TIMEOUT, None,
                           reset_entrypoint=True)  # fmt: skip
            found["actionlint"] = {"ok": run["exit_code"] == 0,
                                   "log": (run["stdout"] + run["stderr"])[-4000:]}  # fmt: skip
    return found


# ---------------------------------------------------------------- leftovers (step 46)

COMPOSE_PREFIXES = ("se-run-", "se-system-", "se-sandbox-")  # runs, system tests, smoke tests
_COMPOSE_IMAGE = re.compile(r"(se-(?:run|system|sandbox)-[0-9a-f]{12})-.+")
_SIZE = re.compile(r"([\d.]+)\s*([kKMGT]?B)")
_UNITS = {"B": 1, "kB": 1000, "KB": 1000, "MB": 1000**2, "GB": 1000**3, "TB": 1000**4}


def tool_image_tags() -> set[str]:
    """The browser and Bicep images as their recipes are now: an older recipe's are unused."""
    return {_browser_tag(), _bicep_tag()}


def _bytes(size: str) -> int | None:
    match = _SIZE.search(size)
    return int(float(match[1]) * _UNITS.get(match[2], 1)) if match else None


def docker_leftovers(
    keep_images: set[str], keep_projects: set[str], containers_only: bool = False
) -> list[dict[str, Any]]:
    """Our images, containers and volumes that nothing needs any more (the Gardener's list).

    Only what we made: images we tagged or labelled, containers with our label, volumes of
    our compose projects. Kept: the images in keep_images (what a project needs now) and
    the tool images of the current recipes; anything of a compose project in keep_projects
    (a run of this environment); running containers, except a run's that this environment
    doesn't know (left by one that was killed); a volume a container still uses."""
    found: list[dict[str, Any]] = []
    containers = _docker(
        "ps", "-a", "--filter", f"label={LABEL}", "--format",
        '{{.ID}}\t{{.State}}\t{{.Names}}\t{{.Label "com.docker.compose.project"}}'
        '\t{{.Label "se-env.run"}}',
        timeout=20,
    )  # fmt: skip
    if containers.code != 0:
        raise SandboxError("Docker isn't running: its leftovers can't be listed.")
    alive: set[str] = set()  # compose projects with a running container
    for line in containers.stdout.splitlines():
        cid, state, name, project, run = (line.split("\t") + [""] * 5)[:5]
        owner = project or run
        if state == "running":
            alive.add(owner)
        if owner in keep_projects or (state == "running" and not owner.startswith("se-run-")):
            continue
        why = "a run left by an environment that stopped" if state == "running" else "stopped"
        found.append({"kind": "container", "ref": cid, "what": f"container {name}", "why": why,
                      "size": None})  # fmt: skip
    if containers_only:
        return found
    images = _docker(
        "image", "ls", "--format", "{{.Repository}}\t{{.Tag}}\t{{.ID}}\t{{.Size}}", timeout=30
    )
    tools = tool_image_tags()
    for line in images.stdout.splitlines() if images.code == 0 else []:
        repository, tag, image_id, size = (line.split("\t") + [""] * 4)[:4]
        reference = f"{repository}:{tag}"
        why = None
        if repository == "se-sandbox-test" and reference not in keep_images:
            why = "test tools for dependencies no project has any more"
        elif repository in ("se-sandbox-browser", "se-sandbox-bicep") and reference not in tools:
            why = "an older version of a tool image"
        elif repository == "se-sandbox-build" and reference not in keep_images:
            why = "built from a folder that is gone"
        elif (match := _COMPOSE_IMAGE.fullmatch(repository)) and not (
            match[1] in keep_projects or match[1] in alive
        ):
            why = "built for a run or test that ended"
        if why:
            found.append({"kind": "image", "ref": reference, "what": f"image {reference}",
                          "why": why, "size": _bytes(size)})  # fmt: skip
    dangling = _docker(
        "image", "ls", "--filter", "dangling=true", "--filter", f"label={LABEL}",
        "--format", "{{.ID}}\t{{.Size}}", timeout=30,
    )  # fmt: skip
    for line in dangling.stdout.splitlines() if dangling.code == 0 else []:
        image_id, size = (line.split("\t") + [""])[:2]
        found.append({"kind": "image", "ref": image_id, "what": f"image {image_id} (untagged)",
                      "why": "replaced by a newer build", "size": _bytes(size)})  # fmt: skip
    volumes = _docker(
        "volume", "ls", "--filter", "dangling=true", "--format",
        '{{.Name}}\t{{.Label "com.docker.compose.project"}}', timeout=20,
    )  # fmt: skip
    for line in volumes.stdout.splitlines() if volumes.code == 0 else []:
        name, project = (line.split("\t") + [""])[:2]
        if project.startswith(COMPOSE_PREFIXES) and project not in keep_projects | alive:
            found.append({"kind": "volume", "ref": name, "what": f"volume {name}",
                          "why": "data of a run or test that ended", "size": None})  # fmt: skip
    return found


def remove_docker(kind: str, ref: str) -> str | None:
    """Removes one leftover; None, or what went wrong (an image still in use stays)."""
    command = {
        "container": ("rm", "-f", ref),
        "image": ("rmi", ref),
        "volume": ("volume", "rm", ref),
    }[kind]
    result = _docker(*command, timeout=120)
    if result.code == 0:
        return None
    text = (result.stderr or result.stdout).strip()
    return text.splitlines()[-1] if text else f"docker {command[0]} failed"
