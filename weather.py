"""Open-Meteo integration. All upstream URLs are fixed, not user supplied."""
from datetime import date, datetime, timedelta, timezone
from functools import partial
import logging
import math
from pathlib import Path
import re
import json
import socket
import ssl
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from errors import AppError

GEOCODING = "https://geocoding-api.open-meteo.com/v1"
FORECAST = "https://api.open-meteo.com/v1/forecast"
ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
AIR_QUALITY = "https://air-quality-api.open-meteo.com/v1/air-quality"
DAILY = "temperature_2m_max,temperature_2m_min,weather_code,precipitation_sum"
CURRENT = "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,is_day"
LOGGER = logging.getLogger(__name__)


def make_tls_context():
    """Keep TLS verification enabled, including on python.org macOS installs.

    Those installs may not have run Install Certificates.command yet. If their
    default CA store is empty, load the existing macOS CA bundle instead.
    """
    context = ssl.create_default_context()
    system_bundle = Path("/etc/ssl/cert.pem")
    if sys.platform == "darwin" and context.cert_store_stats()["x509_ca"] == 0 and system_bundle.is_file():
        context.load_verify_locations(cafile=str(system_bundle))
    return context


def local_today(location):
    try:
        return datetime.now(ZoneInfo(location["timezone"])).date()
    except (ZoneInfoNotFoundError, KeyError):
        return datetime.now(timezone.utc).date()


def validate_dates(start, end, today):
    if not all(isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) for v in (start, end)):
        raise AppError("Use YYYY-MM-DD for both dates.")
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError as exc:
        raise AppError("Enter valid calendar dates.") from exc
    if first > last:
        raise AppError("Start date must be on or before end date.")
    if first < date(1940, 1, 1):
        raise AppError("Historical weather is available from January 1, 1940.")
    if last > today + timedelta(days=15):
        raise AppError("Forecasts are available through " + (today + timedelta(days=15)).isoformat() + ".")
    if (last - first).days >= 31:
        raise AppError("Choose a maximum of 31 days per saved query.")
    return first, last


def normalize_location(raw):
    try:
        latitude, longitude = float(raw["latitude"]), float(raw["longitude"])
        if not (math.isfinite(latitude) and math.isfinite(longitude) and -90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ValueError
        label = ", ".join(dict.fromkeys(str(raw[k]) for k in ("name", "admin1", "country") if raw.get(k)))
        if not label:
            raise ValueError
        return {"id": raw["id"], "name": raw["name"], "label": label,
                "latitude": latitude, "longitude": longitude, "timezone": raw.get("timezone", "UTC")}
    except (KeyError, TypeError, ValueError) as exc:
        raise AppError("The location service returned an incomplete result. Try another city.", 502, "upstream_error") from exc


class WeatherClient:
    def __init__(self, opener=None):
        self.opener = opener or partial(urlopen, context=make_tls_context())

    def _get(self, url, params):
        try:
            query = Request(url + "?" + urlencode(params), headers={"User-Agent": "WeatherAtlasAssessment/1.0", "Accept": "application/json"})
            with self.opener(query, timeout=15) as response:
                raw = response.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024:
                raise ValueError("Oversized provider response")
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("error"):
                raise ValueError("Unexpected provider response")
            return data
        except (TimeoutError, socket.timeout) as exc:
            raise AppError("The weather service took too long. Please try again.", 504, "upstream_timeout") from exc
        except URLError as exc:
            LOGGER.warning("Provider request failed (%s): %s", type(exc.reason).__name__, exc.reason)
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise AppError("The weather service took too long. Please try again.", 504, "upstream_timeout") from exc
            if isinstance(exc.reason, ssl.SSLCertVerificationError):
                raise AppError("Python could not verify the weather service's HTTPS certificate. Check the trusted certificate setup, then restart the app.", 502, "tls_verification_failed") from exc
            raise AppError("The weather service is temporarily unavailable. Please try again.", 502, "upstream_error") from exc
        except (HTTPError, ValueError, OSError) as exc:
            raise AppError("The weather service is temporarily unavailable. Please try again.", 502, "upstream_error") from exc

    def search(self, query):
        if not isinstance(query, str) or not 2 <= len(query.strip()) <= 100:
            raise AppError("Enter a city or postal code between 2 and 100 characters.")
        data = self._get(GEOCODING + "/search", {"name": query.strip(), "count": 8, "language": "en", "format": "json"})
        raw_results = data.get("results", [])
        if not isinstance(raw_results, list):
            raise AppError("The location service returned an invalid response.", 502, "upstream_error")
        return [normalize_location(item) for item in raw_results]

    def location(self, location_id):
        if isinstance(location_id, bool) or not re.fullmatch(r"[1-9]\d{0,9}", str(location_id)):
            raise AppError("Choose a valid city from the search results.")
        data = self._get(GEOCODING + "/get", {"id": int(location_id)})
        if not data.get("id"):
            raise AppError("Location not found. Please search again.", 404, "location_not_found")
        return normalize_location(data)

    @staticmethod
    def _daily(data, first, last, source):
        try:
            daily = data["daily"]
            times = daily["time"]
            fields = ["temperature_2m_min", "temperature_2m_max", "weather_code", "precipitation_sum"]
            if not isinstance(times, list) or any(not isinstance(daily.get(k), list) or len(daily[k]) != len(times) for k in fields):
                raise ValueError
            rows = []
            for i, day in enumerate(times):
                parsed = date.fromisoformat(day)
                if not first <= parsed <= last:
                    continue
                low, high = daily[fields[0]][i], daily[fields[1]][i]
                if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in (low, high)) or low > high:
                    raise ValueError
                rows.append({"date": day, "min_c": low, "max_c": high,
                             "weather_code": daily["weather_code"][i],
                             "precipitation_mm": daily["precipitation_sum"][i], "source": source})
            expected = [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]
            if [r["date"] for r in rows] != expected:
                raise ValueError
            return rows
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise AppError("Complete weather data is unavailable for that date range. Try a different range.", 502, "incomplete_weather") from exc

    def daily(self, location, first, last):
        # Reanalysis has publication lag. Recent days use the forecast API's past-day data.
        boundary = local_today(location) - timedelta(days=5)
        pieces = []
        if first <= boundary:
            pieces.append((ARCHIVE, first, min(last, boundary), "historical_reanalysis"))
        if last > boundary:
            pieces.append((FORECAST, max(first, boundary + timedelta(days=1)), last, "forecast_model"))
        rows = []
        for url, start, end, source in pieces:
            data = self._get(url, {"latitude": location["latitude"], "longitude": location["longitude"],
                                  "timezone": location["timezone"], "daily": DAILY,
                                  "start_date": start.isoformat(), "end_date": end.isoformat(),
                                  "temperature_unit": "celsius"})
            rows.extend(self._daily(data, start, end, source))
        return rows

    def current(self, location):
        today = local_today(location)
        data = self._get(FORECAST, {"latitude": location["latitude"], "longitude": location["longitude"],
                                  "timezone": location["timezone"], "current": CURRENT, "daily": DAILY,
                                  "forecast_days": 5, "temperature_unit": "celsius", "wind_speed_unit": "kmh"})
        current = data.get("current")
        if not isinstance(current, dict) or not isinstance(current.get("temperature_2m"), (float, int)) or not current.get("time"):
            raise AppError("Current weather data is unavailable for this location.", 502, "incomplete_weather")
        return {"location": location, "current": current,
                "forecast": self._daily(data, today, today + timedelta(days=4), "forecast_model"),
                "fetched_at": datetime.now(timezone.utc).isoformat()}

    def air_quality(self, location):
        data = self._get(AIR_QUALITY, {"latitude": location["latitude"], "longitude": location["longitude"],
                                     "timezone": location["timezone"], "current": "us_aqi,pm2_5", "forecast_days": 1})
        current = data.get("current")
        if not isinstance(current, dict) or current.get("us_aqi") is None:
            raise AppError("Air quality data is currently unavailable.", 502, "incomplete_air_quality")
        return {"location": location, "current": current, "source": "CAMS via Open-Meteo"}
