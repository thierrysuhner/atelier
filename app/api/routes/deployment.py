"""P6: the DevOps agent, the check against the design, and the smoke test (step 15)."""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from app.api.deps import ApiError, answer, project, refuse_while_busy, submit
from app.core import cloud_deploy
from app.services import artefacts as artefacts_service
from app.services import cloud_deploy as cloud_service
from app.services import deployment as service

router = APIRouter(tags=["P6 deployment"])


@router.get("/projects/{name}/deployment")
def state(name: str) -> dict[str, Any] | None:
    return service.state(project(name))


@router.post("/projects/{name}/deployment/write", status_code=202)
def write(name: str) -> dict[str, Any]:
    ws = project(name)
    current = service.state(ws)
    if not current or not current["can_write"]:
        raise ApiError(
            409, (current or {}).get("blocked") or "The deployment can't be written now."
        )
    return answer(job=submit(ws, service.write_job(ws)))


@router.post("/projects/{name}/deployment/smoke", status_code=202)
def smoke(name: str) -> dict[str, Any]:
    ws = project(name)
    if not ws.files_of("deployment"):
        raise ApiError(409, "There is no deployment to test yet.")
    return answer(job=submit(ws, artefacts_service.smoke_job(ws)))


@router.post("/projects/{name}/deployment/fix", status_code=202)
def fix(name: str) -> dict[str, Any]:
    """ "Fix it": the DevOps agent gets the differences and the failed smoke test."""
    ws = project(name)
    current = service.state(ws) or {}
    if not current.get("can_fix"):
        raise ApiError(409, "The deployment matches the design and its smoke test passes.")
    if current.get("fix_refusal"):
        raise ApiError(409, current["fix_refusal"])
    return answer(job=submit(ws, service.fix_job(ws)))


# ---------------------------------------------------------------- the cloud (step 30)


class Targets(BaseModel):
    targets: list[str]


@router.get("/projects/{name}/cloud")
def cloud_state(name: str) -> dict[str, Any] | None:
    """Cloud targets (Azure, Render, image workflow, GitHub Pages): prepared, not deployed."""
    return service.cloud_state(project(name))


@router.post("/projects/{name}/cloud/prepare")
def prepare(name: str, body: Targets) -> dict[str, Any]:
    ws = project(name)
    refuse_while_busy(ws)
    if not ws.files_of("deployment"):
        raise ApiError(409, "Write the deployment first: the cloud files come from it.")
    return answer(service.prepare_cloud(ws, body.targets))


@router.post("/projects/{name}/cloud/lint", status_code=202)
def lint(name: str) -> dict[str, Any]:
    ws = project(name)
    if not (service.cloud_state(ws) or {}).get("targets") or not any(
        t["prepared"] for t in service.cloud_state(ws)["targets"]
    ):
        raise ApiError(409, "Prepare a cloud target first.")
    return answer(job=submit(ws, service.lint_job(ws)))


# ---------------------------------------------------------------- deploying it (step 45)


class Deploy(BaseModel):
    target: str
    confirm: bool = False  # the developer saw what it costs and how to remove it
    public: bool = True  # GitHub: a public repository (free; its images can be pulled)
    location: str = cloud_deploy.DEFAULT_LOCATION
    subscription: str | None = None
    environment: str | None = None  # Azure: an existing Container Apps environment's ID


class Remove(BaseModel):
    target: str
    confirm: bool = False


@router.get("/projects/{name}/cloud/deploy")
def deploy_state(name: str) -> dict[str, Any]:
    """Per target: signed in (or what to do in your own terminal), what it costs, what is
    deployed now."""
    return cloud_service.status(project(name))


@router.post("/projects/{name}/cloud/deploy", status_code=202)
def deploy(name: str, body: Deploy) -> dict[str, Any]:
    ws = project(name)
    refuse_while_busy(ws)
    refused = cloud_service.refusal(ws, body.target, body.confirm)
    if refused:
        raise ApiError(409, refused)
    if not re.fullmatch(r"[a-z0-9]{3,40}", body.location):
        raise ApiError(400, "Give an Azure region like switzerlandnorth.")
    if body.subscription and not re.fullmatch(r"[0-9a-fA-F-]{36}", body.subscription):
        raise ApiError(400, "A subscription ID looks like 00000000-0000-0000-0000-000000000000.")
    existing = (body.environment or "").strip() or None
    if existing and not cloud_deploy.ENVIRONMENT_ID.fullmatch(existing):
        raise ApiError(
            400,
            "An environment's resource ID looks like /subscriptions/…/resourceGroups/…"
            "/providers/Microsoft.App/managedEnvironments/<name>.",
        )
    job = (
        cloud_service.github_job(ws, body.public)
        if body.target == "github"
        else cloud_service.azure_job(ws, body.location, body.subscription, existing=existing)
    )
    return answer(job=submit(ws, job))


@router.post("/projects/{name}/cloud/remove", status_code=202)
def remove(name: str, body: Remove) -> dict[str, Any]:
    ws = project(name)
    refuse_while_busy(ws)
    if body.target not in cloud_deploy.TARGETS:
        raise ApiError(400, f"Choose a target from: {', '.join(cloud_deploy.TARGETS)}.")
    if not body.confirm:
        raise ApiError(409, "Removing deletes the deployment and its data: confirm it.")
    if (cloud_deploy.load(ws.root).get(body.target) or {}).get("status") in (None, "removed"):
        raise ApiError(409, "Nothing is deployed there.")
    return answer(job=submit(ws, cloud_service.remove_job(ws, body.target)))


@router.post("/projects/{name}/cloud/system-tests", status_code=202)
def cloud_system_tests(name: str) -> dict[str, Any]:
    ws = project(name)
    refuse_while_busy(ws)
    azure = cloud_deploy.load(ws.root).get("azure") or {}
    if azure.get("status") != "deployed" or not azure.get("urls"):
        raise ApiError(409, "Deploy to Azure first: the system tests need its address.")
    return answer(job=submit(ws, cloud_service.system_tests_job(ws)))
