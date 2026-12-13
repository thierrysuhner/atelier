"""Step 15: the plan's "Done when" with the real model, replayed from recorded answers in
tests/llm_cache/ (free, same result every time). The deployment itself really builds and
runs, so this needs Docker and Node.js.

To re-record (under a cent):
    LLM_CACHE_MODE=record pytest tests/test_deployment_recorded.py
"""

import asyncio

from app.agents import devops
from app.core.deploy_check import check, last_smoke
from app.core.phases import PhaseController
from app.core.workspace import Workspace
from tests.test_developer import needs_npx
from tests.test_devops import GOOD, deployment_project
from tests.test_sandbox import needs_docker


@needs_docker
@needs_npx
def test_the_example_project_is_deployed_and_really_runs(monkeypatch):
    ws = deployment_project("library-deploy")
    real_smoke_test = devops.smoke_test
    # The agent's own smoke tests print build logs that differ per run, which recorded
    # answers can't follow. So the real one runs below, on the files it wrote.
    monkeypatch.setattr(devops, "smoke_test", lambda folder, design: GOOD)
    reply = asyncio.run(devops.run_devops(ws, lambda text: None))
    monkeypatch.setattr(devops, "smoke_test", real_smoke_test)
    fresh = Workspace(ws.root)
    design = fresh.read_design()
    assert check(design, fresh.root) == [], reply.text
    result = devops.run_and_save(fresh)
    assert result["ok"], result
    assert last_smoke(fresh)["ok"]
    assert PhaseController(Workspace(ws.root)).can_approve("deployment") == (True, "")
