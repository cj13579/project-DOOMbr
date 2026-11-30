# WebAssembly Chocolate Doom Engine

This directory contains the vendored WebAssembly port of **Chocolate Doom**.

## Local telemetry build

The active engine has been rebuilt with gameplay-event instrumentation from the
local `doom-wasm-source` checkout at the upstream commit below, using Emscripten
3.1.45. The original, unmodified engine is retained in `original/`. The source
changes and `build-instrumented-engine.sh` in the parent workspace are needed to
rebuild this local demo; the upstream source URL alone does not include them.

The instrumented engine emits level start/completion, player damage/death,
pickup, and monster-death events. Pickup sprite IDs and monster type IDs are
engine enum values, not descriptive names. Monster deaths include whether the
engine credited the console player; in single-player, the game's kill count can
also include monsters killed by other monsters. Built-in demo playback is
excluded. Events use the in-game episode, map, and level tic.

The local collector writes `doom-events.parquet` in the parent workspace.
Interactive sessions are marked `interactive`; the supplied browser tests use
`automated_test`. Records created before this field was added have a null session kind.
Event delivery is best-effort, and the footer reports collection failures.
On the first start without a Parquet file, the collector imports
`doom-events.jsonl` if present and leaves the original file untouched. It does
not continue writing to JSONL.

Parquet has one row per event. Common columns include `session_id`,
`session_kind`, `sequence`, `timestamp` (UTC timestamp), and `type`; event
details such as `health`, `damage`, `episode`, and `map` are separate nullable
columns. To keep the single file readable between events, each accepted event
atomically replaces the whole file. This is suitable for the local demo, not
large-scale or high-rate collection.

### Reading events locally

The collector also provides:

* `GET http://127.0.0.1:8000/api/events` returns the complete Parquet history
  as `{"events": [...]}` (including test sessions and older unlabelled records).
  There is no pagination, so response size grows with the log.
* `ws://127.0.0.1:8000/ws/events` sends one JSON event per message for events
  recorded **after** the client connects. It is read-only and does not replay
  history. Slow or disconnected clients can miss events; use REST to recover.

```bash
curl -s http://127.0.0.1:8000/api/events
```

In the game page's browser console:

```js
const stream = new WebSocket("ws://127.0.0.1:8000/ws/events");
stream.onmessage = event => console.log(JSON.parse(event.data));
```

To restart the collector from the parent workspace:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python doom-event-server.py
```

If `python3 -m venv` reports that `ensurepip` is unavailable and `uv` is
installed, run `uv pip install --python .venv/bin/python -r requirements.txt`
instead of the `.venv/bin/pip` command.

The server binds to all interfaces, as configured for this local demo, but
accepts only the `localhost:8000` and `127.0.0.1:8000` Host headers and enforces
same-origin checks for browser requests. These checks are not authentication;
do not expose this development server to untrusted networks.

## Upstream Provenance

- **Upstream Repository**: [https://github.com/cloudflare/doom-wasm](https://github.com/cloudflare/doom-wasm)
- **Base Engine**: Chocolate Doom 3.0.0 ([https://www.chocolate-doom.org/](https://www.chocolate-doom.org/))
- **Upstream Commit Hash**: `65e0d3ae2ffa604155eebd96ed40da6567bd08f4`
- **License**: GNU General Public License v2.0 (GPL-2.0) — see `CHOCOLATE-DOOM-LICENSE.txt`

## Architecture & Characteristics

- **Single-Threaded**: Runs completely in a single WebAssembly thread without `SharedArrayBuffer` or `pthread`.
- **Zero COOP/COEP Requirements**: Works out-of-the-box on standard static hosting (such as GitHub Pages) without needing special HTTP headers or cross-origin isolation service workers.
- **Pure Open Source**: Does not contain or require any proprietary id Software files. Runs free and open-source game data such as Freedoom Phase 1, Freedoom Phase 2, and user-provided custom WADs.

## Building from Source

To compile the engine yourself using Emscripten:

```bash
git clone https://github.com/cloudflare/doom-wasm.git
cd doom-wasm
git checkout 65e0d3ae2ffa604155eebd96ed40da6567bd08f4

# Prerequisites: emsdk, automake, autoconf, libtool
./scripts/build.sh
```

The resulting `websockets-doom.js` and `websockets-doom.wasm` correspond directly to `chocolate-doom.js` and `chocolate-doom.wasm`.
