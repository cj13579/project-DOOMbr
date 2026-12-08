#!/usr/bin/env python3
"""Serve the game and collect local telemetry."""

import argparse
import asyncio
import hmac
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import WSCloseCode, web
from dotenv import dotenv_values
import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parent
DEFAULT_EVENT_FILE = ROOT / "data" / "doom-events.parquet"
AUTH_TIMEOUT = 5
DETAIL_FIELDS = {
    "selection": pa.string(), "code": pa.string(), "button": pa.int64(),
    "episode": pa.int64(), "map": pa.int64(), "level_tic": pa.int64(),
    "sprite_id": pa.int64(), "health": pa.int64(), "armor": pa.int64(),
    "monster_type_id": pa.int64(), "credited_to_player": pa.bool_(),
    "kill_count": pa.int64(), "damage": pa.int64(), "skill_id": pa.int64(),
    "kills": pa.int64(), "items": pa.int64(), "secrets": pa.int64(),
}
SCHEMA = pa.schema([
    ("session_id", pa.string()), ("session_kind", pa.string()),
    ("sequence", pa.int64()), ("timestamp", pa.timestamp("us", tz="UTC")),
    ("timestamp_text", pa.string()), ("type", pa.string()), ("detail_json", pa.string()),
    *DETAIL_FIELDS.items(),
])


def event_to_row(event):
    if not isinstance(event, dict):
        raise ValueError("event must be an object")
    if set(event) != {"session_id", "session_kind", "sequence", "timestamp", "type", "detail"}:
        raise ValueError("event has missing or unexpected fields")
    if not all(isinstance(event[key], str) and event[key] for key in
               ("session_id", "session_kind", "timestamp", "type")):
        raise ValueError("event identifiers and timestamp must be nonempty strings")
    if type(event["sequence"]) is not int or event["sequence"] < 1:
        raise ValueError("sequence must be a positive integer")
    if not isinstance(event["detail"], dict):
        raise ValueError("detail must be an object")
    try:
        timestamp = datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00"))
        if timestamp.utcoffset() is None:
            raise ValueError
    except ValueError as exc:
        raise ValueError("timestamp must include a timezone") from exc
    row = {
        key: event[key] for key in ("session_id", "session_kind", "sequence", "type")
    }
    row.update(timestamp=timestamp.astimezone(timezone.utc), timestamp_text=event["timestamp"],
               detail_json=json.dumps(event["detail"], allow_nan=False, separators=(",", ":")))
    for key, field_type in DETAIL_FIELDS.items():
        value = event["detail"].get(key)
        if value is not None:
            expected = bool if pa.types.is_boolean(field_type) else int if pa.types.is_integer(field_type) else str
            if type(value) is not expected:
                raise ValueError(f"detail.{key} has an invalid type")
        row[key] = value
    return row


class EventStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = asyncio.Lock()
        self.rows = pq.read_table(self.path, schema=SCHEMA).to_pylist() if self.path.exists() else []

    def write(self, rows):
        temporary = self.path.with_name(self.path.name + ".tmp")
        try:
            pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), temporary)
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)

    async def append(self, row):
        async with self.lock:
            rows = [*self.rows, row]
            await asyncio.to_thread(self.write, rows)
            self.rows = rows

    async def history(self):
        async with self.lock:
            return [{
                "session_id": row["session_id"], "session_kind": row["session_kind"],
                "sequence": row["sequence"], "timestamp": row["timestamp_text"],
                "type": row["type"], "detail": json.loads(row["detail_json"]),
            } for row in self.rows]


PORT_KEY = web.AppKey("port", int)
HOSTS_KEY = web.AppKey("allowed_hosts", set)
ORIGINS_KEY = web.AppKey("allowed_origins", set)
STORE_KEY = web.AppKey("store", EventStore)
SOCKETS_KEY = web.AppKey("sockets", set)
PENDING_SOCKETS_KEY = web.AppKey("pending_sockets", set)
WS_KEY = web.AppKey("ws_key", bytes)


def load_ws_key(env_file=ROOT / ".env"):
    file_values = dotenv_values(env_file)
    key = os.environ.get("DOOM_WS_KEY", file_values.get("DOOM_WS_KEY"))
    if not key or not key.strip():
        raise ValueError("Set DOOM_WS_KEY in the environment or the repository-root .env file")
    encoded = key.encode("utf-8")
    if len(encoded) > 1024:
        raise ValueError("DOOM_WS_KEY must not exceed 1024 UTF-8 bytes")
    return encoded


def normalize_origin(origin):
    try:
        parsed = urlsplit(origin)
        port = parsed.port
        if (parsed.scheme not in ("http", "https") or not parsed.hostname or
                parsed.username is not None or parsed.password is not None or
                parsed.path or parsed.query or parsed.fragment or
                "?" in origin or "#" in origin or "*" in parsed.netloc or
                parsed.netloc.endswith(":") or
                any(ord(char) <= 32 or ord(char) == 127 for char in origin) or
                (port is not None and port == 0)):
            raise ValueError
    except ValueError as exc:
        raise ValueError("Origins must be exact http(s)://host[:port] values") from exc
    return f"{parsed.scheme}://{parsed.netloc.lower()}"


def load_allowed_origins(env_file=ROOT / ".env"):
    file_values = dotenv_values(env_file)
    configured = os.environ.get("DOOM_ALLOWED_ORIGINS", file_values.get("DOOM_ALLOWED_ORIGINS")) or ""
    return {normalize_origin(origin.strip()) for origin in configured.split(",") if origin.strip()}


def key_matches(supplied, expected):
    if not isinstance(supplied, str):
        return False
    try:
        return hmac.compare_digest(supplied.encode("utf-8"), expected)
    except UnicodeEncodeError:
        return False


@web.middleware
async def local_origin_only(request, handler):
    host = request.headers.get("Host", "").lower()
    if host not in request.app[HOSTS_KEY]:
        raise web.HTTPForbidden(text="Invalid Host header")
    origin = request.headers.get("Origin")
    if origin:
        try:
            normalized = normalize_origin(origin)
        except ValueError as exc:
            raise web.HTTPForbidden(text="Invalid Origin header") from exc
        if normalized not in request.app[ORIGINS_KEY] or urlsplit(normalized).netloc != host:
            raise web.HTTPForbidden(text="Invalid Origin header")
    return await handler(request)


async def post_event(request):
    try:
        event = await request.json()
        row = event_to_row(event)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise web.HTTPBadRequest(text=f"Invalid event: {exc}") from exc
    try:
        await request.app[STORE_KEY].append(row)
    except (OSError, pa.ArrowException, OverflowError) as exc:
        logging.exception("Could not persist event")
        raise web.HTTPInternalServerError(text="Could not persist event") from exc
    for socket in list(request.app[SOCKETS_KEY]):
        try:
            await asyncio.wait_for(socket.send_json(event), timeout=1)
        except (ConnectionError, asyncio.TimeoutError, RuntimeError):
            logging.warning("Disconnecting slow or disconnected event subscriber")
            await socket.close()
            request.app[SOCKETS_KEY].discard(socket)
    return web.Response(status=204)


async def get_events(request):
    scheme, separator, key = request.headers.get("Authorization", "").partition(" ")
    if not separator or scheme.lower() != "bearer" or not key_matches(key, request.app[WS_KEY]):
        raise web.HTTPUnauthorized(
            text="Authentication required",
            headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
        )
    return web.json_response(
        {"events": await request.app[STORE_KEY].history()},
        headers={"Cache-Control": "no-store"},
    )


async def websocket_events(request):
    socket = web.WebSocketResponse(max_msg_size=4096)
    await socket.prepare(request)
    request.app[PENDING_SOCKETS_KEY].add(socket)
    try:
        try:
            message = await socket.receive(timeout=AUTH_TIMEOUT)
            auth = json.loads(message.data) if message.type == web.WSMsgType.TEXT else None
            supplied = auth.get("key") if isinstance(auth, dict) else None
            valid = key_matches(supplied, request.app[WS_KEY])
        except (asyncio.TimeoutError, ValueError):
            valid = False
        if not valid:
            await socket.close(code=WSCloseCode.POLICY_VIOLATION, message=b"Authentication failed")
            return socket
        await socket.send_json({"type": "authenticated"})
        request.app[PENDING_SOCKETS_KEY].discard(socket)
        request.app[SOCKETS_KEY].add(socket)
        async for message in socket:
            if message.type == web.WSMsgType.ERROR:
                logging.warning("Event WebSocket error: %s", socket.exception())
    finally:
        request.app[PENDING_SOCKETS_KEY].discard(socket)
        request.app[SOCKETS_KEY].discard(socket)
    return socket


async def game_file(request):
    paths = {
        "/": ROOT / "index.html",
        "/index.html": ROOT / "index.html",
        "/events.js": ROOT / "events.js",
        "/engine/chocolate-doom.js": ROOT / "engine/chocolate-doom.js",
        "/engine/chocolate-doom.wasm": ROOT / "engine/chocolate-doom.wasm",
        "/engine/default.cfg": ROOT / "engine/default.cfg",
        "/wads/freedoom1.wad": ROOT / "wads/freedoom1.wad",
        "/wads/freedoom2.wad": ROOT / "wads/freedoom2.wad",
    }
    path = paths.get(request.path)
    if path is None or not path.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(path)


async def close_sockets(app):
    for socket in list(app[SOCKETS_KEY] | app[PENDING_SOCKETS_KEY]):
        await socket.close(code=WSCloseCode.GOING_AWAY, message=b"Server shutting down")


def create_app(event_file=DEFAULT_EVENT_FILE, port=8000, *, ws_key=None, allowed_origins=None):
    key = load_ws_key() if ws_key is None else ws_key
    if not isinstance(key, bytes) or not key.strip() or len(key) > 1024:
        raise ValueError("WebSocket key must be nonempty and at most 1024 UTF-8 bytes")
    configured = load_allowed_origins() if allowed_origins is None else {
        normalize_origin(origin) for origin in allowed_origins
    }
    origins = {f"http://localhost:{port}", f"http://127.0.0.1:{port}"} | configured
    app = web.Application(middlewares=[local_origin_only], client_max_size=64 * 1024)
    app[PORT_KEY] = port
    app[HOSTS_KEY] = {urlsplit(origin).netloc for origin in origins}
    app[ORIGINS_KEY] = origins
    app[STORE_KEY] = EventStore(event_file)
    app[SOCKETS_KEY] = set()
    app[PENDING_SOCKETS_KEY] = set()
    app[WS_KEY] = key
    app.on_shutdown.append(close_sockets)
    app.router.add_post("/events", post_event)
    app.router.add_get("/api/events", get_events)
    app.router.add_get("/ws/events", websocket_events)
    app.router.add_get("/{path:.*}", game_file)
    return app


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Listening port (default: 8000)")
    parser.add_argument("--event-file", type=Path, default=DEFAULT_EVENT_FILE,
                        help="Parquet event file")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    try:
        app = create_app(event_file=args.event_file, port=args.port)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    web.run_app(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
