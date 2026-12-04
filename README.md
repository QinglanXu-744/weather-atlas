# Weather Atlas

**Author: Qinglan Xu**  
**Submission scope: PM Accelerator Backend Engineering Assessment #2**

A runnable weather application with a Python REST API, persistent SQLite notebook,
current weather, a five-day forecast, historical date-range queries, and CSV/JSON exports.
The browser interface is vanilla JavaScript. This is a **Backend** submission; it is
not presented as the separate JavaScript-framework Frontend Assessment #1.

## Run locally

Requires **Python 3.11 or later**, a modern browser, and internet access for weather
requests. There are **no third-party Python dependencies and no API keys**.

On macOS, if a python.org installation has no default trusted CA bundle, the
app loads the existing macOS bundle at `/etc/ssl/cert.pem`. HTTPS certificate and
hostname verification remain enabled.

```bash
python3 app.py
```

Open **http://127.0.0.1:8765**. On macOS, you can also double-click
`Start_Weather_Atlas.command`, leave the Terminal window open, and open that URL.
Press **Ctrl+C** in Terminal to stop the server.

If port 8765 is in use:

```bash
PORT=5050 python3 app.py
```

Then open http://127.0.0.1:5050. An “Operation not permitted” error means the
execution environment does not allow a local listener; changing the port will
not resolve that restriction. Run the command in your own Terminal instead.

The database is created automatically at `instance/weather.sqlite3`. Set
`WEATHER_DB=/absolute/path/weather.sqlite3` to use another database. No seeded
weather records, mock data, or offline weather fallback are included in the app.

## Use the app

1. Search a city or postal code. Choose an actual result to resolve ambiguity.
2. View current weather, a five-day forecast, and current modeled air quality.
3. Choose a start/end date, optionally add a note, and select **Fetch & save query**.
4. Use **View data** to inspect the saved daily temperatures and precipitation.
5. Use **Edit** to change the note, dates, or location. To change a location while
   editing, search and select a different city, then save the changes.
6. Export the selected record to **CSV** or **JSON**, or delete it after confirmation.

The °C/°F switch changes display only. Stored and exported temperatures remain in
Celsius, with explicit field names. Refreshing the browser does not erase saved data.

## Assessment coverage

| Requirement | Implementation |
| --- | --- |
| Real current weather by user-entered location | Geocoding search + current-weather endpoint |
| Create a location/date-range query | `POST /api/queries`; input + fetched daily data saved together |
| Validate dates and actual locations | Server-side date checks and provider-resolved GeoNames IDs |
| Read previous requests | List and individual endpoints; visible saved-query notebook |
| Update stored information | Notes, date ranges and location; changing dates/location re-fetches weather |
| Delete records | Record endpoint; related daily data removed with foreign-key cascade |
| SQL persistence | SQLite tables for queries and daily weather |
| Data export | CSV and JSON downloads from persisted data |
| Additional API integration | Open-Meteo Air Quality API (CAMS US AQI and PM2.5) |
| Name and PM Accelerator information | Header and About section in the app |
| Code and run instructions | This README and `requirements.txt` |

## API

All `/api/` responses use JSON except CSV exports and successful DELETE responses.
Errors have this form:

```json
{"error":{"code":"invalid_input","message":"Start date must be on or before end date."}}
```

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/api/health` | Local service/database health; does not call weather provider |
| GET | `/api/locations?q=New%20York` | Up to eight matching locations |
| GET | `/api/weather/current?location_id=5128581` | Current weather and five daily forecast entries |
| GET | `/api/air-quality?location_id=5128581` | Current modeled US AQI and PM2.5 |
| POST | `/api/queries` | Create a saved date-range query |
| GET | `/api/queries?limit=20&offset=0` | Paginated records, latest first |
| GET | `/api/queries/1` | One persisted query and its daily values |
| PATCH | `/api/queries/1` | Update location, dates and/or note |
| DELETE | `/api/queries/1` | Delete query; returns 204 |
| GET | `/api/queries/1/export?format=csv` | Download CSV |
| GET | `/api/queries/1/export?format=json` | Download JSON |

Example create body (dates are examples; use a valid range):

```json
{
  "location_id": 5128581,
  "start_date": "2026-11-01",
  "end_date": "2026-11-05",
  "note": "Compare temperatures before a trip"
}
```

Successful creates return `201`, the saved record, and a `Location` header.
To update, send the most recently read `version`:

```json
{"version":1,"note":"Updated trip note"}
```

Stale versions return `409`, avoiding silent overwrites. Notes update without an
upstream request. Weather measurements are read-only; date/location changes fetch
new provider data rather than allowing invented temperatures. Failed weather
requests leave the original record unchanged. Deletes return `404` if absent.

Other statuses include `400` invalid input, `403` cross-site write, `404` missing
record, `405` unsupported method, `413` oversized body, `415` wrong content type,
`502` unavailable/incomplete upstream data, `503` unavailable database, and `504`
upstream timeout.

## Data boundaries and design decisions

- Inclusive date ranges, maximum **31 days** per saved query, earliest **1940-01-01**.
- Latest allowed date is **today + 15 days**, based on the chosen city's timezone.
  Specific model availability can still vary; incomplete data produces an error,
  not a partially saved query.
- Dates through today minus five days use historical reanalysis. More recent
  dates use forecast-model data, including recent past days. Ranges spanning the
  boundary are split and merged with a completeness check. Each saved day includes
  its data-source category. Reanalysis and forecasts are model estimates, not
  direct station measurements.
- The current weather panel is live; saved queries are snapshots. Reading an old
  query never silently replaces its data with a newer forecast.
- Each write uses a SQLite transaction and parameterized SQL. Daily rows have a
  foreign key and a unique `(query_id, date)` key. A version column protects updates.
- Upstream HTTPS URLs are fixed. Requests have a 15-second timeout and a bounded
  response size. No submitted URL is fetched. Unavailable air quality does not
  hide otherwise successful current weather.
- The app renders user/provider strings with `textContent`, rejects cross-site
  changes, serves only three allowlisted UI files, and escapes formula-like text
  fields in CSV exports. Negative numeric temperatures remain numeric.
- No user accounts or row-level access control: shared records are intentional,
  as permitted by the assessment. The server binds only to loopback and validates
  local hostnames. This is a local assessment app, not a production deployment;
  internet hosting would require an appropriate deployment/authentication setup.
- No caching, background refresh, or automatic retry. This keeps snapshot semantics
  clear and avoids hidden extra upstream requests. Refresh/search explicitly.
- City names and postal codes are supported; GPS input, landmark search, and
  browser geolocation are not part of this Backend submission.

## Project structure

| File | Responsibility |
| --- | --- |
| `app.py` | Request validation, REST endpoints, exports and response formatting |
| `server.py` | Local threaded HTTP adapter |
| `weather.py` | Geocoding, current weather, historical/forecast data and air quality |
| `repository.py` | SQLite schema, transactions and persistence |
| `errors.py` | Safe error contract |
| `templates/index.html` | Accessible single-page UI and PMA information |
| `static/app.js` | Search, weather display, notebook CRUD and exports |
| `static/styles.css` | Responsive layout and styling |
| `tests/test_app.py` | Offline API/persistence/provider-contract tests |
| `scripts/live_check.py` | Explicit live integration check using a temporary database |

## Verification

Offline tests:

```bash
python3 -m unittest discover -s tests -v
```

These use controlled provider responses only inside tests, with the real API
application, parsing code and SQLite persistence. They do not verify external
provider availability or browser behavior.

Live integration check (requires internet, does not touch your saved notebook):

```bash
python3 scripts/live_check.py
```

It checks actual geocoding, current weather, air quality, future/history/mixed
date ranges, CRUD and exports. See `VALIDATION.md` for the verification actually
performed in the development environment and remaining checks.

## Attribution and usage

- [Open-Meteo forecast documentation](https://open-meteo.com/en/docs)
- [Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api)
- [Geocoding API](https://open-meteo.com/en/docs/geocoding-api), location data from [GeoNames](https://www.geonames.org/)
- [Air Quality API](https://open-meteo.com/en/docs/air-quality-api), modeled data from [Copernicus CAMS](https://atmosphere.copernicus.eu/)
- [Open-Meteo terms](https://open-meteo.com/en/terms): free hosted service intended for non-commercial usage; weather data attribution required. Review current terms before a commercial deployment.
- PM Accelerator About text is paraphrased from its [LinkedIn About section](https://www.linkedin.com/school/pmaccelerator/).

Code is provided under the MIT license. Provider data remains subject to its own
terms. Implementation and documentation were prepared with AI assistance; the
app does not claim to contain an ML model or LLM integration.
