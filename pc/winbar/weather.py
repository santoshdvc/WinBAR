"""Weather for the Command Center clock card.

Uses two free, key-less services:
  * Open-Meteo forecast + geocoding (weather data, manual place lookup)
  * ip-api.com (approximate city from the public IP when no place is set)

All network calls happen on a background thread with a 15 minute cache, so the
render loop only ever reads the latest snapshot.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, replace
from typing import Any

_USER_AGENT = "WinBAR/1.0 (local dashboard host)"
_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
_IP_URL = "http://ip-api.com/json/?fields=status,city,regionName,country,lat,lon,timezone"


@dataclass
class WeatherInfo:
    ok: bool = False
    temp_c: float | None = None
    feels_c: float | None = None
    hi_c: float | None = None
    lo_c: float | None = None
    code: int = 0
    kind: str = "cloud"
    description: str = ""
    place: str = ""
    is_day: bool = True
    updated: float = 0.0
    error: str = ""


# WMO weather interpretation codes → (short description, icon kind)
_WMO: dict[int, tuple[str, str]] = {
    0: ("Clear sky", "clear"),
    1: ("Mainly clear", "partly"),
    2: ("Partly cloudy", "partly"),
    3: ("Overcast", "cloud"),
    45: ("Foggy", "fog"),
    48: ("Freezing fog", "fog"),
    51: ("Light drizzle", "rain"),
    53: ("Drizzle", "rain"),
    55: ("Heavy drizzle", "rain"),
    56: ("Freezing drizzle", "rain"),
    57: ("Freezing drizzle", "rain"),
    61: ("Light rain", "rain"),
    63: ("Rain", "rain"),
    65: ("Heavy rain", "rain"),
    66: ("Freezing rain", "rain"),
    67: ("Freezing rain", "rain"),
    71: ("Light snow", "snow"),
    73: ("Snow", "snow"),
    75: ("Heavy snow", "snow"),
    77: ("Snow grains", "snow"),
    80: ("Rain showers", "rain"),
    81: ("Rain showers", "rain"),
    82: ("Heavy showers", "rain"),
    85: ("Snow showers", "snow"),
    86: ("Snow showers", "snow"),
    95: ("Thunderstorm", "storm"),
    96: ("Thunderstorm", "storm"),
    99: ("Thunderstorm", "storm"),
}


def describe_code(code: int, is_day: bool = True) -> tuple[str, str]:
    """Return ``(description, icon_kind)`` for a WMO weather code."""
    description, kind = _WMO.get(int(code), ("Unknown", "cloud"))
    if kind == "clear":
        kind = "sun" if is_day else "moon"
    return description, kind


def _get_json(url: str, timeout: float = 6.0) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def parse_forecast(payload: Any, place: str) -> WeatherInfo:
    """Convert an Open-Meteo forecast payload into a WeatherInfo."""
    if not isinstance(payload, dict):
        raise ValueError("Malformed forecast response")
    current = payload.get("current") or {}
    if not isinstance(current, dict) or _number(current.get("temperature_2m")) is None:
        raise ValueError("Forecast has no current temperature")
    code = int(_number(current.get("weather_code")) or 0)
    is_day = bool(int(_number(current.get("is_day")) if _number(current.get("is_day")) is not None else 1))
    description, kind = describe_code(code, is_day)
    daily = payload.get("daily") or {}
    hi = lo = None
    try:
        highs = daily.get("temperature_2m_max") or []
        lows = daily.get("temperature_2m_min") or []
        hi = _number(highs[0]) if highs else None
        lo = _number(lows[0]) if lows else None
    except (AttributeError, IndexError, TypeError):
        pass
    return WeatherInfo(
        ok=True,
        temp_c=_number(current.get("temperature_2m")),
        feels_c=_number(current.get("apparent_temperature")),
        hi_c=hi,
        lo_c=lo,
        code=code,
        kind=kind,
        description=description,
        place=place,
        is_day=is_day,
        updated=time.time(),
    )


def geocode_place(name: str, timeout: float = 6.0) -> dict[str, Any] | None:
    """Look up a place name with the Open-Meteo geocoding API."""
    query = str(name or "").strip()
    if not query:
        return None
    url = _GEOCODE_URL + "?" + urllib.parse.urlencode({"name": query, "count": 1, "language": "en", "format": "json"})
    payload = _get_json(url, timeout=timeout)
    results = payload.get("results") if isinstance(payload, dict) else None
    if not results:
        return None
    top = results[0]
    latitude, longitude = _number(top.get("latitude")), _number(top.get("longitude"))
    if latitude is None or longitude is None:
        return None
    label = str(top.get("name") or query)
    region = str(top.get("admin1") or top.get("country") or "").strip()
    place = f"{label}, {region}" if region and region.lower() != label.lower() else label
    return {"place": place, "latitude": latitude, "longitude": longitude}


def detect_location(timeout: float = 5.0) -> dict[str, Any] | None:
    """Approximate the current city from the public IP address."""
    try:
        payload = _get_json(_IP_URL, timeout=timeout)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(payload, dict) or payload.get("status") != "success":
        return None
    latitude, longitude = _number(payload.get("lat")), _number(payload.get("lon"))
    if latitude is None or longitude is None:
        return None
    city = str(payload.get("city") or "").strip()
    region = str(payload.get("regionName") or "").strip()
    label = ", ".join(part for part in (city, region) if part) or str(payload.get("country") or "Current location")
    return {"place": label, "latitude": latitude, "longitude": longitude}


def fetch_forecast(latitude: float, longitude: float, timeout: float = 6.0) -> Any:
    """Fetch the current conditions and today's high/low from Open-Meteo."""
    params = {
        "latitude": f"{latitude:.4f}",
        "longitude": f"{longitude:.4f}",
        "current": "temperature_2m,apparent_temperature,weather_code,is_day",
        "daily": "temperature_2m_max,temperature_2m_min",
        "timezone": "auto",
        "forecast_days": "1",
    }
    return _get_json(_FORECAST_URL + "?" + urllib.parse.urlencode(params), timeout=timeout)


class WeatherService:
    """Polls weather in the background and keeps the newest result."""

    def __init__(self, place: str = "", interval: float = 900.0) -> None:
        self._place = " ".join(str(place or "").split())[:80]
        self._interval = max(30.0, float(interval))
        self._lock = threading.Lock()
        self._info = WeatherInfo(error="Loading weather…")
        self._stop = threading.Event()
        self._reload = threading.Event()
        self._thread: threading.Thread | None = None
        self._location: dict[str, Any] | None = None
        self._location_place = ""
        self._location_at = 0.0

    # ------------------------------------------------------------- public API
    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="winbar-weather", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._reload.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)
        self._thread = None

    def current(self) -> WeatherInfo:
        with self._lock:
            return replace(self._info)

    def set_place(self, place: str) -> None:
        cleaned = " ".join(str(place or "").split())[:80]
        with self._lock:
            changed = cleaned != self._place
            self._place = cleaned
            if changed and not self._info.ok:
                self._info = WeatherInfo(error="Loading weather…")
        if changed:
            self._reload.set()

    def refresh(self) -> None:
        self._reload.set()

    # --------------------------------------------------------------- internals
    def _loop(self) -> None:
        while not self._stop.is_set():
            self._reload.clear()
            self._refresh()
            waited = self._reload.wait(self._interval)
            if self._stop.is_set():
                break
            if not waited:
                continue

    def _refresh(self) -> None:
        with self._lock:
            place = self._place
        try:
            location = self._resolve_location(place)
            payload = fetch_forecast(location["latitude"], location["longitude"])
            info = parse_forecast(payload, location["place"])
        except Exception as exc:  # noqa: BLE001 - offline should not break the dashboard
            with self._lock:
                if not self._info.ok:
                    self._info = WeatherInfo(error=self._friendly_error(exc, bool(place)))
            return
        with self._lock:
            if self._place == place:
                self._info = info
            else:
                self._reload.set()

    def _resolve_location(self, place: str) -> dict[str, Any]:
        now = time.time()
        if place:
            if self._location and self._location_place == place and now - self._location_at < 21600:
                return self._location
            found = geocode_place(place)
            if not found:
                raise LookupError("place not found")
            self._location, self._location_place, self._location_at = found, place, now
            return found
        if self._location and self._location_place == "" and now - self._location_at < 21600:
            return self._location
        found = detect_location()
        if not found:
            raise LookupError("location unavailable")
        self._location, self._location_place, self._location_at = found, "", now
        return found

    @staticmethod
    def _friendly_error(exc: Exception, manual_place: bool) -> str:
        if isinstance(exc, LookupError):
            message = str(exc)
            if message == "place not found":
                return "Place not found — check the weather location"
            return "Location unavailable — set a place in the PC app"
        return "Weather offline — will retry"
