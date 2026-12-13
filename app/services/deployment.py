"""P6: the DevOps agent, the check against the design, and the smoke test (step 15)."""

from __future__ import annotations

import hashlib
import json
import shlex
from datetime import UTC, datetime
from typing import Any

from app.agents import devops
from app.core import change as plans
from app.core import cloud
from app.core.chat import ChatLog, Reply
from app.core.deploy_check import check, last_smoke, smoke_is_current
from app.core.jobs import Progress
from app.core.llm import LLMError, log_event
from app.core.phases import PHASES
from app.core.workspace import PROPOSALS_DIR, Workspace, write_atomically
from app.services import JobSpec, Notice
from app.tools import sandbox


def state(ws: Workspace) -> dict[str, Any] | None:
    design = ws.read_design()
    if design is None:
        return None
    current_state = ws.refresh_status()
    result: dict[str, Any] = {
        "has_deployment": bool(ws.files_of("deployment")),
        "can_write": False,
        "blocked": None,
    }
    if not result["has_deployment"]:
        # In P7 too: a version from before the deployment can be restored (found in the
        # 2026-12-11 night check: neither the DevOps agent nor a reason was offered).
        if PHASES.index(current_state.phase) >= PHASES.index("deployment"):
            # A running change writes it in its own step (review of PR #15).
            if refusal := plans.tab_refusal(ws, "deployment"):
                result["blocked"] = refusal
            elif current_state.artefacts["tests"] == "approved":
                result["can_write"] = True
            else:
                result["blocked"] = (
                    "The DevOps agent deploys approved work. Approve the tests first."
                )
        return result
    problems = check(design, ws.root)
    smoke = last_smoke(ws)
    current = smoke_is_current(ws, smoke) if smoke else False
    result.update(
        problems=[p.message for p in problems],
        smoke=(
            {
                "current": current,
                "ok": bool(smoke.get("ok")),
                "message": smoke.get("message"),
                "steps": smoke.get("steps", []),
                "log": smoke.get("log") or "",
            }
            if smoke
            else None
        ),
        can_fix=bool(problems) or bool(smoke and current and not smoke.get("ok")),
        fix_refusal=plans.tab_refusal(ws, "deployment"),
        run_it=(
            f"cd {shlex.quote(str(ws.root))}\n./run.sh"
            if smoke and current and smoke.get("ok")
            else None
        ),
    )
    return result


def write_job(ws: Workspace) -> JobSpec:
    return JobSpec(
        "Writing the deployment",
        devops.devops_job(ws, "The DevOps agent reads the design and writes the deployment."),
    )


def fix_job(ws: Workspace) -> JobSpec:
    """ "Fix it": the DevOps agent gets the check's differences and the failed smoke test."""
    design = ws.read_design()
    problems = check(design, ws.root) if design else []
    smoke = last_smoke(ws)
    lines = [f"- {p.message}" for p in problems]
    if smoke and not smoke.get("ok"):
        lines.append(f"The smoke test failed: {smoke.get('message')}")
        log = (smoke.get("log") or "")[-2000:]
        if log:
            lines.append(f"Its log:\n{log}")
    return JobSpec(
        "Fixing the deployment",
        devops.devops_job(
            ws,
            "The DevOps agent reads the logs and fixes the deployment.",
            developer_message="Fix the deployment.\n" + "\n".join(lines),
        ),
    )


# ---------------------------------------------------------------- the cloud (step 30)

LINT_FILE = "cloud-lint.json"


def _cloud_fingerprint(ws: Workspace) -> str:
    digest = hashlib.sha256()
    for path in ws.all_files():
        if path.startswith(("deploy/cloud/", ".github/")):
            digest.update(path.encode() + (ws.root / path).read_bytes())
    return digest.hexdigest()


def cloud_state(ws: Workspace) -> dict[str, Any] | None:
    """The targets (does each fit? is it prepared?), the check, and the last offline lint."""
    if not ws.files_of("deployment"):
        return None
    reasons = cloud.fit(ws.root)
    prepared = cloud.prepared(ws.root)
    lint = None
    try:
        saved = json.loads((ws.root / PROPOSALS_DIR / LINT_FILE).read_text(encoding="utf-8"))
        lint = {**saved, "current": saved.get("fingerprint") == _cloud_fingerprint(ws)}
    except (OSError, ValueError):
        pass
    return {
        "targets": [
            {
                "id": target,
                "title": cloud.TITLES[target],
                "fits": reasons[target] is None,
                "reason": reasons[target],
                "prepared": target in prepared,
                "files": sorted(cloud.files_for(ws.root, ws.name, target))
                if reasons[target] is None
                else [],
            }
            for target in cloud.TARGETS
        ],
        "problems": cloud.check(ws.root),
        "lint": lint,
        "settings": [
            {"key": k, "secret": cloud.is_secret(k)}
            for k in cloud.used_settings(cloud.services(ws.root), cloud.settings(ws.root))
        ],  # fmt: skip
    }


def prepare_cloud(ws: Workspace, targets: list[str]) -> list[Notice]:
    """Writes the files of these targets: directly while the deployment is a draft, as a
    proposal to review once it's approved (R5)."""
    unknown = [t for t in targets if t not in cloud.TARGETS]
    if unknown or not targets:
        return [Notice("error", f"Choose targets from: {', '.join(cloud.TARGETS)}.")]
    reasons = cloud.fit(ws.root)
    refused = [f"{cloud.TITLES[t]}: {reasons[t]}" for t in targets if reasons[t]]
    if refused:
        return [Notice("error", " ".join(refused))]
    files: dict[str, str] = {}
    for target in targets:
        files.update(cloud.files_for(ws.root, ws.name, target))
    names = ", ".join(cloud.TITLES[t] for t in targets)
    if ws.load_state().artefacts["deployment"] != "approved":
        ws.write_files(files, author="environment", message=f"Prepared for the cloud: {names}")
        return [Notice("success", f"Prepared: {names}. See deploy/cloud/.")]
    proposal = ws.start_proposal(f"Prepared for the cloud: {names}")
    for path, text in files.items():
        target = proposal.path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return [Notice("info", f"Proposed: {names}. Review it under Proposed changes and accept it.")]


def lint_job(ws: Workspace) -> JobSpec:
    """The offline lint (Bicep, actionlint) in Docker: no account, no AI."""
    chat = ChatLog(ws.root)

    async def run(progress: Progress) -> Reply:
        chat.append("system", "The cloud files are checked offline in Docker (Bicep, actionlint).")
        progress("Checking the cloud files offline in Docker …")
        try:
            result = sandbox.lint_cloud(ws.root)
        except sandbox.SandboxError as error:
            raise LLMError(str(error)) from error
        saved = {"tools": result, "fingerprint": _cloud_fingerprint(ws),
                 "time": datetime.now(UTC).isoformat(timespec="seconds")}  # fmt: skip
        path = ws.root / PROPOSALS_DIR / LINT_FILE
        path.parent.mkdir(exist_ok=True)
        write_atomically(path, json.dumps(saved, indent=1))
        failed = [tool for tool, found in result.items() if not found["ok"]]
        text = (
            "The cloud files pass the offline checks ("
            + ", ".join(result) + ")." if not failed else
            f"The offline check found problems in: {', '.join(failed)}. See the Deployment tab."
        ) if result else "There are no cloud files to check yet."  # fmt: skip
        reply = Reply("DevOps", text)
        chat.append("assistant", text, agent="DevOps", context={"tab": "deployment"})
        log_event(ws.root, "DevOps", f"Checked the cloud files offline: {failed or 'ok'}")
        return reply

    return JobSpec("Checking the cloud files", run)
