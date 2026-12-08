import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer
import pyarrow.parquet as pq

from run import DEFAULT_EVENT_FILE, PORT_KEY, STORE_KEY, create_app, load_allowed_origins, load_ws_key, main


class CollectorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "events.parquet"
        self.client = TestClient(TestServer(create_app(self.path, ws_key=b"test-key", allowed_origins=())))
        await self.client.start_server()
        self.headers = {"Host": "localhost:8000", "Origin": "http://localhost:8000"}

    async def asyncTearDown(self):
        await self.client.close()
        self.directory.cleanup()

    async def test_event_is_streamed_and_persisted(self):
        socket = await self.client.ws_connect("/ws/events", headers=self.headers)
        await socket.send_json({"key": "test-key"})
        self.assertEqual(await socket.receive_json(timeout=2), {"type": "authenticated"})
        event = {
            "session_id": "session", "session_kind": "interactive", "sequence": 1,
            "timestamp": "2026-01-01T00:00:00.123Z", "type": "player_damaged",
            "detail": {"episode": 1, "map": 1, "level_tic": 7, "damage": 5, "health": 95, "armor": 0},
        }
        response = await self.client.post("/events", json=event, headers=self.headers)
        self.assertEqual(response.status, 204)
        self.assertEqual(await socket.receive_json(timeout=2), event)
        response = await self.client.get(
            "/api/events", headers={**self.headers, "Authorization": "Bearer test-key"}
        )
        self.assertEqual(response.status, 200)
        self.assertEqual(await response.json(), {"events": [event]})
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        row = pq.read_table(self.path).to_pylist()[0]
        self.assertEqual(row["damage"], 5)
        self.assertEqual(row["health"], 95)
        await socket.close()

        restarted = create_app(self.path, ws_key=b"test-key", allowed_origins=())
        self.assertEqual(await restarted[STORE_KEY].history(), [event])

    async def test_history_requires_the_same_key(self):
        for authorization in (None, "Bearer wrong-key", "Basic test-key", "Bearer", "Bearer "):
            headers = dict(self.headers)
            if authorization is not None:
                headers["Authorization"] = authorization
            response = await self.client.get("/api/events", headers=headers)
            self.assertEqual(response.status, 401)
            self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertNotIn("events", await response.text())

        response = await self.client.head("/api/events", headers=self.headers)
        self.assertEqual(response.status, 401)
        response = await self.client.get(
            "/api/events", headers={**self.headers, "Authorization": "bearer test-key"}
        )
        self.assertEqual(await response.json(), {"events": []})

    async def test_unverified_socket_receives_no_events_and_bad_key_is_rejected(self):
        socket = await self.client.ws_connect("/ws/events", headers=self.headers)
        event = {
            "session_id": "session", "session_kind": "interactive", "sequence": 1,
            "timestamp": "2026-01-01T00:00:00.123Z", "type": "engine_started",
            "detail": {"selection": "freedoom1"},
        }
        response = await self.client.post("/events", json=event, headers=self.headers)
        self.assertEqual(response.status, 204)
        with self.assertRaises(asyncio.TimeoutError):
            await socket.receive(timeout=0.1)
        await socket.send_json({"key": "wrong-key"})
        message = await socket.receive(timeout=2)
        self.assertEqual(message.type, WSMsgType.CLOSE)
        self.assertEqual(message.data, 1008)
        await socket.close()

    async def test_missing_and_malformed_authentication_is_rejected(self):
        with patch("run.AUTH_TIMEOUT", 0.1):
            socket = await self.client.ws_connect("/ws/events", headers=self.headers)
            message = await socket.receive(timeout=2)
            self.assertEqual((message.type, message.data), (WSMsgType.CLOSE, 1008))
            await socket.close()
        socket = await self.client.ws_connect("/ws/events", headers=self.headers)
        await socket.send_str("not json")
        message = await socket.receive(timeout=2)
        self.assertEqual((message.type, message.data), (WSMsgType.CLOSE, 1008))
        await socket.close()

    async def test_invalid_requests_do_not_record_events(self):
        response = await self.client.post("/events", json={"type": "bad"}, headers=self.headers)
        self.assertEqual(response.status, 400)
        response = await self.client.get("/api/events", headers={"Host": "evil.example"})
        self.assertEqual(response.status, 403)
        response = await self.client.get(
            "/api/events", headers={"Host": "localhost:8000", "Origin": "http://evil.example"}
        )
        self.assertEqual(response.status, 403)
        self.assertFalse(self.path.exists())

    async def test_only_game_files_are_served(self):
        response = await self.client.get("/", headers=self.headers)
        self.assertEqual(response.status, 200)
        self.assertIn("DOOM", await response.text())
        response = await self.client.get("/run.py", headers=self.headers)
        self.assertEqual(response.status, 404)

    async def test_event_store_creates_missing_data_directory(self):
        path = Path(self.directory.name) / "data" / "events.parquet"
        app = create_app(path, ws_key=b"test-key", allowed_origins=())
        self.assertTrue(path.parent.is_dir())
        self.assertEqual(await app[STORE_KEY].history(), [])

    async def test_reverse_proxy_origins_and_websocket(self):
        app = create_app(self.path, ws_key=b"test-key", allowed_origins={"https://doom.example.test"})
        client = TestClient(TestServer(app))
        await client.start_server()
        try:
            headers = {"Host": "doom.example.test", "Origin": "https://doom.example.test"}
            response = await client.get("/", headers=headers)
            self.assertEqual(response.status, 200)
            response = await client.get("/api/events", headers=headers)
            self.assertEqual(response.status, 401)
            response = await client.get("/api/events", headers={**headers, "Authorization": "Bearer test-key"})
            self.assertEqual(response.status, 200)
            socket = await client.ws_connect("/ws/events", headers=headers)
            await socket.send_json({"key": "test-key"})
            self.assertEqual(await socket.receive_json(timeout=2), {"type": "authenticated"})
            event = {
                "session_id": "session", "session_kind": "interactive", "sequence": 1,
                "timestamp": "2026-01-01T00:00:00.123Z", "type": "engine_started",
                "detail": {"selection": "freedoom1"},
            }
            response = await client.post("/events", json=event, headers=headers)
            self.assertEqual(response.status, 204)
            self.assertEqual(await socket.receive_json(timeout=2), event)
            await socket.close()

            for bad_headers in (
                {"Host": "evil.example", "X-Forwarded-Host": "doom.example.test"},
                {"Host": "doom.example.test", "Origin": "http://doom.example.test"},
                {"Host": "doom.example.test", "Origin": "https://evil.example"},
                {"Host": "localhost:8000", "Origin": "https://doom.example.test"},
                {"Host": "doom.example.test", "Origin": "https://[invalid"},
            ):
                response = await client.get("/", headers=bad_headers)
                self.assertEqual(response.status, 403)
        finally:
            await client.close()


class KeyConfigurationTests(unittest.TestCase):
    def test_dotenv_and_environment_precedence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("DOOM_WS_KEY=from-file\n", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(load_ws_key(path), b"from-file")
            with patch.dict(os.environ, {"DOOM_WS_KEY": "from-env"}, clear=True):
                self.assertEqual(load_ws_key(path), b"from-env")

    def test_missing_or_empty_key_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            path = Path(directory) / ".env"
            with self.assertRaisesRegex(ValueError, "DOOM_WS_KEY"):
                load_ws_key(path)
            path.write_text("DOOM_WS_KEY=\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "DOOM_WS_KEY"):
                load_ws_key(path)

    def test_allowed_origins_from_dotenv_and_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("DOOM_ALLOWED_ORIGINS=https://doom.example.test\n", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(load_allowed_origins(path), {"https://doom.example.test"})
            with patch.dict(os.environ, {"DOOM_ALLOWED_ORIGINS": "http://localhost:9000,https://doom.example.test:8443"}, clear=True):
                self.assertEqual(load_allowed_origins(path), {"http://localhost:9000", "https://doom.example.test:8443"})
            for invalid in ("*", "https://*.example.test", "https://doom.example.test/path",
                            "https://user@doom.example.test", "https://doom.example.test:99999"):
                with patch.dict(os.environ, {"DOOM_ALLOWED_ORIGINS": invalid}, clear=True):
                    with self.assertRaisesRegex(ValueError, "Origins"):
                        load_allowed_origins(path)

    def test_server_options_select_bind_address_and_event_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.parquet"
            with patch.dict(os.environ, {"DOOM_WS_KEY": "test-key", "DOOM_ALLOWED_ORIGINS": ""}, clear=True):
                with patch("run.web.run_app") as run_app:
                    main(["--host", "0.0.0.0", "--port", "8123", "--event-file", str(path)])
            app = run_app.call_args.args[0]
            self.assertEqual(app[STORE_KEY].path, path)
            self.assertEqual(app[PORT_KEY], 8123)
            self.assertEqual(run_app.call_args.kwargs, {"host": "0.0.0.0", "port": 8123})

    def test_server_uses_data_directory_by_default(self):
        with patch.dict(os.environ, {"DOOM_WS_KEY": "test-key"}, clear=True):
            with patch("run.create_app") as create, patch("run.web.run_app"):
                main([])
        self.assertEqual(create.call_args.kwargs["event_file"], DEFAULT_EVENT_FILE)
        self.assertEqual(DEFAULT_EVENT_FILE.name, "doom-events.parquet")
        self.assertEqual(DEFAULT_EVENT_FILE.parent.name, "data")


if __name__ == "__main__":
    unittest.main()
