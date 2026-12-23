"""WebSocket streaming server + UDP discovery responder for WinBAR."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from . import PROTOCOL_VERSION, VERSION
from .config import DISCOVERY_PORT
from .hub import Client, Hub
from .netutil import local_ip_for


def _clamp_size(value: Any, fallback: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return fallback
    return max(320, min(5000, number))


def create_app(hub: Hub) -> FastAPI:
    """Build the FastAPI application around a Hub."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        hub.attach_loop(asyncio.get_running_loop())
        try:
            yield
        finally:
            hub.detach_loop()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/")
    async def index() -> JSONResponse:
        return JSONResponse(
            {
                "service": "winbar-host",
                "version": VERSION,
                "protocol": PROTOCOL_VERSION,
                "clients": hub.client_count,
                "scene": hub.scene_title,
            }
        )

    @app.get("/health")
    async def health() -> JSONResponse:
        return JSONResponse({"ok": True, "clients": hub.client_count, "frames": hub.frames_published})

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        params = websocket.query_params
        if not hub.check_pin(params.get("pin")):
            # Closing before accept makes Starlette/Uvicorn answer HTTP 403.
            await websocket.close(code=1008)
            return

        await websocket.accept()
        remote = websocket.client.host if websocket.client else ""
        link = "USB" if remote in ("127.0.0.1", "::1") else "Wi-Fi"
        name = (params.get("name") or "Android display").strip()[:40] or "Android display"
        client = hub.register(
            name=name,
            width=_clamp_size(params.get("w"), 2340),
            height=_clamp_size(params.get("h"), 1080),
            link=link,
            remote=remote,
        )
        try:
            await websocket.send_text(
                json.dumps(
                    {
                        "type": "welcome",
                        "host": hub.hostname,
                        "port": hub.port if hasattr(hub, "port") else 8765,
                        "version": hub.version,
                        "protocol": PROTOCOL_VERSION,
                        "scene": hub.scene_title,
                    },
                    separators=(",", ":"),
                )
            )
            client.control_queue.put_nowait(
                json.dumps({"type": "touch_mode", "enabled": hub.touch_enabled}, separators=(",", ":"))
            )
            client.control_queue.put_nowait(json.dumps(hub.hotspots_message(), separators=(",", ":")))
            sender = asyncio.create_task(_send_loop(websocket, hub, client))
            receiver = asyncio.create_task(_receive_loop(websocket, hub, client))
            done, pending = await asyncio.wait({sender, receiver}, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                # Consume exceptions so "Task exception was never retrieved" stays quiet.
                if not task.cancelled():
                    task.exception()
        except WebSocketDisconnect:
            pass
        except Exception as exc:  # pragma: no cover - defensive network handling
            hub.emit("log", f"Display connection error: {exc.__class__.__name__}")
        finally:
            hub.unregister(client)

    return app


async def _send_loop(websocket: WebSocket, hub: Hub, client: Client) -> None:
    after_seq = 0
    while True:
        # Control messages (touch mode, pong) take priority over video frames.
        while True:
            try:
                control = client.control_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            await websocket.send_text(control)
        seq, frame = await hub.next_frame(after_seq, timeout=0.35)
        if frame is not None:
            await websocket.send_bytes(frame)
            client.frames_sent += 1
            client.bytes_sent += len(frame)
            after_seq = seq


async def _receive_loop(websocket: WebSocket, hub: Hub, client: Client) -> None:
    while True:
        raw = await websocket.receive_text()
        try:
            message = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if not isinstance(message, dict):
            continue
        kind = message.get("type")
        if kind == "hello":
            hub.update_client(client, message)
        elif kind == "ping":
            client.control_queue.put_nowait('{"type":"pong"}')
        elif kind == "touch":
            if hub.touch_enabled:
                action = message.get("action")
                if action in ("tap", "down", "move", "up"):
                    hub.emit("touch", message)
        elif kind == "tap":
            # Hotspot taps always work, whether or not touch passthrough is on.
            hotspot_id = message.get("id")
            if isinstance(hotspot_id, str) and 0 < len(hotspot_id) <= 40:
                try:
                    x = max(0.0, min(1.0, float(message.get("x", 0.0))))
                    y = max(0.0, min(1.0, float(message.get("y", 0.0))))
                except (TypeError, ValueError):
                    continue
                hub.emit("tap", {"id": hotspot_id, "x": x, "y": y, "client": client.id})


class DiscoveryResponder(threading.Thread):
    """Answers WinBAR UDP discovery broadcasts from Android phones."""

    def __init__(self, port: int, discovery_port: int, name: str, events=None) -> None:
        super().__init__(name="winbar-discovery", daemon=True)
        self.port = port
        self.discovery_port = discovery_port
        self.hostname = name
        self.events = events
        self._stop_event = threading.Event()
        self._sock: socket.socket | None = None
        self.error: str | None = None

    def run(self) -> None:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("0.0.0.0", self.discovery_port))
            sock.settimeout(0.5)
            self._sock = sock
        except OSError as exc:
            self.error = str(exc)
            if self.events is not None:
                self.events.put_nowait(("log", f"Wi-Fi auto-discovery unavailable on UDP {self.discovery_port}"))
            return
        try:
            while not self._stop_event.is_set():
                try:
                    data, address = sock.recvfrom(2048)
                except socket.timeout:
                    continue
                except OSError:
                    break
                try:
                    request = json.loads(data.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    continue
                if not isinstance(request, dict):
                    continue
                if request.get("service") != "winbar" or request.get("type") != "discover":
                    continue
                reply = {
                    "service": "winbar",
                    "type": "host",
                    "name": self.hostname,
                    "host": local_ip_for(address[0]),
                    "port": self.port,
                    "pin": True,
                    "version": VERSION,
                }
                try:
                    sock.sendto(json.dumps(reply, separators=(",", ":")).encode("utf-8"), address)
                except OSError:
                    continue
        finally:
            try:
                sock.close()
            except OSError:
                pass

    def stop(self) -> None:
        self._stop_event.set()
        sock = self._sock
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


class HostServer:
    """Runs uvicorn in a background thread and (optionally) LAN discovery."""

    def __init__(
        self,
        hub: Hub,
        port: int = 8765,
        discovery_port: int = DISCOVERY_PORT,
        start_discovery: bool = True,
    ) -> None:
        self.hub = hub
        self.port = int(port)
        self.discovery_port = int(discovery_port)
        self.start_discovery = start_discovery
        self.hub.port = self.port  # type: ignore[attr-defined]
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self._discovery: DiscoveryResponder | None = None
        self._run_error: BaseException | None = None

    @staticmethod
    def _port_available(port: int) -> bool:
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False
        finally:
            probe.close()

    def start(self) -> None:
        if not self._port_available(self.port):
            raise RuntimeError(
                f"Port {self.port} is already in use. WinBAR may already be running — "
                "check the system tray (notification area), or close the other host / change the port."
            )
        app = create_app(self.hub)
        config = uvicorn.Config(
            app,
            host="0.0.0.0",
            port=self.port,
            log_level="error",
            access_log=False,
            lifespan="on",
            ws_ping_interval=20,
            ws_ping_timeout=20,
        )
        self._server = uvicorn.Server(config)
        # uvicorn tries to install signal handlers only in the main thread;
        # guard explicitly for older versions as well.
        self._server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self._thread = threading.Thread(target=self._run, name="winbar-server", daemon=True)
        self._thread.start()

        deadline = time.time() + 6.0
        while time.time() < deadline:
            if self.hub.loop is not None:
                break
            if not self._thread.is_alive():
                detail = f": {self._run_error}" if self._run_error else ""
                raise RuntimeError(f"Streaming server failed to start{detail}")
            time.sleep(0.02)
        if self.hub.loop is None:
            raise RuntimeError("Streaming server did not start in time.")

        if self.start_discovery:
            self._discovery = DiscoveryResponder(
                port=self.port,
                discovery_port=self.discovery_port,
                name=self.hub.hostname,
                events=self.hub.events,
            )
            self._discovery.start()

    def _run(self) -> None:
        try:
            assert self._server is not None
            self._server.run()
        except BaseException as exc:  # noqa: BLE001 - reported by start()/stop()
            self._run_error = exc

    def stop(self) -> None:
        if self._discovery is not None:
            self._discovery.stop()
            self._discovery.join(timeout=1.5)
            self._discovery = None
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=2.5)
            self._thread = None
        self._server = None
