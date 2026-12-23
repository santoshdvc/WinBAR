"""Shared state between the FastAPI WebSocket server and the Tkinter host UI.

The UI runs on the main thread while connections live on uvicorn's asyncio
loop. Frames flow UI -> loop through publish_frame(); UI-bound events flow
through a thread-safe queue.Queue polled by Tk.
"""

from __future__ import annotations

import asyncio
import hmac
import itertools
import json
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from . import PROTOCOL_VERSION, VERSION


@dataclass
class Client:
    id: int
    name: str
    width: int
    height: int
    link: str
    remote: str
    connected_at: float = field(default_factory=time.time)
    android: str = ""
    app_version: str = ""
    frames_sent: int = 0
    bytes_sent: int = 0
    control_queue: asyncio.Queue = field(default_factory=asyncio.Queue, repr=False)

    def snapshot(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "width": self.width,
            "height": self.height,
            "link": self.link,
            "remote": self.remote,
            "connected_at": self.connected_at,
            "android": self.android,
            "app_version": self.app_version,
            "frames_sent": self.frames_sent,
            "bytes_sent": self.bytes_sent,
        }


class Hub:
    """Thread-safe bridge between the WebSocket server and the host UI."""

    def __init__(
        self,
        pin: str,
        hostname: str,
        version: str = VERSION,
        events: "queue.Queue[tuple] | None" = None,
    ) -> None:
        self.pin = str(pin)
        self.hostname = hostname
        self.version = version
        self.events: queue.Queue = events if events is not None else queue.Queue()
        self.port = 8765
        self.clients: dict[int, Client] = {}
        self.loop: asyncio.AbstractEventLoop | None = None
        self.latest_frame: bytes | None = None
        self.seq = 0
        self.touch_enabled = False
        self.hotspots: list[dict[str, Any]] = []
        self._hotspots_blob = "[]"
        self.scene_title = "Command Center"
        self.frames_published = 0
        self._event: asyncio.Event | None = None
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    # ----------------------------------------------------------- lifecycle
    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        self._event = asyncio.Event()

    def detach_loop(self) -> None:
        self.loop = None
        self._event = None

    # --------------------------------------------------------------- auth
    def check_pin(self, candidate: str | None) -> bool:
        if candidate is None:
            return False
        return hmac.compare_digest(str(candidate).strip(), self.pin)

    # ------------------------------------------------------------- clients
    def register(self, name: str, width: int, height: int, link: str, remote: str) -> Client:
        client = Client(
            id=next(self._ids),
            name=name or "Android display",
            width=width,
            height=height,
            link=link,
            remote=remote,
        )
        with self._lock:
            self.clients[client.id] = client
        self._emit("clients", self.snapshot())
        return client

    def unregister(self, client: Client) -> None:
        with self._lock:
            self.clients.pop(client.id, None)
        self._emit("clients", self.snapshot())

    def update_client(self, client: Client, hello: dict[str, Any]) -> None:
        device = str(hello.get("device") or "").strip()
        if device:
            client.name = device[:40]
        client.android = str(hello.get("android") or "")[:24]
        client.app_version = str(hello.get("app") or "")[:16]
        try:
            w, h = int(hello.get("w") or 0), int(hello.get("h") or 0)
            if 320 <= w <= 5000 and 320 <= h <= 5000:
                client.width, client.height = w, h
        except (TypeError, ValueError):
            pass
        self._emit("clients", self.snapshot())

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            clients = sorted(self.clients.values(), key=lambda c: c.connected_at)
            return [c.snapshot() for c in clients]

    @property
    def client_count(self) -> int:
        with self._lock:
            return len(self.clients)

    def first_client(self) -> Client | None:
        with self._lock:
            clients = sorted(self.clients.values(), key=lambda c: c.connected_at)
            return clients[0] if clients else None

    # -------------------------------------------------------------- frames
    def publish_frame(self, jpeg: bytes) -> None:
        """Called from the Tk thread; wakes every waiting WebSocket sender."""
        self.latest_frame = jpeg
        self.seq += 1
        self.frames_published += 1
        loop = self.loop
        if loop is None or self.client_count == 0:
            return
        try:
            loop.call_soon_threadsafe(self._wake)
        except RuntimeError:
            pass  # loop closed while shutting down

    def _wake(self) -> None:
        if self._event is not None:
            event, self._event = self._event, asyncio.Event()
            event.set()

    async def next_frame(self, after_seq: int, timeout: float = 0.35) -> tuple[int, bytes | None]:
        """Wait for a frame newer than after_seq, or time out."""
        if self.seq <= after_seq and self._event is not None:
            event = self._event
            try:
                await asyncio.wait_for(event.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                pass
        if self.seq > after_seq and self.latest_frame is not None:
            return self.seq, self.latest_frame
        return after_seq, None

    # -------------------------------------------------------------- control
    def send_control(self, payload: dict[str, Any]) -> None:
        """Queue a JSON control message for every connected display."""
        text = json.dumps(payload, separators=(",", ":"))
        loop = self.loop
        if loop is None:
            return

        def _put() -> None:
            with self._lock:
                clients = list(self.clients.values())
            for client in clients:
                client.control_queue.put_nowait(text)

        try:
            loop.call_soon_threadsafe(_put)
        except RuntimeError:
            pass

    def set_touch_enabled(self, enabled: bool) -> None:
        self.touch_enabled = bool(enabled)
        self.send_control({"type": "touch_mode", "enabled": self.touch_enabled})

    # ------------------------------------------------------------ hotspots
    @staticmethod
    def clean_hotspots(hotspots: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        """Normalise hotspot rects to clamped 0..1 coordinates with short ids."""
        result: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in hotspots or []:
            if not isinstance(item, dict):
                continue
            hid = str(item.get("id") or "").strip()[:40]
            if not hid or hid in seen:
                continue
            try:
                x = float(item.get("x", 0.0))
                y = float(item.get("y", 0.0))
                w = float(item.get("w", 0.0))
                h = float(item.get("h", 0.0))
            except (TypeError, ValueError):
                continue
            x = max(0.0, min(1.0, x))
            y = max(0.0, min(1.0, y))
            w = max(0.0, min(1.0 - x, w))
            h = max(0.0, min(1.0 - y, h))
            if w <= 0.0 or h <= 0.0:
                continue
            seen.add(hid)
            result.append(
                {
                    "id": hid,
                    "x": round(x, 5),
                    "y": round(y, 5),
                    "w": round(w, 5),
                    "h": round(h, 5),
                }
            )
        return result

    def set_hotspots(self, hotspots: list[dict[str, Any]] | None) -> None:
        """Publish the current tap targets; broadcasts only when they change."""
        clean = self.clean_hotspots(hotspots)
        blob = json.dumps(clean, separators=(",", ":"))
        if blob == self._hotspots_blob:
            return
        self._hotspots_blob = blob
        self.hotspots = clean
        self.send_control({"type": "hotspots", "items": clean})

    def hotspots_message(self) -> dict[str, Any]:
        """The control message a freshly connected display should receive."""
        return {"type": "hotspots", "items": self.hotspots}

    def _emit(self, kind: str, payload: Any) -> None:
        try:
            self.events.put_nowait((kind, payload))
        except Exception:
            pass

    def emit(self, kind: str, payload: Any) -> None:
        self._emit(kind, payload)
