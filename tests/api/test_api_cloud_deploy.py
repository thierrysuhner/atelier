"""Step 45 through the API: deploying needs a sign-in in your own terminal and a confirmed
click; without them nothing runs."""

from app.core import cloud_deploy as deploy
from app.core.workspace import Workspace
from app.services import deployment
from tests.test_cloud_deploy import Programs
from tests.test_devops import with_deployment


def prepared(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = with_deployment()
    deployment.prepare_cloud(ws, ["images", "azure"])
    return Workspace(ws.root)


def message(response) -> str:
    return response.json()["detail"]["message"]


def test_without_a_sign_in_the_card_says_what_to_do(client, monkeypatch):
    prepared(monkeypatch)
    monkeypatch.setattr(deploy, "installed", lambda target: target == "github")
    monkeypatch.setattr(deploy, "run", Programs({"gh auth status": deploy.Result(False, "")}))
    state = client.get("/api/projects/library/cloud/deploy").json()
    github, azure = state["targets"]["github"], state["targets"]["azure"]
    assert not github["ok"] and "`gh auth login`" in github["message"]
    assert not azure["ok"] and "brew install azd" in azure["message"]
    assert github["prepared"] and azure["prepared"] and "azd down --purge" in azure["cost"]
    assert state["repo"] == "library" and state["env"] == "library-cloud"


def test_deploying_and_removing_need_a_confirmation(client, monkeypatch):
    prepared(monkeypatch)
    programs = Programs()
    monkeypatch.setattr(deploy, "run", programs)
    refused = client.post("/api/projects/library/cloud/deploy", json={"target": "github"})
    assert refused.status_code == 409 and "costs money" in message(refused)
    early = client.post("/api/projects/library/cloud/deploy",
                        json={"target": "azure", "confirm": True})  # fmt: skip
    assert early.status_code == 409 and "Deploy to GitHub first" in message(early)
    bad = {"target": "github", "confirm": True, "location": "Mars; rm"}
    wrong = client.post("/api/projects/library/cloud/deploy", json=bad)
    assert wrong.status_code == 400
    deploy.save(Workspace.open("library").root, "github", status="deployed", images="ghcr.io/x/y")
    odd = {"target": "azure", "confirm": True, "environment": "cae-other; az group delete"}
    refused_id = client.post("/api/projects/library/cloud/deploy", json=odd)
    assert refused_id.status_code == 400 and "resource ID" in message(refused_id)
    deploy.save(Workspace.open("library").root, "github", status="removed")
    nothing = client.post("/api/projects/library/cloud/remove",
                          json={"target": "azure", "confirm": True})  # fmt: skip
    assert nothing.status_code == 409
    tests = client.post("/api/projects/library/cloud/system-tests")
    assert tests.status_code == 409 and "Deploy to Azure first" in message(tests)
    assert programs.calls == []  # nothing ran
