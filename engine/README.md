# WebAssembly Chocolate Doom Engine

This directory contains the vendored WebAssembly port of **Chocolate Doom**.

## Local telemetry build

The active engine was rebuilt with gameplay-event instrumentation from a local
`doom-wasm-source` checkout at the upstream commit below, using Emscripten
3.1.45. The instrumentation source and build script are not in this repository;
the upstream source URL alone does not include them.

The instrumented engine emits level start/completion, player damage/death,
pickup, and monster-death events. Pickup sprite IDs and monster type IDs are
engine enum values, not descriptive names. Monster deaths include whether the
engine credited the console player; in single-player, the game's kill count can
also include monsters killed by other monsters. Built-in demo playback is
excluded. Events use the in-game episode, map, and level tic.

The collector in `run.py` writes `data/doom-events.parquet` by default. Docker
Compose bind-mounts the same `data/` directory at `/data` in the container.
Interactive sessions are marked `interactive`; the supplied browser tests use
`?telemetry_test=1` and are marked `automated_test`.
Event delivery is best-effort, and the footer reports collection failures.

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
  Supply the same key as an `Authorization: Bearer <DOOM_WS_KEY>` header.
  Missing or invalid keys receive HTTP 401. There is no pagination, so response
  size grows with the log.
* `ws://127.0.0.1:8000/ws/events` requires authentication as the first message:
  send `{"key":"<DOOM_WS_KEY>"}` within five seconds, then wait for
  `{"type":"authenticated"}`. It sends one JSON event per message after
  authentication and does not replay history. Authentication failures close the
  socket with code 1008. Slow or disconnected clients can miss events; use REST
  to recover.

In the game page's browser console:

```js
const key = "YOUR_DOOM_WS_KEY";
const history = await fetch("/api/events", {
  headers: { Authorization: `Bearer ${key}` }
});
console.log(await history.json());

const protocol = location.protocol === "https:" ? "wss:" : "ws:";
const stream = new WebSocket(`${protocol}//${location.host}/ws/events`);
stream.onopen = () => stream.send(JSON.stringify({ key }));
stream.onmessage = event => console.log(JSON.parse(event.data));
```

Set `DOOM_WS_KEY` in the ignored repository-root `.env` file before starting
the game and collector (see the main README for setup):

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python run.py
```

The local server binds to loopback; Docker Compose binds inside the container
and publishes only to host loopback. Additional reverse-proxy origins must be
explicitly configured using `DOOM_ALLOWED_ORIGINS`; see the main README. Origin
and Host checks are not authentication. The game and `POST /events` remain
available without a key; use HTTPS and appropriate proxy access controls if
exposing them beyond loopback.

## Upstream Provenance

- **Upstream Repository**: [https://github.com/cloudflare/doom-wasm](https://github.com/cloudflare/doom-wasm)
- **Base Engine**: Chocolate Doom 3.0.0 ([https://www.chocolate-doom.org/](https://www.chocolate-doom.org/))
- **Upstream Commit Hash**: `65e0d3ae2ffa604155eebd96ed40da6567bd08f4`
- **License**: GNU General Public License v2.0 (GPL-2.0) — see `../CHOCOLATE-DOOM-LICENSE.txt`

## Architecture & Characteristics

- **Single-Threaded**: Runs completely in a single WebAssembly thread without `SharedArrayBuffer` or `pthread`.
- **Zero COOP/COEP Requirements**: Runs in standard browsers without special HTTP headers or cross-origin isolation service workers.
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

The resulting `websockets-doom.js` and `websockets-doom.wasm` are the upstream
engine artifacts; they do not contain this repository's gameplay instrumentation.
