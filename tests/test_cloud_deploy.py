"""Step 45: deploying to the cloud from the environment, with the developer's own accounts.
No real account here: the programs are replaced by a recorder that answers like them."""

import asyncio
import json

import pytest

from app import config
from app.core import cloud_deploy as deploy
from app.core.workspace import Workspace
from app.services import cloud_deploy as service
from app.services import deployment
from tests.test_devops import with_deployment

SUB = "11111111-2222-3333-4444-555555555555"


class Programs:
    """Stands in for gh, git and azd: records each call and answers from a script."""

    def __init__(self, answers=None):
        self.calls: list[list[str]] = []
        self.answers = answers or {}

    def __call__(self, command: deploy.Command) -> deploy.Result:
        self.calls.append(command.argv)
        line = " ".join(command.argv)
        for start, result in self.answers.items():
            if line.startswith(start):
                return result
        return deploy.Result(True, "")


SIGNED_IN = deploy.Result(
    True, "github.com\n  ✓ Logged in to github.com account dev-user (keyring)"
)
AZURE_IN = deploy.Result(True, "Logged in to Azure as dev@example.org")


@pytest.fixture(autouse=True)
def programs_are_there(monkeypatch):
    monkeypatch.setattr(deploy, "installed", lambda target: True)


@pytest.fixture
def ws(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    project = with_deployment()
    deployment.prepare_cloud(project, ["images", "azure"])
    return Workspace(project.root)


def job(spec):
    return asyncio.run(spec.function(lambda text: None))


# ---------------------------------------------------------------- the commands


def test_the_github_commands_create_the_repository_and_push_with_gh_as_helper(tmp_path):
    create, push = deploy.github_commands(tmp_path, "dev-user", "library", public=True)
    assert create.argv[:4] == ["gh", "repo", "create", "dev-user/library"]
    assert "--public" in create.argv
    assert push.argv[-2:] == ["https://github.com/dev-user/library.git", "HEAD:refs/heads/main"]
    assert "credential.helper=!gh auth git-credential" in push.argv  # for this call only
    assert push.cwd == tmp_path
    private, _ = deploy.github_commands(tmp_path, "dev-user", "library", public=False)
    assert "--private" in private.argv
    assert deploy.image_prefix("Dev-User", "Library") == "ghcr.io/dev-user/library"


def test_the_azure_commands_make_an_environment_set_the_images_and_run_up(tmp_path):
    new, region, subscription, images, shared, up = deploy.azure_commands(
        tmp_path, "library-cloud", "switzerlandnorth", "0000-sub", "ghcr.io/dev-user/library"
    )
    assert new.argv == ["azd", "env", "new", "library-cloud", "--location", "switzerlandnorth",
                        "--no-prompt", "--subscription", "0000-sub"]  # fmt: skip
    assert region.argv[3:5] == ["AZURE_LOCATION", "switzerlandnorth"]  # also on a later run
    # the subscription too, on every run (2026-12-13: azd up asked for it)
    assert subscription.argv[3:5] == ["AZURE_SUBSCRIPTION_ID", "0000-sub"]
    assert images.argv == ["azd", "env", "set", "IMAGE_PREFIX", "ghcr.io/dev-user/library",
                           "-e", "library-cloud"]  # fmt: skip
    assert shared.argv[3:5] == ["EXISTING_ENVIRONMENT_ID", ""]  # an environment of its own
    assert up.argv == ["azd", "up", "--no-prompt", "-e", "library-cloud"]
    assert {c.cwd for c in (new, region, subscription, images, shared, up)} == {tmp_path}
    existing = (
        "/subscriptions/" + "0" * 36 + "/resourceGroups/rg-other/providers/"
        "Microsoft.App/managedEnvironments/cae-other"
    )
    *_, shared, _ = deploy.azure_commands(tmp_path, "library-cloud", "polandcentral", None,
                                          "ghcr.io/dev-user/library", existing)  # fmt: skip
    assert shared.argv[3:5] == ["EXISTING_ENVIRONMENT_ID", existing]
    assert deploy.ENVIRONMENT_ID.fullmatch(existing)
    assert not deploy.ENVIRONMENT_ID.fullmatch(existing + "; rm -rf /")
    down = deploy.azure_remove(tmp_path, "library-cloud")
    assert down.argv == ["azd", "down", "--purge", "--force", "--no-prompt", "-e", "library-cloud"]


def test_the_programs_never_get_the_models_api_key(monkeypatch):
    monkeypatch.setenv(config.API_KEY_VARIABLE, "sk-secret")
    env = deploy._environment()
    assert config.API_KEY_VARIABLE not in env and env["GH_PROMPT_DISABLED"] == "1"


def test_outputs_become_addresses_and_missing_secrets_are_named(ws):
    values = {"URL_WEB": "https://web.example.azurecontainerapps.io", "URL_X": "http://no",
              "AZURE_LOCATION": "switzerlandnorth"}  # fmt: skip
    assert deploy.urls(values) == {"web": "https://web.example.azurecontainerapps.io"}
    runs = json.dumps([{"databaseId": 7, "headSha": "abc"}, {"databaseId": 8, "headSha": "def"}])
    assert deploy.run_for(runs, "def")["databaseId"] == 8 and deploy.run_for("?", "x") is None


# ---------------------------------------------------------------- signed in?


def test_without_the_program_or_a_sign_in_the_card_says_what_to_do(monkeypatch):
    monkeypatch.setattr(deploy, "installed", lambda target: False)
    assert "brew install azd" in deploy.signed_in("azure", Programs())["message"]
    monkeypatch.setattr(deploy, "installed", lambda target: True)
    out = Programs({"gh auth status": deploy.Result(False, "You are not logged into any hosts")})
    state = deploy.signed_in("github", out)
    assert not state["ok"] and "`gh auth login`" in state["message"]
    assert "never asks for or stores" in state["message"]
    assert deploy.signed_in("github", Programs({"gh auth status": SIGNED_IN}))["account"] == (
        "dev-user"
    )
    assert deploy.signed_in("azure", Programs({"azd auth": AZURE_IN}))["ok"]


# ---------------------------------------------------------------- the rules


def test_deploying_needs_a_confirmation_that_names_the_cost(ws):
    refused = service.refusal(ws, "azure", confirmed=False)
    assert "costs money" in refused and "azd down --purge" in refused
    assert "Deploy to GitHub first" in service.refusal(ws, "azure", confirmed=True)
    assert service.refusal(ws, "github", confirmed=True) is None
    assert "Choose a target" in service.refusal(ws, "heroku", confirmed=True)


def test_a_target_that_isnt_prepared_is_refused(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    bare = with_deployment()
    assert "Prepare *Container images* first" in service.refusal(bare, "github", True)


# ---------------------------------------------------------------- the jobs


def test_github_pushes_waits_for_the_images_and_remembers_them(ws):
    sha = ws.head()
    runs = json.dumps([{"databaseId": 42, "headSha": sha, "url": "https://github.com/run/42"}])
    programs = Programs({
        "gh auth status": SIGNED_IN,
        "gh repo view": deploy.Result(False, "not found"),
        "gh run list": deploy.Result(True, runs),
    })  # fmt: skip
    reply = job(service.github_job(ws, public=True, runner=programs, sleep=lambda s: None))
    lines = [" ".join(c) for c in programs.calls]
    assert any(line.startswith("gh repo create dev-user/library --public") for line in lines)
    assert any("push https://github.com/dev-user/library.git" in line for line in lines)
    assert any(line.startswith("gh run watch 42") for line in lines)
    saved = deploy.load(ws.root)["github"]
    assert saved["status"] == "deployed" and saved["images"] == "ghcr.io/dev-user/library"
    assert "ghcr.io/dev-user/library" in reply.text
    assert service.refusal(ws, "azure", confirmed=True) is None  # now Azure can follow


def test_without_a_sign_in_nothing_runs(ws):
    programs = Programs({"gh auth status": deploy.Result(False, "not logged in")})
    with pytest.raises(Exception, match="gh auth login"):
        job(service.github_job(ws, public=True, runner=programs))
    assert len(programs.calls) == 1  # only the check


def test_azure_waits_for_secrets_the_developer_sets_then_shows_the_addresses(ws, monkeypatch):
    deploy.save(ws.root, "github", status="deployed", images="ghcr.io/dev-user/library")
    monkeypatch.setattr(deploy, "missing_secrets", lambda root, values: (
        [] if values.get("ADMIN_PASSWORD") else ["ADMIN_PASSWORD"]))  # fmt: skip
    values = deploy.Result(True, json.dumps({"IMAGE_PREFIX": "ghcr.io/dev-user/library",
                                             "AZURE_SUBSCRIPTION_ID": SUB}))  # fmt: skip
    programs = Programs({"azd auth": AZURE_IN, "azd env get-values": values})
    with pytest.raises(Exception, match="azd env set ADMIN_PASSWORD <value> -e library-cloud"):
        job(service.azure_job(ws, "switzerlandnorth", None, runner=programs))
    assert deploy.load(ws.root)["azure"]["status"] == "waiting"
    assert not any(c[:2] == ["azd", "up"] for c in programs.calls)
    folder = deploy.azure_folder(ws.root)
    assert (folder / "azure.yaml").is_file() and not (folder / "DEPLOY.md").exists()
    assert ".proposals" in folder.as_posix()  # never committed, never pushed

    after = deploy.Result(True, json.dumps({"ADMIN_PASSWORD": "set-by-the-developer",
                                            "AZURE_SUBSCRIPTION_ID": SUB,
                                            "URL_WEB": "https://web.example.io"}))  # fmt: skip
    programs = Programs({"azd auth": AZURE_IN, "azd env get-values": after})
    reply = job(service.azure_job(ws, "switzerlandnorth", None, runner=programs))
    assert ["azd", "up", "--no-prompt", "-e", "library-cloud"] in programs.calls
    saved = deploy.load(ws.root)["azure"]
    assert saved["status"] == "deployed" and saved["urls"] == {"web": "https://web.example.io"}
    assert "https://web.example.io" in reply.text and "azd down --purge" in reply.text
    assert "set-by-the-developer" not in json.dumps(deploy.load(ws.root))  # never kept


def test_without_a_subscription_azure_says_how_to_choose_one_before_azd_up(ws):
    """2026-12-13: azd up --no-prompt stopped at "Missing required inputs: subscription"."""
    deploy.save(ws.root, "github", status="deployed", images="ghcr.io/dev-user/library")
    none = deploy.Result(False, "ERROR: no value stored at path 'defaults.subscription'")
    programs = Programs({"azd auth": AZURE_IN, "azd env get-values": deploy.Result(True, "{}"),
                         "azd config get": none})  # fmt: skip
    with pytest.raises(Exception, match="azd config set defaults.subscription"):
        job(service.azure_job(ws, "switzerlandnorth", None, runner=programs))
    assert not any(c[:2] == ["azd", "up"] for c in programs.calls)
    assert deploy.load(ws.root)["azure"]["status"] == "failed"


def test_azure_takes_azds_default_subscription(ws):
    deploy.save(ws.root, "github", status="deployed", images="ghcr.io/dev-user/library")
    programs = Programs({"azd auth": AZURE_IN, "azd env get-values": deploy.Result(True, "{}"),
                         "azd config get": deploy.Result(True, f'"{SUB}"\n')})  # fmt: skip
    job(service.azure_job(ws, "switzerlandnorth", None, runner=programs))
    use = ["azd", "env", "set", "AZURE_SUBSCRIPTION_ID", SUB, "-e", "library-cloud"]
    assert programs.calls.index(use) < programs.calls.index(
        ["azd", "up", "--no-prompt", "-e", "library-cloud"]
    )


def test_a_subscription_given_later_reaches_an_existing_environment(ws):
    """It went only to `azd env new`, which runs once: a later one was never set."""
    deploy.save(ws.root, "github", status="deployed", images="ghcr.io/dev-user/library")
    (deploy.azure_folder(ws.root) / ".azure" / "library-cloud").mkdir(parents=True)
    programs = Programs({"azd auth": AZURE_IN,
                         "azd env get-values": deploy.Result(True, json.dumps(
                             {"AZURE_SUBSCRIPTION_ID": SUB}))})  # fmt: skip
    job(service.azure_job(ws, "switzerlandnorth", SUB, runner=programs))
    assert not any(c[:3] == ["azd", "env", "new"] for c in programs.calls)
    assert ["azd", "env", "set", "AZURE_SUBSCRIPTION_ID", SUB, "-e", "library-cloud"] in (
        programs.calls
    )
    assert not any(c[:3] == ["azd", "config", "get"] for c in programs.calls)


def test_removing_runs_azd_down_and_says_nothing_is_billed(ws):
    deploy.save(ws.root, "azure", status="deployed", env="library-cloud", urls={"web": "x"})
    programs = Programs()
    reply = job(service.remove_job(ws, "azure", runner=programs))
    assert programs.calls == [["azd", "down", "--purge", "--force", "--no-prompt", "-e",
                               "library-cloud"]]  # fmt: skip
    assert deploy.load(ws.root)["azure"]["status"] == "removed"
    assert "Nothing is billed" in reply.text


def test_removing_github_without_the_right_says_how_to_get_it(ws):
    deploy.save(ws.root, "github", status="deployed", repo="dev-user/library")
    programs = Programs({"gh repo delete": deploy.Result(False, "HTTP 403: delete_repo")})
    with pytest.raises(Exception, match="gh auth refresh -s delete_repo"):
        job(service.remove_job(ws, "github", runner=programs))


def test_the_system_tests_reach_only_https_addresses_and_need_tests(ws):
    from app.tools import sandbox

    with pytest.raises(sandbox.SandboxError, match="no web address"):
        sandbox.run_system_tests_remote(ws.root, {})
    with pytest.raises(sandbox.SandboxError, match="Only https"):
        sandbox.run_system_tests_remote(ws.root, {"web": "http://10.0.0.1:8000"})
    with pytest.raises(sandbox.SandboxError, match="no system tests"):
        sandbox.run_system_tests_remote(ws.root, {"web": "https://web.example.io"})


def test_a_subscription_with_its_one_environment_taken_gets_told_what_to_do(ws):
    deploy.save(ws.root, "github", status="deployed", images="ghcr.io/dev-user/library")
    full = deploy.Result(False, "MaxNumberOfGlobalEnvironmentsInSubExceeded: The subscription "
                         "cannot have more than 1 Container App Environments.")  # fmt: skip
    programs = Programs({"azd auth": AZURE_IN, "azd up": full,
                         "azd env get-values": deploy.Result(True, "{}"),
                         "azd config get": deploy.Result(True, f'"{SUB}"')})  # fmt: skip
    told = "only one Container Apps environment.*Existing environment"
    with pytest.raises(Exception, match=told):
        job(service.azure_job(ws, "switzerlandnorth", None, runner=programs))
    assert deploy.load(ws.root)["azure"]["status"] == "failed"


COMPOSE_WITH_A_VOLUME = """
services:
  web:
    build: .
    ports: ["127.0.0.1:8000:5000"]
    volumes: [data:/app/data]
volumes:
  data:
"""


def test_the_bicep_can_use_an_existing_environment_and_adds_nothing_to_it(tmp_path):
    from app.core import cloud

    (tmp_path / "deploy").mkdir()
    (tmp_path / "deploy" / "docker-compose.yml").write_text(COMPOSE_WITH_A_VOLUME)
    (tmp_path / "Dockerfile").write_text("FROM python:3.12-slim\n")
    resources = cloud._azure_resources(tmp_path)
    assert "param existingEnvironmentId string = ''" in resources
    assert "managedEnvironmentId: environmentId" in resources
    made = [line for line in resources.splitlines() if line.startswith("resource ")
            and "containerApps@" not in line]  # fmt: skip
    assert made and all("if (!shared)" in line for line in made)  # only the apps when shared
    assert "storageType: 'EmptyDir'" in resources and "storageType: 'AzureFile'" in resources
    main = cloud._azure_main(tmp_path)
    assert "existingEnvironmentId: existingEnvironmentId" in main
    # azd reads only main.bicep's outputs: without this, no address (step 45)
    assert "output URL_WEB string = app.outputs.url_web" in main
    assert "${EXISTING_ENVIRONMENT_ID=}" in cloud._azure_parameters(tmp_path)
