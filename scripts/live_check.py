"""Explicit live integration check; uses a temporary DB, never your notebook.

Run from the project directory: python3 scripts/live_check.py
Requires internet access to Open-Meteo. Prints actual outcomes; no fake fallback.
"""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app
from weather import local_today


def main():
    with tempfile.TemporaryDirectory() as directory:
        app = create_app(Path(directory) / "live.sqlite3")
        outcomes = []
        def check(method, path, data=None, expected=200):
            response = app.handle(method, path, json.dumps(data).encode() if data else b"",
                                  {"Content-Type": "application/json", "Host": "127.0.0.1:8765"})
            result = json.loads(response.body) if response.body and "application/json" in response.headers.get("Content-Type", "") else None
            outcomes.append({"method": method, "path": path, "status": response.status, "passed": response.status == expected})
            if response.status != expected:
                raise RuntimeError(f"{method} {path}: {response.status}: {result}")
            return result
        try:
            places = check("GET", "/api/locations?q=New%20York")["locations"]
            location = next(p for p in places if p["id"] == 5128581)
            check("GET", f"/api/weather/current?location_id={location['id']}")
            check("GET", f"/api/air-quality?location_id={location['id']}")
            today = local_today(location)
            for first, last in [(today, today + timedelta(days=4)), (today - timedelta(days=60), today - timedelta(days=58)),
                                (today - timedelta(days=8), today + timedelta(days=2))]:
                record = check("POST", "/api/queries", {"location_id": location["id"], "start_date": str(first), "end_date": str(last), "note": "Live integration check"}, 201)
                base = f"/api/queries/{record['id']}"
                check("GET", base)
                check("PATCH", base, {"version": 1, "note": "Updated live check"})
                check("GET", base + "/export?format=json")
                check("GET", base + "/export?format=csv")
                check("DELETE", base, expected=204)
                check("GET", base, expected=404)
            check("GET", "/api/queries")
        except Exception as error:
            print(json.dumps({"checked_at": datetime.now(timezone.utc).isoformat(), "passed": False, "error": str(error), "checks": outcomes}, indent=2))
            return 1
        print(json.dumps({"checked_at": datetime.now(timezone.utc).isoformat(), "passed": True, "checks": outcomes}, indent=2))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
