"""Current outdoor model estimates for a configured installation area."""

from __future__ import annotations

from datetime import datetime, timezone
from http.client import HTTPException, HTTPSConnection
import json
from threading import Lock
from urllib.parse import urlencode

from print_guardian import number, timestamp


SOURCE = "Open-Meteo"
SOURCE_URL = "https://open-meteo.com/en/docs"
CURRENT_FIELDS = ("temperature_2m", "relative_humidity_2m", "precipitation")
CACHE_SECONDS = 300
RETRY_SECONDS = 60
MAX_OBSERVATION_AGE = 1800
MAX_BODY = 32 * 1024


def fetch_current(location):
    """Fetch only the rounded coordinates through a fixed verified HTTPS endpoint."""
    query = urlencode({
        "latitude": f"{location['latitude']:.3f}", "longitude": f"{location['longitude']:.3f}",
        "current": ",".join(CURRENT_FIELDS), "timeformat": "unixtime",
        "temperature_unit": "celsius", "precipitation_unit": "mm",
    })
    connection = HTTPSConnection("api.open-meteo.com", timeout=4)
    try:
        connection.request("GET", "/v1/forecast?" + query, headers={"Accept": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("weather service returned an error")
        body = response.read(MAX_BODY + 1)
        if len(body) > MAX_BODY:
            raise ValueError("weather response exceeds size limit")
        return json.loads(body)
    finally:
        connection.close()


def _observation(payload, location, fetched_at):
    current, units = payload["current"], payload["current_units"]
    if not isinstance(current, dict) or not isinstance(units, dict):
        raise ValueError("weather current conditions are absent")
    expected_units = {"temperature_2m": "°C", "relative_humidity_2m": "%", "precipitation": "mm",
                      "interval": "seconds", "time": "unixtime"}
    if any(units.get(field) != unit for field, unit in expected_units.items()):
        raise ValueError("unexpected current conditions units")
    if type(current.get("time")) is not int or type(current.get("interval")) is not int:
        raise ValueError("weather validity period is absent")
    valid_at = datetime.fromtimestamp(current["time"], tz=timezone.utc)
    interval = current["interval"]
    if not 0 < interval <= 86400 or (valid_at - fetched_at).total_seconds() > 120:
        raise ValueError("invalid weather validity period")
    temperature, humidity, precipitation = (number(current.get(field)) for field in CURRENT_FIELDS)
    humidity = humidity if humidity is not None and 0 <= humidity <= 100 else None
    precipitation = precipitation if precipitation is not None and precipitation >= 0 else None
    if all(value is None for value in (temperature, humidity, precipitation)):
        raise ValueError("weather variables are unavailable")
    return {
        "source": SOURCE, "location": location, "valid_at": valid_at.isoformat(timespec="seconds"),
        "fetched_at": fetched_at.isoformat(timespec="seconds"), "interval_s": interval,
        "temperature_c": temperature, "humidity_pct": humidity, "precipitation_mm": precipitation,
        "model_latitude": number(payload.get("latitude")), "model_longitude": number(payload.get("longitude")),
    }


def _state(location, observation=None, *, now=None, error=None):
    if location is None:
        label = "unconfigured"
    elif observation is None:
        label = "unavailable"
    else:
        age = (now - timestamp(observation["valid_at"])).total_seconds()
        label = "fresh" if not error and -120 <= age <= MAX_OBSERVATION_AGE else "stale"
    return {"state": label, "location": location, "observation": observation, "error": error}


class WeatherService:
    def __init__(self, store, *, fetch=fetch_current, clock=None):
        self.store = store
        self.fetch = fetch
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = Lock()
        self._failed_location = None
        self._failed_at = None

    def snapshot(self):
        """Share one refresh across concurrent dashboard requests."""
        with self._lock:
            location = self.store.weather_location()
            if location is None:
                self._failed_location, self._failed_at = None, None
                return _state(location)
            cached = self.store.cached_weather(location)
            now = self.clock()
            if cached and 0 <= (now - timestamp(cached["fetched_at"])).total_seconds() < CACHE_SECONDS:
                return _state(location, cached, now=now)
            if self._failed_location == location and 0 <= (now - self._failed_at).total_seconds() < RETRY_SECONDS:
                return _state(location, cached, now=now, error="lookup_failed")
            try:
                payload = self.fetch(location)
                now = self.clock()
                fresh = _observation(payload, location, now)
                if cached and timestamp(fresh["valid_at"]) < timestamp(cached["valid_at"]):
                    raise ValueError("weather validity time moved backward")
            except (OSError, HTTPException, ValueError, TypeError, KeyError, OverflowError, RecursionError):
                now = self.clock()
                self._failed_location, self._failed_at = location, now
                current = self.store.weather_location()
                if current != location:
                    return _state(current, now=now)
                return _state(location, cached, now=now, error="lookup_failed")
            self._failed_location, self._failed_at = None, None
            if self.store.save_weather_observation(location, fresh):
                return _state(location, fresh, now=now)
            # The location may be changed by another request while the call is in flight.
            current = self.store.weather_location()
            return _state(current, now=now)
