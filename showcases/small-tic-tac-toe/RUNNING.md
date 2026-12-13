# Running the tic-tac-toe web app

This is a local, browser-based two-player tic-tac-toe game. `src/server.js` is a
tiny dependency-free Node.js server that serves `src/index.html` plus the
TypeScript game modules (Node strips the types before they reach the browser).

Everything runs in one Docker service, `local-browser` (components: `Web`, `Core`).

## Start it

```sh
./run.sh
```

This builds the image and starts the service in the background on
<http://127.0.0.1:8000/>. Open that address in a browser and play: click any
square, X starts, and "New game" resets the board.

## Use it

- Left/bottom indicator shows whose turn it is, or the result of the game.
- Click a square to place your symbol; occupied squares are ignored.
- The winning line is highlighted; "New game" clears the board.

## Change settings

Copy `config.example` to `.env` in the project root (or export the variables in
your shell) before running:

| Variable  | Default   | Meaning                                                     |
| --------- | --------- | ----------------------------------------------------------- |
| `PORT`    | `8000`    | Port on **this machine** only; the container always uses 8000 |
| `HOST`    | `0.0.0.0` | Interface the server binds to inside the container          |
| `DATA_DIR`| `/data`   | Data folder inside the container, backed by the `game-data` named volume |

Example: `PORT=9000 ./run.sh` then open <http://127.0.0.1:9000/>.

## Stop it

```sh
./run.sh stop
```

Data written under `/data` lives in the named Docker volume `game-data` and
survives restarts. Remove it with `docker volume rm` if you want a clean slate.
