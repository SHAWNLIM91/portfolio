"""Installation-area weather tests using injected network responses (AT-09)."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from guardian.store import Store
from guardian.weather import WeatherService, fetch_current


AT = datetime(2026, 12, 9, 4, 0, tzinfo=timezone.utc)


def weather_payload(valid=AT):
    return {
        "latitude": 51.5, "longitude": -0.1,
        "current_units": {"time": "unixtime", "interval": "seconds", "temperature_2m": "°C",
                          "relative_humidity_2m": "%", "precipitation": "mm"},
        "current": {"time": int(valid.timestamp()), "interval": 900, "temperature_2m": 4.3,
                    "relative_humidity_2m": 52, "precipitation": 0.0},
    }


class WeatherTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.addCleanup(self.store.close)
        self.now = AT
        self.calls = []
        self.payload = weather_payload()

        def fetch(location):
            self.calls.append(location)
            if self.payload is None:
                raise OSError("provider timeout")
            return self.payload

        self.weather = WeatherService(self.store, fetch=fetch, clock=lambda: self.now)

    def configure(self):
        return self.store.set_weather_location("테스트 지역", "51.50123", "-0.12345")

    def test_unconfigured_never_calls_provider(self):
        self.assertEqual(self.weather.snapshot(), {"state": "unconfigured", "location": None,
                                                    "observation": None, "error": None})
        self.assertEqual(self.calls, [])

    def test_current_conditions_reuse_the_cache_and_keep_zero_precipitation(self):
        location = self.configure()
        self.assertEqual(location, {"label": "테스트 지역", "latitude": 51.501, "longitude": -0.123})
        fresh = self.weather.snapshot()
        self.assertEqual(fresh["state"], "fresh")
        self.assertEqual(fresh["observation"]["location"], location)
        self.assertEqual(fresh["observation"]["temperature_c"], 4.3)
        self.assertEqual(fresh["observation"]["precipitation_mm"], 0.0)
        self.assertEqual(fresh["observation"]["interval_s"], 900)
        self.assertEqual(fresh["observation"]["humidity_pct"], 52)
        self.assertEqual(fresh["observation"]["source"], "Open-Meteo")
        self.assertEqual(fresh["observation"]["valid_at"], AT.isoformat())
        self.now += timedelta(seconds=10)
        self.assertEqual(self.weather.snapshot(), fresh)
        self.assertEqual(self.calls, [location])

    def test_provider_failure_keeps_distinct_last_value_and_backs_off(self):
        self.configure()
        fresh = self.weather.snapshot()["observation"]
        self.payload = None
        self.now += timedelta(minutes=31)
        stale = self.weather.snapshot()
        self.assertEqual((stale["state"], stale["error"], stale["observation"]),
                         ("stale", "lookup_failed", fresh))
        self.assertEqual(self.weather.snapshot(), stale)
        self.assertEqual(len(self.calls), 2)
        self.store.clear_weather_location()
        self.assertEqual(self.weather.snapshot()["state"], "unconfigured")
        self.configure()
        self.assertEqual(self.weather.snapshot()["state"], "unavailable")

    def test_race_with_location_change_drops_in_flight_report(self):
        old = self.configure()
        new_location = {"label": "다른 지역", "latitude": 47.0, "longitude": 2.5}

        def fetch(_: dict):
            self.store.set_weather_location(**new_location)
            return weather_payload()

        reported = WeatherService(self.store, fetch=fetch, clock=lambda: AT).snapshot()
        self.assertEqual(reported["location"], new_location)
        self.assertIsNone(reported["observation"])
        self.assertIsNone(self.store.cached_weather(old))

    def test_units_and_missing_values_are_independent(self):
        self.configure()
        self.payload["current"]["relative_humidity_2m"] = None
        self.assertIsNone(self.weather.snapshot()["observation"]["humidity_pct"])
        self.payload["current_units"]["temperature_2m"] = "°F"
        self.now += timedelta(minutes=31)
        self.assertEqual(self.weather.snapshot()["error"], "lookup_failed")

    def test_old_model_response_is_stale_even_with_a_current_http_fetch(self):
        self.configure()
        self.payload = weather_payload(valid=AT - timedelta(hours=2))
        stale = self.weather.snapshot()
        self.assertEqual(stale["state"], "stale")
        self.assertEqual(stale["observation"]["fetched_at"], AT.isoformat())
        self.assertIsNone(stale["error"])

    def test_weather_history_survives_restart_and_keeps_original_report(self):
        self.configure()
        report = self.weather.snapshot()["observation"]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "history.sqlite3"
            store = Store(path)
            store.set_weather_location(**report["location"])
            store.save_weather_observation(report["location"], report)
            store.upsert_job("live:real-1", source="live", job_id="real-1")
            store.upsert_job("mock:sample-1", source="mock", job_id="sample-1")
            self.assertFalse(store.save_job_weather("mock:sample-1", report))
            self.assertTrue(store.save_job_weather("live:real-1", report))
            self.assertFalse(store.save_job_weather("live:real-1", {**report, "temperature_c": 15}))
            store.close()

            reopened = Store(path)
            self.assertEqual(reopened.cached_weather(reopened.weather_location()), report)
            self.assertEqual(reopened.job_weather("live:real-1"), report)
            reopened.close()

    @patch("guardian.weather.HTTPSConnection")
    def test_https_request_sends_only_rounded_coordinates_to_fixed_host(self, factory):
        response = factory.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps(weather_payload()).encode()
        location = self.configure()
        self.assertEqual(fetch_current(location), weather_payload())
        factory.assert_called_once_with("api.open-meteo.com", timeout=4)
        method, path = factory.return_value.request.call_args.args
        self.assertEqual(method, "GET")
        self.assertIn("/v1/forecast?latitude=51.501&longitude=-0.123", path)
        self.assertNotIn("51.50123", path)
        self.assertNotIn("label", path)
        factory.return_value.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
