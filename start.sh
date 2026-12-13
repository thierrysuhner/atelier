#!/usr/bin/env bash
# Start Atelier with one command: checks the diagram renderer, builds the
# web UI when it's missing or older than its sources, then starts the environment on
# http://127.0.0.1:8000 and opens it. Run from anywhere:  ./start.sh
#
# Diagrams (PlantUML) are drawn with one of:
#   - tools/plantuml.jar + Java (default; see README for the one-time download), or
#   - the PlantUML server in Docker: set PLANTUML_SERVER=http://localhost:8080 and
#     this script starts the container if it isn't running.
set -euo pipefail
cd "$(dirname "$0")"

if [[ ! -x .venv/bin/python ]] || ! .venv/bin/python -c "import fastapi" 2>/dev/null; then
  echo "No virtual environment found. Set it up first (README, 'Setup')." >&2
  exit 1
fi
# A package added since the environment was set up (review of PR #17: anthropic, step 58,
# is imported at every start): say how to add it, instead of a ModuleNotFoundError.
if ! .venv/bin/python -c "import anthropic" 2>/dev/null; then
  echo "The virtual environment is missing a package added since it was set up." >&2
  echo "Install it with: .venv/bin/pip install -e '.[dev]'" >&2
  exit 1
fi
if ! command -v npm >/dev/null 2>&1; then
  echo "Node.js isn't installed: the web UI needs it once to be built (README, 'Setup')." >&2
  exit 1
fi

if [[ -n "${PLANTUML_SERVER:-}" ]]; then
  if ! docker info >/dev/null 2>&1; then
    echo "PLANTUML_SERVER is set, but Docker isn't running. Start Docker Desktop first." >&2
    exit 1
  fi
  if [[ -z "$(docker ps -q --filter name=se-plantuml)" ]]; then
    echo "Starting the PlantUML server (Docker) ..."
    docker rm -f se-plantuml >/dev/null 2>&1 || true
    # SANDBOX: diagrams can't read files or fetch URLs (see app/tools/plantuml.py).
    docker run -d --name se-plantuml -p 8080:8080 -e PLANTUML_SECURITY_PROFILE=SANDBOX \
      plantuml/plantuml-server:jetty >/dev/null
  fi
elif ! command -v java >/dev/null 2>&1; then
  echo "Warning: Java isn't installed, so diagrams can't be drawn (see README)." >&2
elif [[ ! -f "${PLANTUML_JAR:-tools/plantuml.jar}" ]]; then
  echo "Warning: tools/plantuml.jar is missing, so diagrams can't be drawn." >&2
  echo "Download it once (see README, 'Diagrams')." >&2
fi

# The web UI: installed and built once, and again when its sources changed.
if [[ ! -d frontend/node_modules ]]; then
  echo "Installing the web UI's packages (once) ..."
  npm --prefix frontend ci --no-audit --no-fund
fi
if [[ ! -f frontend/dist/index.html ]] || \
   [[ -n "$(find frontend/src frontend/index.html frontend/package.json -newer frontend/dist/index.html 2>/dev/null | head -1)" ]]; then
  echo "Building the web UI ..."
  npm --prefix frontend run build
fi

PORT="${SE_ENV_PORT:-8000}"
URL="http://127.0.0.1:${PORT}"
echo "The environment runs on ${URL} (stop it with Ctrl+C)."
if [[ "${NO_BROWSER:-}" != "1" ]] && command -v open >/dev/null 2>&1; then
  (sleep 2 && open "${URL}") &
fi
exec .venv/bin/python -m app.api "$@"
