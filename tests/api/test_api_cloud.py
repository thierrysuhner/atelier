"""Step 30 through the API: prepare the deployment for the cloud."""

from app.core.deploy_check import save_smoke
from app.core.workspace import Workspace
from tests.api.test_api_projects import create
from tests.test_devops import GOOD, with_deployment


def test_without_a_deployment_there_is_nothing_to_prepare(client):
    create(client)
    assert client.get("/api/projects/demo/cloud").json() is None
    refused = client.post("/api/projects/demo/cloud/prepare", json={"targets": ["render"]})
    assert refused.status_code == 409


def test_targets_are_prepared_and_checked(client, monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    save_smoke(with_deployment(), GOOD)
    state = client.get("/api/projects/library/cloud").json()
    assert [t["id"] for t in state["targets"] if t["fits"]] == ["images", "azure", "render"]
    assert client.post("/api/projects/library/cloud/lint").status_code == 409  # nothing yet
    wrong = client.post("/api/projects/library/cloud/prepare", json={"targets": ["heroku"]})
    assert wrong.json()["notices"][0]["kind"] == "error"
    done = client.post("/api/projects/library/cloud/prepare", json={"targets": ["render"]})
    assert done.json()["notices"][0]["kind"] == "success"
    state = client.get("/api/projects/library/cloud").json()
    assert [t["id"] for t in state["targets"] if t["prepared"]] == ["render"]
    assert state["problems"] == []
    assert (Workspace.open("library").root / "deploy/cloud/render/render.yaml").is_file()
