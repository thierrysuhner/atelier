"""Shared test setup.

- Logs go to a temporary folder, so tests never touch logs/usage.jsonl.
- Rendered diagrams are cached in one temporary folder per test run (rendering
  needs Java and tools/plantuml.jar; tests that render are skipped without them).
- Tracing is off (no network).
- LLM calls default to replay mode with answers from tests/llm_cache/, so a
  test can never call the real API by accident. To record new answers once:
      LLM_CACHE_MODE=record pytest
"""

import os
import tempfile
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
_SHELL_CACHE_MODE = os.environ.get("LLM_CACHE_MODE", "")
_DIAGRAM_CACHE = tempfile.mkdtemp(prefix="se-diagrams-")  # shared by all tests of a run

# Sample projects: their tests run inside Docker (one fails on purpose), not in this suite.
collect_ignore_glob = ["fixtures/*"]


@pytest.fixture(autouse=True)
def _isolated_llm_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("LOGS_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("LLM_CACHE_DIR", str(TESTS_DIR / "llm_cache"))
    monkeypatch.setenv("LLM_TRACING", "off")
    monkeypatch.setenv("LLM_CACHE_MODE", "record" if _SHELL_CACHE_MODE == "record" else "replay")
    # Generated projects of tests never end up in ~/se-workspaces.
    monkeypatch.setenv("WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("DIAGRAM_CACHE_DIR", _DIAGRAM_CACHE)
    monkeypatch.delenv("PLANTUML_SERVER", raising=False)
    # The recorded answers are of the course's model, whatever this computer's .env sets.
    for name in (
        "REVIEWER_MODEL",
        "MODEL_SET",
        "CLAUDE_MODELS",
        "LLM_REPLAY_FALLBACK",  # replay stays strict in the tests
        "LLM_CACHE_BACKFILL",
    ):
        monkeypatch.delenv(name, raising=False)
    # The recorded flows approve the design without a review; the rule has its own tests.
    monkeypatch.setenv("DESIGN_REVIEW_REQUIRED", "0")
    monkeypatch.setenv("REQUIREMENTS_AUTO_REVIEW", "0")
    # The API's start doesn't look for (and remove) runs left in Docker (step 26).
    monkeypatch.setenv("SE_ENV_RUN_CLEANUP", "0")


@pytest.fixture(autouse=True)
def _no_quality_check(request, monkeypatch):
    """Step 38: the linter and type checker need Docker and would change what the agents
    are told after a round (and so the recorded answers). Off unless a test is marked
    `real_quality_check`; tests of the flow replace `run_tools` themselves."""
    if request.node.get_closest_marker("real_quality_check"):
        return
    from app.core import code_quality

    monkeypatch.setattr(
        code_quality,
        "run_tools",
        lambda folder, design: code_quality.Report(False, note="Not run in tests."),
    )


DOCKER_REASON = "needs a running Docker"


def pytest_collection_modifyitems(config, items):
    """Step 31: tests that need Docker are marked `docker` (so `pytest -m "not docker"` is the
    fast run): those behind the shared Docker gate, and the real import check."""
    for item in items:
        gated = any(m.kwargs.get("reason") == DOCKER_REASON for m in item.iter_markers("skipif"))
        real = item.get_closest_marker("real_import_check") or item.get_closest_marker(
            "real_quality_check"
        )
        if gated or real:
            item.add_marker(pytest.mark.docker)
