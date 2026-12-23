"""Small network helpers shared by the server, discovery responder and UI."""

from __future__ import annotations

import socket


def get_primary_ip() -> str:
    """Return the IPv4 address Windows would use for an outbound connection."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # UDP connect does not send packets; it only selects a route/interface.
        sock.connect(("10.255.255.255", 1))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    finally:
        sock.close()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def get_lan_ips() -> list[str]:
    """Best-effort list of non-loopback IPv4 addresses, primary interface first."""
    ips: list[str] = []
    primary = get_primary_ip()
    if primary != "127.0.0.1":
        ips.append(primary)
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


def local_ip_for(peer_ip: str) -> str:
    """Return the local interface address that reaches peer_ip."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((peer_ip, 9))
        return sock.getsockname()[0]
    except OSError:
        return get_primary_ip()
    finally:
        sock.close()
