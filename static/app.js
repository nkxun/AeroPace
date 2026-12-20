"use strict";
const el = id => document.getElementById(id);
const demo = el("demo");
const slider = el("offset-slider");
const exact = el("depart-at");
const deadline = el("arrive-by");
const planBtn = el("plan-btn");
const errorBox = el("plan-error");
const chat = el("chat-input");
const answer = el("chat-response");
const stationBtn = el("toggle-stations-btn");
const stationText = el("val-status-text");
const endpoints = [
  { select: el("origin-select"), lat: el("orig-lat"), lon: el("orig-lon") },
  { select: el("dest-select"), lat: el("dest-lat"), lon: el("dest-lon") }
];
const modes = () => document.querySelectorAll('input[name="mode"]');
let landmarks = {};
let map, tiles, bounds;
let routeLayers = [], stationLayers = [];
let stationsVisible = false;
let latestPlan, latestChat, latestStations;

function text(id, value) { el(id).textContent = value; }
function notice(id, message) {
  text(id, message);
  el(id).hidden = !message;
}
function removeLayers(layers) {
  for (const layer of layers) map?.removeLayer(layer);
  layers.length = 0;
}
function time(iso) { return iso?.slice(11, 16) || "—"; }
function dateTime(iso) {
  if (!iso) return "—";
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kolkata", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"
  }).format(new Date(iso));
}
function tripParams() {
  return new URLSearchParams({
    orig_lat: endpoints[0].lat.value, orig_lon: endpoints[0].lon.value,
    dest_lat: endpoints[1].lat.value, dest_lon: endpoints[1].lon.value,
    mode: document.querySelector('input[name="mode"]:checked').value,
    arrive_by: deadline.value, depart_at: exact.value,
    departure_offset_hr: exact.value ? "0" : slider.value,
    demo: demo.checked ? "1" : "0"
  });
}
function showDeparture() {
  const label = exact.value ? exact.value.replace("T", " ") + " IST"
    : Number(slider.value) === 0 ? "Leave now" : "In " + slider.value + " hr";
  text("offset-label", label);
  slider.setAttribute("aria-valuetext", label);
}
async function request(url, controller) {
  const timer = setTimeout(() => controller.abort(), 35000);
  try {
    const res = await fetch(url, {signal: controller.signal});
    if (!res.ok) {
      const problem = await res.json().catch(() => ({}));
      const names = {orig_lat: "Origin latitude", orig_lon: "Origin longitude",
        dest_lat: "Destination latitude", dest_lon: "Destination longitude"};
      const message = typeof problem.detail === "string" ? problem.detail : "Request failed. Please retry.";
      throw new Error(names[problem.field] ? message.replace(problem.field, names[problem.field]) : message);
    }
    return await res.json();
  } catch (err) {
    if (err.name === "AbortError") throw new Error("The request timed out. Retry or use demo mode.");
    if (err instanceof TypeError) throw new Error("Cannot reach AeroPace. Check the local server and retry.");
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

function setEndpoint(index, key, point) {
  const item = endpoints[index];
  item.select.value = key;
  item.lat.value = point.lat;
  item.lon.value = point.lon;
}

async function loadLandmarks() {
  const data = await request("/api/landmarks", new AbortController());
  landmarks = data.landmarks;
  endpoints.forEach(({select}, i) => {
    select.replaceChildren();
    for (const [key, info] of Object.entries(landmarks)) {
      select.add(new Option(info.name.split(/,| \(/)[0], key));
    }
    select.add(new Option("Custom coordinates", "custom"));
    const key = i ? "hazratganj" : "foet_lu";
    setEndpoint(i, key, landmarks[key]);
  });
}

function setTiles() {
  if (!map) return;
  if (demo.checked) {
    tiles.remove();
    notice("map-notice", "Demo mode · Pins only. No street map or verified route.");
  } else {
    notice("map-notice", "");
    tiles.addTo(map);
  }
}
function fitTrip() {
  if (map && bounds) map.fitBounds(bounds, {padding: [32, 32], maxZoom: 17, animate: false});
}
function initMap() {
  map = L.map("map", {scrollWheelZoom: false}).setView([26.875, 80.942], 12);
  tiles = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
  });
  tiles.on("tileerror", () => {
    if (!demo.checked) notice("map-notice", "Some map tiles are unavailable. Route details remain below.");
  });
  setTiles();
  map.on("click", e => {
    const index = document.querySelector('input[name="click-target"]:checked').value === "origin" ? 0 : 1;
    setEndpoint(index, "custom", {lat: e.latlng.lat.toFixed(4), lon: e.latlng.lng.toFixed(4)});
    runPlan();
  });
  map.on("resize", fitTrip);
}

function hideStations() {
  latestStations?.abort();
  latestStations = null;
  removeLayers(stationLayers);
  stationsVisible = false;
  stationBtn.disabled = false;
  stationBtn.textContent = "Show stations";
  stationBtn.setAttribute("aria-pressed", "false");
  stationBtn.classList.remove("active");
  stationText.textContent = "";
  el("station-list").replaceChildren();
}

async function showStations(supplied) {
  hideStations();
  const controller = latestStations = new AbortController();
  stationBtn.disabled = true;
  stationBtn.textContent = "Loading…";
  try {
    const data = supplied || await request("/api/stations?demo=" + Number(demo.checked), controller);
    if (controller !== latestStations) return;
    const cmp = data.comparison;
    stationText.textContent = data.source_label + (cmp
      ? " · Mean absolute difference from CAMS " + cmp.mae + " µg/m³ across " +
        cmp.matched_count + " matched readings. Descriptive comparison only."
      : " · No comparison available.");
    for (const st of data.stations) {
      const line = document.createElement("p");
      const source = data.is_live ? st.provider + " · " + dateTime(st.observed_at) +
        " IST (" + st.age_minutes + " min old at retrieval)" : "Demo example";
      line.textContent = st.name + " · " + st.pm25 + " " + st.unit + " · " + source;
      if (st.model_pm25 != null) line.textContent += " · CAMS " + st.model_pm25 + " " + st.unit;
      el("station-list").appendChild(line);
      if (!map) continue;
      const icon = L.divIcon({className: "station-marker-icon", iconSize: [30, 30],
        html: data.is_live ? String(Math.round(st.pm25)) : "D"});
      stationLayers.push(L.marker([st.lat, st.lon], {icon, title: st.name})
        .bindPopup(line.cloneNode(true)).addTo(map));
    }
    stationsVisible = true;
    stationBtn.textContent = "Hide stations";
    stationBtn.classList.add("active");
    stationBtn.setAttribute("aria-pressed", "true");
  } catch (err) {
    if (controller === latestStations) {
      hideStations();
      stationText.textContent = err.message;
    }
  } finally {
    if (controller === latestStations) stationBtn.disabled = false;
  }
}

function cancelChat() {
  latestChat?.abort();
  latestChat = null;
  el("chat-btn").disabled = false;
  answer.classList.add("hidden");
}
function stopPlan() {
  latestPlan?.abort();
  latestPlan = null;
  planBtn.disabled = false;
  planBtn.textContent = "Compare departures";
}
async function ask() {
  const query = chat.value.trim();
  if (!query) return chat.focus();
  cancelChat();
  const controller = latestChat = new AbortController();
  const params = tripParams();
  params.set("query", query);
  params.set("execute", "1");
  el("chat-btn").disabled = true;
  answer.classList.remove("hidden");
  answer.textContent = "Checking your request…";
  try {
    const data = await request("/api/chat?" + params, controller);
    if (controller !== latestChat) return;
    answer.textContent = data.explanation + " (" + data.parser + ")";
    if (data.needs_clarification) return;
    if (data.station_data) {
      await showStations(data.station_data);
      return;
    }
    if (!data.plan) return;
    stopPlan();
    errorBox.hidden = true;
    if (data.parsed_mode) for (const radio of modes()) radio.checked = radio.value === data.parsed_mode;
    if (data.parsed_origin && data.parsed_destination) {
      setEndpoint(0, data.parsed_origin, data.plan.origin);
      setEndpoint(1, data.parsed_destination, data.plan.destination);
    }
    if (data.parsed_offset != null || data.depart_at) {
      slider.value = data.parsed_offset ?? 0;
      exact.value = data.depart_at || "";
      showDeparture();
    }
    if (data.arrive_by) deadline.value = data.arrive_by;
    if (deadline.value || exact.value) el("times").open = true;
    renderPlan(data.plan);
  } catch (err) {
    if (controller === latestChat) answer.textContent = err.message;
  } finally {
    if (controller === latestChat) el("chat-btn").disabled = false;
  }
}

function pending(message) {
  cancelChat();
  stopPlan();
  clearRouteResults();
  errorBox.hidden = true;
  text("leave-by-banner", message);
}
async function runPlan() {
  pending("Comparing departures…");
  const controller = latestPlan = new AbortController();
  planBtn.disabled = true;
  planBtn.textContent = "Calculating…";
  try {
    const payload = await request("/api/plan?" + tripParams(), controller);
    if (controller !== latestPlan) return;
    renderPlan(payload);
  } catch (err) {
    if (controller !== latestPlan) return;
    clearRouteResults();
    notice("plan-error", err.message);
    text("leave-by-banner", "No recommendation for this request.");
    text("route-status-pill", "Route unavailable");
    text("aq-status-pill", "Air data unavailable");
  } finally {
    if (controller === latestPlan) stopPlan();
  }
}

function clearRouteResults() {
  removeLayers(routeLayers);
  bounds = null;
  for (const id of ["route-cards", "route-legend", "timeline-bars", "mode-note", "assumptions-list",
                    "timeline-note", "source-info"]) el(id).replaceChildren();
  document.querySelector("#mode-table tbody").replaceChildren();
  for (const [id, label] of [["route-status-pill", "Route"], ["aq-status-pill", "Air data"]]) {
    el(id).className = "pill";
    text(id, label + " pending");
  }
}

function renderPlan(data) {
  clearRouteResults();
  const {air_quality: aq, routing_meta: routing, evaluation: ev} = data;
  const fastest = ev.routes.find(r => r.route_id === ev.fastest_route_id);
  const reference = ev.routes.find(r => r.route_id === ev.lowest_dose_route_id);
  const multiple = ev.routes.length > 1;
  const example = !routing.is_live_routing || !aq.is_live;
  el("aq-status-pill").className = "pill " + (aq.is_live ? "pill-live" : "pill-fallback");
  text("aq-status-pill", (aq.is_live ? "PM2.5 " : "Demo PM2.5 ") + aq.active_pm25 + " µg/m³");
  el("route-status-pill").className = "pill " + (routing.is_live_routing ? "pill-live" : "pill-fallback");
  text("route-status-pill", routing.is_live_routing ? "OSRM · " + ev.selected_mode_label.split(" ")[0] : "Demo route");
  text("source-info", aq.source_label + " · " + dateTime(aq.valid_at) + " IST" +
    (aq.is_live ? " · Retrieved " + dateTime(aq.retrieved_at) + " IST" : "") + ". " + routing.routing_source);
  if (map) {
    for (const [i, point] of [data.origin, data.destination].entries()) {
      const title = i ? "Destination" : "Origin";
      const icon = L.divIcon({className: i ? "endpoint finish" : "endpoint", iconSize:[30,30], html:i ? "2" : "1"});
      routeLayers.push(L.marker([point.lat,point.lon], {icon,title}).addTo(map).bindPopup(title));
    }
  }
  for (const r of ev.routes) {
    const first = r === fastest;
    const color = first ? "#51e5bf" : "#81aeff";
    const legend = document.createElement("span");
    legend.style.color = color;
    legend.textContent = r.is_simulated_geometry ? "No verified street route" : r.name +
      (multiple ? (first ? " (fastest)" : " (alternative)") : " (only route found)");
    el("route-legend").appendChild(legend);
    if (map && !r.is_simulated_geometry) {
      const line = L.polyline(r.geometry, {color, weight: first ? 5 : 4, dashArray:first ? null : "9 7"});
      routeLayers.push(line.addTo(map).bindPopup(r.name + " · " + r.mode_duration_min + " min · " + r.dose_ug.mean_ug + " µg"));
    }
    const card = document.createElement("article");
    card.className = "route-card" + (first ? " fast-card" : "");
    card.innerHTML = `
      <div class="between"><h3>${r.name}</h3><small>${r.distance_km} km</small></div>
      <div class="dose-value">${r.mode_duration_min} min <small>· ${r.dose_ug.mean_ug} µg</small></div>
      <p>${time(ev.selected_departure)} → ${time(r.arrival_at)} IST ${r.meets_deadline === false ? "(late)" : ""}</p>
      <details><summary>Dose details</summary>
      <p>P10–P90 · ${r.dose_ug.p10_ug}–${r.dose_ug.p90_ug} µg · ${r.dose_per_km_ug} µg/km</p>
      <p>${r.corridor_assumption_note}</p>
      ${r.beats_fastest_pct != null ? "<p>Lower dose than fastest in " + r.beats_fastest_pct + "% of uncalibrated simulations.</p>" : ""}
      </details>`;
    el("route-cards").appendChild(card);
  }
  if (map) {
    bounds = L.featureGroup(routeLayers).getBounds();
    fitTrip();
  }
  const best = ev.best_departure_window;
  const banner = el("leave-by-banner");
  if (!best) {
    banner.textContent = "No departure meets your deadline. Try leaving earlier or adjusting the deadline.";
  } else {
    const delay = best.wait_minutes > 0
      ? "Wait " + best.wait_minutes + " min from " + time(ev.selected_departure) +
        " for an estimated " + ev.time_shift_saving_pct + "% lower dose. Lower in " +
        ev.time_shift_win_pct + "% of paired simulations (uncalibrated)."
      : "No extra wait needed.";
    banner.innerHTML = `
      <strong>${example ? "Demo estimate" : "Lowest estimated dose"} · ${reference.name}</strong>
      <div class="times"><div><small>Leave</small>${time(best.iso_time)}</div><span>→</span>
      <div><small>Arrive</small>${time(best.arrival_at)}</div></div>
      <small>${dateTime(best.iso_time)} → ${dateTime(best.arrival_at)} IST</small>
      <div><b>${best.mean_dose_ug} µg</b> <small>· P10–P90 ${best.p10_ug}–${best.p90_ug} µg</small></div>
      <small>${delay}</small>`;
  }
  const max = Math.max(...ev.departure_windows.map(w => w.mean_dose_ug), 0.01);
  for (const w of ev.departure_windows) {
    const row = document.createElement("div");
    const chosen = w.iso_time === best?.iso_time;
    row.className = "chart-line time-row" + (chosen ? " best-slot" : !w.meets_deadline ? " late" : "");
    row.title = w.time_label + " → " + w.arrival_label + " · " + w.ambient_pm25 + " µg/m³";
    row.innerHTML = `<span>${time(w.iso_time)}</span><span>${time(w.arrival_at)}</span>
      <div class="bar-wrap"><div class="bar-fill" style="width:${w.mean_dose_ug / max * 100}%"></div></div>
      <span>${w.mean_dose_ug}</span>`;
    if (!w.meets_deadline || chosen) {
      const note = document.createElement("b");
      note.textContent = chosen ? "Best" : "Late";
      row.children[2].appendChild(note);
    }
    row.setAttribute("role", "listitem");
    row.setAttribute("aria-label", row.title + ", " + w.mean_dose_ug + " micrograms" +
      (chosen ? ", best" : !w.meets_deadline ? ", late" : ""));
    el("timeline-bars").appendChild(row);
  }
  text("timeline-note", "Trip average at the suggested time" + (best ? " · " + best.ambient_pm25 + " µg/m³" : " unavailable") +
    (ev.forecast_limited || ev.excluded_routes || ev.mode_comparison.length < 4 ? ". Options beyond forecast coverage are omitted." : ""));
  text("mode-note", "At " + dateTime(ev.selected_departure) + " IST · " + fastest.distance_km +
    " km. " + (routing.is_live_routing ? "Other modes use assumed speeds for the same distance." : "All speeds are illustrative."));
  const tbody = document.querySelector("#mode-table tbody");
  for (const m of ev.mode_comparison) {
    const tr = document.createElement("tr");
    if (m.mode_key === ev.selected_mode) tr.className = "active-mode-row";
    tr.innerHTML = `<th scope="row">${m.label}</th><td>${m.duration_min} min</td><td>${m.mean_dose_ug}</td>
      <td>${m.p10_ug}–${m.p90_ug}</td><td>${m.dose_per_km_ug}</td><td>${m.relative_to_car_per_km ?? "N/A"}</td>`;
    tbody.appendChild(tr);
  }
  for (const item of ev.assumptions_and_disclaimers) {
    const li = document.createElement("li");
    li.textContent = item;
    el("assumptions-list").appendChild(li);
  }
}

function bindControls() {
  for (const [i, item] of endpoints.entries()) {
    item.select.addEventListener("change", () => {
      const key = item.select.value;
      if (key === "custom") {
        cancelChat();
        el("coords").open = true;
        item.lat.focus();
      } else {
        setEndpoint(i, key, landmarks[key]);
        runPlan();
      }
    });
    for (const field of [item.lat,item.lon]) {
      field.addEventListener("input", () => {
        item.select.value = "custom";
        pending("Compare departures to update your trip.");
      });
      field.addEventListener("keydown", e => { if (e.key === "Enter") runPlan(); });
    }
  }
  el("swap").addEventListener("click", () => {
    const [a,b] = endpoints;
    for (const field of ["select","lat","lon"]) {
      [a[field].value,b[field].value] = [b[field].value,a[field].value];
    }
    runPlan();
  });
  el("recenter").addEventListener("click", fitTrip);
  stationBtn.addEventListener("click", () => stationsVisible ? hideStations() : showStations());
  slider.addEventListener("input", () => {
    exact.value = "";
    showDeparture();
    pending("Adjusting departure…");
  });
  slider.addEventListener("change", runPlan);
  exact.addEventListener("change", () => {
    slider.value = 0;
    showDeparture();
    runPlan();
  });
  deadline.addEventListener("change", runPlan);
  for (const radio of modes()) radio.addEventListener("change", runPlan);
  planBtn.addEventListener("click", runPlan);
  chat.addEventListener("input", cancelChat);
  chat.addEventListener("keydown", e => { if (e.key === "Enter" && !e.isComposing) ask(); });
  el("chat-btn").addEventListener("click", ask);
  demo.addEventListener("change", () => {
    hideStations();
    setTiles();
    runPlan();
  });
}

window.addEventListener("DOMContentLoaded", async () => {
  const narrow = window.matchMedia("(max-width:780px)");
  el("hourly").open = !narrow.matches;
  narrow.addEventListener("change", () => { el("hourly").open = !narrow.matches; });
  demo.checked = new URLSearchParams(location.search).get("demo") === "1";
  try {
    await loadLandmarks();
  } catch {
    for (const item of endpoints) item.select.replaceChildren(new Option("Custom coordinates", "custom"));
    el("coords").open = true;
    notice("landmark-error", "Presets unavailable. Enter coordinates or reload to retry.");
  }
  bindControls();
  try {
    initMap();
  } catch {
    map = null;
    el("map").hidden = el("pin-tools").hidden = true;
    notice("map-notice", "Map unavailable. Use presets or coordinates to plan a trip.");
  }
  showDeparture();
  runPlan();
});
