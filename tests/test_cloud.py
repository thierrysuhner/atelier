"""Step 30: the deployment, prepared for the cloud (Azure, Render, image workflow, Pages)."""

import json

import pytest
import yaml

from app.core import cloud
from app.core.deploy_check import save_smoke, smoke_is_current
from app.core.phases import PhaseController
from app.core.workspace import Workspace
from app.services import deployment as service
from app.tools import sandbox
from tests.test_devops import GOOD, with_deployment
from tests.test_sandbox import needs_docker

# A deployment with more to translate: a database image, a secret, a composite address,
# a shared volume, and a worker.
BIGGER = """\
services:
  web:
    build:
      context: ..
      dockerfile: deploy/Dockerfile
    labels:
      se-env.components: "web"
      se-env.smoke: "http:8000:/"
    environment:
      DATABASE_URL: postgres://shop:${DB_PASSWORD}@db:5432/shop
      API_TOKEN: ${API_TOKEN}
      SHOP_NAME: ${SHOP_NAME:-Corner shop}
    ports:
      - "127.0.0.1:${PORT:-8000}:8000"
    volumes:
      - uploads:/app/uploads
  worker:
    build:
      context: ..
      dockerfile: deploy/Dockerfile
    command: ["python", "worker.py"]
    environment:
      DATABASE_URL: postgres://shop:${DB_PASSWORD}@db:5432/shop
    volumes:
      - uploads:/app/uploads
  db:
    image: postgres:16
    environment:
      POSTGRES_PASSWORD: ${DB_PASSWORD}
    expose:
      - "5432"
    volumes:
      - data:/var/lib/postgresql/data
volumes:
  uploads:
  data:
"""
BIGGER_CONFIG = "PORT=8000\nSHOP_NAME=Corner shop\nDB_PASSWORD=change-me\nAPI_TOKEN=change-me\n"


@pytest.fixture
def deployed(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = with_deployment()
    save_smoke(ws, GOOD)
    return Workspace(ws.root)


@pytest.fixture
def bigger(tmp_path):
    (tmp_path / "deploy").mkdir()
    (tmp_path / "deploy" / "docker-compose.yml").write_text(BIGGER)
    (tmp_path / "config.example").write_text(BIGGER_CONFIG)
    return tmp_path


def write(folder, files):
    for path, text in files.items():
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)


# ---------------------------------------------------------------- reading


def test_the_compose_file_is_read_as_a_cloud_host_needs_it(bigger):
    web, worker, db = cloud.services(bigger)
    assert (web.build, web.web, web.ports) == ((".", "deploy/Dockerfile"), 8000, [8000])
    assert web.volumes == [("uploads", "/app/uploads")]
    assert worker.command == ["python", "worker.py"] and worker.web is None
    assert db.image == "postgres:16" and db.database and db.ports == [5432] and not db.web
    used = cloud.used_settings(cloud.services(bigger), cloud.settings(bigger))
    assert used == ["DB_PASSWORD", "API_TOKEN", "SHOP_NAME"]  # PORT: only the host's port
    assert [k for k in used if cloud.is_secret(k)] == ["DB_PASSWORD", "API_TOKEN"]


def test_github_pages_only_fits_static_pages(bigger, tmp_path):
    assert "runs a server program" in cloud.fit(bigger)["pages"]
    assert cloud.fit(bigger)["azure"] is None
    site = tmp_path / "site"
    (site / "src").mkdir(parents=True)
    (site / "src" / "index.html").write_text("<h1>Hi</h1>")
    (site / "src" / "app.js").write_text("console.log(1)")
    assert cloud.is_static(site) and cloud.fit(site)["pages"] is None
    assert "no compose file" in cloud.fit(site)["azure"]


# ---------------------------------------------------------------- the files


def test_azure_has_an_app_per_service_and_secrets_only_as_parameters(bigger):
    files = cloud.files_for(bigger, "shop", "azure")
    resources = files["deploy/cloud/azure/infra/resources.bicep"]
    for name in ("web", "worker", "db"):
        assert f"// compose service {name}\n" in resources
    assert "ingress: { external: true, targetPort: 8000" in resources
    assert "exposedPort: 5432, transport: 'tcp'" in resources  # the database, over TCP
    assert "Microsoft.Network/virtualNetworks" in resources  # which needs a VNet
    assert "@secure()\nparam dbPassword string\n" in resources
    assert "change-me" not in json.dumps(files)  # the example secret never lands in a file
    assert "secretRef: 'api-token'" in resources
    assert "value: 'postgres://shop:${dbPassword}@db:5432/shop'" in resources
    assert "param shopName string = 'Corner shop'" in resources
    assert "storageType: 'AzureFile'" in resources and "share_uploads" in resources
    assert "command: ['python', 'worker.py']" in resources
    parameters = json.loads(files["deploy/cloud/azure/infra/main.parameters.json"])["parameters"]
    assert parameters["apiToken"] == {"value": "${API_TOKEN}"}
    assert parameters["shopName"] == {"value": "${SHOP_NAME=Corner shop}"}
    guide = files["deploy/cloud/azure/DEPLOY.md"]
    assert "azd up" in guide and "azd env set API_TOKEN <value>" in guide and "costs" in guide
    assert ".github/workflows/container-images.yml" in files  # Azure takes the images from GHCR


def test_render_and_the_image_workflow(bigger):
    blueprint = yaml.safe_load(cloud.render_blueprint(bigger))
    services = {s["name"]: s for s in blueprint["services"]}
    assert services["web"]["type"] == "web" and services["worker"]["type"] == "worker"
    assert services["db"]["runtime"] == "image"
    assert services["db"]["image"]["url"] == "docker.io/library/postgres:16"
    env = {e["key"]: e for e in services["web"]["envVars"]}
    assert env["API_TOKEN"] == {"key": "API_TOKEN", "sync": False}
    assert env["DATABASE_URL"] == {"key": "DATABASE_URL", "sync": False}  # holds a secret
    assert env["SHOP_NAME"]["value"] == "Corner shop"
    assert "web, worker share the volume uploads" in cloud.render_blueprint(bigger)
    workflow = yaml.safe_load(cloud.images_workflow(bigger))
    matrix = workflow["jobs"]["build"]["strategy"]["matrix"]["include"]
    assert [m["service"] for m in matrix] == ["web", "worker"]  # db is an image already


# ---------------------------------------------------------------- the check


def test_the_check_finds_a_missing_service_and_a_secret_value(bigger):
    for target in ("azure", "render"):
        write(bigger, cloud.files_for(bigger, "shop", target))
    assert cloud.check(bigger) == []
    resources = bigger / "deploy/cloud/azure/infra/resources.bicep"
    text = resources.read_text()
    start = text.index("// compose service worker")
    end = text.index("// compose service db")
    resources.write_text(text[:start] + text[end:])
    blueprint = bigger / "deploy/cloud/render/render.yaml"
    blueprint.write_text(blueprint.read_text().replace(
        "- key: API_TOKEN\n    sync: false", "- key: API_TOKEN\n    value: abc123"))  # fmt: skip
    main = bigger / "deploy/cloud/azure/infra/main.bicep"
    main.write_text(
        main.read_text().replace("param apiToken string", "param apiToken string = 'x'")
    )
    problems = cloud.check(bigger)
    assert any("no container app for the service worker" in p for p in problems)
    assert any("render.yaml: the secret API_TOKEN has a value" in p for p in problems)
    assert any("main.bicep: the secret apiToken has a value" in p for p in problems)


def test_a_service_added_later_makes_the_cloud_files_stale(bigger):
    write(bigger, cloud.files_for(bigger, "shop", "render"))
    compose = bigger / "deploy/docker-compose.yml"
    compose.write_text(compose.read_text().replace("volumes:\n  uploads:", (
        "  mailer:\n    image: mailhog/mailhog\nvolumes:\n  uploads:")))  # fmt: skip
    assert "deploy/cloud/render/render.yaml has no service mailer." in cloud.check(bigger)


# ---------------------------------------------------------------- in the project


def test_preparing_is_a_proposal_once_approved_and_keeps_the_smoke_test(deployed):
    PhaseController(deployed).approve("deployment")
    ws = Workspace(deployed.root)
    state = service.cloud_state(ws)
    assert {t["id"]: t["fits"] for t in state["targets"]} == {
        "images": True, "azure": True, "render": True, "pages": False
    }  # fmt: skip
    notices = service.prepare_cloud(ws, ["pages"])
    assert notices[0].kind == "error" and "GitHub Pages serves only static files" in notices[0].text
    notices = service.prepare_cloud(ws, ["azure", "render"])
    assert "Proposed" in notices[0].text
    (proposal,) = ws.list_proposals()
    assert "deploy/cloud/azure/infra/resources.bicep" in ws.proposal_files(proposal.id)
    assert ".github/workflows/container-images.yml" in ws.proposal_files(proposal.id)
    ws.accept_proposal(proposal.id)
    fresh = Workspace(ws.root)
    assert smoke_is_current(fresh)  # the cloud files don't change what the smoke test ran
    assert cloud.prepared(fresh.root) == ["images", "azure", "render"]
    assert service.cloud_state(fresh)["problems"] == []
    assert PhaseController(fresh).can_approve("deployment") == (True, "")


def test_stale_cloud_files_block_the_approval(deployed):
    service.prepare_cloud(deployed, ["render"])  # a draft: written directly
    ws = Workspace(deployed.root)
    blueprint = ws.root / "deploy/cloud/render/render.yaml"
    blueprint.write_text(blueprint.read_text().replace("name: app-server", "name: app"))
    ok, reason = PhaseController(Workspace(ws.root)).can_approve("deployment")
    assert not ok and "differs from the design" in reason


# ---------------------------------------------------------------- with Docker


@needs_docker
def test_the_example_s_cloud_files_pass_the_offline_lint(deployed):
    service.prepare_cloud(deployed, ["azure", "render"])
    result = sandbox.lint_cloud(deployed.root)
    assert result["bicep"]["ok"], result["bicep"]["log"]
    assert "Warning" not in result["bicep"]["log"]
    assert result["actionlint"]["ok"], result["actionlint"]["log"]


@needs_docker
def test_the_bigger_deployment_s_bicep_compiles_too(deployed):
    """A database over TCP in a VNet, secrets, a composite address, shared Azure Files."""
    deployed.write_files({"deploy/docker-compose.yml": BIGGER, "config.example": BIGGER_CONFIG},
                         author="environment", message="Bigger")  # fmt: skip
    ws = Workspace(deployed.root)
    write(ws.root, cloud.files_for(ws.root, "shop", "azure"))
    result = sandbox.lint_cloud(ws.root)
    assert result["bicep"]["ok"], result["bicep"]["log"]
    assert "Warning" not in result["bicep"]["log"], result["bicep"]["log"]


def test_a_command_line_program_fits_only_a_container_image(tmp_path):
    """Found in the 2026-12-11 night check: a Go command-line program "fit" Azure and
    Render, where it would be started again and again."""
    deploy = tmp_path / "deploy"
    deploy.mkdir()
    (deploy / "docker-compose.yml").write_text(
        "services:\n  cli:\n    build:\n      context: ..\n      dockerfile: deploy/Dockerfile\n"
        '    labels:\n      se-env.smoke: "run:--help"\n'
    )
    reasons = cloud.fit(tmp_path)
    assert reasons["images"] is None
    assert "command-line program" in reasons["azure"] and "Render" in reasons["render"]
    assert reasons["pages"].endswith("this is a command-line program.")
