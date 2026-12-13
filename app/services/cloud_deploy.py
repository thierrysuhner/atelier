"""Step 45: deploying to the cloud from the environment (see app/core/cloud_deploy.py).

Each action is a job, like a test run: the programs (`gh`, `git`, `azd`) run with the
developer's own sign-in, and their output goes to the job's progress and the saved state.
"""

from __future__ import annotations

import json
import time
from typing import Any

from app.core import cloud
from app.core import cloud_deploy as deploy
from app.core.chat import ChatLog, Reply
from app.core.jobs import Progress
from app.core.llm import LLMError, log_event
from app.core.workspace import Workspace
from app.services import JobSpec
from app.tools import sandbox

AGENT = "DevOps"  # shown as the DevOps agent's work, though no model is involved
WAIT_FOR_RUN = 120  # seconds until the workflow's run for the push shows up


def status(ws: Workspace, runner=None) -> dict[str, Any]:
    """Per target: installed and signed in (or what to do), prepared, what it costs, and what
    is deployed now."""
    runner = runner or deploy.run
    prepared = set(cloud.prepared(ws.root)) if ws.files_of("deployment") else set()
    saved = deploy.load(ws.root)
    needs = {"github": "images", "azure": "azure"}
    targets = {}
    for target in deploy.TARGETS:
        targets[target] = {
            **deploy.signed_in(target, runner),
            "prepared": needs[target] in prepared,
            "cost": deploy.COSTS[target],
            "deployed": saved.get(target),
        }
    azure = deploy.azure_folder(ws.root)
    return {
        "targets": targets,
        "repo": deploy.repo_name(ws.name),
        "env": deploy.env_name(ws.name),
        "location": deploy.DEFAULT_LOCATION,
        "azure_folder": str(azure),
        "secrets": [
            k
            for k in cloud.used_settings(cloud.services(ws.root), cloud.settings(ws.root))
            if cloud.is_secret(k)
        ]
        if ws.files_of("deployment")
        else [],
    }


def refusal(ws: Workspace, target: str, confirmed: bool) -> str | None:
    """Why it can't be deployed now (None: it can)."""
    if target not in deploy.TARGETS:
        return f"Choose a target from: {', '.join(deploy.TARGETS)}."
    if not confirmed:
        return f"Deploying costs money: {deploy.COSTS[target]} Confirm it to go on."
    if not ws.files_of("deployment"):
        return "Write the deployment first."
    prepared = cloud.prepared(ws.root)
    if target == "github" and "images" not in prepared:
        return "Prepare *Container images* first (Prepare for the cloud)."
    if target == "azure" and "azure" not in prepared:
        return "Prepare *Azure Container Apps* first (Prepare for the cloud)."
    problems = cloud.check(ws.root)
    if problems:
        return "The cloud files don't match the deployment: " + "; ".join(problems[:3])
    if target == "azure" and not (deploy.load(ws.root).get("github") or {}).get("images"):
        return "Deploy to GitHub first: Azure runs the images its workflow builds."
    return None


def _step(command: deploy.Command, progress: Progress, log: list[str], runner) -> deploy.Result:
    progress(f"{command.label} …")
    result = runner(command)
    log.append(f"$ {' '.join(command.argv)}\n{result.output.strip()}")
    return result


def _fail(ws: Workspace, target: str, what: str, log: list[str]) -> LLMError:
    deploy.save(ws.root, target, status="failed", log="\n\n".join(log)[-deploy.MAX_LOG :])
    log_event(ws.root, AGENT, f"Cloud deployment ({target}) failed", what)
    return LLMError(what)


def _say(ws: Workspace, text: str) -> Reply:
    ChatLog(ws.root).append("assistant", text, agent=AGENT, context={"tab": "deployment"})
    return Reply(AGENT, text)


# ---------------------------------------------------------------- GitHub


def github_job(ws: Workspace, public: bool, runner=None, sleep=time.sleep) -> JobSpec:
    async def run(progress: Progress) -> Reply:
        nonlocal runner
        runner = runner or deploy.run
        log: list[str] = []
        signed = deploy.signed_in("github", runner)
        if not signed["ok"]:
            raise LLMError(signed["message"])
        owner, repo = signed["account"], deploy.repo_name(ws.name)
        if not owner:
            raise LLMError("The GitHub account couldn't be read from `gh auth status`.")
        deploy.save(ws.root, "github", status="deploying", repo=f"{owner}/{repo}")
        exists = runner(
            deploy.Command("Is the repository there?", ["gh", "repo", "view", f"{owner}/{repo}"])
        )
        create, push = deploy.github_commands(ws.root, owner, repo, public)
        if not exists.ok and not _step(create, progress, log, runner).ok:
            raise _fail(ws, "github", "The repository couldn't be created (see the log).", log)
        sha = ws.head()
        if not _step(push, progress, log, runner).ok:
            raise _fail(ws, "github", "The project couldn't be pushed (see the log).", log)
        found = None
        waited = 0
        while found is None and waited <= WAIT_FOR_RUN:
            listed = _step(deploy.workflow_runs(owner, repo), progress, log, runner)
            found = deploy.run_for(listed.output, sha) if listed.ok else None
            if found is None:
                sleep(10)
                waited += 10
        if found is None:
            raise _fail(ws, "github", "The image workflow didn't start for the push.", log)
        watched = _step(deploy.watch_run(owner, repo, found["databaseId"]), progress, log, runner)
        if not watched.ok:
            raise _fail(ws, "github", f"The images weren't built: {found.get('url')}", log)
        prefix = deploy.image_prefix(owner, repo)
        deploy.save(
            ws.root,
            "github",
            status="deployed",
            repo=f"{owner}/{repo}",
            url=f"https://github.com/{owner}/{repo}",
            images=prefix,
            sha=sha,
            run=found.get("url"),
            public=public,
            log="\n\n".join(log)[-deploy.MAX_LOG :],
        )
        log_event(ws.root, AGENT, f"Pushed to GitHub and built the images: {prefix}")
        visibility = (
            ""
            if public
            else (
                " The repository is private, so its images are too: for Azure, set "
                "`azd env set REGISTRY_USERNAME …` and `REGISTRY_PASSWORD …` (a token with "
                "read:packages) yourself in the Azure folder, or make the packages public."
            )
        )
        return _say(
            ws,
            f"Pushed to https://github.com/{owner}/{repo}; the workflow built the "
            f"images ({prefix}/<service>).{visibility}",
        )

    return JobSpec("Deploying to GitHub", run)


# ---------------------------------------------------------------- Azure


def _values(folder, env, progress, log, runner) -> dict[str, str]:
    """azd's environment values. Only their names go into the log: some are the app's
    secrets, set by the developer."""
    command = deploy.env_values(folder, env)
    progress(f"{command.label} …")
    result = runner(command)
    try:
        values = json.loads(result.output) if result.ok else {}
    except ValueError:
        values = {}
    log.append(f"$ {' '.join(command.argv)}\n(values of: {', '.join(sorted(values)) or 'none'})")
    return values


def azure_job(
    ws: Workspace,
    location: str,
    subscription: str | None,
    runner=None,
    existing: str | None = None,
) -> JobSpec:
    async def run(progress: Progress) -> Reply:
        nonlocal runner
        runner = runner or deploy.run
        log: list[str] = []
        signed = deploy.signed_in("azure", runner)
        if not signed["ok"]:
            raise LLMError(signed["message"])
        prefix = deploy.load(ws.root)["github"]["images"]
        env = deploy.env_name(ws.name)
        folder = deploy.copy_azure_files(ws.root)
        deploy.save(ws.root, "azure", status="deploying", env=env, location=location,
                    existing=existing)  # fmt: skip
        new, *settings, up = deploy.azure_commands(
            folder, env, location, subscription, prefix, existing
        )
        if not (folder / ".azure" / env).is_dir() and not _step(new, progress, log, runner).ok:
            raise _fail(ws, "azure", "The azd environment couldn't be created (see the log).", log)
        for setting in settings:
            if not _step(setting, progress, log, runner).ok:
                raise _fail(ws, "azure", f"{setting.label}: that failed (see the log).", log)
        values = _values(folder, env, progress, log, runner)
        if not values.get(deploy.SUBSCRIPTION):
            # Not given and not set before: azd's default, or the developer says which.
            found = deploy.subscription_in(_step(deploy.default_subscription(), progress, log,
                                                 runner).output)  # fmt: skip
            if found is None:
                raise _fail(ws, "azure", deploy.NO_SUBSCRIPTION, log)
            use = deploy.Command(
                "Set the subscription",
                ["azd", "env", "set", deploy.SUBSCRIPTION, found, "-e", env],
                cwd=folder,
            )
            if not _step(use, progress, log, runner).ok:
                raise _fail(ws, "azure", f"{use.label}: that failed (see the log).", log)
        missing = deploy.missing_secrets(ws.root, values)
        if missing:
            commands = "\n".join(f"azd env set {k} <value> -e {env}" for k in missing)
            deploy.save(ws.root, "azure", status="waiting", missing=missing)
            raise LLMError(
                "Set the app's secret settings yourself first (the environment never types "
                f"them), in your terminal in {folder}:\n{commands}\nThen deploy again."
            )
        result = _step(up, progress, log, runner)
        if not result.ok and deploy.ONE_ENVIRONMENT in result.output:
            raise _fail(
                ws,
                "azure",
                "Your subscription allows only one Container Apps environment, and it has one "
                "already. Nothing was created. Deploy into that one: put its resource ID under "
                "*Existing environment* and choose its region (the app gets a resource group "
                "of its own, and nothing else is added to it). Or remove it, or choose another "
                "subscription.",
                log,
            )
        if not result.ok:
            raise _fail(
                ws,
                "azure",
                "`azd up` failed (see the log). Nothing is left half "
                "running unless the log says so; Remove cleans up.",
                log,
            )
        addresses = deploy.urls(_values(folder, env, progress, log, runner))
        deploy.save(
            ws.root,
            "azure",
            status="deployed",
            urls=addresses,
            missing=[],
            log="\n\n".join(log)[-deploy.MAX_LOG :],
        )
        log_event(
            ws.root,
            AGENT,
            "Deployed to Azure Container Apps",
            ", ".join(f"{s}: {u}" for s, u in addresses.items()),
        )
        listed = "\n".join(f"- {s}: {u}" for s, u in addresses.items()) or "(no web service)"
        return _say(
            ws,
            f"Deployed to Azure Container Apps ({env}, {location}):\n{listed}\n"
            "It costs money while it runs: *Remove* runs `azd down --purge`.",
        )

    return JobSpec("Deploying to Azure", run)


# ---------------------------------------------------------------- removing it


def remove_job(ws: Workspace, target: str, runner=None) -> JobSpec:
    async def run(progress: Progress) -> Reply:
        nonlocal runner
        runner = runner or deploy.run
        log: list[str] = []
        saved = deploy.load(ws.root).get(target) or {}
        if target == "azure":
            command = deploy.azure_remove(
                deploy.azure_folder(ws.root), saved.get("env") or deploy.env_name(ws.name)
            )
        else:
            owner, _, repo = (saved.get("repo") or "/").partition("/")
            command = deploy.github_remove(owner, repo)
        deploy.save(ws.root, target, status="removing")
        if not _step(command, progress, log, runner).ok:
            hint = (
                (
                    " GitHub needs the right to delete: run `gh auth refresh -s delete_repo` "
                    "in your terminal, then Remove again."
                )
                if target == "github"
                else ""
            )
            raise _fail(ws, target, f"It couldn't be removed (see the log).{hint}", log)
        deploy.save(
            ws.root, target, status="removed", urls={}, log="\n\n".join(log)[-deploy.MAX_LOG :]
        )
        log_event(ws.root, AGENT, f"Removed the cloud deployment ({target})")
        extra = (
            (" Its images stay under Packages in your GitHub account until you delete them there.")
            if target == "github"
            else " Nothing is billed any more."
        )
        return _say(ws, f"Removed ({target}).{extra}")

    return JobSpec(f"Removing ({target})", run)


# ---------------------------------------------------------------- system tests against it


def system_tests_job(ws: Workspace) -> JobSpec:
    async def run(progress: Progress) -> Reply:
        urls = (deploy.load(ws.root).get("azure") or {}).get("urls") or {}
        progress("Running the system tests against the cloud deployment …")
        try:
            result = sandbox.run_system_tests_remote(ws.root, urls)
        except sandbox.SandboxError as error:
            raise LLMError(str(error)) from error
        summary = {k: result.get(k) for k in ("passed", "failed", "errors", "skipped", "ok")}
        deploy.save(ws.root, "azure", system_tests={**summary, "against": result["against"]})
        log_event(
            ws.root,
            "Test Engineer",
            "System tests against the cloud deployment",
            f"{result['against']}: {summary['passed']} passed, {summary['failed']} failed",
        )
        return _say(
            ws,
            f"System tests against {result['against']}: {summary['passed']} "
            f"passed, {summary['failed']} failed, {summary['errors']} errors.",
        )

    return JobSpec("System tests against the cloud", run)
