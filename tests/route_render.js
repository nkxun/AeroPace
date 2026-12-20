// Run with node tests/route_render.js. Minimal DOM and Leaflet doubles.
const vm = require("node:vm");
const fs = require("node:fs");
const assert = require("node:assert/strict");

const nodes = {};
const lines = new Set();
const element = () => ({
  style: {},
  classList: { add() {}, remove() {} },
  setAttribute() {},
  children: [],
  appendChild(child) { this.children.push(child); },
  replaceChildren() { this.children = []; },
  set innerHTML(value) { this.children = []; },
  append() {},
  addEventListener() {}
});
const get = id => nodes[id] ??= element();
const layer = () => ({ addTo() { return this; }, bindPopup() { return this; } });
const ctx = {
  AbortController, URLSearchParams, setTimeout, clearTimeout,
  document: { getElementById: get, querySelector: get, createElement: element },
  window: element(),
  mapDouble: { fitBounds() {}, removeLayer(item) { lines.delete(item); } },
  L: {
    divIcon: options => options,
    marker: layer,
    featureGroup: () => ({ addLayer() {}, getBounds() {} }),
    polyline() {
      const line = layer();
      lines.add(line);
      return line;
    }
  }
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync("static/app.js", "utf8") + "\nmap = mapDouble;", ctx);

for (const count of [2, 1, 0]) {
  const routes = Array.from({ length: count || 1 }, (_, i) => ({
    name: "Route " + i, route_id: i, dose_ug: {}, is_simulated_geometry: !count
  }));
  ctx.renderPlan({
    air_quality: {is_live: true, active_pm25: 38}, routing_meta: { is_live_routing: !!count }, origin: {}, destination: {},
    evaluation: {
      selected_mode_label: "Cyclist",
      routes, fastest_route_id: routes.length - 1, lowest_dose_route_id: routes.length - 1,
      departure_windows: [], best_departure_window: count === 1 ? null : {}, mode_comparison: [], assumptions_and_disclaimers: []
    }
  });
  if (count === 1) assert.match(get("leave-by-banner").textContent, /No departure/);
  assert.equal(lines.size, count);
  assert.equal(get("route-cards").children.length, count || 1);
  const legend = get("route-legend").children.at(-1).textContent;
  assert.match(legend, [/No verified/, /only route/, /Route 1 .*fastest/][count]);
}
ctx.clearRouteResults();
assert.equal(get("route-cards").children.length, 0);
vm.runInContext("map = null;", ctx);
ctx.renderPlan({
  air_quality: {}, routing_meta: { is_live_routing: false },
  evaluation: {
    selected_mode_label: "Cyclist", fastest_route_id: "demo", lowest_dose_route_id: "demo",
    routes: [{name: "Demo", route_id: "demo", dose_ug: {}, is_simulated_geometry: true}],
    departure_windows: [], best_departure_window: null, mode_comparison: [], assumptions_and_disclaimers: []
  }
});
assert.equal(get("route-cards").children.length, 1);
assert.equal(lines.size, 0);
console.log("Route display transitions passed.");

async function checkRequestOrder() {
  // Deliberately ignore aborts to test responses already in flight.
  const replies = [];
  ctx.fetch = () => new Promise(resolve => replies.push(resolve));
  const fail = detail => ({ok: false, json: async () => ({detail})});
  const first = ctx.runPlan();
  const second = ctx.runPlan();
  replies[1](fail("Current trip"));
  await second;
  replies[0](fail("Previous trip"));
  await first;
  assert.equal(get("plan-error").textContent, "Current trip");
  assert.equal(get("plan-btn").disabled, false);

  const pending = ctx.showStations();
  ctx.hideStations();
  replies[2]({ok: true, json: async () => ({stations: [], source_label: "Old readings"})});
  await pending;
  assert.equal(get("val-status-text").textContent, "");
  assert.equal(get("toggle-stations-btn").textContent, "Show stations");

  get("chat-input").value = "walk";
  const oldChat = ctx.ask();
  ctx.cancelChat();
  replies[3](fail("Stale chat"));
  await oldChat;
  assert.notEqual(get("chat-response").textContent, "Stale chat");
  console.log("Out-of-order plan, station and chat responses ignored.");
}
checkRequestOrder().catch(error => { console.error(error); process.exitCode = 1; });
