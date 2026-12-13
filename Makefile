# Our own tests (step 31): see docs/testing.md. Every target works without an API key:
# the model's answers replay from tests/llm_cache/.
PYTHON ?= .venv/bin/python
NPM ?= npm --prefix frontend

.PHONY: lint test test-docker test-e2e test-frontend test-ui test-all record-flow

lint:  ## ruff, and the frontend's lint, format check, and type check
	$(PYTHON) -m ruff check .
	$(PYTHON) -m ruff format --check .
	$(NPM) run lint
	cd frontend && npx prettier --check src e2e
	cd frontend && npx tsc -b --noEmit

test:  ## unit and integration tests: fast, no Docker
	$(PYTHON) -m pytest -m "not docker and not slow"

test-docker:  ## everything that runs in Docker, except the whole-project flow
	$(PYTHON) -m pytest -m "docker and not e2e"

test-e2e:  ## system level: a whole project through the API (Docker, recorded answers)
	$(PYTHON) -m pytest -m e2e

test-frontend:  ## Vitest (components, the recorder)
	$(NPM) test

test-ui:  ## end to end: Playwright drives the React UI (Docker for the Run test)
	$(NPM) run test:e2e

test-all: lint test test-docker test-e2e test-frontend test-ui

record-flow:  ## re-record the whole-project flow with the real model (a few cents)
	LLM_CACHE_MODE=record $(PYTHON) -m pytest -m e2e -s
