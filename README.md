# DOOM in Browser (WebAssembly + Freedoom)

Run Chocolate Doom in a browser using a single-threaded WebAssembly engine and open-source Freedoom assets. The game, WAD files, saves, and configuration run locally in the browser. The local telemetry collector is documented in [`engine/README.md`](engine/README.md).

## Features

- Chocolate Doom WebAssembly engine with no `SharedArrayBuffer`, workers, or
  special cross-origin headers.
- Freedoom Phase 1 and Phase 2, plus local custom IWAD/PWAD upload.
- Keyboard, pointer-lock mouse, and mobile touch controls.
- Savegame and engine configuration persistence in IndexedDB.
- Local event collection for engine and gameplay events, with a WebSocket stream.

## Run with Docker Compose

Install Docker with the Compose plugin, and set `DOOM_WS_KEY` to a long random secret in file called `.env`:

```text
DOOM_WS_KEY=your-random-secret
```

You can generate a key with `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`. Then build and start the application:

```bash
docker compose up --build
```

Open `http://localhost:8000/`. The build, downloads, and verifies Freedoom WADs. Stop with Ctrl+C, or run `docker compose down` from another terminal.

Compose passes `.env` to the container at runtime; it is excluded from the build context. Port 8000 is published only on the host's loopback interface. The repository's `data/` directory is bind-mounted into the container, so local and container runs use the same `data/doom-events.parquet` file. Stop one server before starting the other. Browser saves remain in IndexedDB.

Compose runs as UID and GID 1000 by default so it can write to the mounted directory. On Linux, if your IDs differ, use:

```bash
DOOM_UID=$(id -u) DOOM_GID=$(id -g) docker compose up --build
```

Existing data in the old Docker named volume is not migrated automatically.

## Reverse proxy

If nginx serves the game at an address other than `http://localhost:8000`, add
the exact browser origin (scheme, hostname and any non-default port) to `.env`:

```text
DOOM_ALLOWED_ORIGINS=https://doom.example.com
```

For multiple origins, separate them with commas. Localhost remains allowed.
Environment variables take precedence over `.env`. Restart the local server or
recreate the Compose container with `docker compose up -d --build` after
changing the setting.

Forward the original Host header and WebSocket upgrade headers. For example,
with nginx on the same host as the app, add the following `map` in nginx's
`http` block and the `location` inside its TLS-enabled `server` block:

```nginx
map $http_upgrade $connection_upgrade {
    default upgrade;
    '' close;
}

server {
    # Configure your listen, server_name and TLS certificate here.
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
    }
}
```

If nginx is in another container, point `proxy_pass` at the app's reachable
service address on a shared Docker network instead of `127.0.0.1`. Serve the
app over HTTPS, and restrict access at the proxy: the game and `POST /events`
are unauthenticated. The allowlist is not a substitute for access controls.

## Run locally

### Prepare game assets

Requirements: `bash`, `curl`, `unzip`, and `sha256sum`.

```bash
./build.sh
```

The script downloads Freedoom 0.13.0, verifies the archive and extracted WAD checksums, and writes `wads/ freedoom1.wad` and `wads/freedoom2.wad`. It is idempotent; WAD files are generated locally and excluded from Git.

### Serve the app

Create a Python virtual environment and install the server dependencies:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

If `python3 -m venv` reports that `ensurepip` is unavailable, install the system's Python venv package, or use `uv pip install --python .venv/bin/python -r requirements.txt` if `uv` is available.

Set `DOOM_WS_KEY` to a long random secret in the repository-root `.env` file, for example `DOOM_WS_KEY=your-random-secret`. Generate a key with `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`. An existing environment variable takes precedence over `.env`. The server refuses to start without a nonempty key.

```bash
.venv/bin/python run.py
```

Open `http://localhost:8000/` to play. The server serves the game and collects telemetry by default. It listens only on `127.0.0.1:8000`; stop it with Ctrl+C. Events are stored in the ignored `data/doom-events.parquet` file. To keep history from an older local installation, stop the server and move its root-level `doom-events.parquet` into `data/`, provided no history file already exists there. Logs from the previously documented external collector are not imported automatically.

## Tests

Install the declared Playwright dependency and Chromium:

```bash
npm install --no-package-lock
npx playwright install chromium
```

Run the collector tests with `.venv/bin/python -m unittest test_server`. With `run.py` running on port 8000, run the browser checks:

```bash
npm test
node --env-file=.env test-events.js
node --env-file=.env test-gameplay.js
```

The event and gameplay tests need the same `DOOM_WS_KEY` as the server. `--env-file` requires Node.js 20.12 or newer; alternatively export the key in the test process's environment.

`npm test` runs the browser smoke test. All tests need `POST /events`; the event and gameplay tests additionally use `GET /api/events` and `GET /ws/events`. Gameplay fixture variants:

```bash
DOOM_TEST_FIXTURE=1 node --env-file=.env test-gameplay.js
DOOM_TEST_EXIT=1 node --env-file=.env test-gameplay.js
DOOM_TEST_DEATH=1 node --env-file=.env test-gameplay.js
```

The smoke test checks startup, WAD loading, WebAssembly execution, rendered canvas pixels, browser errors, and failed network requests.

## Project layout

- `index.html` and `events.js` are the browser application and telemetry client. 
- `run.py` serves the game and provides the local telemetry collector; 
- `Dockerfile` and `compose.yaml` build and run it in a container.
- `engine/` contains the vendored Emscripten loader, WebAssembly binary,
  configuration, and provenance/build notes.
- `wads/` is generated by `build.sh`.
- `test-doom.js`, `test-events.js`, and `test-gameplay.js` are Playwright browser
  checks.
- `CHOCOLATE-DOOM-LICENSE.txt` and `FREEDOOM-LICENSE.txt` contain the bundled
  engine and game-data licenses.

## Legal and licensing

- The Chocolate Doom WebAssembly port is based on [cloudflare/doom-wasm](https://github.com/cloudflare/doom-wasm), commit `65e0d3ae2ffa604155eebd96ed40da6567bd08f4`, and is licensed under GPL-2.0.
- Freedoom game data is licensed under BSD-3-Clause.
- This repository does not contain proprietary id Software binaries.
