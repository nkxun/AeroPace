// Run with node tests/route_render.js. Minimal DOM and Leaflet doubles.
const vm = require("node:vm");
const fs = require("node:fs");
const assert = require("node:assert/strict");

const nodes = {};
const lines = new Set();
const element = () => ({
  style: {},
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
  document: { getElementById: get, querySelector: get, createElement: element },
  window: element(),
  mapDouble: { fitBounds() {}, removeLayer(item) { lines.delete(item); } },
  L: {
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
    air_quality: {}, routing_meta: { is_live_routing: !!count }, origin: {}, destination: {},
    evaluation: {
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
console.log("Route display transitions passed.");
