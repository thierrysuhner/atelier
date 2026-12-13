# Running the Tennis and Badminton Club application

The whole application server (web front end, members and teams service, court booking
service, live score service, reminder job, backup job and the database) runs as one
container. Its data and backups live in named Docker volumes, so they survive restarts
and rebuilds.

## Start

```sh
./run.sh
```

Then open <http://127.0.0.1:8000/login> in your browser.

On the first start, an admin member is created from `ADMIN_EMAIL` and `ADMIN_PASSWORD`
(defaults: `admin@example.com` / `change-me-please`). Log in with those, change the
password, and create further members from the members page. The admin is only created
while the data volume is still empty.

## Use

- `/login`, `/password` – sign in and change your password
- `/members`, `/teams/new`, `/courts/new` – manage members, teams and courts
- `/bookings/new`, `/matches/...` – book courts and run matches
- `/scoreboard`, `/api/scoreboard` – live scores (the scoreboard page refreshes itself)
- `/fees/schedule`, `/fees/{memberId}/{year}` – fee schedules and fee records
- `/reminders` – outstanding reminders
- `/backup` and `POST /backup/restore` – daily backups and restoring one

The reminder job and the backup job run inside the same process (at 02:00 and 03:00).

## Health and smoke check

The smoke check of the deployment is `http:8000:/` (`se-env.smoke` label in
`deploy/docker-compose.yml`): the one web front end must answer `GET /` with HTTP 200
and the application page. `GET /` is the front end itself, so it needs no login and no
data; a deployment is healthy only when the front end answers at `/`
(REQ-022-AC1, REQ-022-AC2).

The same check runs as the container healthcheck of `application-server`, in-process
with Python (there is no `curl` in the image), every 15 seconds after a 30 second
start period. To look at it by hand:

```sh
curl -i http://127.0.0.1:8000/            # expect 200 and the app page
./run.sh                                  # then: docker compose -f deploy/docker-compose.yml ps
docker compose -f deploy/docker-compose.yml logs application-server
```

The `STATUS` column of `ps` shows `healthy` while `GET /` answers 200 with the page,
and `unhealthy` as soon as it does not.

## Change settings

Copy `config.example` to `.env` and edit it, or export the variables before starting:

- `PORT` – port on this machine (default `8000`); the program keeps port 8000 inside
- `ADMIN_EMAIL`, `ADMIN_PASSWORD` – first admin member on a fresh install

Changing `ADMIN_EMAIL`/`ADMIN_PASSWORD` has no effect once members exist. To start over,
remove the volumes:

```sh
docker compose -f deploy/docker-compose.yml down -v
```

## Stop

```sh
./run.sh stop
```
