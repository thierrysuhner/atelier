# How Atelier is tested

Four levels, all without an API key: the model's answers are recorded once with the real
model and replayed from `tests/llm_cache/` (free, the same result every time). The versions
of the agent SDK and the model client are pinned in `pyproject.toml`, because a new version
can change what is sent to the model, and then a recorded answer no longer matches.

| Level | What | Where | Command |
|---|---|---|---|
| Unit | one module or agent: checks, adapters, parsers, an agent with a scripted model | `tests/test_*.py` | `make test` |
| Integration | the API's routes with real workspaces (git) and recorded or faked agents | `tests/api/` | `make test` |
| Docker | everything that runs in the sandbox: tests in containers, the smoke test, runs, system tests, the cloud files' offline lint | marked `docker` | `make test-docker` |
| System | one small project from its description to a running deployment and one maintenance change, through the API, with recorded answers and Docker | `tests/flow/` (marked `e2e`) | `make test-e2e` |
| End to end | Playwright drives the React UI: the phases' views, voice input, running the software, recorded sessions, system and property tests, the cloud card | `frontend/e2e/` | `make test-ui` |
| Frontend | Vitest: components and the page recorder | `frontend/src/**/*.test.ts(x)` | `make test-frontend` |

`make test-all` runs all of them; `make lint` runs ruff and the frontend's lint, format
check, and type check.

## Markers

- `docker`: set automatically (in `tests/conftest.py`) for every test behind the Docker gate
  (`needs_docker`) and for the real import check. `pytest -m "not docker"` is the fast run and
  passes with Docker stopped.
- `e2e`: the whole-project flow (also `docker`).
- `slow`: loads the speech model (voice input).

## Recorded answers

- Record new answers once with the real model: `LLM_CACHE_MODE=record pytest <test>` (a
  few cents), then commit the new files in `tests/llm_cache/`.
- The whole-project flow: `make record-flow` (10–20 minutes). Because it chains every agent,
  it shows any change to an agent's input or instructions as a missing recorded answer.
- An agent's input is built to be deterministic for this: no dates, temporary paths, object
  addresses, or durations (found and removed in steps 17 and 27).
- Replaying needs the same tools as recording: the Architect gets PlantUML's `validate`
  only when Java and `tools/plantuml.jar` are there, and an agent's tools are part of each
  recorded call. Without them its calls don't replay (found in the first CI run).
- Record on an idle machine: what happens during the recording is kept. A test run that hits
  the time limit while recording (and not later) changes the next prompt (found in step 31;
  the sandbox now runs 30 Hypothesis examples, far from the limit).
- When a recorded answer doesn't replay, run once with `LLM_CACHE_TRACE_DIR=<folder>`: every
  model call's request is saved under its key. Compare the missing key's request with the one
  of a run that replayed (the input differs in one place, e.g. a tool's result).

## The whole-project flow and the demo path

- `tests/flow/test_whole_project.py`: a to-do app (Flask, SQLite) from its description to an
  approved deployment and one change, through the API: about 2 minutes in replay.
- `frontend/e2e/demo.spec.ts`: the same project through the UI, replaying the same answers
  (about 3 minutes). Both need Docker.

## Regressions

Every bug found gets a test named after where it was found (a review, a live check, a
showcase), with a docstring saying so — e.g. `test_a_run_started_while_leftovers_are_removed_waits_for_it`
("Seen live: the API restarted …").

## CI

`.github/workflows/ci.yml` runs on every push and pull request: Python (ruff, unit and
integration tests), Python with Docker (the Docker tests and the whole-project flow), the
frontend (lint, prettier, types, Vitest), and end to end (Playwright with the runner's Chrome).
No secrets are needed.
