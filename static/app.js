// AeroPace Phase 1 Frontend Controller (Leaflet + Deterministic API)
let map;
let routeLayers = [];
let originMarker = null;
let destMarker = null;
let landmarksData = {};
let stationLayers = [];
let stationsVisible = false;


const origSelect = document.getElementById("origin-select");
const destSelect = document.getElementById("dest-select");
const origLatInput = document.getElementById("orig-lat");
const origLonInput = document.getElementById("orig-lon");
const destLatInput = document.getElementById("dest-lat");
const destLonInput = document.getElementById("dest-lon");
const modeSelect = document.getElementById("mode-select");
const departAt = document.getElementById("depart-at");
const arriveBy = document.getElementById("arrive-by");
const offsetSlider = document.getElementById("offset-slider");
const offsetLabel = document.getElementById("offset-label");
const planBtn = document.getElementById("plan-btn");
const planError = document.getElementById("plan-error");
let planRequest;


// Chat Intent Parser
const chatInput = document.getElementById("chat-input");
const chatBtn = document.getElementById("chat-btn");
const chatRes = document.getElementById("chat-response");

function tripParams() {
  return new URLSearchParams({
    orig_lat: origLatInput.value,
    orig_lon: origLonInput.value,
    dest_lat: destLatInput.value,
    dest_lon: destLonInput.value,
    mode: modeSelect.value,
    depart_at: departAt.value,
    arrive_by: arriveBy.value,
    departure_offset_hr: departAt.value ? "0" : offsetSlider.value
  });
}

function showDeparture() {
  offsetLabel.textContent = departAt.value ? departAt.value.replace("T", " ") + " IST"
    : Number(offsetSlider.value) === 0 ? "Leave now" : "In " + offsetSlider.value + " hr";
}

chatInput.addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.isComposing) chatBtn.click();
});

chatBtn.addEventListener("click", async () => {
  const query = chatInput.value.trim();
  if (!query) return;
  const params = tripParams();
  const before = params.toString();
  params.set("query", query);
  params.set("execute", "1");
  chatBtn.disabled = true;
  chatRes.classList.remove("hidden");
  chatRes.textContent = "Checking your request...";
  try {
    const res = await fetch("/api/chat?" + params);
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Unable to interpret this trip.");
    if (before !== tripParams().toString() || query !== chatInput.value.trim()) {
      chatRes.textContent = "Your inputs changed. Ask again to use the latest selections.";
      return;
    }
    chatRes.textContent = data.explanation + " (" + data.parser + ")";
    if (data.needs_clarification) return;
    if (data.station_data) {
      if (!toggleStationsBtn.disabled) await showStations(data.station_data);
      return;
    }
    if (!data.plan) return;
    planRequest?.abort();
    planRequest = null;
    planBtn.disabled = false;
    planBtn.textContent = "Compare departures";
    planError.hidden = true;
    if (data.parsed_mode) modeSelect.value = data.parsed_mode;
    if (data.parsed_origin && data.parsed_destination) {
      origSelect.value = data.parsed_origin;
      destSelect.value = data.parsed_destination;
      origLatInput.value = data.plan.origin.lat;
      origLonInput.value = data.plan.origin.lon;
      destLatInput.value = data.plan.destination.lat;
      destLonInput.value = data.plan.destination.lon;
    }
    if (data.parsed_offset != null || data.depart_at) {
      offsetSlider.value = data.parsed_offset ?? 0;
      departAt.value = data.depart_at || "";
      showDeparture();
    }
    if (data.arrive_by) arriveBy.value = data.arrive_by;
    renderPlan(data.plan);
  } catch (err) {
    chatRes.textContent = err.message;
  } finally {
    chatBtn.disabled = false;
  }
});

function initMap() {
  map = L.map("map").setView([26.875, 80.942], 12);

  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
  }).addTo(map);

  map.on("click", (e) => {
    const target = document.querySelector('input[name="click-target"]:checked').value;
    const lat = e.latlng.lat.toFixed(4);
    const lon = e.latlng.lng.toFixed(4);

    if (target === "origin") {
      origLatInput.value = lat;
      origLonInput.value = lon;
      origSelect.value = "custom";
    } else {
      destLatInput.value = lat;
      destLonInput.value = lon;
      destSelect.value = "custom";
    }
    runPlan();
  });
}

async function loadLandmarks() {
  const res = await fetch("/api/landmarks");
  const data = await res.json();
  landmarksData = data.landmarks || {};

  const buildOptions = (selectEl, defaultKey) => {
    selectEl.innerHTML = "";
    Object.entries(landmarksData).forEach(([key, info]) => {
      const opt = document.createElement("option");
      opt.value = key;
      opt.textContent = info.name;
      if (key === defaultKey) opt.selected = true;
      selectEl.appendChild(opt);
    });
    const customOpt = document.createElement("option");
    customOpt.value = "custom";
    customOpt.textContent = "Custom Map Pin / Coordinates";
    selectEl.appendChild(customOpt);
  };

  buildOptions(origSelect, "foet_lu");
  buildOptions(destSelect, "hazratganj");

  origSelect.addEventListener("change", () => {
    const lm = landmarksData[origSelect.value];
    if (lm) {
      origLatInput.value = lm.lat;
      origLonInput.value = lm.lon;
      runPlan();
    }
  });

  destSelect.addEventListener("change", () => {
    const lm = landmarksData[destSelect.value];
    if (lm) {
      destLatInput.value = lm.lat;
      destLonInput.value = lm.lon;
      runPlan();
    }
  });
}


const toggleStationsBtn = document.getElementById("toggle-stations-btn");
const valStatusText = document.getElementById("val-status-text");

toggleStationsBtn.addEventListener("click", async () => {
  if (stationsVisible) {
    stationLayers.forEach(layer => map.removeLayer(layer));
    stationLayers = [];
    stationsVisible = false;
    toggleStationsBtn.textContent = "Show stations";
    toggleStationsBtn.classList.remove("active");
    valStatusText.textContent = "Stations hidden.";
    return;
  }
  showStations();
});

async function showStations(data) {
  toggleStationsBtn.disabled = true;
  toggleStationsBtn.textContent = "Loading...";
  try {
    if (!data) {
      const res = await fetch("/api/stations");
      if (!res.ok) throw new Error("Station request failed");
      data = await res.json();
    }
    stationLayers.forEach(layer => map.removeLayer(layer));
    stationLayers = [];
    for (const st of data.stations) {
      const icon = L.divIcon({
        className: "station-marker-icon",
        html: data.is_live ? String(Math.round(st.pm25)) : "D",
        iconSize: [24, 24]
      });
      const popup = document.createElement("div");
      const source = data.is_live
        ? st.provider + " via OpenAQ, " + st.observed_at + " (" + st.age_minutes + " min old at retrieval)"
        : "DEMO example only";
      popup.textContent = st.name + " | " + source + " | " + st.pm25 + " " + st.unit;
      if (st.model_pm25 != null) {
        popup.textContent += " | CAMS " + st.model_hour + " " + st.model_pm25 + " " + st.unit;
      }
      stationLayers.push(L.marker([st.lat, st.lon], {icon}).bindPopup(popup).addTo(map));
    }
    stationsVisible = true;
    toggleStationsBtn.textContent = "Hide stations";
    toggleStationsBtn.classList.add("active");
    const cmp = data.comparison;
    valStatusText.textContent = data.source_label + (cmp
      ? " | Mean absolute difference from CAMS at the same location and hour: " +
        cmp.mae + " " + data.stations[0].unit + " across " + cmp.matched_count +
        " matched readings. Descriptive comparison only."
      : " | No comparison available.");
  } catch (err) {
    stationLayers.forEach(layer => map.removeLayer(layer));
    stationLayers = [];
    valStatusText.textContent = "Stations unavailable. Try again.";
    toggleStationsBtn.textContent = "Show stations";
  } finally {
    toggleStationsBtn.disabled = false;
  }
}

offsetSlider.addEventListener("input", () => {
  departAt.value = "";
  showDeparture();
});

departAt.addEventListener("change", () => {
  offsetSlider.value = 0;
  showDeparture();
  runPlan();
});
offsetSlider.addEventListener("change", runPlan);
arriveBy.addEventListener("change", runPlan);
modeSelect.addEventListener("change", runPlan);
planBtn.addEventListener("click", runPlan);

async function runPlan() {
  chatRes.classList.add("hidden");
  planRequest?.abort();
  const request = new AbortController();
  planRequest = request;
  planError.hidden = true;
  planBtn.textContent = "Calculating...";
  planBtn.disabled = true;

  const params = tripParams();
  try {
    const res = await fetch(`/api/plan?${params.toString()}`, { signal: request.signal });
    const payload = await res.json();
    if (request !== planRequest) return;
    if (!res.ok) {
      throw new Error(res.status === 422 ? payload.detail : "Could not calculate this trip.");
    }
    renderPlan(payload);
  } catch (err) {
    if (request !== planRequest) return;
    clearRouteResults();
    planError.textContent = err.message;
    planError.hidden = false;
    document.getElementById("leave-by-banner").textContent = "No recommendation for this request.";
    console.error("Failed to fetch plan:", err);
  } finally {
    if (request === planRequest) {
      planBtn.textContent = "Compare departures";
      planBtn.disabled = false;
    }
  }
}

function clearRouteResults() {
  routeLayers.forEach(layer => map.removeLayer(layer));
  routeLayers = [];
  if (originMarker) map.removeLayer(originMarker);
  if (destMarker) map.removeLayer(destMarker);
  originMarker = destMarker = null;
  for (const id of ["route-cards", "route-legend", "timeline-bars", "mode-note", "assumptions-list"]) {
    document.getElementById(id).replaceChildren();
  }
  document.querySelector("#mode-table tbody").replaceChildren();
  for (const id of ["route-status-pill", "aq-status-pill"]) {
    const pill = document.getElementById(id);
    pill.textContent = "Unavailable";
    pill.className = "pill pill-neutral";
  }
}

function renderPlan(data) {
  clearRouteResults();
  const aq = data.air_quality;
  const routingMeta = data.routing_meta;
  const ev = data.evaluation;


  // Update status pills
  const aqPill = document.getElementById("aq-status-pill");
  aqPill.textContent = `${aq.source_label} (${aq.active_pm25} µg/m³)`;
  aqPill.textContent += " | Departure " + ev.departure_label;
  if (aq.is_live) aqPill.textContent += " | Retrieved " + aq.retrieved_at;
  aqPill.className = `pill ${aq.is_live ? "pill-live" : "pill-fallback"}`;

  const routePill = document.getElementById("route-status-pill");
  routePill.textContent = routingMeta.routing_source;
  routePill.className = `pill ${routingMeta.is_live_routing ? "pill-live" : "pill-fallback"}`;

  originMarker = L.marker([data.origin.lat, data.origin.lon])
    .addTo(map)
    .bindPopup("<strong>Origin</strong>");
  destMarker = L.marker([data.destination.lat, data.destination.lon])
    .addTo(map)
    .bindPopup("<strong>Destination</strong>");

  const boundsGroup = L.featureGroup([originMarker, destMarker]);

  // Render route polylines & cards
  const cardsContainer = document.getElementById("route-cards");
  cardsContainer.innerHTML = "";

  const fastest = ev.routes.find(r => r.route_id === ev.fastest_route_id);
  const reference = ev.routes.find(r => r.route_id === ev.lowest_dose_route_id);
  const legend = document.getElementById("route-legend");
  const demo = !routingMeta.is_live_routing;
  const multiple = ev.routes.length > 1;
  document.getElementById("mode-note").textContent =
    "Based on " + fastest.name + " (" + fastest.distance_km + " km). " +
    (demo ? "All times use assumed speeds." :
      "Other modes use assumed speeds for this distance. Select a mode to request its own route.");

  ev.routes.forEach((r) => {
    const isFastest = r.route_id === ev.fastest_route_id;
    const color = isFastest ? "#f97316" : "#10b981";
    const label = document.createElement("span");
    label.style.color = color;
    label.textContent = demo ? "No verified street route" : r.name +
      (multiple ? (isFastest ? " (fastest)" : " (alternative)") : " (only route found)");
    legend.appendChild(label);

    if (!r.is_simulated_geometry) {
      const poly = L.polyline(r.geometry, {
        color,
        weight: isFastest ? 5 : 6,
        opacity: 0.88,
      })
        .addTo(map)
        .bindPopup(
          `<strong>${r.name}</strong><br/>` +
          `Mode Duration: ${r.mode_duration_min} min (${r.distance_km} km)<br/>` +
          `Mean Inhaled Dose: <strong>${r.dose_ug.mean_ug} µg</strong> (P10–P90: ${r.dose_ug.p10_ug}–${r.dose_ug.p90_ug} µg)`
        );

      routeLayers.push(poly);
      boundsGroup.addLayer(poly);

    }

    const card = document.createElement("div");
    card.className = `route-card ${isFastest ? "fast-card" : "low-card"}`;
    card.innerHTML = `
      ${r.is_simulated_geometry ? '<span class="sim-badge">Demo distance only</span>' : '<span class="sim-badge" style="color:#34d399;background:rgba(16,185,129,0.15)">OSRM Street Geometry</span>'}
      <h3>${r.name}</h3>
      <div class="uncertainty-tag">Arrival ${r.arrival_label}${r.meets_deadline === false ? " (late)" : ""}</div>
      ${r.beats_fastest_pct != null ? '<div class="uncertainty-tag">Lower dose than fastest in ' + r.beats_fastest_pct + '% of paired simulations (uncalibrated)</div>' : ''}
      <div class="dose-value">${r.dose_ug.mean_ug} µg <span style="font-size:0.78rem;font-weight:400;color:#cbd5e1">inhaled PM<sub>2.5</sub></span></div>
      <div class="uncertainty-tag">Monte Carlo P10–P90: <strong>${r.dose_ug.p10_ug} – ${r.dose_ug.p90_ug} µg</strong> (${r.dose_per_km_ug} µg/km)</div>
      <div class="uncertainty-tag">Trip Time (${ev.selected_mode_label}): <strong>${r.mode_duration_min} min</strong> | Distance: <strong>${r.distance_km} km</strong></div>
      <div class="uncertainty-tag" style="margin-top:0.2rem;color:#94a3b8">${r.corridor_assumption_note}</div>
    `;
    cardsContainer.appendChild(card);
  });

  map.fitBounds(boundsGroup.getBounds(), { padding: [28, 28] });

  // Leave-by banner & 12h bars
  const banner = document.getElementById("leave-by-banner");
  const bestW = ev.best_departure_window;
  if (bestW) {
    const change = bestW.wait_minutes > 0
      ? "Wait " + bestW.wait_minutes + " min from " + ev.departure_label +
        ". Estimated dose reduction " + ev.time_shift_saving_pct +
        "%. Lower dose in " + ev.time_shift_win_pct + "% of paired simulations (uncalibrated)."
      : "No additional wait recommended.";
    banner.innerHTML = `
      <strong>${aq.is_live && !demo ? reference.name : "Demo only"} · Leave ${bestW.time_label}</strong><br/>
      Arrive ${bestW.arrival_label} · Trip average ${bestW.ambient_pm25} µg/m³<br/>
      Estimated dose <strong>${bestW.mean_dose_ug} µg</strong> (P10–P90: ${bestW.p10_ug}–${bestW.p90_ug} µg)<br/>
      ${change}
    `;
  } else {
    banner.textContent = "No departure meets your deadline. Leave earlier or adjust the arrival time.";
  }
  if (ev.forecast_limited || ev.excluded_routes || ev.mode_comparison.length < 4) {
    banner.append(" Options beyond the available forecast are omitted.");
  }

  const timelineEl = document.getElementById("timeline-bars");
  timelineEl.innerHTML = "";
  const maxDose = Math.max(...ev.departure_windows.map((w) => w.mean_dose_ug), 1);

  ev.departure_windows.forEach((w) => {
    const isBest = bestW && w.iso_time === bestW.iso_time;
    const widthPct = Math.round((w.mean_dose_ug / maxDose) * 100);
    const row = document.createElement("div");
    row.className = `time-row ${isBest ? "best-slot" : ""}`;
    row.innerHTML = `
      <span>${w.time_label}<br/>Arrive ${w.arrival_label}${w.meets_deadline ? "" : " (late)"}</span>
      <div class="bar-wrap"><div class="bar-fill" style="width:${widthPct}%"></div></div>
      <span style="text-align:right">${w.mean_dose_ug} µg <small style="color:#94a3b8">(${w.ambient_pm25})</small></span>
    `;
    timelineEl.appendChild(row);
  });

  // Mode table
  const tbody = document.querySelector("#mode-table tbody");
  tbody.innerHTML = "";
  ev.mode_comparison.forEach((m) => {
    const tr = document.createElement("tr");
    if (m.mode_key === ev.selected_mode) tr.className = "active-mode-row";
    tr.innerHTML = `
      <td>${m.label}</td>
      <td>${m.duration_min} m</td>
      <td>${m.mean_dose_ug} µg <br/><small style="color:#94a3b8">(${m.p10_ug}–${m.p90_ug})</small></td>
      <td>${m.dose_per_km_ug} µg/km <span style="color:#38bdf8">(${m.relative_to_car_per_km ?? "N/A"})</span></td>
    `;
    tbody.appendChild(tr);
  });

  // Assumptions list
  const assumptionsEl = document.getElementById("assumptions-list");
  assumptionsEl.innerHTML = "";
  ev.assumptions_and_disclaimers.forEach((item) => {
    const li = document.createElement("li");
    li.textContent = item;
    assumptionsEl.appendChild(li);
  });
}

window.addEventListener("DOMContentLoaded", async () => {
  initMap();
  await loadLandmarks();
  await runPlan();
});
