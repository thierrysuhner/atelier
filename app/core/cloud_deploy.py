"""Step 45: deploying to the cloud from the environment, with the developer's own accounts.

Two targets, in this order, because Azure runs the images GitHub builds:

1. **GitHub** (`gh`): a repository for the project, the project's history pushed to it, and
   the workflow *Container images* (step 30) building every service's image to
   `ghcr.io/<owner>/<repo>/<service>`.
2. **Azure Container Apps** (`azd`): `azd up` in a working folder outside the project's
   history (`.proposals/cloud-azure`, a copy of `deploy/cloud/azure` with azd's own `.azure`
   environment), with the images from 1. Its outputs `url_<service>` are the addresses.

The developer signs in in their own terminal (`gh auth login`, `azd auth login`). This
module never asks for, stores or types a credential: it runs the two programs, which use
their own sign-in, with our API key taken out of their environment (R10). A secret setting
of the app (a database password) is set by the developer with `azd env set` in that folder;
we only check that it is there. Every deployment and every removal is an explicit click
that names what it costs and how to remove it.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from app import config
from app.core import cloud
from app.core.masking import mask_text
from app.core.workspace import PROPOSALS_DIR

Target = Literal["github", "azure"]
TARGETS: tuple[Target, ...] = ("github", "azure")
STATE_FILE = "cloud-deploy.json"
AZURE_FOLDER = "cloud-azure"  # in .proposals: never committed, never pushed
WORKFLOW = "container-images.yml"
MAX_LOG = 6000
DEFAULT_LOCATION = "switzerlandnorth"

COSTS = {
    "github": (
        "Free for a public repository (GitHub Actions minutes and the package storage of "
        "public packages cost nothing); a private one uses your account's included Actions "
        "minutes and storage. Remove it with `gh repo delete <owner>/<repo>` (needs "
        "`gh auth refresh -s delete_repo`), and its packages under Packages in GitHub."
    ),
    "azure": (
        "Azure Container Apps bill per vCPU-second and GiB-second after a monthly free grant; "
        "one replica of 0.5 vCPU / 1 GiB per service is a few francs to a few tens of francs "
        "a month while it runs, plus a little for Log Analytics and storage. Remove "
        "everything with `azd down --purge` (the button Remove does that): then nothing is "
        "billed any more."
    ),
}
SIGN_IN = {
    "github": "gh auth login",
    "azure": "azd auth login",
}
INSTALL = {
    "github": "GitHub CLI: brew install gh (https://cli.github.com)",
    "azure": "Azure Developer CLI: brew install azd (https://aka.ms/azd)",
}
PROGRAM = {"github": "gh", "azure": "azd"}


class DeployError(RuntimeError):
    """A step failed; the message says which and what to do (R8)."""


@dataclass
class Command:
    """One program call: what it does in words, the arguments, where it runs."""

    label: str
    argv: list[str]
    cwd: Path | None = None
    timeout: float = 120


@dataclass
class Result:
    ok: bool
    output: str
    code: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------- running a program


def _environment() -> dict[str, str]:
    """The programs' environment: ours without the model's API key (R10) and without
    anything that would make them prompt."""
    env = {k: v for k, v in os.environ.items() if k != config.API_KEY_VARIABLE}
    env.update({"GH_PROMPT_DISABLED": "1", "AZD_DEBUG_FORCE_NO_TTY": "1", "NO_COLOR": "1"})
    return env


def run(command: Command) -> Result:
    """Runs one program; its output masked (R13), never raised for a non-zero exit."""
    try:
        done = subprocess.run(  # noqa: S603 (fixed programs, arguments as a list)
            command.argv,
            cwd=command.cwd,
            env=_environment(),
            capture_output=True,
            text=True,
            timeout=command.timeout,
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        return Result(False, f"{command.argv[0]} is not installed.", 127)
    except subprocess.TimeoutExpired:
        return Result(False, f"{command.label}: no result after {command.timeout:.0f} s.", 124)
    output = mask_text((done.stdout or "") + (done.stderr or ""))
    return Result(done.returncode == 0, output[-MAX_LOG:], done.returncode)


def installed(target: Target) -> bool:
    return shutil.which(PROGRAM[target]) is not None


# ---------------------------------------------------------------- signed in?


def sign_in_check(target: Target) -> Command:
    if target == "github":
        return Command(
            "Is GitHub signed in?", ["gh", "auth", "status", "--hostname", "github.com"], timeout=30
        )
    return Command("Is Azure signed in?", ["azd", "auth", "login", "--check-status"], timeout=30)


def signed_in(target: Target, runner=run) -> dict[str, Any]:
    """Whether the program is there and signed in; if not, what the developer does in their
    own terminal (the environment never signs in for them)."""
    if not installed(target):
        return {
            "ok": False,
            "account": None,
            "message": f"Install the {INSTALL[target]}, then sign in in your own "
            f"terminal: `{SIGN_IN[target]}`.",
        }
    result = runner(sign_in_check(target))
    if not result.ok or re.search(
        r"not logged in|not signed in|not authenticated", result.output, re.IGNORECASE
    ):
        return {
            "ok": False,
            "account": None,
            "message": f"Sign in in your own terminal: `{SIGN_IN[target]}`. The environment "
            "never asks for or stores your credentials.",
        }
    return {"ok": True, "account": account(target, result.output), "message": None}


def account(target: Target, output: str) -> str | None:
    """The signed-in account, as the program says it."""
    if target == "github":
        found = re.search(r"Logged in to github\.com (?:account|as) ([\w-]+)", output)
    else:
        found = re.search(r"Logged in to Azure as ([^\s]+)", output, re.IGNORECASE)
    return found[1] if found else None


# ---------------------------------------------------------------- GitHub


def repo_name(project: str) -> str:
    return re.sub(r"[^a-z0-9._-]", "-", project.lower())


def image_prefix(owner: str, repo: str) -> str:
    return f"ghcr.io/{owner.lower()}/{repo.lower()}"


def github_commands(root: Path, owner: str, repo: str, public: bool) -> list[Command]:
    """Create the repository (if it isn't there yet) and push the project's history. The push
    uses gh's sign-in as git's credential helper for this one call: nothing is configured or
    stored in the project."""
    full = f"{owner}/{repo}"
    return [
        Command(
            "Create the repository on GitHub",
            [
                "gh",
                "repo",
                "create",
                full,
                "--public" if public else "--private",
                "--description",
                "Generated with Atelier",
            ],
        ),
        Command(
            "Push the project",
            [
                "git",
                "-c",
                "credential.helper=",
                "-c",
                "credential.helper=!gh auth git-credential",
                "push",
                f"https://github.com/{full}.git",
                "HEAD:refs/heads/main",
            ],
            cwd=root,
            timeout=300,
        ),
    ]


def workflow_runs(owner: str, repo: str) -> Command:
    return Command(
        "Find the image workflow's run",
        [
            "gh",
            "run",
            "list",
            "-R",
            f"{owner}/{repo}",
            "--workflow",
            WORKFLOW,
            "--branch",
            "main",
            "--limit",
            "5",
            "--json",
            "databaseId,headSha,status,conclusion,url",
        ],
    )


def watch_run(owner: str, repo: str, run_id: int) -> Command:
    return Command(
        "Wait for the images to be built",
        [
            "gh",
            "run",
            "watch",
            str(run_id),
            "-R",
            f"{owner}/{repo}",
            "--exit-status",
            "--interval",
            "10",
        ],
        timeout=1800,
    )


def run_for(output: str, sha: str) -> dict[str, Any] | None:
    """The workflow run for the pushed commit, from `gh run list --json`."""
    try:
        runs = json.loads(output or "[]")
    except ValueError:
        return None
    return next((r for r in runs if r.get("headSha") == sha), None)


def github_remove(owner: str, repo: str) -> Command:
    return Command("Delete the repository", ["gh", "repo", "delete", f"{owner}/{repo}", "--yes"])


# ---------------------------------------------------------------- Azure


def azure_folder(root: Path) -> Path:
    return root / PROPOSALS_DIR / AZURE_FOLDER


def env_name(project: str) -> str:
    return re.sub(r"[^a-z0-9-]", "-", project.lower())[:40].strip("-") + "-cloud"


def copy_azure_files(root: Path) -> Path:
    """deploy/cloud/azure, copied next to azd's own environment (which stays)."""
    source = root / cloud.CLOUD_DIR / "azure"
    folder = azure_folder(root)
    folder.mkdir(parents=True, exist_ok=True)
    for path in source.rglob("*"):
        if path.is_file() and path.name != "DEPLOY.md":
            target = folder / path.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
    return folder


def azure_commands(
    folder: Path,
    env: str,
    location: str,
    subscription: str | None,
    prefix: str,
    existing: str | None = None,
) -> list[Command]:
    """The environment (once); the region, the images and the Container Apps environment to
    use (every time: a later deployment may change them); then `azd up`."""
    new = ["azd", "env", "new", env, "--location", location, "--no-prompt"]
    if subscription:
        new += ["--subscription", subscription]

    def setting(label: str, key: str, value: str) -> Command:
        return Command(label, ["azd", "env", "set", key, value, "-e", env], cwd=folder)

    # The subscription every time, not only when the environment is created: `azd up
    # --no-prompt` asks for it otherwise, also when it was given on a later deployment
    # (2026-12-13: "Missing required inputs: subscription").
    chosen = [setting("Set the subscription", SUBSCRIPTION, subscription)] if subscription else []
    return [
        Command("Create the azd environment", new, cwd=folder),
        setting("Set the region", "AZURE_LOCATION", location),
        *chosen,
        setting("Set the images", "IMAGE_PREFIX", prefix),
        setting(
            "Use an existing Container Apps environment"
            if existing
            else "Use a Container Apps environment of its own",
            "EXISTING_ENVIRONMENT_ID",
            existing or "",
        ),  # fmt: skip
        Command(
            "Deploy to Azure (azd up)",
            ["azd", "up", "--no-prompt", "-e", env],
            cwd=folder,
            timeout=1800,
        ),
    ]


SUBSCRIPTION = "AZURE_SUBSCRIPTION_ID"
SUBSCRIPTION_ID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


def default_subscription() -> Command:
    """azd's own default, if the developer set one (`azd config set defaults.subscription`)."""
    return Command(
        "Read azd's default subscription", ["azd", "config", "get", "defaults.subscription"]
    )


def subscription_in(output: str) -> str | None:
    """The subscription ID `azd config get` printed ("…" in JSON), or None."""
    found = SUBSCRIPTION_ID.search(output or "")
    return found[0] if found else None


NO_SUBSCRIPTION = (
    "Azure needs to know which subscription to deploy to, and azd has none set. Enter its ID "
    "under *Subscription ID* (the Azure portal lists it under Subscriptions; with the Azure "
    "CLI: `az account list -o table`), or set azd's default once in your terminal: `azd config "
    "set defaults.subscription <id>`. Then deploy again."
)


ENVIRONMENT_ID = re.compile(
    r"/subscriptions/[0-9a-fA-F-]{36}/resourceGroups/[\w.()-]{1,90}"
    r"/providers/Microsoft\.App/managedEnvironments/[\w-]{1,60}"
)
ONE_ENVIRONMENT = "MaxNumberOfGlobalEnvironmentsInSubExceeded"


def env_values(folder: Path, env: str) -> Command:
    return Command(
        "Read the environment's values",
        ["azd", "env", "get-values", "-e", env, "--output", "json"],
        cwd=folder,
    )


def missing_secrets(root: Path, values: dict[str, str]) -> list[str]:
    """The app's secret settings (step 30's parameters without a value) not yet set with
    `azd env set` in the working folder."""
    used = cloud.used_settings(cloud.services(root), cloud.settings(root))
    return [k for k in used if cloud.is_secret(k) and not values.get(k)]


def urls(values: dict[str, str]) -> dict[str, str]:
    """The web services' addresses from azd's outputs (`url_<service>` → URL_<SERVICE>)."""
    return {
        key[4:].lower(): value
        for key, value in values.items()
        if key.upper().startswith("URL_") and value.startswith("https://")
    }


def azure_remove(folder: Path, env: str) -> Command:
    return Command(
        "Remove everything (azd down --purge)",
        ["azd", "down", "--purge", "--force", "--no-prompt", "-e", env],
        cwd=folder,
        timeout=1800,
    )


# ---------------------------------------------------------------- what was deployed


def load(root: Path) -> dict[str, Any]:
    try:
        return json.loads((root / PROPOSALS_DIR / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(root: Path, target: Target, **values: Any) -> dict[str, Any]:
    state = load(root)
    entry = {
        **state.get(target, {}),
        **values,
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    state[target] = entry
    path = root / PROPOSALS_DIR / STATE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=1), encoding="utf-8")
    return entry
