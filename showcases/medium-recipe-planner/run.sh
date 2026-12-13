#!/bin/sh
# Starts medium-recipe-planner with Docker. Written by the environment.
set -eu
cd "$(dirname "$0")"
command -v docker >/dev/null 2>&1 || { echo "Please install Docker Desktop." >&2; exit 1; }
docker info >/dev/null 2>&1 || { echo "Please start Docker Desktop." >&2; exit 1; }
[ -f .env ] || cp config.example .env
compose() { docker compose -p medium-recipe-planner --env-file .env -f deploy/docker-compose.yml "$@"; }

# ./run.sh   starts it      ./run.sh logs   shows its output      ./run.sh stop   stops it
case "${1:-start}" in
  stop) compose down ;;
  logs) compose logs -f ;;
  *)
    compose up --build --detach --wait
    echo "It is running:"
    compose ps --format '{{.Service}}: {{.Ports}}'
    echo "Stop it with: ./run.sh stop"
    ;;
esac
