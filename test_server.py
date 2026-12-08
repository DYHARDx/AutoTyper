import asyncio
import json
import socket
import threading
import time
import urllib.request
from unittest.mock import patch

import uvicorn
import websockets

from server import create_app, is_same_wifi_lan


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def run_ws_checks(port: int) -> None:
    # Invalid token should be rejected
    try:
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws?token=wrong") as ws:
            await ws.recv()
            assert False, "Expected WebSocket rejection for invalid token"
    except Exception:
        pass

    # Valid token should connect and handle events
    async with websockets.connect(f"ws://127.0.0.1:{port}/ws?token=test123") as ws:
        ready = json.loads(await ws.recv())
        assert ready == {"type": "ready"}

        await ws.send(json.dumps({"type": "ping", "ts": 42}))
        assert json.loads(await ws.recv()) == {"type": "pong", "ts": 42}

        for msg in (
            {"type": "move", "dx": 12.5, "dy": -4.2},
            {"type": "scroll", "dx": 0, "dy": -2.0},
            {"type": "click", "button": "left", "count": 1},
            {"type": "mouse_down", "button": "left"},
            {"type": "mouse_up", "button": "left"},
            {"type": "text", "text": "hello"},
            {"type": "human_text", "text": "hi there", "delay_ms": 10},
            {"type": "cancel_typing"},
            {"type": "key", "key": "c", "modifiers": ["ctrl"]},
        ):
            await ws.send(json.dumps(msg))

        await ws.send(json.dumps({"type": "ping", "ts": 99}))
        assert json.loads(await ws.recv()) == {"type": "pong", "ts": 99}


def test_server_end_to_end() -> None:
    assert is_same_wifi_lan("192.168.1.42", "192.168.1.10") is True
    assert is_same_wifi_lan("192.168.2.42", "192.168.1.10") is False
    assert is_same_wifi_lan("8.8.8.8", "192.168.1.10") is False
    assert is_same_wifi_lan("127.0.0.1", "192.168.1.10") is True

    port = find_free_port()
    with patch("server.MouseController"), patch("server.KeyboardController"):
        app = create_app(token="test123", port=port)
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
        srv = uvicorn.Server(config)
        thread = threading.Thread(target=srv.run, daemon=True)
        thread.start()

        # Wait for server startup
        for _ in range(50):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as resp:
                    if resp.status == 200:
                        break
            except Exception:
                time.sleep(0.1)
        else:
            raise RuntimeError("Server did not start in time")

        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as resp:
                health = json.loads(resp.read().decode("utf-8"))
                assert health == {"status": "ok", "clients": 0, "auth_required": True}

            for path in ("/", "/manifest.json", "/sw.js", "/icon.svg", "/styles.css", "/app.js", "/qr", "/qr.svg"):
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as resp:
                    assert resp.status == 200, f"{path} returned {resp.status}"

            asyncio.run(run_ws_checks(port))
        finally:
            srv.should_exit = True
            thread.join(timeout=5)

    print("ALL_TESTS_PASSED")


if __name__ == "__main__":
    test_server_end_to_end()
