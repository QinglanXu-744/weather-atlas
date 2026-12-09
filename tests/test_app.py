"""Offline contract tests. Synthetic provider responses exist only in tests."""
import csv
from datetime import date, timedelta
import io
import json
from pathlib import Path
import ssl
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from app import create_app
from errors import AppError
from weather import ARCHIVE, FORECAST, WeatherClient, local_today, make_tls_context, validate_dates

LOCATION = {"id": 5128581, "name": "New York", "admin1": "New York", "country": "United States",
            "latitude": 40.71427, "longitude": -74.00597, "timezone": "America/New_York"}
LONDON = {**LOCATION, "id": 2643743, "name": "London", "admin1": "England", "country": "United Kingdom",
          "latitude": 51.50853, "longitude": -0.12574, "timezone": "Europe/London"}


class Provider:
    """Controlled HTTP transport, with real WeatherClient parsing above it."""
    def __init__(self):
        self.calls = []
        self.fail_weather = False
        self.incomplete = False

    def __call__(self, request, timeout):
        self.calls.append(request.full_url)
        url = urlsplit(request.full_url)
        args = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/v1/search":
            result = {"results": [LOCATION, LONDON]} if args["name"] != "zzzznonexistent" else {}
        elif url.path == "/v1/get":
            result = {str(LOCATION["id"]): LOCATION, str(LONDON["id"]): LONDON}.get(args["id"], {})
        elif url.path == "/v1/air-quality":
            result = {"current": {"time": "2026-12-03T12:00", "us_aqi": 34, "pm2_5": 6.5}}
        else:
            if self.fail_weather:
                raise URLError("Provider offline")
            today = local_today(LOCATION)
            first = date.fromisoformat(args.get("start_date", today.isoformat()))
            last = date.fromisoformat(args.get("end_date", (today + timedelta(days=4)).isoformat()))
            days = [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]
            n = len(days)
            result = {"daily": {"time": days, "temperature_2m_min": [4.0] * n,
                      "temperature_2m_max": [12.0] * n, "weather_code": [2] * n, "precipitation_sum": [0.4] * n}}
            if self.incomplete:
                result["daily"]["temperature_2m_max"][-1] = None
            if "current" in args:
                result["current"] = {"temperature_2m": 9.5, "time": today.isoformat() + "T12:00",
                    "apparent_temperature": 8.2, "relative_humidity_2m": 60, "weather_code": 2,
                    "wind_speed_10m": 7.2, "is_day": 1}
        return io.BytesIO(json.dumps(result).encode())


class AppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.provider = Provider()
        self.weather = WeatherClient(self.provider)
        self.db = Path(self.temp.name) / "weather.sqlite3"
        self.app = create_app(self.db, self.weather)
        self.today = local_today(LOCATION)
        self.payload = {"location_id": LOCATION["id"], "start_date": self.today.isoformat(),
                        "end_date": (self.today + timedelta(days=4)).isoformat(), "note": "Weekend trip"}

    def tearDown(self):
        self.temp.cleanup()

    def call(self, method, path, data=None, **kwargs):
        headers = {"Content-Type": "application/json", "Host": "127.0.0.1:8765", **kwargs.pop("headers", {})}
        raw = json.dumps(data).encode() if data is not None else b""
        response = self.app.handle(method, path, kwargs.pop("raw", raw), headers)
        result = json.loads(response.body) if response.body and "application/json" in response.headers.get("Content-Type", "") else None
        return response, result

    def create(self, **updates):
        response, result = self.call("POST", "/api/queries", {**self.payload, **updates})
        self.assertEqual(response.status, 201, result)
        return result

    def test_static_and_health(self):
        for path in ("/", "/static/app.js", "/static/styles.css", "/api/health"):
            self.assertEqual(self.call("GET", path)[0].status, 200)
        self.assertIn(b"Qinglan Xu", self.call("GET", "/")[0].body)

    def test_search_and_no_results(self):
        self.assertEqual(len(self.call("GET", "/api/locations?q=New%20York")[1]["locations"]), 2)
        self.assertEqual(self.call("GET", "/api/locations?q=zzzznonexistent")[1]["locations"], [])
        self.assertEqual(self.call("GET", "/api/locations?q=a")[0].status, 400)

    def test_current_and_air_quality(self):
        result = self.call("GET", "/api/weather/current?location_id=5128581")[1]
        self.assertEqual(result["current"]["temperature_2m"], 9.5)
        self.assertEqual(len(result["forecast"]), 5)
        self.assertEqual(self.call("GET", "/api/air-quality?location_id=5128581")[1]["current"]["us_aqi"], 34)

    def test_invalid_or_missing_location(self):
        for value in (None, -1, True, "1;DROP TABLE queries", "", 99999999999):
            self.assertEqual(self.call("POST", "/api/queries", {**self.payload, "location_id": value})[0].status, 400)
        self.assertEqual(self.call("GET", "/api/weather/current?location_id=123456789")[0].status, 404)

    def test_create_read_and_persistence_after_restart(self):
        record = self.create()
        self.assertEqual(len(record["days"]), 5)
        self.assertEqual(record["location"]["label"], "New York, United States")
        self.assertEqual(self.call("GET", f"/api/queries/{record['id']}")[1], record)
        restarted = create_app(self.db, self.weather)
        response = restarted.handle("GET", f"/api/queries/{record['id']}")
        self.assertEqual(json.loads(response.body)["days"], record["days"])

    def test_note_only_update_does_not_call_provider(self):
        record = self.create()
        count = len(self.provider.calls)
        response, updated = self.call("PATCH", f"/api/queries/{record['id']}", {"version": 1, "note": "Updated note"})
        self.assertEqual(response.status, 200)
        self.assertEqual(updated["note"], "Updated note")
        self.assertEqual(updated["days"], record["days"])
        self.assertEqual(updated["version"], 2)
        self.assertEqual(len(self.provider.calls), count)

    def test_change_location_and_dates_refetches(self):
        record = self.create()
        response, updated = self.call("PATCH", f"/api/queries/{record['id']}", {
            "version": 1, "location_id": LONDON["id"], "end_date": self.today.isoformat()})
        self.assertEqual(response.status, 200)
        self.assertEqual(updated["location"]["name"], "London")
        self.assertEqual(len(updated["days"]), 1)

    def test_failed_update_preserves_original(self):
        record = self.create()
        self.provider.fail_weather = True
        self.assertEqual(self.call("PATCH", f"/api/queries/{record['id']}", {"version": 1, "end_date": self.today.isoformat()})[0].status, 502)
        self.assertEqual(self.call("GET", f"/api/queries/{record['id']}")[1], record)

    def test_stale_update_is_rejected(self):
        record = self.create()
        path = f"/api/queries/{record['id']}"
        self.assertEqual(self.call("PATCH", path, {"version": 1, "note": "First"})[0].status, 200)
        self.assertEqual(self.call("PATCH", path, {"version": 1, "note": "Stale"})[0].status, 409)
        self.assertEqual(self.call("GET", path)[1]["note"], "First")

    def test_delete_cascades_daily_rows(self):
        record = self.create()
        self.assertEqual(self.call("DELETE", f"/api/queries/{record['id']}")[0].status, 204)
        self.assertEqual(self.call("GET", f"/api/queries/{record['id']}")[0].status, 404)
        with self.app.repository.connect() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM daily_weather").fetchone()[0], 0)

    def test_csv_json_export_and_formula_escaping(self):
        record = self.create(note='=HYPERLINK("https://example.com")\nUnicode: 长沙, test')
        path = f"/api/queries/{record['id']}/export"
        response, exported = self.call("GET", path + "?format=json")
        self.assertEqual(exported, record)
        self.assertIn("attachment", response.headers["Content-Disposition"])
        response, _ = self.call("GET", path + "?format=csv")
        rows = list(csv.DictReader(io.StringIO(response.body.decode())))
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0]["note"], "'" + record["note"])
        self.assertEqual(rows[0]["min_c"], "4.0")
        self.assertEqual(self.call("GET", path + "?format=pdf")[0].status, 400)

    def test_invalid_dates_rejected_without_persistence(self):
        ranges = [("2026-02-30", "2026-03-01"), ("2026-2-01", "2026-03-01"),
                  ("1939-12-31", "1940-01-01"), ("2026-04-02", "2026-04-01"),
                  (self.today.isoformat(), (self.today + timedelta(days=16)).isoformat()),
                  ("2020-01-01", "2020-02-01"), (None, None)]
        for start, end in ranges:
            with self.subTest(start=start, end=end):
                response, _ = self.call("POST", "/api/queries", {**self.payload, "start_date": start, "end_date": end})
                self.assertEqual(response.status, 400)
        self.assertEqual(self.call("GET", "/api/queries")[1]["total"], 0)

    def test_31_day_range_is_allowed(self):
        record = self.create(start_date="2020-01-01", end_date="2020-01-31")
        self.assertEqual(len(record["days"]), 31)

    def test_invalid_note_and_provider_field_update(self):
        for note in (None, [], "x" * 501):
            self.assertEqual(self.call("POST", "/api/queries", {**self.payload, "note": note})[0].status, 400)
        record = self.create()
        self.assertEqual(self.call("PATCH", f"/api/queries/{record['id']}", {"version": 1, "min_c": -10})[0].status, 400)

    def test_incomplete_provider_data_is_never_saved(self):
        self.provider.incomplete = True
        self.assertEqual(self.call("POST", "/api/queries", self.payload)[0].status, 502)
        self.assertEqual(self.call("GET", "/api/queries")[1]["total"], 0)

    def test_pagination(self):
        one, two = self.create(), self.create()
        result = self.call("GET", "/api/queries?limit=1&offset=1")[1]
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["records"][0]["id"], one["id"])
        for suffix in ("limit=101", "offset=-1", "limit=1.5"):
            self.assertEqual(self.call("GET", "/api/queries?" + suffix)[0].status, 400)

    def test_bad_json_and_content_type(self):
        for raw in (b"{", b"[]", b'{"note": NaN}', b"null"):
            self.assertEqual(self.call("POST", "/api/queries", raw=raw)[0].status, 400)
        self.assertEqual(self.call("POST", "/api/queries", self.payload, headers={"Content-Type": "text/plain"})[0].status, 415)

    def test_security_and_request_limits(self):
        self.assertEqual(self.call("DELETE", "/api/queries/1", headers={"Origin": "https://other.example"})[0].status, 403)
        self.assertEqual(self.call("POST", "/api/queries", raw=b"x" * 17000)[0].status, 413)
        self.assertEqual(self.call("GET", "/api/locations?q=a&q=b")[0].status, 400)
        self.assertEqual(self.call("GET", "/static/../app.py")[0].status, 404)
        self.assertEqual(self.call("GET", "/instance/weather.sqlite3")[0].status, 404)
        self.assertEqual(self.call("GET", "/api/queries/99999999999999999999")[0].status, 404)
        self.assertEqual(self.call("PUT", "/api/health")[0].status, 405)
        response, _ = self.call("GET", "/api/health")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")

    def test_sql_like_notes_are_stored_as_data(self):
        self.create(note="'; DROP TABLE queries; --")
        self.assertEqual(self.call("GET", "/api/queries")[1]["total"], 1)


class WeatherTests(unittest.TestCase):
    def test_missing_macos_python_ca_store_uses_system_bundle(self):
        context = Mock()
        context.cert_store_stats.return_value = {"x509_ca": 0}
        with patch("weather.ssl.create_default_context", return_value=context), patch("weather.sys.platform", "darwin"), patch("weather.Path.is_file", return_value=True):
            self.assertIs(make_tls_context(), context)
        context.load_verify_locations.assert_called_once_with(cafile="/etc/ssl/cert.pem")

    def test_tls_certificate_and_hostname_verification_remain_required(self):
        context = make_tls_context()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    def test_range_split_covers_boundary_without_duplicates(self):
        provider = Provider()
        client = WeatherClient(provider)
        first = local_today(LOCATION) - timedelta(days=8)
        last = local_today(LOCATION) + timedelta(days=2)
        rows = client.daily(LOCATION, first, last)
        self.assertEqual(len(rows), 11)
        self.assertEqual(len({r["date"] for r in rows}), 11)
        self.assertTrue(any(url.startswith(ARCHIVE) for url in provider.calls))
        self.assertTrue(any(url.startswith(FORECAST) for url in provider.calls))
        self.assertEqual(rows[3]["source"], "historical_reanalysis")
        self.assertEqual(rows[4]["source"], "forecast_model")

    def test_timeout_and_unavailable(self):
        for cause, expected in [(TimeoutError(), 504), (URLError("DNS error"), 502), (URLError(TimeoutError()), 504),
                                (HTTPError("https://example.com", 429, "Rate limited", {}, None), 502)]:
            with self.subTest(cause=type(cause).__name__):
                def fail(*args, **kwargs):
                    raise cause
                with self.assertRaises(AppError) as context:
                    WeatherClient(fail).search("New York")
                self.assertEqual(context.exception.status, expected)

    def test_malformed_provider_response(self):
        for raw in (b"not-json", b"[]", b'{"error":true}', b"x" * (2 * 1024 * 1024 + 1)):
            client = WeatherClient(lambda *a, **k: io.BytesIO(raw))
            with self.assertRaises(AppError):
                client.search("New York")

    def test_timezone_is_location_specific(self):
        from datetime import datetime, timezone
        moment = datetime(2026, 12, 3, 2, tzinfo=timezone.utc)
        with patch("weather.datetime") as clock:
            clock.now.side_effect = lambda tz: moment.astimezone(tz)
            self.assertEqual(local_today({"timezone": "America/New_York"}), date(2026, 12, 2))
            self.assertEqual(local_today({"timezone": "Asia/Shanghai"}), date(2026, 12, 3))

    def test_leap_day_and_inclusive_forecast_boundary(self):
        self.assertEqual(validate_dates("2024-02-29", "2024-02-29", date(2026, 12, 3))[0], date(2024, 2, 29))
        validate_dates("2026-12-03", "2026-12-18", date(2026, 12, 3))


if __name__ == "__main__":
    unittest.main()
