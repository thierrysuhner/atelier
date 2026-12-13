# Running the Household Recipe Planner

The application is a FastAPI JSON API plus a single-page app, backed by SQLite.
Everything is packaged in one service, `household-web-server` (components: web, core, storage).

## Start

```sh
./run.sh
```

This builds the image and starts the service. The web app is then available at
<http://127.0.0.1:8000/> (the JSON API lives under `/api/...`).

## Use

- Browser: open <http://127.0.0.1:8000/> and manage recipes, the week plan and the
  shopping list.
- JSON API examples:

```sh
curl http://127.0.0.1:8000/api/recipes
curl http://127.0.0.1:8000/api/weeks/2024-01-01/plan
curl http://127.0.0.1:8000/api/weeks/2024-01-01/shopping-list
```

Recipes, plan entries and manual shopping-list items are stored in the SQLite file
`/data/planner.db` inside the named volume `planner-data`, so they survive restarts and
`./run.sh stop`.

## Change settings

Settings are environment variables (see `config.example`). Copy it to `.env` next to
`deploy/docker-compose.yml` or export the variables before starting:

- `PORT` - port on this machine (default `8000`). The container port stays `8000`.
- `RECIPE_DB_PATH` - SQLite file path inside the container (default `/data/planner.db`).

Example: `PORT=9000 ./run.sh` serves the app on <http://127.0.0.1:9000/>.

## Stop

```sh
./run.sh stop
```

The data volume is kept, so your recipes stay. To remove it as well, run
`docker volume rm deploy_planner-data` (the exact name is printed by `docker volume ls`).
