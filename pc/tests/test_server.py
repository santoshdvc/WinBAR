import asyncio
import json
import queue
import socket
import time

import pytest
import websockets
from websockets.exceptions import InvalidStatus

from winbar.hub import Hub
from winbar.server import DiscoveryResponder, HostServer


def free_port(kind=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(predicate, timeout=2.0, interval=0.02):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


@pytest.fixture
def host_server():
    events: queue.Queue = queue.Queue()
    hub = Hub(pin="4821", hostname="TEST-PC", events=events)
    port = free_port()
    discovery_port = free_port(socket.SOCK_DGRAM)
    server = HostServer(hub, port=port, discovery_port=discovery_port, start_discovery=True)
    server.start()
    try:
        yield hub, port, discovery_port, events
    finally:
        server.stop()


def ws_url(port, **params):
    query = "&".join(f"{k}={v}" for k, v in params.items())
    return f"ws://127.0.0.1:{port}/ws" + (f"?{query}" if query else "")


def drain_touch(q: queue.Queue):
    """Return queued touch payloads, leaving other events in the queue."""
    touches = []
    kept = []
    while True:
        try:
            kind, payload = q.get_nowait()
        except queue.Empty:
            break
        if kind == "touch":
            touches.append(payload)
        else:
            kept.append((kind, payload))
    for item in kept:
        q.put_nowait(item)
    return touches


def test_health_and_root(host_server):
    import httpx

    hub, port, _discovery, _events = host_server
    root = httpx.get(f"http://127.0.0.1:{port}/", timeout=3).json()
    assert root["service"] == "winbar-host"
    assert root["clients"] == 0
    health = httpx.get(f"http://127.0.0.1:{port}/health", timeout=3).json()
    assert health["ok"] is True


def test_bad_pin_is_rejected_with_403(host_server):
    hub, port, _discovery, _events = host_server

    async def scenario():
        with pytest.raises(InvalidStatus) as info:
            async with websockets.connect(ws_url(port, pin="0000", name="Intruder")):
                pass
        return info.value

    exc = asyncio.run(scenario())
    assert exc.response.status_code == 403
    assert hub.client_count == 0


def test_missing_pin_is_rejected(host_server):
    hub, port, _discovery, _events = host_server

    async def scenario():
        with pytest.raises(InvalidStatus) as info:
            async with websockets.connect(ws_url(port, name="Intruder")):
                pass
        return info.value

    exc = asyncio.run(scenario())
    assert exc.response.status_code == 403
    assert hub.client_count == 0


def test_stream_hello_and_touch_mode(host_server):
    hub, port, _discovery, events = host_server

    async def scenario():
        url = ws_url(port, pin="4821", name="Android%20Phone", w=2340, h=1080)
        async with websockets.connect(url) as ws:
            welcome = json.loads(await asyncio.wait_for(ws.recv(), 3))
            assert welcome["type"] == "welcome"
            assert welcome["host"] == "TEST-PC"
            assert welcome["port"] == port
            assert welcome["protocol"] == 1
            touch_mode = json.loads(await asyncio.wait_for(ws.recv(), 3))
            assert touch_mode == {"type": "touch_mode", "enabled": False}
            hotspots = json.loads(await asyncio.wait_for(ws.recv(), 3))
            assert hotspots == {"type": "hotspots", "items": []}

            clients = hub.snapshot()
            assert len(clients) == 1
            assert clients[0]["name"] == "Android Phone"
            assert clients[0]["width"] == 2340 and clients[0]["height"] == 1080
            assert clients[0]["link"] == "USB"  # loopback connection in tests

            # hello renames the client and reports Android details
            await ws.send(json.dumps({"type": "hello", "device": "Pixel 7", "android": "13", "app": "1.0.0"}))
            for _ in range(40):
                if hub.snapshot()[0]["name"] == "Pixel 7":
                    break
                await asyncio.sleep(0.03)
            client = hub.snapshot()[0]
            assert client["name"] == "Pixel 7"
            assert client["android"] == "13"
            assert client["app_version"] == "1.0.0"

            # binary JPEG frames are delivered in order
            frame1 = b"\xff\xd8frame-one\xff\xd9"
            frame2 = b"\xff\xd8frame-two\xff\xd9"
            hub.publish_frame(frame1)
            assert await asyncio.wait_for(ws.recv(), 3) == frame1
            hub.publish_frame(frame2)
            assert await asyncio.wait_for(ws.recv(), 3) == frame2
            for _ in range(40):
                if hub.snapshot()[0]["frames_sent"] == 2:
                    break
                await asyncio.sleep(0.03)
            assert hub.snapshot()[0]["frames_sent"] == 2

            # touch messages are dropped while touch passthrough is off
            await ws.send(json.dumps({"type": "touch", "action": "tap", "x": 0.5, "y": 0.5}))
            await asyncio.sleep(0.2)
            assert drain_touch(events) == []

            # enabling touch broadcasts a control message and starts forwarding touches
            hub.set_touch_enabled(True)
            control = json.loads(await asyncio.wait_for(ws.recv(), 3))
            assert control == {"type": "touch_mode", "enabled": True}
            await ws.send(json.dumps({"type": "touch", "action": "tap", "x": 0.25, "y": 0.75}))
            touches = []
            for _ in range(40):
                touches = drain_touch(events)
                if touches:
                    break
                await asyncio.sleep(0.03)
            assert len(touches) == 1
            assert touches[0]["x"] == 0.25 and touches[0]["y"] == 0.75

            # unknown actions are ignored
            await ws.send(json.dumps({"type": "touch", "action": "explode", "x": 0.1, "y": 0.1}))
            await ws.send("this is not json")
            await asyncio.sleep(0.15)
            assert drain_touch(events) == []

            # disabling touch broadcasts again
            hub.set_touch_enabled(False)
            control = json.loads(await asyncio.wait_for(ws.recv(), 3))
            assert control == {"type": "touch_mode", "enabled": False}

        # disconnect unregisters the client
        for _ in range(60):
            if hub.client_count == 0:
                break
            await asyncio.sleep(0.03)
        assert hub.client_count == 0

    asyncio.run(scenario())


def drain_events(q: queue.Queue, kind: str):
    found = []
    kept = []
    while True:
        try:
            k, payload = q.get_nowait()
        except queue.Empty:
            break
        if k == kind:
            found.append(payload)
        else:
            kept.append((k, payload))
    for item in kept:
        q.put_nowait(item)
    return found


def test_hotspots_broadcast_only_on_change(host_server):
    hub, port, _discovery, _events = host_server
    items = [
        {"id": "app:0", "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.3},
        {"id": "app:1", "x": 0.4, "y": 0.1, "w": 0.2, "h": 0.3},
    ]

    async def scenario():
        async with websockets.connect(ws_url(port, pin="4821", name="Phone-A")) as ws:
            assert json.loads(await ws.recv())["type"] == "welcome"
            assert json.loads(await ws.recv())["type"] == "touch_mode"
            assert json.loads(await ws.recv()) == {"type": "hotspots", "items": []}

            hub.set_hotspots(items)
            msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert msg["type"] == "hotspots"
            assert [i["id"] for i in msg["items"]] == ["app:0", "app:1"]

            # identical list (even as fresh dicts) is not re-broadcast
            hub.set_hotspots([dict(i) for i in items])
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(ws.recv(), 0.35)

            hub.set_hotspots([items[0]])
            msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert [i["id"] for i in msg["items"]] == ["app:0"]

            # late joiners get the current hotspots right after touch_mode
            async with websockets.connect(ws_url(port, pin="4821", name="Phone-B")) as ws2:
                assert json.loads(await ws2.recv())["type"] == "welcome"
                assert json.loads(await ws2.recv())["type"] == "touch_mode"
                late = json.loads(await ws2.recv())
                assert late["type"] == "hotspots"
                assert [i["id"] for i in late["items"]] == ["app:0"]

    asyncio.run(scenario())


def test_tap_events_forwarded_even_with_touch_off(host_server):
    hub, port, _discovery, events = host_server

    async def scenario():
        async with websockets.connect(ws_url(port, pin="4821", name="Phone-A")) as ws:
            for _ in range(3):
                await asyncio.wait_for(ws.recv(), 2)

            await ws.send(json.dumps({"type": "tap", "id": "media:toggle", "x": 0.5, "y": 0.5}))
            taps = []
            for _ in range(50):
                taps = drain_events(events, "tap")
                if taps:
                    break
                await asyncio.sleep(0.02)
            assert len(taps) == 1
            assert taps[0]["id"] == "media:toggle"
            assert taps[0]["x"] == 0.5 and taps[0]["y"] == 0.5
            assert "client" in taps[0]

            # out-of-range coordinates are clamped
            await ws.send(json.dumps({"type": "tap", "id": "vol:slider", "x": 5, "y": -3}))
            taps = []
            for _ in range(50):
                taps = drain_events(events, "tap")
                if taps:
                    break
                await asyncio.sleep(0.02)
            assert len(taps) == 1
            assert taps[0]["id"] == "vol:slider"
            assert taps[0]["x"] == 1.0 and taps[0]["y"] == 0.0

            # invalid ids / coordinates are ignored
            await ws.send(json.dumps({"type": "tap", "id": "", "x": 0.1, "y": 0.1}))
            await ws.send(json.dumps({"type": "tap", "id": "x" * 60, "x": 0.1, "y": 0.1}))
            await ws.send(json.dumps({"type": "tap", "id": "app:0", "x": "nope", "y": 0.1}))
            await ws.send(json.dumps({"type": "tap", "id": 42}))
            await asyncio.sleep(0.2)
            assert drain_events(events, "tap") == []

    asyncio.run(scenario())


def test_udp_discovery_responder():
    port = free_port()
    discovery_port = free_port(socket.SOCK_DGRAM)
    events: queue.Queue = queue.Queue()
    responder = DiscoveryResponder(port=port, discovery_port=discovery_port, name="STUDIO-PC", events=events)
    responder.start()
    try:
        time.sleep(0.25)
        assert responder.error is None
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            client.settimeout(2.0)
            client.sendto(b'{"service":"winbar","type":"discover","v":1}', ("127.0.0.1", discovery_port))
            data, _addr = client.recvfrom(2048)
            reply = json.loads(data.decode("utf-8"))
            assert reply["service"] == "winbar"
            assert reply["type"] == "host"
            assert reply["name"] == "STUDIO-PC"
            assert reply["port"] == port
            assert reply["pin"] is True
            assert reply["version"]
            assert reply["host"]

            # Unrelated or malformed packets are ignored (no reply, just timeout).
            client.settimeout(0.45)
            client.sendto(b'{"service":"other","type":"discover"}', ("127.0.0.1", discovery_port))
            client.sendto(b"not json", ("127.0.0.1", discovery_port))
            with pytest.raises(socket.timeout):
                client.recvfrom(2048)
    finally:
        responder.stop()
        responder.join(timeout=2)


def test_port_in_use_raises_runtime_error():
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("0.0.0.0", 0))
    blocker.listen(1)
    port = blocker.getsockname()[1]
    try:
        hub = Hub(pin="1111", hostname="TEST-PC")
        server = HostServer(hub, port=port, start_discovery=False)
        with pytest.raises(RuntimeError, match="already in use"):
            server.start()
    finally:
        blocker.close()
