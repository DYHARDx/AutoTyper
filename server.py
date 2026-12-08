from __future__ import annotations

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import io
import ipaddress
import os
from pathlib import Path
import random
import secrets
import socket
import sys
from typing import Any

from fastapi import FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pynput.keyboard import Controller as KeyboardController, Key
from pynput.mouse import Button, Controller as MouseController
import qrcode
import qrcode.image.svg
import uvicorn


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static" if (BASE_DIR / "static").is_dir() else BASE_DIR
FRONTEND_FILES = {
    "index.html": "text/html; charset=utf-8",
    "styles.css": "text/css; charset=utf-8",
    "app.js": "application/javascript; charset=utf-8",
    "manifest.json": "application/manifest+json; charset=utf-8",
    "sw.js": "application/javascript; charset=utf-8",
    "icon.svg": "image/svg+xml",
}

SPECIAL_KEYS: dict[str, Key] = {
    "enter": Key.enter,
    "return": Key.enter,
    "backspace": Key.backspace,
    "tab": Key.tab,
    "space": Key.space,
    "esc": Key.esc,
    "escape": Key.esc,
    "delete": Key.delete,
    "home": Key.home,
    "end": Key.end,
    "page_up": Key.page_up,
    "page_down": Key.page_down,
    "up": Key.up,
    "down": Key.down,
    "left": Key.left,
    "right": Key.right,
    "caps_lock": Key.caps_lock,
    "print_screen": Key.print_screen,
    "insert": Key.insert,
    "f1": Key.f1,
    "f2": Key.f2,
    "f3": Key.f3,
    "f4": Key.f4,
    "f5": Key.f5,
    "f6": Key.f6,
    "f7": Key.f7,
    "f8": Key.f8,
    "f9": Key.f9,
    "f10": Key.f10,
    "f11": Key.f11,
    "f12": Key.f12,
    "media_play_pause": Key.media_play_pause,
    "media_volume_up": Key.media_volume_up,
    "media_volume_down": Key.media_volume_down,
    "media_volume_mute": Key.media_volume_mute,
}

MODIFIER_KEYS: dict[str, Key] = {
    "ctrl": Key.ctrl,
    "control": Key.ctrl,
    "alt": Key.alt,
    "shift": Key.shift,
    "win": Key.cmd,
    "cmd": Key.cmd,
    "meta": Key.cmd,
}

MOUSE_BUTTONS: dict[str, Button] = {
    "left": Button.left,
    "right": Button.right,
    "middle": Button.middle,
}


def get_local_ip() -> str:
    """Detect the PC's primary local network IPv4 address."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    finally:
        sock.close()

    try:
        hostname = socket.gethostname()
        ip = socket.gethostbyname(hostname)
        if ip:
            return ip
    except OSError:
        pass
    return "127.0.0.1"


def is_same_wifi_lan(client_host: str | None, server_ip: str) -> bool:
    """Allow only localhost or devices on the same local Wi-Fi/LAN subnet."""
    if not client_host:
        return False
    if client_host in ("127.0.0.1", "::1", "localhost"):
        return True
    try:
        client_addr = ipaddress.ip_address(client_host)
        server_addr = ipaddress.ip_address(server_ip)
    except ValueError:
        return False

    if client_addr.is_loopback:
        return True
    if not (client_addr.is_private and isinstance(client_addr, ipaddress.IPv4Address)):
        return False
    if server_addr.is_loopback or not isinstance(server_addr, ipaddress.IPv4Address):
        return True
    same_subnet = ipaddress.ip_network(f"{server_addr}/24", strict=False)
    return client_addr in same_subnet


class InputController:
    """Thread-safe wrapper around pynput mouse and keyboard controllers."""

    def __init__(self) -> None:
        self.mouse = MouseController()
        self.keyboard = KeyboardController()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="input")
        self._move_rem_x = 0.0
        self._move_rem_y = 0.0
        self._scroll_rem_x = 0.0
        self._scroll_rem_y = 0.0
        self._typing_task: asyncio.Task[None] | None = None
        self._typing_cancel = asyncio.Event()

    def shutdown(self) -> None:
        self._typing_cancel.set()
        self._executor.shutdown(wait=False)

    def _move_sync(self, dx: float, dy: float) -> None:
        self._move_rem_x += dx
        self._move_rem_y += dy
        ix = int(self._move_rem_x)
        iy = int(self._move_rem_y)
        self._move_rem_x -= ix
        self._move_rem_y -= iy
        if ix != 0 or iy != 0:
            self.mouse.move(ix, iy)

    def _scroll_sync(self, dx: float, dy: float) -> None:
        self._scroll_rem_x += dx
        self._scroll_rem_y += dy
        ix = int(self._scroll_rem_x)
        iy = int(self._scroll_rem_y)
        self._scroll_rem_x -= ix
        self._scroll_rem_y -= iy
        if ix != 0 or iy != 0:
            self.mouse.scroll(ix, iy)

    def _click_sync(self, button_name: str, count: int) -> None:
        btn = MOUSE_BUTTONS.get(button_name, Button.left)
        self.mouse.click(btn, max(1, min(count, 3)))

    def _mouse_press_sync(self, button_name: str, down: bool) -> None:
        btn = MOUSE_BUTTONS.get(button_name, Button.left)
        if down:
            self.mouse.press(btn)
        else:
            self.mouse.release(btn)

    def _type_sync(self, text: str) -> None:
        if text:
            self.keyboard.type(text)

    def _type_char_sync(self, ch: str) -> None:
        if ch == "\n":
            self.keyboard.tap(Key.enter)
        elif ch == "\t":
            self.keyboard.tap(Key.tab)
        else:
            self.keyboard.type(ch)

    async def _human_type_async(self, text: str, base_delay_ms: float = 85.0) -> None:
        loop = asyncio.get_running_loop()
        min_d = max(0.02, (base_delay_ms * 0.55) / 1000.0)
        max_d = max(min_d + 0.02, (base_delay_ms * 1.45) / 1000.0)
        for ch in text:
            if self._typing_cancel.is_set():
                break
            await loop.run_in_executor(self._executor, self._type_char_sync, ch)
            delay = random.uniform(min_d, max_d)
            if ch in ".!?,;:":
                delay += random.uniform(0.08, 0.22)
            elif ch == " ":
                delay += random.uniform(0.02, 0.07)
            elif ch == "\n":
                delay += random.uniform(0.12, 0.28)
            elif random.random() < 0.05:
                delay += random.uniform(0.08, 0.18)
            await asyncio.sleep(delay)

    def cancel_human_typing(self) -> None:
        self._typing_cancel.set()
        if self._typing_task and not self._typing_task.done():
            self._typing_task.cancel()

    def _key_sync(self, key_name: str, modifiers: list[str]) -> None:
        normalized = key_name.lower()
        target: Key | str | None = SPECIAL_KEYS.get(normalized)
        if target is None and len(key_name) == 1:
            target = key_name
        if target is None:
            return

        mod_keys = [MODIFIER_KEYS[m.lower()] for m in modifiers if m.lower() in MODIFIER_KEYS]
        for mod in mod_keys:
            self.keyboard.press(mod)
        try:
            self.keyboard.tap(target)
        finally:
            for mod in reversed(mod_keys):
                self.keyboard.release(mod)

    async def handle_event(self, payload: dict[str, Any]) -> None:
        loop = asyncio.get_running_loop()
        ev_type = payload.get("type")

        if ev_type == "move":
            dx = float(payload.get("dx", 0.0))
            dy = float(payload.get("dy", 0.0))
            await loop.run_in_executor(self._executor, self._move_sync, dx, dy)
        elif ev_type == "scroll":
            dx = float(payload.get("dx", 0.0))
            dy = float(payload.get("dy", 0.0))
            await loop.run_in_executor(self._executor, self._scroll_sync, dx, dy)
        elif ev_type == "click":
            button = str(payload.get("button", "left"))
            count = int(payload.get("count", 1))
            await loop.run_in_executor(self._executor, self._click_sync, button, count)
        elif ev_type == "mouse_down":
            button = str(payload.get("button", "left"))
            await loop.run_in_executor(self._executor, self._mouse_press_sync, button, True)
        elif ev_type == "mouse_up":
            button = str(payload.get("button", "left"))
            await loop.run_in_executor(self._executor, self._mouse_press_sync, button, False)
        elif ev_type == "text":
            text = str(payload.get("text", ""))
            await loop.run_in_executor(self._executor, self._type_sync, text)
        elif ev_type == "human_text":
            text = str(payload.get("text", ""))
            delay_ms = float(payload.get("delay_ms", 85.0))
            self.cancel_human_typing()
            self._typing_cancel.clear()
            if text:
                self._typing_task = asyncio.create_task(self._human_type_async(text, delay_ms))
        elif ev_type == "cancel_typing":
            self.cancel_human_typing()
        elif ev_type == "key":
            key_name = str(payload.get("key", ""))
            modifiers = payload.get("modifiers") or []
            if not isinstance(modifiers, list):
                modifiers = []
            await loop.run_in_executor(
                self._executor,
                self._key_sync,
                key_name,
                [str(m) for m in modifiers],
            )


def create_app(token: str | None = None, port: int = 8765) -> FastAPI:
    controller = InputController()
    active_connections: set[WebSocket] = set()
    server_token = token if token is not None else os.environ.get("PC_REMOTE_TOKEN") or secrets.token_urlsafe(4)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        controller.shutdown()

    app = FastAPI(title="PC Remote", lifespan=lifespan)
    app.state.token = server_token
    app.state.port = port

    @app.middleware("http")
    async def wifi_lan_only_middleware(request: Request, call_next):
        client_host = request.client.host if request.client else None
        if not is_same_wifi_lan(client_host, get_local_ip()):
            return JSONResponse({"detail": "Only same Wi-Fi LAN devices allowed"}, status_code=403)
        return await call_next(request)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "clients": len(active_connections),
            "auth_required": bool(server_token),
        }

    @app.get("/qr.svg")
    async def qr_svg() -> Response:
        ip = get_local_ip()
        url = f"http://{ip}:{app.state.port}/"
        if server_token:
            url += f"?token={server_token}"
        qr = qrcode.QRCode(border=2, box_size=8)
        qr.add_data(url)
        qr.make(fit=True)
        img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
        buf = io.BytesIO()
        img.save(buf)
        return Response(content=buf.getvalue(), media_type="image/svg+xml")

    @app.get("/qr", response_class=HTMLResponse)
    async def qr_page() -> str:
        ip = get_local_ip()
        url = f"http://{ip}:{app.state.port}/"
        if server_token:
            url += f"?token={server_token}"
        return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>PC Remote - Connect Phone</title>
  <style>
    :root {{ color-scheme: light dark; font-family: system-ui, sans-serif; }}
    body {{ margin: 0; min-height: 100dvh; display: grid; place-items: center; padding: 24px; }}
    main {{ max-width: 420px; width: 100%; text-align: center; padding: 24px; border-radius: 16px; border: 1px solid color-mix(in srgb, currentColor 18%, transparent); }}
    .qr-box {{ background: #fff; padding: 16px; border-radius: 12px; display: inline-block; margin: 16px 0; }}
    .qr-box img {{ display: block; width: 240px; height: 240px; }}
    code {{ display: block; padding: 10px 12px; border-radius: 8px; word-break: break-all; background: color-mix(in srgb, currentColor 8%, transparent); font-size: 0.9rem; }}
    p {{ opacity: 0.8; line-height: 1.5; }}
  </style>
</head>
<body>
  <main>
    <h1>PC Remote</h1>
    <p>Phone aur PC ko same Wi-Fi par rakhein, aur phone camera se ye QR code scan karein:</p>
    <div class="qr-box"><img src="/qr.svg" alt="QR Code to connect phone"></div>
    <code>{url}</code>
    <p>Connected devices: <strong>{len(active_connections)}</strong></p>
  </main>
</body>
</html>"""

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket, token: str | None = Query(default=None)) -> None:
        client_host = websocket.client.host if websocket.client else None
        if not is_same_wifi_lan(client_host, get_local_ip()):
            await websocket.close(code=1008, reason="Only same Wi-Fi LAN devices allowed")
            return
        if server_token and not secrets.compare_digest(token or "", server_token):
            await websocket.close(code=1008, reason="Invalid pairing token")
            return

        await websocket.accept()
        active_connections.add(websocket)
        try:
            await websocket.send_json({"type": "ready"})
            while True:
                data = await websocket.receive_json()
                if not isinstance(data, dict):
                    continue
                if data.get("type") == "ping":
                    await websocket.send_json({"type": "pong", "ts": data.get("ts")})
                    continue
                await controller.handle_event(data)
        except WebSocketDisconnect:
            pass
        finally:
            active_connections.discard(websocket)

    if (BASE_DIR / "static").is_dir():
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    else:
        @app.get("/")
        async def serve_root() -> FileResponse:
            return FileResponse(STATIC_DIR / "index.html", media_type="text/html; charset=utf-8")

        @app.get("/{filename}")
        async def serve_frontend_file(filename: str) -> Response:
            media_type = FRONTEND_FILES.get(filename)
            file_path = STATIC_DIR / filename
            if media_type and file_path.is_file():
                return FileResponse(file_path, media_type=media_type)
            return JSONResponse({"detail": "Not found"}, status_code=404)

    return app


def print_banner(ip: str, port: int, token: str) -> None:
    url = f"http://{ip}:{port}/" + (f"?token={token}" if token else "")
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make(fit=True)

    print("\n" + "=" * 54)
    print("  PC Remote Server Running")
    print("=" * 54)
    print(f"  Phone URL : {url}")
    print(f"  PC QR Page: http://127.0.0.1:{port}/qr")
    print("  Scan this QR code from your phone camera:")
    print("-" * 54)
    qr.print_ascii(invert=True)
    print("-" * 54)
    print("  Tip: Make sure Windows Firewall allows Python on port", port)
    print("=" * 54 + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="PC Remote FastAPI WebSocket Server")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument("--token", default=None, help="Custom pairing token")
    parser.add_argument("--no-auth", action="store_true", help="Disable pairing token check")
    args = parser.parse_args()

    token = "" if args.no_auth else (args.token or secrets.token_urlsafe(4))
    app = create_app(token=token, port=args.port)
    ip = get_local_ip()

    if sys.stdout.isatty():
        print_banner(ip, args.port, token)
    else:
        url = f"http://{ip}:{args.port}/" + (f"?token={token}" if token else "")
        print(f"PC Remote listening on {url} (QR page: http://127.0.0.1:{args.port}/qr)", flush=True)

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
