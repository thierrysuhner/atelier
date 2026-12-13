"""Step 15: the deployment files compared with the design (no AI, no Docker)."""

import json
import re
import shutil
from pathlib import Path

import pytest

from app.core import deploy_check
from app.core.deploy_check import (
    check,
    parse_smoke,
    service_name,
    smoke_checks,
)
from app.tools.example import example_design

DEPLOY = Path(__file__).parent / "fixtures" / "library_deploy"


@pytest.fixture
def folder(tmp_path):
    target = tmp_path / "project"
    shutil.copytree(DEPLOY, target)
    (target / "run.sh").write_text("#!/bin/sh\n")
    return target


def edit(folder, file, old, new):
    path = folder / file
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


def messages(folder, design=None):
    return [p.message for p in check(design or example_design(), folder)]


def test_the_example_design_and_matching_files_are_ok(folder):
    assert messages(folder) == []


@pytest.mark.parametrize(
    ("setting", "reported"),
    [
        ("INITIAL_SHOP_LEAD_KEY=", True),
        ('ADMIN_TOKEN=""', True),
        ("DB_PASSWORD=", True),
        ("INITIAL_SHOP_LEAD_KEY=dev-shop-lead-key", False),
        ("LOG_LEVEL=", False),  # not a key: empty may be fine
        ("KEYBOARD_LAYOUT=", False),  # KEY only as a word of its own
        ("ADMIN_TOKEN= # choose one", True),  # an inline comment: review of PR #17
        ("ADMIN_TOKEN=dev-token # change it", False),
        ("ADMIN_TOKEN='dev # token'", False),  # in quotes, # is part of the value
    ],
)
def test_a_key_the_service_needs_has_a_development_value(folder, setting, reported):
    """Found in the comparison on Claude (2026-12-11): the first shop lead key was empty,
    so nobody could call the API after ./run.sh, and every system test got 401."""
    name = setting.split("=")[0]
    edit(folder, "config.example", "PORT=8000", f"PORT=8000\n{setting}")
    edit(folder, "deploy/docker-compose.yml", "app-server:", "app-server:\n    environment:\n"
         f"      {name}: ${{{name}:-}}")  # fmt: skip
    found = [p for p in check(example_design(), folder) if p.kind == "setting_empty"]
    assert bool(found) is reported
    if found:
        assert found[0].element == name
        assert f"Give it a development value (e.g. dev-{name.lower().replace('_', '-')})" in (
            found[0].message
        )


@pytest.mark.parametrize(
    ("reference", "reported"),
    [
        ("${ADMIN_TOKEN:-dev-admin-token}", False),  # Compose uses the default while empty
        ("${ADMIN_TOKEN:-}", True),  # an empty default is still empty
        ("${ADMIN_TOKEN-dev-admin-token}", True),  # only while unset: KEY= is set, empty
        ("${ADMIN_TOKEN:?set ADMIN_TOKEN}", True),  # required, without a value of its own
    ],
)
def test_a_key_with_a_default_in_the_compose_file_isnt_empty(folder, reference, reported):
    """Review of PR #17: ${KEY:-value} (as DevOps wrote it in the study-rooms demo) was
    reported as an empty key, though the service gets the value."""
    edit(folder, "config.example", "PORT=8000", "PORT=8000\nADMIN_TOKEN=")
    edit(folder, "deploy/docker-compose.yml", "app-server:", "app-server:\n    environment:\n"
         f"      ADMIN_TOKEN: {reference}")  # fmt: skip
    found = [p for p in check(example_design(), folder) if p.kind == "setting_empty"]
    assert bool(found) is reported


def test_an_empty_key_the_compose_file_doesnt_use_is_left_alone(folder):
    edit(folder, "config.example", "PORT=8000", "PORT=8000\nUNUSED_API_KEY=")
    assert [p for p in check(example_design(), folder) if p.kind == "setting_empty"] == []


def test_an_optional_key_may_stay_empty(folder):
    """Found in the review of PR #17: a placeholder would switch on an outside service the
    program leaves off while its key is empty."""
    edit(folder, "config.example", "PORT=8000",
         "PORT=8000\n# Optional: empty switches the AI hints off.\nOPENAI_API_KEY=\n"
         "# The key the first admin signs in with.\nADMIN_KEY=")  # fmt: skip
    edit(folder, "deploy/docker-compose.yml", "app-server:", "app-server:\n    environment:\n"
         "      OPENAI_API_KEY: ${OPENAI_API_KEY:-}\n      ADMIN_KEY: ${ADMIN_KEY:-}")  # fmt: skip
    found = [p for p in check(example_design(), folder) if p.kind == "setting_empty"]
    assert [p.element for p in found] == ["ADMIN_KEY"]  # its comment doesn't say optional
    assert "# optional" in found[0].message


def test_a_missing_service_is_reported(folder):
    edit(folder, "deploy/docker-compose.yml", "app-server:", "other:")
    found = messages(folder)
    assert "Deployment node 'app server' has no compose service 'app-server'." in found
    assert "Service other isn't a deployment node of the design." in found


def test_a_second_node_needs_its_own_service(folder):
    design = example_design()
    design.deployment_nodes[0].runs = ["web", "library"]
    design.deployment_nodes.append(type(design.deployment_nodes[0])(name="db", runs=["storage"]))
    found = messages(folder, design)
    assert "Deployment node 'db' has no compose service 'db'." in found
    assert any("should run library, web" in m for m in found)


def test_missing_components_are_reported(folder):
    edit(folder, "deploy/docker-compose.yml", "web,library,storage", "web,library")
    assert any("should run library, storage, web" in m for m in messages(folder))


@pytest.mark.parametrize("name", ["deploy/Dockerfile", "config.example", "RUNNING.md", "run.sh"])
def test_a_missing_file_is_reported(folder, name):
    (folder / name).unlink()
    assert f"{name} is missing." in messages(folder)


def test_a_broken_compose_file_is_reported(folder):
    (folder / "deploy" / "docker-compose.yml").write_text("services: [broken\n")
    assert "deploy/docker-compose.yml can't be read." in messages(folder)


@pytest.mark.parametrize("port", ["8000:8000", "0.0.0.0:8000:8000", "8000"])
def test_a_port_open_to_the_network_is_reported(folder, port):
    edit(folder, "deploy/docker-compose.yml", "127.0.0.1:${PORT:-8000}:8000", port)
    assert any("must be published on 127.0.0.1" in m for m in messages(folder))


def test_every_setting_must_be_in_the_config_example(folder):
    (folder / "config.example").write_text("# nothing\n")
    assert "PORT isn't listed in config.example." in messages(folder)


def test_a_real_key_in_the_config_example_is_reported(folder):
    (folder / "config.example").write_text("PORT=8000\nAPI=sk-abcdefghijklmnop\n")
    assert any("real key" in m for m in messages(folder))


def test_no_smoke_test_is_reported(folder):
    edit(folder, "deploy/docker-compose.yml", '      se-env.smoke: "http:8000:/books"\n', "")
    assert any("nothing shows that it works" in m for m in messages(folder))


def test_a_command_line_program_needs_an_entrypoint(folder):
    edit(folder, "deploy/docker-compose.yml", "http:8000:/books", "run:--help")
    assert any("needs an ENTRYPOINT" in m for m in messages(folder))
    edit(folder, "deploy/Dockerfile", 'CMD ["python"', 'ENTRYPOINT ["python"')
    # Found in the 2026-12-10 run: RUNNING.md's "-w /work" then looked for /work/src/main.py.
    assert [m for m in messages(folder) if "ENTRYPOINT" in m] == [
        "ENTRYPOINT starts src/main.py relative to the working directory, so a user who runs "
        "it in another folder (-w, to reach their own files) gets 'not found'. Use the "
        "absolute path: /app/src/main.py."
    ]
    edit(folder, "deploy/Dockerfile", '"src/main.py"', '"/app/src/main.py"')
    assert not any("ENTRYPOINT" in m for m in messages(folder))


def test_the_entrypoint_check_reads_the_last_stage_and_a_shell_string(folder):
    """Review of PR #14: the WORKDIR of an earlier stage was used for the advice, and a
    `sh -c` string counted as one path ("/app/node src/main.js")."""
    from app.core.deploy_check import _relative_entrypoint

    dockerfile = (
        "FROM node:22 AS build\nWORKDIR /build\nRUN npm ci\n"
        "FROM node:22-slim\nCOPY --from=build /build /srv\n"
        'ENTRYPOINT ["sh", "-c", "node src/main.js \\"$@\\"", "--"]\n'
    )
    assert [p.message.rsplit(": ", 1)[1] for p in _relative_entrypoint(dockerfile)] == [
        "/src/main.js."
    ]


def test_a_web_server_may_start_relative_to_its_folder(folder):
    edit(folder, "deploy/Dockerfile", 'CMD ["python"', 'ENTRYPOINT ["python"')
    assert not any("ENTRYPOINT" in m for m in messages(folder))  # nobody runs it elsewhere


def with_code(folder):
    shutil.copytree(DEPLOY.parent / "library_code" / "src", folder / "src")


def test_program_code_in_the_deployment_is_refused(folder):
    """F8 (2026-12-10 run): DevOps wrote deploy/app.py, its own FastAPI app with /health
    around the code, and the deployment started that."""
    with_code(folder)
    (folder / "deploy" / "app.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n")
    (folder / "deploy" / "start.sh").write_text("#!/bin/sh\nexec python /app/src/main.py\n")
    found = [m for m in messages(folder) if "program code" in m]
    assert len(found) == 1 and found[0].startswith("deploy/app.py is program code")


def test_helper_scripts_in_the_deployment_are_not_program_code(folder):
    """Review of PR #14: slim images have no curl, so a health check is a small script, and
    gunicorn reads its settings from a .py file. Neither serves requests nor runs src/."""
    with_code(folder)
    (folder / "deploy" / "healthcheck.py").write_text(
        "import sys, urllib.request\n"
        "ok = urllib.request.urlopen('http://localhost:8000/health').status == 200\n"
        "sys.exit(0 if ok else 1)\n"
    )
    (folder / "deploy" / "gunicorn.conf.py").write_text("bind = '0.0.0.0:8000'\nworkers = 2\n")
    (folder / "deploy" / "healthcheck.mjs").write_text(
        "const r = await fetch('http://localhost:3000/health');\nprocess.exit(r.ok ? 0 : 1);\n"
    )
    (folder / "deploy" / "healthcheck.js").write_text(  # Node's http as a client
        "const http = require('http');\n"
        "http.get('http://localhost:3000/health', (r) =>\n"
        "  process.exit(r.statusCode === 200 ? 0 : 1));\n"
    )
    assert not any("program code" in m for m in messages(folder))
    (folder / "deploy" / "wrap.py").write_text("from src.main import app\n")  # runs the code
    (folder / "deploy" / "serve.js").write_text("const express = require('express');\n")
    found = sorted(m.split(" ")[0] for m in messages(folder) if "program code" in m)
    assert found == ["deploy/serve.js", "deploy/wrap.py"]


def test_a_file_server_for_a_program_in_the_browser_is_allowed(folder):
    """The small showcase (tic-tac-toe) runs in the browser alone: its src/ has no server,
    so DevOps' deploy/server.mjs serves the page."""
    with_code(folder)
    (folder / "deploy" / "server.mjs").write_text(
        "import http from 'node:http';\nhttp.createServer(serveFile).listen(8080);\n"
    )
    assert any("program code" in m for m in messages(folder))  # the library has its routes
    (folder / "src" / "main.py").unlink()  # the routes: now only the classes are left
    assert not any("program code" in m for m in messages(folder))


def test_settings_files_belong_in_the_root(folder):
    """Found in the 2026-12-09 run: "belongs in the project root" while the root's was there
    already. It says which copy goes (step 47)."""
    shutil.copy(folder / "config.example", folder / "deploy" / "config.example")
    assert (
        "deploy/config.example must be removed: the project root's config.example is the one "
        "that is used." in messages(folder)
    )
    (folder / "RUNNING.md").rename(folder / "deploy" / "RUNNING.md")
    assert (
        "deploy/RUNNING.md must be removed: the project root's RUNNING.md is the one that is "
        "used (write it there first)." in messages(folder)
    )


def test_what_the_sandbox_refuses_is_found_before_the_smoke_test(folder):
    """Found in the 2026-12-09 run: a `# syntax=` line passed the check and failed only in
    the smoke test. The sandbox's own rules, with its words (step 47)."""
    dockerfile = folder / "deploy" / "Dockerfile"
    dockerfile.write_text("# syntax=docker/dockerfile:1\n" + dockerfile.read_text())
    found = messages(folder)
    assert any("Dockerfile: a '# syntax=' line isn't allowed in the sandbox." in m for m in found)
    dockerfile.write_text(dockerfile.read_text().split("\n", 1)[1])
    edit(
        folder,
        "deploy/docker-compose.yml",
        "    build:",
        "    volumes:\n      - ./data:/app/data\n    build:",
    )
    assert (
        "Service app-server: a project folder can only be mounted read-only (add :ro). Use a named "
        "volume for data." in messages(folder)
    )
    edit(folder, "deploy/docker-compose.yml", "./data:/app/data", "./data:/app/data:ro")
    assert messages(folder) == []


@pytest.mark.parametrize(
    ("label", "kind"),
    [
        ("http:8000:/health", "http"),
        ("http:8000:/search?q=a", "http"),
        ("run:--help", "run"),
        ("http:99999:/", None),
        ("http:8000:health", None),
        ("run:", None),
        ("curl http://x", None),
    ],
)
def test_smoke_labels(label, kind):
    found = parse_smoke("web", label)
    assert (found.kind if found else None) == kind


def test_an_invalid_smoke_label_is_reported(folder):
    edit(folder, "deploy/docker-compose.yml", "http:8000:/books", "curl http://x")
    assert any("must be http:<port>" in m for m in messages(folder))


def test_labels_can_also_be_a_list(folder):
    edit(
        folder,
        "deploy/docker-compose.yml",
        '      se-env.components: "web,library,storage"\n      se-env.smoke: "http:8000:/books"\n',
        '      - "se-env.components=web,library,storage"\n'
        '      - "se-env.smoke=http:8000:/books"\n',
    )
    assert messages(folder) == []
    assert smoke_checks(folder)[0].port == 8000


@pytest.mark.parametrize(
    ("node", "name"),
    [("app server", "app-server"), ("Local Machine", "local-machine"), ("db_1", "db-1")],
)
def test_service_names(node, name):
    assert service_name(node) == name


def test_a_long_node_name_becomes_a_service_name_a_host_can_have():
    """Found in the end-to-end check of the new UI: a 77-character service name, and the
    smoke test couldn't reach it ("encoding with 'idna' codec failed")."""
    node = "Local machine (Python 3 / Flask app process with the SQLite file reading_list.db)"
    name = service_name(node)
    assert len(name) <= 63 and name.startswith("local-machine-python-3-flask-app-process")
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name)
    name.encode("idna")  # what failed: a label of a host name is at most 63 characters
    assert service_name(node) == name  # the same every time (check, DevOps, trace)
    other = node.replace("reading_list.db", "books.db")
    assert service_name(other) != name  # cut to the same words, still two services
    assert service_name("x" * 63) == "x" * 63  # names that fit stay as they are


@pytest.mark.parametrize(
    "setting",
    [
        "    privileged: true\n",
        "    network_mode: host\n",
        "    cap_add: [SYS_ADMIN]\n",
        "    volumes:\n      - /var/run/docker.sock:/var/run/docker.sock\n",
        "    volumes:\n      - ~/secrets:/s\n",
        "    volumes:\n      - ${HOME}:/h\n",
        "    volumes:\n      - ../../..:/up\n",
    ],
)
def test_settings_that_are_unsafe_outside_the_sandbox_are_reported(folder, setting):
    path = folder / "deploy" / "docker-compose.yml"
    path.write_text(path.read_text() + setting)
    found = [p for p in check(example_design(), folder) if p.kind == "unsafe"]
    assert found


def test_a_named_volume_is_fine(folder):
    path = folder / "deploy" / "docker-compose.yml"
    path.write_text(path.read_text() + "    volumes:\n      - data:/data\nvolumes:\n  data:\n")
    assert messages(folder) == []


def test_a_volume_without_data_in_the_design_is_reported(folder):
    """Karla's KS11, and the small project again: a data volume for a game that keeps
    nothing. Fine with a database (above); tmpfs is no data."""
    design = example_design()
    design.tech_stack.database = None
    path = folder / "deploy" / "docker-compose.yml"
    plain = path.read_text()
    path.write_text(plain + "    volumes:\n      - data:/data\nvolumes:\n  data:\n")
    found = [p for p in check(design, folder) if p.kind == "volume_without_data"]
    assert [p.message.split(",")[0] for p in found] == [
        "Service app-server mounts the volume data:/data"
    ]
    path.write_text(plain + "    volumes:\n      - type: tmpfs\n        target: /tmp/x\n")
    assert not [p for p in check(design, folder) if p.kind == "volume_without_data"]
    for kept in ("none (in memory)", "localStorage", ""):
        design.tech_stack.database = kept
        assert not deploy_check.keeps_data(design)
    design.tech_stack.database = "PostgreSQL"
    assert deploy_check.keeps_data(design)


def test_the_guide_names_only_classes_the_design_has(folder):
    """N8: the small project's RUNNING.md named GameRules, GameUI and AppBootstrap."""
    guide = folder / "RUNNING.md"
    guide.write_text(
        guide.read_text() + "\nThe `LoanService` lends books; `GameRules` and `GameUI` run in "
        "`TypeScript`. `DATABASE_URL` and `Dockerfile` are no classes.\n"
    )
    found = [p.message for p in check(example_design(), folder) if p.kind == "guide_unknown_name"]
    assert [m.split(", but")[0] for m in found] == ["RUNNING.md names GameRules, GameUI"]


def test_the_guide_may_name_the_tools_it_uses(folder):
    """Review of PR #13: tool names in code spans aren't classes of the design."""
    guide = folder / "RUNNING.md"
    guide.write_text(
        guide.read_text() + "\nOn Windows, use `PowerShell` with `DockerDesktop` running. The "
        "page uses `BrowserRouter`. `LoanRepository` keeps the loans.\n"
    )
    found = [p.message for p in check(example_design(), folder) if p.kind == "guide_unknown_name"]
    assert [m.split(", but")[0] for m in found] == ["RUNNING.md names LoanRepository"]


def test_images_must_not_get_the_settings_or_git(folder):
    (folder / ".dockerignore").write_text("__pycache__\n")
    assert ".dockerignore must exclude .env and .git." in messages(folder)
    (folder / ".dockerignore").write_text(".git\n.env\n")
    (folder / "deploy" / "Dockerfile.dockerignore").write_text("nothing\n")
    assert any("would replace" in m for m in messages(folder))


def test_a_port_given_in_long_form_must_name_this_machine(folder):
    edit(folder, "deploy/docker-compose.yml", '      - "127.0.0.1:${PORT:-8000}:8000"',
         "      - target: 8000\n        published: 8000")  # fmt: skip
    assert any("must be published on 127.0.0.1" in m for m in messages(folder))


@pytest.mark.parametrize(
    ("old", "new", "text"),
    [
        ("context: ..", "context: ../../..", "build context"),
        ("context: ..", "context: ${HOME}", "build context"),
        ("dockerfile: deploy/Dockerfile", "dockerfile: /etc/Dockerfile", "Dockerfile must be"),
        ("    labels:", "    image: postgres:16\n    labels:", "no image: key"),
    ],
)
def test_a_build_stays_in_the_project(folder, old, new, text):
    edit(folder, "deploy/docker-compose.yml", old, new)
    assert any(text in m for m in messages(folder))


def test_the_outside_port_must_not_move_the_program_inside(folder):
    edit(folder, "deploy/docker-compose.yml", 'PORT: "8000"', 'PORT: "${PORT:-8000}"')
    assert any("is the port on this machine" in m for m in messages(folder))


@pytest.mark.parametrize(
    "command",
    ["sleep infinity", "tail -f /dev/null", "python -c 'import time; time.sleep(3600)'"],
)
def test_a_service_that_only_waits_is_reported(folder, command):
    path = folder / "deploy" / "docker-compose.yml"
    path.write_text(path.read_text() + f"    command: {json.dumps(command)}\n")
    assert any("only waits" in m for m in messages(folder))
