# Validation record

Checked on **2026-12-03** with **Python 3.13.15**.

## Passed in the development environment

Command: `python3 -m unittest discover -s tests -v`

**26 tests passed** after the HTTPS certificate fix (24 before that fix). These exercise the real application request handler, weather
response parser, and SQLite repository with an isolated temporary database and
controlled upstream responses. No synthetic weather data is loaded into the app.

Coverage includes:

- Static assets and local database health.
- Geocoding results, no results, invalid IDs, current weather, five-day forecast and air quality parsing.
- Create/read/update/delete and persistence after reconstructing the application.
- Note-only updates without network calls; location/date updates with refreshed data.
- Failed updates preserving the original snapshot, and stale-version conflicts.
- Cascading daily-data deletion, pagination, and parameterized SQL behavior.
- CSV/JSON round-trip export, Unicode notes and spreadsheet formula escaping.
- Reversed/malformed/out-of-bounds dates, valid leap day, 31-day boundary and timezone-specific dates.
- Incomplete/malformed provider data, upstream failures/timeouts, and mixed historical/forecast ranges.
- JSON/content-type validation, body limits, cross-site writes and unavailable file paths.

## Earlier environment limitations

The development command runner blocks outbound DNS/network requests and local
server listening. Two explicit checks were attempted:

1. `python3 app.py`: local listening was rejected with `Operation not permitted`.
2. `python3 scripts/live_check.py`: the first actual geocoding request returned
   the application's `502 upstream_error` because the runner could not reach the provider.

These were the initial development results. External API access was subsequently
verified successfully after fixing the certificate configuration, as recorded
below. Actual HTTP serving with the updated code, browser interactions and
visual responsiveness still need end-to-end verification after a server restart.

## Required local verification before submission

1. In a normal Terminal, run `python3 scripts/live_check.py`. A successful result
   prints `"passed": true` and per-request statuses. If a provider rejects a
   request, use the actual output to resolve it before recording/submitting.
2. Run `python3 app.py`, then open http://127.0.0.1:8765.
3. Search/select New York; verify live values, a five-day forecast and the air quality panel.
4. Save the default date range; open its daily table; export CSV and JSON.
5. Edit its note, then date range; refresh the browser to verify persistence.
6. Save a historical range and a range spanning recent past and forecast days.
7. Search a nonexistent location; try reversed dates; verify understandable errors.
8. Delete a record made for testing, then verify it is no longer listed.
9. Resize the browser to phone/tablet widths; check input controls, record actions and horizontal table scrolling.

Once these checks are performed, update this record with actual outcomes rather
than treating the offline test result as proof of live/browser functionality.

## Startup correction — 2026-12-03

A local listener check found macOS Control Center occupying TCP port 5000.
The app default was changed to 8765; no listener was found on that port at the
time of the check. The macOS launcher now opens the browser only after the
server binds successfully. The managed command runner still cannot start the
listener, so actual startup must be verified from the user’s normal Terminal.

## HTTPS certificate correction — 2026-12-03

After the user started the local service, an actual provider request exposed
`SSLCertVerificationError: unable to get local issuer certificate`. The Python
3.13 default CA paths were absent. Loading the existing macOS CA bundle at
`/etc/ssl/cert.pem` allowed the real New York geocoding request to return HTTP 200.

The app now uses that system bundle when its default CA store is empty on macOS.
Certificate and hostname verification remain enabled; regression tests cover the
missing-bundle case and retained TLS verification. A running service must be
restarted to load this change.

## Live external API verification — 2026-12-03

`python3 -u scripts/live_check.py` completed successfully at
2026-12-03T18:50:59Z: **25 checks passed**, with the real Open-Meteo services and
a temporary SQLite database. No notebook records were changed.

The successful checks cover New York geocoding, current weather/five-day
forecast, air quality, and three ranges: future, historical and mixed past/future.
Each range was created, read, updated, exported as JSON and CSV, deleted and
confirmed absent. The final list request also succeeded.

This tests the real application handler, SQLite persistence and outbound HTTPS
integration. It does not by itself prove browser interactions or the HTTP socket
adapter. Those remain to be checked using the restarted local application.
