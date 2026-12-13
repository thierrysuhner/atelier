"""Step 46 through the API: *Clean up* shows what it would remove, and removes only what
the developer confirmed and the list still shows."""

import shutil

from app.core.workspace import Workspace
from app.services import gardener
from tests.api.conftest import wait


def made_with_a_leftover(client, monkeypatch) -> str:
    monkeypatch.setattr(gardener, "docker_items", lambda: [])
    client.post("/api/projects", json={"name": "garden", "description": "A library app."})
    ws = Workspace.open("garden")
    proposal = ws.start_proposal("Gone")
    shutil.rmtree(proposal.path)
    return proposal.id


def message(response) -> str:
    return response.json()["detail"]["message"]


def test_the_list_changes_nothing_and_removing_needs_a_confirmation(client, monkeypatch):
    gone = made_with_a_leftover(client, monkeypatch)
    listed = client.get("/api/projects/garden/cleanup").json()
    branch = f"branch:proposal/{gone}"
    assert branch in [item["id"] for item in listed["items"]]
    assert client.get("/api/projects/garden/cleanup").json() == listed  # a dry run

    refused = client.post("/api/projects/garden/cleanup", json={"items": [branch]})
    assert refused.status_code == 409 and "confirm" in message(refused)
    empty = client.post("/api/projects/garden/cleanup", json={"confirm": True, "items": []})
    assert empty.status_code == 400

    started = client.post("/api/projects/garden/cleanup",
                          json={"confirm": True, "items": [branch, "branch:main"]})  # fmt: skip
    assert started.status_code == 202
    job = wait(client, "garden")
    assert job and job["status"] == "done", job
    after = client.get("/api/projects/garden/cleanup").json()
    assert branch not in [item["id"] for item in after["items"]]
    assert client.get("/api/projects/garden").status_code == 200  # still opens
    assert "main" in Workspace.open("garden")._git("branch").stdout  # skipped: never listed
