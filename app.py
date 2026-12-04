"""HTTP API + static UI for Backend Engineering Assessment #2.

Application.handle is independent of sockets, so the complete HTTP contract can
be tested with a temporary SQLite database and controlled upstream responses.
"""
import csv
from dataclasses import dataclass, field
import io
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
from urllib.parse import parse_qs, urlsplit

from errors import AppError
from repository import Repository
from weather import WeatherClient, local_today, validate_dates

ROOT = Path(__file__).resolve().parent
LOGGER = logging.getLogger(__name__)
MAX_BODY_BYTES = 16 * 1024


@dataclass
class Response:
    status: int
    body: bytes = b""
    headers: dict = field(default_factory=dict)


def json_response(data, status=200, headers=None):
    return Response(status, json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                    {"Content-Type": "application/json; charset=utf-8", **(headers or {})})


def integer(value, field_name, low, high):
    if isinstance(value, bool) or not re.fullmatch(r"\d+", str(value)):
        raise AppError(f"{field_name} must be a whole number between {low} and {high}.")
    result = int(value)
    if not low <= result <= high:
        raise AppError(f"{field_name} must be between {low} and {high}.")
    return result


def note_value(data, default=""):
    note = data.get("note", default)
    if not isinstance(note, str) or len(note) > 500:
        raise AppError("Notes must be text of no more than 500 characters.")
    return note.strip()


class Application:
    def __init__(self, database=None, weather_client=None):
        self.repository = Repository(database or os.environ.get("WEATHER_DB", str(ROOT / "instance" / "weather.sqlite3")))
        self.weather = weather_client or WeatherClient()

    def handle(self, method, target, raw_body=b"", headers=None):
        headers = {k.lower(): v for k, v in (headers or {}).items()}
        try:
            parts = urlsplit(target)
            arguments = parse_qs(parts.query, keep_blank_values=True, max_num_fields=20)
            if any(len(values) != 1 for values in arguments.values()):
                raise AppError("Do not repeat query parameters.")
            args = {key: values[0] for key, values in arguments.items()}
            data = None
            if len(raw_body) > MAX_BODY_BYTES:
                raise AppError("Request body is too large.", 413, "payload_too_large")
            if method in ("POST", "PATCH", "DELETE"):
                origin = headers.get("origin")
                expected = "http://" + headers.get("host", "127.0.0.1:8765")
                if headers.get("sec-fetch-site") == "cross-site" or (origin and origin.rstrip("/") != expected):
                    raise AppError("Cross-site changes are not allowed.", 403, "forbidden")
            if method in ("POST", "PATCH"):
                if headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
                    raise AppError("Send Content-Type: application/json.", 415, "unsupported_media_type")
                try:
                    def invalid_constant(value):
                        raise ValueError(value)
                    data = json.loads(raw_body, parse_constant=invalid_constant)
                except (ValueError, UnicodeDecodeError) as exc:
                    raise AppError("Send valid JSON.") from exc
                if not isinstance(data, dict):
                    raise AppError("Send a JSON object.")
            response = self.route(method, parts.path, args, data)
        except AppError as error:
            response = json_response({"error": {"code": error.code, "message": error.message}}, error.status)
        except (ValueError, OverflowError):
            response = json_response({"error": {"code": "invalid_input", "message": "Invalid request parameters."}}, 400)
        except sqlite3.OperationalError:
            LOGGER.exception("Database operation failed")
            response = json_response({"error": {"code": "database_unavailable", "message": "The notebook is temporarily unavailable. Please try again."}}, 503)
        except Exception:
            LOGGER.exception("Unhandled application error")
            response = json_response({"error": {"code": "internal_error", "message": "An unexpected error occurred. Please try again."}}, 500)
        response.headers.update({"X-Content-Type-Options": "nosniff", "Referrer-Policy": "strict-origin-when-cross-origin",
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"})
        if target.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Length"] = str(len(response.body))
        return response

    def route(self, method, path, args, data):
        static = {"/": ("templates/index.html", "text/html; charset=utf-8"),
                  "/static/app.js": ("static/app.js", "text/javascript; charset=utf-8"),
                  "/static/styles.css": ("static/styles.css", "text/css; charset=utf-8")}
        if path in static and method == "GET":
            file_name, content_type = static[path]
            return Response(200, (ROOT / file_name).read_bytes(), {"Content-Type": content_type})
        if path == "/api/health" and method == "GET":
            with self.repository.connect() as connection:
                connection.execute("SELECT 1")
            return json_response({"status": "ok"})
        if path == "/api/locations" and method == "GET":
            return json_response({"locations": self.weather.search(args.get("q", ""))})
        if path == "/api/weather/current" and method == "GET":
            return json_response(self.weather.current(self.weather.location(args.get("location_id"))))
        if path == "/api/air-quality" and method == "GET":
            return json_response(self.weather.air_quality(self.weather.location(args.get("location_id"))))
        if path == "/api/queries":
            if method == "GET":
                limit = integer(args.get("limit", 100), "limit", 1, 100)
                offset = integer(args.get("offset", 0), "offset", 0, 1000000)
                records, total = self.repository.list(limit, offset)
                return json_response({"records": records, "total": total, "limit": limit, "offset": offset})
            if method == "POST":
                if set(data) - {"location_id", "start_date", "end_date", "note"}:
                    raise AppError("Unknown field in saved query.")
                note = note_value(data)
                location = self.weather.location(data.get("location_id"))
                first, last = validate_dates(data.get("start_date"), data.get("end_date"), local_today(location))
                days = self.weather.daily(location, first, last)
                record = self.repository.create(location, first.isoformat(), last.isoformat(), note, days)
                return json_response(record, 201, {"Location": f"/api/queries/{record['id']}"})
        match = re.fullmatch(r"/api/queries/([1-9]\d*)(/export)?", path)
        if match:
            query_id = int(match[1])
            if query_id > 9223372036854775807:
                raise AppError("Saved query not found.", 404, "not_found")
            if match[2] and method == "GET":
                return self.export(query_id, args.get("format", "json"))
            if not match[2]:
                if method == "GET":
                    return json_response(self.repository.get(query_id))
                if method == "PATCH":
                    return json_response(self.update(query_id, data))
                if method == "DELETE":
                    self.repository.delete(query_id)
                    return Response(204)
        known = path in static or path in {"/api/health", "/api/locations", "/api/weather/current", "/api/air-quality", "/api/queries"} or match
        raise AppError("Method not allowed." if known else "Endpoint not found.", 405 if known else 404,
                       "method_not_allowed" if known else "not_found")

    def update(self, query_id, data):
        if set(data) - {"version", "location_id", "start_date", "end_date", "note"}:
            raise AppError("Only location, dates and notes can be updated. Provider temperatures cannot be edited.")
        old = self.repository.get(query_id)
        version = integer(data.get("version"), "version", 1, 2147483647)
        if version != old["version"]:
            raise AppError("This record changed. Reload it before updating.", 409, "version_conflict")
        note = note_value(data, old["note"])
        weather_changed = any(key in data for key in ("location_id", "start_date", "end_date"))
        location = self.weather.location(data["location_id"]) if "location_id" in data else old["location"]
        start, end = data.get("start_date", old["start_date"]), data.get("end_date", old["end_date"])
        days = None
        if weather_changed:
            first, last = validate_dates(start, end, local_today(location))
            days = self.weather.daily(location, first, last)
        return self.repository.update(query_id, version, location, start, end, note, days)

    def export(self, query_id, format_name):
        if format_name not in ("json", "csv"):
            raise AppError("Choose json or csv for the export format.")
        record = self.repository.get(query_id)
        if format_name == "json":
            response = json_response(record)
        else:
            output = io.StringIO(newline="")
            writer = csv.writer(output)
            writer.writerow(["query_id", "location", "timezone", "date", "min_c", "max_c", "weather_code", "precipitation_mm", "source", "note"])
            def safe_cell(value):
                if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
                    return "'" + value
                return value
            for day in record["days"]:
                writer.writerow([query_id, safe_cell(record["location"]["label"]), record["location"]["timezone"],
                                 day["date"], day["min_c"], day["max_c"], day["weather_code"],
                                 day["precipitation_mm"], day["source"], safe_cell(record["note"])])
            response = Response(200, output.getvalue().encode("utf-8"), {"Content-Type": "text/csv; charset=utf-8"})
        response.headers["Content-Disposition"] = f'attachment; filename="weather-query-{query_id}.{format_name}"'
        return response


def create_app(database=None, weather_client=None):
    return Application(database, weather_client)


if __name__ == "__main__":
    from server import run
    run()
