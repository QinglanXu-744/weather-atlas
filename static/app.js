"use strict";

const $ = (id) => document.getElementById(id);
const state = { location: null, weather: null, unit: "c", records: [], total: 0, editing: null, detail: null, weatherRequest: 0, busy: false };
let toastTimer;
function toast(message, error = false) {
  $("toast").textContent = message;
  $("toast").className = error ? "error" : "";
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, error ? 8000 : 4200);
}
async function api(path, options = {}) {
  const response = await fetch(path, { ...options, headers: { "Content-Type": "application/json", ...options.headers } });
  if (response.status === 204) return null;
  let result;
  try { result = await response.json(); } catch { throw new Error("The server returned an unreadable response. Please try again."); }
  if (!response.ok) throw new Error(result.error?.message || "The request could not be completed.");
  return result;
}
function el(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}
function temperature(value) {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return Math.round(state.unit === "f" ? value * 9 / 5 + 32 : value) + "°" + state.unit.toUpperCase();
}
function condition(code) {
  if (code === 0) return ["☀", "Clear sky"];
  if ([1, 2].includes(code)) return ["⛅", "Partly cloudy"];
  if (code === 3) return ["☁", "Overcast"];
  if ([45, 48].includes(code)) return ["🌫", "Fog"];
  if ([51, 53, 55, 56, 57].includes(code)) return ["🌦", "Drizzle"];
  if ([61, 63, 65, 66, 67, 80, 81, 82].includes(code)) return ["🌧", "Rain"];
  if ([71, 73, 75, 77, 85, 86].includes(code)) return ["❄", "Snow"];
  if ([95, 96, 99].includes(code)) return ["⛈", "Thunderstorm"];
  return ["☁", "Conditions unavailable"];
}
function localDate(location, offset = 0) {
  const parts = new Intl.DateTimeFormat("en-US", { timeZone: location.timezone, year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(new Date());
  const values = Object.fromEntries(parts.map(p => [p.type, p.value]));
  const day = new Date(`${values.year}-${values.month}-${values.day}T12:00:00Z`);
  day.setUTCDate(day.getUTCDate() + offset);
  return day.toISOString().slice(0, 10);
}
function setDateLimits() {
  if (!state.location) return;
  $("start-date").max = $("end-date").max = localDate(state.location, 15);
}
function renderWeather() {
  if (!state.weather) return;
  const { current, location, forecast } = state.weather;
  $("weather-empty").hidden = true;
  $("weather-content").hidden = false;
  $("forecast-section").hidden = false;
  $("current-location").textContent = location.label;
  $("current-time").textContent = `${current.time.replace("T", " · ")} · ${location.timezone}`;
  $("temperature").textContent = temperature(current.temperature_2m);
  const [icon, description] = condition(current.weather_code);
  $("weather-icon").textContent = current.is_day === 0 && current.weather_code === 0 ? "☾" : icon;
  $("condition").textContent = description;
  $("feels-like").textContent = temperature(current.apparent_temperature);
  $("humidity").textContent = current.relative_humidity_2m == null ? "—" : `${current.relative_humidity_2m}%`;
  $("wind").textContent = current.wind_speed_10m == null ? "—" : `${current.wind_speed_10m} km/h`;
  $("forecast").replaceChildren(...forecast.map((day) => {
    const item = el("div", "forecast-day");
    const weekday = new Intl.DateTimeFormat("en-US", { weekday: "short", timeZone: "UTC" }).format(new Date(day.date + "T12:00:00Z"));
    item.append(el("div", "muted", weekday), el("div", "day-icon", condition(day.weather_code)[0]), el("div", "day-temp", `${temperature(day.min_c)} → ${temperature(day.max_c)}`));
    item.title = `${day.date}: ${condition(day.weather_code)[1]}`;
    return item;
  }));
}
async function loadWeather(location) {
  const requestId = ++state.weatherRequest;
  state.weather = null;
  $("weather-content").hidden = true;
  $("forecast-section").hidden = true;
  $("weather-empty").hidden = false;
  $("weather-empty").replaceChildren(el("span", "empty-icon", "☁"), el("h3", "", "Checking the sky…"), el("p", "", location.label));
  try {
    const data = await api(`/api/weather/current?location_id=${location.id}`);
    if (requestId !== state.weatherRequest) return;
    state.weather = data;
    renderWeather();
    $("aqi").textContent = "Loading…";
    $("aqi-note").textContent = "";
    try {
      const air = await api(`/api/air-quality?location_id=${location.id}`);
      if (requestId !== state.weatherRequest) return;
      $("aqi").textContent = String(Math.round(air.current.us_aqi));
      $("aqi-note").textContent = `PM2.5: ${air.current.pm2_5 ?? "—"} µg/m³ · ${air.current.time.replace("T", " ")} · modeled estimate`;
    } catch (error) {
      if (requestId !== state.weatherRequest) return;
      $("aqi").textContent = "Unavailable";
      $("aqi-note").textContent = error.message;
    }
  } catch (error) {
    if (requestId !== state.weatherRequest) return;
    $("weather-empty").replaceChildren(el("span", "empty-icon", "☁"), el("h3", "", "Couldn't load the weather."), el("p", "", error.message));
    toast(error.message, true);
  }
}
function chooseLocation(location) {
  state.location = location;
  $("selected-place").textContent = location.label;
  $("save-button").disabled = state.busy;
  setDateLimits();
  if (!state.editing) {
    $("start-date").value = localDate(location);
    $("end-date").value = localDate(location, 4);
  }
  $("search-results").replaceChildren();
  $("search-status").textContent = `Selected ${location.label}.`;
  loadWeather(location);
}
$("search-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("search-button").disabled = true;
  $("search-status").textContent = "Finding matching places…";
  $("search-results").replaceChildren();
  try {
    const data = await api(`/api/locations?q=${encodeURIComponent($("search-input").value.trim())}`);
    $("search-status").textContent = data.locations.length ? "Choose a location:" : "No places found. Try a nearby city or a different spelling.";
    $("search-results").replaceChildren(...data.locations.map((location) => {
      const button = el("button", "place-option", location.label);
      button.type = "button";
      button.addEventListener("click", () => chooseLocation(location));
      return button;
    }));
  } catch (error) { $("search-status").textContent = error.message; toast(error.message, true); }
  finally { $("search-button").disabled = false; }
});
function resetEditor() {
  state.editing = null;
  $("editor-heading").textContent = "Save a weather query";
  $("save-button").textContent = "Fetch & save query +";
  $("cancel-edit").hidden = true;
  $("note").value = "";
  if (state.location) {
    $("start-date").value = localDate(state.location);
    $("end-date").value = localDate(state.location, 4);
  }
}
$("cancel-edit").addEventListener("click", resetEditor);
$("query-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!state.location || state.busy) return;
  const start = $("start-date").value;
  const end = $("end-date").value;
  if (start > end) return toast("Start date must be on or before end date.", true);
  if ((new Date(end) - new Date(start)) / 86400000 >= 31) return toast("Choose a maximum of 31 days per query.", true);
  const editing = state.editing;
  const payload = { note: $("note").value };
  if (editing) {
    payload.version = editing.version;
    if (state.location.id !== editing.location.id) payload.location_id = state.location.id;
    if (start !== editing.start_date) payload.start_date = start;
    if (end !== editing.end_date) payload.end_date = end;
  } else Object.assign(payload, { location_id: state.location.id, start_date: start, end_date: end });
  state.busy = true;
  $("query-form").setAttribute("aria-busy", "true");
  $("save-button").disabled = true;
  $("save-button").textContent = "Saving…";
  $("cancel-edit").disabled = true;
  try {
    const record = await api(editing ? `/api/queries/${editing.id}` : "/api/queries", { method: editing ? "PATCH" : "POST", body: JSON.stringify(payload) });
    resetEditor();
    await loadRecords();
    showDetail(record);
    toast(editing ? "Query updated." : "Weather query saved.");
  } catch (error) { toast(error.message, true); }
  finally {
    state.busy = false;
    $("query-form").removeAttribute("aria-busy");
    $("save-button").disabled = !state.location;
    $("save-button").textContent = state.editing ? "Save changes" : "Fetch & save query +";
    $("cancel-edit").disabled = false;
  }
});
function showDetail(record) {
  state.detail = record;
  $("record-detail").hidden = false;
  $("detail-title").textContent = record.location.label;
  $("detail-subtitle").textContent = `${record.start_date} → ${record.end_date} · ${record.location.timezone} · Saved ${new Date(record.updated_at).toLocaleString()} · Version ${record.version}`;
  $("detail-note").textContent = record.note;
  $("detail-note").hidden = !record.note;
  $("export-csv").href = `/api/queries/${record.id}/export?format=csv`;
  $("export-json").href = `/api/queries/${record.id}/export?format=json`;
  $("detail-days").replaceChildren(...record.days.map((day) => {
    const tr = el("tr");
    for (const value of [day.date, condition(day.weather_code)[1], temperature(day.min_c), temperature(day.max_c), day.precipitation_mm == null ? "—" : `${day.precipitation_mm} mm`, day.source === "historical_reanalysis" ? "Historical reanalysis" : "Forecast model"]) tr.append(el("td", "", value));
    return tr;
  }));
  renderRecords();
}
function renderRecords() {
  $("record-count").textContent = String(state.total);
  $("load-more").hidden = state.records.length >= state.total;
  if (!state.records.length) {
    $("saved-records").replaceChildren(el("div", "history-empty", "Your notebook is waiting. Save your first query above."));
    return;
  }
  $("saved-records").replaceChildren(...state.records.map((record) => {
    const card = el("article", "record-card" + (state.detail?.id === record.id ? " selected" : ""));
    card.append(el("div", "record-location", record.location.label), el("div", "record-dates", `${record.start_date} → ${record.end_date} · ${record.days.length} days`));
    if (record.note) card.append(el("p", "record-note", record.note));
    const actions = el("div", "record-actions");
    const view = el("button", "text-button", "View data ↗");
    view.addEventListener("click", async () => {
      try { showDetail(await api(`/api/queries/${record.id}`)); $("record-detail").scrollIntoView({ behavior: "smooth", block: "start" }); }
      catch (error) { toast(error.message, true); }
    });
    const edit = el("button", "text-button", "Edit");
    edit.addEventListener("click", async () => {
      if (state.busy) return;
      try {
        const fresh = await api(`/api/queries/${record.id}`);
        state.editing = fresh;
        state.location = fresh.location;
        $("selected-place").textContent = fresh.location.label;
        $("editor-heading").textContent = `Edit query #${fresh.id}`;
        $("start-date").value = fresh.start_date;
        $("end-date").value = fresh.end_date;
        $("note").value = fresh.note;
        $("save-button").disabled = false;
        $("save-button").textContent = "Save changes";
        $("cancel-edit").hidden = false;
        setDateLimits();
        loadWeather(fresh.location);
        $("query-form").scrollIntoView({ behavior: "smooth", block: "center" });
        $("note").focus({ preventScroll: true });
      } catch (error) { toast(error.message, true); }
    });
    const remove = el("button", "text-button delete-button", "Delete");
    remove.addEventListener("click", async () => {
      if (state.busy || !window.confirm(`Delete the saved query for ${record.location.label}?`)) return;
      remove.disabled = true;
      try {
        await api(`/api/queries/${record.id}`, { method: "DELETE" });
        if (state.detail?.id === record.id) { state.detail = null; $("record-detail").hidden = true; }
        if (state.editing?.id === record.id) resetEditor();
        await loadRecords();
        toast("Query deleted.");
      } catch (error) { toast(error.message, true); }
      finally { remove.disabled = false; }
    });
    actions.append(view, edit, remove);
    card.append(actions);
    return card;
  }));
}
async function loadRecords(append = false) {
  $("history-status").textContent = "Loading saved queries…";
  $("refresh-records").disabled = $("load-more").disabled = true;
  try {
    const data = await api(`/api/queries?limit=20&offset=${append ? state.records.length : 0}`);
    state.records = append ? state.records.concat(data.records) : data.records;
    state.total = data.total;
    renderRecords();
    $("history-status").textContent = state.total ? `Showing ${state.records.length} of ${state.total} saved queries.` : "";
  } catch (error) { $("history-status").textContent = error.message; }
  finally { $("refresh-records").disabled = $("load-more").disabled = false; }
}
$("refresh-records").addEventListener("click", () => loadRecords());
$("load-more").addEventListener("click", () => loadRecords(true));
document.querySelectorAll('input[name="unit"]').forEach(input => input.addEventListener("change", () => {
  state.unit = input.value;
  renderWeather();
  if (state.detail) showDetail(state.detail);
}));
loadRecords();
