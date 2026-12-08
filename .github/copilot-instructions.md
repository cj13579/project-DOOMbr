# Repository instructions

## Project overview

This is a local browser application that runs a vendored Chocolate Doom
WebAssembly build. The application files and runtime assets live at the
repository root; `index.html` is the game, not a redirect.

The page loads a Freedoom or user-selected WAD, creates the Emscripten virtual
filesystem, starts the engine with `callMain()`, and exposes game/UI state in
the browser. It does not require `SharedArrayBuffer`, Web Workers, COOP, or COEP.

## Build and local commands

Prepare the generated game assets (requires `bash`, `curl`, `unzip`, and
`sha256sum`):

```bash
./build.sh
```

The script downloads Freedoom 0.13.0, verifies release/archive and extracted
WAD checksums, and writes `wads/freedoom1.wad` and `wads/freedoom2.wad`. It is
idempotent. WAD files are intentionally excluded from Git.

For the containerized app, set `DOOM_WS_KEY` in the ignored root `.env`, then
run `docker compose up --build`. The image builds WADs; Compose bind-mounts
`data/` so container and local runs share the Parquet file. Compose exposes port
8000 only on host loopback. On Linux with non-1000 UID/GID, use
`DOOM_UID=$(id -u) DOOM_GID=$(id -g) docker compose up --build`.

Install the Python dependencies and start the game and telemetry collector:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
# Set DOOM_WS_KEY in the ignored repository-root .env before startup.
.venv/bin/python run.py
.venv/bin/python -m unittest test_server
```

Playwright tests:

```bash
npm install --no-package-lock
npx playwright install chromium
npm test
```

`npm test` runs `test-doom.js` against `http://localhost:8000/`. Start the local
server (`run.py`) first; the tests require its event collector endpoints. The same
smoke test can be run directly with `node test-doom.js`.

Run individual verification scripts against that server:

```bash
node --env-file=.env test-events.js
node --env-file=.env test-gameplay.js
```

The event and gameplay checks use `POST /events`, `GET /api/events`, and
`GET /ws/events`. Gameplay fixture variants:

```bash
DOOM_TEST_FIXTURE=1 node --env-file=.env test-gameplay.js
DOOM_TEST_EXIT=1 node --env-file=.env test-gameplay.js
DOOM_TEST_DEATH=1 node --env-file=.env test-gameplay.js
```

There is no lint command or separate unit-test framework in the repository.

## Architecture

- `index.html` contains the player UI, browser controls, WAD loading, Emscripten
  launch configuration, and IndexedDB save synchronization.
- `events.js` converts browser and instrumented-engine events into the local
  event protocol.
- `run.py` serves game files and exposes the local event collector, Parquet
  history, and WebSocket stream. The stream authenticates its first message
  using `DOOM_WS_KEY` from the environment or ignored root `.env`; it replies
  with `{"type":"authenticated"}` before sending events. `GET /api/events`
  requires `Authorization: Bearer <DOOM_WS_KEY>`; the game and `POST /events`
  do not require authentication. Reverse proxies must preserve Host and
  WebSocket upgrade headers; add exact browser origins to `DOOM_ALLOWED_ORIGINS`
  rather than trusting forwarded headers.
- `engine/chocolate-doom.js` is the generated Emscripten loader;
  `engine/chocolate-doom.wasm` is the engine binary.
- `engine/default.cfg` is installed in the engine virtual filesystem and
  persisted as `default.cfg` in IndexedDB.
- `wads/` is populated by `build.sh`.
- The Playwright scripts cover startup/rendering, event persistence/streaming,
  and instrumented gameplay behavior.

The engine is started by assigning `window.Module`, setting `locateFile`,
`preRun`, and `onRuntimeInitialized`, then loading
`./engine/chocolate-doom.js`. `preRun` installs the selected WAD and restores
saves/configuration into Emscripten `FS`; `onRuntimeInitialized` calls
`callMain()` with `-iwad`, `-window`, `-nogui`, `-nomusic`, and
`-config default.cfg`.

## Key conventions

- Keep engine and WAD URLs relative to the repository-root app, such as
  `./engine/...` and `./wads/...`.
- Do not rebuild or hand-edit `engine/chocolate-doom.js` or `.wasm` without the
  Emscripten source/build context. `engine/README.md` documents their provenance
  and the local instrumentation.
- WAD loading validates the first four bytes as `IWAD` or `PWAD`. Custom WADs
  stay in the browser and are not uploaded.
- Keep save persistence aligned with IndexedDB database `DOOM_SAVES_DB`, store
  `saves`, save directory `/libsdl/doom-ws-wasm/savegames`, and `default.cfg`.
- `window.__DOOM_RUNNING__` is the runtime readiness flag used by browser tests.
  Dispatch `doom-engine-started` after `callMain()` succeeds; instrumented
  gameplay uses `doom-gameplay`.
- Telemetry collection is best-effort and must not block or break gameplay.
  It is enabled by default; `?telemetry_test=1` marks test sessions. Changes to
  event payloads need corresponding updates to `events.js` and `run.py`.
- Browser tests use port 8000, `#btn-start`, `#canvas`, and
  `window.__DOOM_RUNNING__`; keep these stable or update tests alongside the UI.
- `telemetry_test=1` labels collected sessions `automated_test`; ordinary
  sessions are `interactive`.
