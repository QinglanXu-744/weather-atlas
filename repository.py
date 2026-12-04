"""SQLite persistence; each operation owns a short transaction."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from errors import AppError


class Repository:
    def __init__(self, path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS queries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    location_json TEXT NOT NULL,
                    start_date TEXT NOT NULL,
                    end_date TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS daily_weather (
                    query_id INTEGER NOT NULL REFERENCES queries(id) ON DELETE CASCADE,
                    date TEXT NOT NULL,
                    min_c REAL NOT NULL,
                    max_c REAL NOT NULL,
                    weather_code INTEGER,
                    precipitation_mm REAL,
                    source TEXT NOT NULL,
                    PRIMARY KEY (query_id, date)
                );
            """)

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _read(connection, query_id):
        row = connection.execute("SELECT * FROM queries WHERE id = ?", (query_id,)).fetchone()
        if row is None:
            raise AppError("Saved query not found.", 404, "not_found")
        record = dict(row)
        record["location"] = json.loads(record.pop("location_json"))
        record["days"] = [dict(r) for r in connection.execute(
            "SELECT date, min_c, max_c, weather_code, precipitation_mm, source FROM daily_weather WHERE query_id = ? ORDER BY date", (query_id,))]
        return record

    @staticmethod
    def _insert_days(connection, query_id, days):
        connection.executemany("""INSERT INTO daily_weather
            (query_id, date, min_c, max_c, weather_code, precipitation_mm, source)
            VALUES (?, ?, ?, ?, ?, ?, ?)""", [
            (query_id, r["date"], r["min_c"], r["max_c"], r["weather_code"], r["precipitation_mm"], r["source"]) for r in days])

    def create(self, location, start, end, note, days):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as connection:
            cursor = connection.execute("""INSERT INTO queries
                (location_json, start_date, end_date, note, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)""", (json.dumps(location), start, end, note, now, now))
            self._insert_days(connection, cursor.lastrowid, days)
            return self._read(connection, cursor.lastrowid)

    def get(self, query_id):
        with self.connect() as connection:
            return self._read(connection, query_id)

    def list(self, limit=100, offset=0):
        with self.connect() as connection:
            ids = connection.execute("SELECT id FROM queries ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall()
            total = connection.execute("SELECT count(*) FROM queries").fetchone()[0]
            return [self._read(connection, r["id"]) for r in ids], total

    def update(self, query_id, version, location, start, end, note, days=None):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as connection:
            changed = connection.execute("""UPDATE queries SET location_json = ?, start_date = ?,
                end_date = ?, note = ?, updated_at = ?, version = version + 1 WHERE id = ? AND version = ?""",
                (json.dumps(location), start, end, note, now, query_id, version))
            if changed.rowcount != 1:
                self._read(connection, query_id)
                raise AppError("This record changed. Reload it before updating.", 409, "version_conflict")
            if days is not None:
                connection.execute("DELETE FROM daily_weather WHERE query_id = ?", (query_id,))
                self._insert_days(connection, query_id, days)
            return self._read(connection, query_id)

    def delete(self, query_id):
        with self.connect() as connection:
            cursor = connection.execute("DELETE FROM queries WHERE id = ?", (query_id,))
            if cursor.rowcount == 0:
                raise AppError("Saved query not found.", 404, "not_found")
