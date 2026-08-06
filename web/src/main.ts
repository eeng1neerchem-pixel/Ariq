import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import "./style.css";
import { drawFieldStrip, drawLedger, sortForLedger, type Field } from "./ledger";

/* Every fetch below is a same-origin request for a file emitted by
 * pipeline/07_export.py. There is no basemap, no tile server, no font CDN and
 * no analytics: the demo has to work with the venue wifi switched off. */
const D = "./data/";
const j = (n: string) => fetch(D + n).then((r) => r.json());

const fmt = (n: number, d = 0) =>
  n.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
const pct = (x: number, d = 0) => `${(x * 100).toFixed(d)}%`;

/* Sequential ramp for demand: salt crust through to deep canal water. Stays
 * inside the district's own palette; the saturated accent is not used here
 * because nothing on this view is an improvement. */
const RAMP = ["#eae6dc", "#c3ccc6", "#93aeb0", "#63909a", "#3e727e", "#24505a"];

type Results = any;

let fields: any;
let results: Results;
let decades: string[] = [];
let selected: string | null = null;

const el = (id: string) => document.getElementById(id)!;

/* ------------------------------------------------------------------ maps */
function blankStyle(): any {
  return {
    version: 8,
    sources: {},
    layers: [
      { id: "bg", type: "background", paint: { "background-color": "#e6e2d7" } },
    ],
  };
}

function makeMap(container: string) {
  return new maplibregl.Map({
    container,
    style: blankStyle(),
    center: [68.075, 40.685],
    zoom: 9.6,
    attributionControl: false,
    dragRotate: false,
  });
}

function boundsOf(gj: any) {
  const b = new maplibregl.LngLatBounds();
  const walk = (c: any): void => {
    if (typeof c[0] === "number") b.extend(c as [number, number]);
    else c.forEach(walk);
  };
  gj.features.forEach((f: any) => walk(f.geometry.coordinates));
  return b;
}

/* Maps whose tab is hidden have a zero-size container, so MapLibre computes a
 * meaningless fit. Resize first, then fit, and refit whenever a tab is shown. */
const refits: (() => void)[] = [];

function fitTo(map: maplibregl.Map, gj: any) {
  const b = boundsOf(gj);
  const go = () => {
    map.resize();
    map.fitBounds(b, { padding: 28, duration: 0 });
  };
  go();
  refits.push(go);
}

/* --------------------------------------------------------- demand view */
async function buildDemand(district: any, network: any) {
  const map = makeMap("map");
  let decade = 14; // mid-season by default

  const valueFor = (p: any) => p.demand[decade] / Math.max(p.ha, 0.01);

  await new Promise((r) => map.on("load", r));

  map.addSource("district", { type: "geojson", data: district });
  map.addLayer({
    id: "district-fill",
    type: "fill",
    source: "district",
    paint: { "fill-color": "#efece4", "fill-opacity": 1 },
  });
  map.addLayer({
    id: "district-line",
    type: "line",
    source: "district",
    paint: { "line-color": "#cdc7b8", "line-width": 1.2 },
  });

  const shaped = () => ({
    ...fields,
    features: fields.features.map((f: any) => ({
      ...f,
      properties: { ...f.properties, v: valueFor(f.properties) },
    })),
  });

  map.addSource("fields", { type: "geojson", data: shaped() });
  map.addLayer({
    id: "fields-fill",
    type: "fill",
    source: "fields",
    paint: {
      "fill-color": [
        "interpolate", ["linear"], ["get", "v"],
        0, RAMP[0], 200, RAMP[1], 500, RAMP[2],
        900, RAMP[3], 1400, RAMP[4], 2000, RAMP[5],
      ],
      "fill-opacity": 0.95,
    },
  });
  map.addLayer({
    id: "fields-line",
    type: "line",
    source: "fields",
    paint: { "line-color": "#b9b3a4", "line-width": 0.3 },
  });
  map.addLayer({
    id: "fields-sel",
    type: "line",
    source: "fields",
    filter: ["==", ["get", "id"], ""],
    paint: { "line-color": "#201e1c", "line-width": 2 },
  });

  map.addSource("net", { type: "geojson", data: network });
  map.addLayer({
    id: "net-line",
    type: "line",
    source: "net",
    paint: {
      "line-color": "#2a4b54",
      "line-width": [
        "match", ["get", "order"],
        "main", 2.2, "distributary", 1.3, 0.6,
      ],
      "line-opacity": 0.55,
    },
  });

  fitTo(map, district);

  map.on("click", "fields-fill", (e) => {
    selected = e.features![0].properties!.id;
    map.setFilter("fields-sel", ["==", ["get", "id"], selected ?? ""]);
    renderDemandPanel(decade);
  });
  map.on("mouseenter", "fields-fill", () => (map.getCanvas().style.cursor = "pointer"));
  map.on("mouseleave", "fields-fill", () => (map.getCanvas().style.cursor = ""));

  el("legend").innerHTML = `
    <h4>Water needed this decade</h4>
    <div class="swatches">
      ${[["0", RAMP[0]], ["200", RAMP[1]], ["500", RAMP[2]], ["900", RAMP[3]],
         ["1400", RAMP[4]], ["2000+", RAMP[5]]]
        .map(([l, c]) => `<div class="sw"><i style="background:${c}"></i>${l} m³/ha</div>`)
        .join("")}
    </div>`;

  function renderDemandPanel(dec: number) {
    decade = dec;
    (map.getSource("fields") as maplibregl.GeoJSONSource).setData(shaped() as any);
    const total = fields.features.reduce(
      (s: number, f: any) => s + f.properties.demand[decade], 0);
    const f = selected
      ? fields.features.find((x: any) => x.properties.id === selected)
      : null;

    el("panel-demand").innerHTML = `
      <div class="block">
        <h3>Choose a decade</h3>
        <div class="slider-row">
          <input type="range" id="dec" min="0" max="${decades.length - 1}" value="${decade}">
          <span class="decade-tag">${decades[decade]}</span>
        </div>
        <p class="hint">Decades are how Uzbek water accounting works: days 1–10,
          11–20 and 21 to month end.</p>
      </div>
      <div class="block">
        <h3>District this decade</h3>
        <div class="kv"><span>Water needed</span><span>${fmt(total / 1e6, 1)} Mm³</span></div>
        <div class="kv"><span>Reference ET</span><span>${results.weather.et0_mm[decade]} mm</span></div>
        <div class="kv"><span>Rainfall</span><span>${results.weather.rain_mm[decade]} mm</span></div>
        <div class="kv"><span>Of which effective</span><span>${results.weather.rain_eff_mm[decade]} mm</span></div>
      </div>
      ${f ? fieldBlock(f.properties) : `
      <div class="block"><h3>Pick a field</h3>
        <p class="hint">Click any parcel on the map to see what it needs and
        when it is scheduled to receive water.</p></div>`}`;

    (el("dec") as HTMLInputElement).addEventListener("input", (ev) =>
      renderDemandPanel(+(ev.target as HTMLInputElement).value));
    if (f) mountStrip(f.properties);
  }

  renderDemandPanel(decade);
}

function fieldBlock(p: any) {
  const inCmd = p.cmd;
  return `
  <div class="block">
    <h3>Field ${p.id}</h3>
    <div class="kv"><span>Inferred crop</span><span>${p.seq || p.crop}</span></div>
    <div class="kv"><span>Area</span><span>${fmt(p.ha, 1)} ha</span></div>
    <div class="kv"><span>Season need</span><span>${fmt(p.m3_ha)} m³/ha</span></div>
    <div class="kv"><span>Boundary</span><span>${p.src === "osm" ? "Surveyed (OSM)" : "Segmented"}</span></div>
    <div class="kv"><span>Distance to canal</span><span>${fmt(p.dist)} m</span></div>
    <div class="kv"><span>Delivery efficiency</span><span>${inCmd ? pct(p.eff, 1) : "—"}</span></div>
    <p class="hint">${inCmd
      ? "Crop type is inferred from the NDVI curve. It has not been checked against ground truth."
      : "<strong>Outside the command area.</strong> This field is more than 2 km from the connected canal network, so it is not scheduled."}</p>
  </div>
  ${inCmd ? `<div class="block"><h3>Delivery slots</h3>
     <canvas id="strip"></canvas></div>` : ""}`;
}

function mountStrip(p: any) {
  const c = document.getElementById("strip") as HTMLCanvasElement | null;
  if (!c) return;
  drawFieldStrip(c, p as Field, decades);
}

/* -------------------------------------------------------- network view */
async function buildNetwork(district: any, network: any, headworks: any) {
  const map = makeMap("map2");
  await new Promise((r) => map.on("load", r));

  map.addSource("district2", { type: "geojson", data: district });
  map.addLayer({ id: "d2-fill", type: "fill", source: "district2",
    paint: { "fill-color": "#efece4" } });
  map.addLayer({ id: "d2-line", type: "line", source: "district2",
    paint: { "line-color": "#cdc7b8", "line-width": 1.2 } });

  map.addSource("f2", { type: "geojson", data: fields });
  map.addLayer({
    id: "f2-fill", type: "fill", source: "f2",
    paint: {
      "fill-color": ["case", ["get", "cmd"], "#ded9cc", "#e9e5db"],
      "fill-opacity": 0.9,
    },
  });
  map.addLayer({ id: "f2-line", type: "line", source: "f2",
    paint: { "line-color": "#c6c0b1", "line-width": 0.3 } });
  map.addLayer({ id: "f2-sel", type: "line", source: "f2",
    filter: ["==", ["get", "id"], ""],
    paint: { "line-color": "#201e1c", "line-width": 2 } });

  map.addSource("n2", { type: "geojson", data: network });
  map.addLayer({
    id: "n2-line", type: "line", source: "n2",
    paint: {
      "line-color": ["match", ["get", "order"],
        "main", "#24505a", "distributary", "#4a737d", "#8fa9ad"],
      "line-width": ["match", ["get", "order"],
        "main", 3.4, "distributary", 1.9, 0.9],
    },
  });
  map.addLayer({ id: "n2-sel", type: "line", source: "n2",
    filter: ["==", ["get", "km"], -1],
    paint: { "line-color": "#00a189", "line-width": 5, "line-opacity": .95 } });

  map.addSource("hw", { type: "geojson", data: headworks });
  map.addLayer({
    id: "hw-pt", type: "circle", source: "hw",
    paint: {
      "circle-radius": 6, "circle-color": "#fbfaf6",
      "circle-stroke-color": "#201e1c", "circle-stroke-width": 2.5,
    },
  });

  fitTo(map, district);

  el("legend2").innerHTML = `
    <h4>Canal order</h4>
    <div class="swatches">
      <div class="sw"><i style="background:#24505a;height:4px"></i>Main canal — ${results.network.by_order.main} km</div>
      <div class="sw"><i style="background:#4a737d;height:3px"></i>Distributary — ${results.network.by_order.distributary} km</div>
      <div class="sw"><i style="background:#8fa9ad;height:2px"></i>Field ditch — ${results.network.by_order.field_ditch} km</div>
      <div class="sw"><i style="background:#fbfaf6;border:2px solid #201e1c;border-radius:50%;height:11px;width:11px"></i>Headworks</div>
    </div>`;

  map.on("click", "f2-fill", (e) => {
    const p = e.features![0].properties as any;
    selected = p.id;
    map.setFilter("f2-sel", ["==", ["get", "id"], selected ?? ""]);
    renderNetPanel(p);
  });
  map.on("mouseenter", "f2-fill", () => (map.getCanvas().style.cursor = "pointer"));
  map.on("mouseleave", "f2-fill", () => (map.getCanvas().style.cursor = ""));

  function renderNetPanel(p: any) {
    const full = fields.features.find((x: any) => x.properties.id === p.id)!.properties;
    el("panel-network").innerHTML = `
      <div class="block">
        <h3>The network as modelled</h3>
        <div class="kv"><span>Mapped reaches</span><span>${results.network.reaches}</span></div>
        <div class="kv"><span>Total length</span><span>${results.network.km_total} km</span></div>
        <div class="kv"><span>Median delivery efficiency</span><span>${pct(results.network.median_delivery_efficiency, 1)}</span></div>
        <p class="hint">Flow direction is <strong>not</strong> read from the
          terrain model. The regional slope here is 0.56 m/km while the DEM's
          own scatter is 1.28 m, so over one kilometre the noise is 2.3× the
          signal. Direction is traced outward from the headworks instead.</p>
      </div>
      ${fieldBlock(full)}`;
    if (full.cmd) mountStrip(full);
  }

  el("panel-network").innerHTML = `
    <div class="block">
      <h3>The network as modelled</h3>
      <div class="kv"><span>Mapped reaches</span><span>${results.network.reaches}</span></div>
      <div class="kv"><span>Total length</span><span>${results.network.km_total} km</span></div>
      <div class="kv"><span>Median delivery efficiency</span><span>${pct(results.network.median_delivery_efficiency, 1)}</span></div>
    </div>
    <div class="block"><h3>Pick a field</h3>
      <p class="hint">Click a parcel to see the reach that serves it and the
        decades it is scheduled to receive water.</p></div>
    <div class="block">
      <h3>The unmapped last mile</h3>
      <p class="hint">OpenStreetMap records no tertiary ditches here: the median
        field sits 1,271 m from the nearest mapped reach. Water does not travel
        that distance for free, so an earthen ditch is modelled over it and
        charged seepage. Treating it as lossless would flatter every number on
        the next tab.</p>
    </div>`;
}

/* ------------------------------------------------------- compare view */
function buildCompare() {
  const h = results.headline;
  const p = h.primary;
  const s = h.secondary;
  const list: Field[] = fields.features
    .filter((f: any) => f.properties.cmd && f.properties.opt)
    .map((f: any) => f.properties as Field);
  const sorted = sortForLedger(list);

  const totHa = list.reduce((a, f) => a + f.ha, 0);
  // Both sides from the same point-estimate run. Mixing the sensitivity median
  // for "before" with the point estimate for "after" is not a comparison.
  const haBelow = (k: "svcB" | "svcO") =>
    list.filter((f) => (f[k] ?? 0) < 0.7).reduce((a, f) => a + f.ha, 0);
  const below70Base = haBelow("svcB");
  const below70Opt = haBelow("svcO");
  const worstBase = Math.min(...list.map((f) => f.svcB ?? 0));
  const worstOpt = Math.min(...list.map((f) => f.svcO ?? 0));

  el("compare").innerHTML = `<div class="wrapmax">
    <div class="kpis">
      <div class="kpi">
        <div class="lab">Water used</div>
        <div class="big">${p.budget_mm3} <span style="font-size:15px">Mm³</span></div>
        <div class="sm">Identical in both schedules. This is the comparison —
          the same water, spent differently.</div>
      </div>
      <div class="kpi">
        <div class="lab">Worst-served field</div>
        <div class="big gain">${pct(worstBase)} <span class="arrow">→</span> ${pct(worstOpt)}</div>
        <div class="sm">Across ${h.n_samples} sensitivity runs the optimized
          figure stays between ${pct(p.optimized_worst_p10)} and
          ${pct(p.optimized_worst_p90)}.</div>
      </div>
      <div class="kpi">
        <div class="lab">Land below 70% service</div>
        <div class="big gain">${fmt(below70Base)} <span class="arrow">→</span> ${fmt(below70Opt)} <span style="font-size:15px">ha</span></div>
        <div class="sm">Hectares where the crop does not get enough water in
          time. Both figures from the same run; the sensitivity median for the
          baseline is ${fmt(p.baseline_ha_below_70)} ha.</div>
      </div>
      <div class="kpi">
        <div class="lab">Modelled yield loss</div>
        <div class="big gain">${pct(p.yield_loss_baseline)} <span class="arrow">→</span> ${pct(p.yield_loss_optimized)}</div>
        <div class="sm">FAO-33 response to water, area weighted across the
          command area.</div>
      </div>
    </div>

    <div class="callout">
      <strong>Read the pattern, not just the numbers.</strong> The baseline
      prints as regular diagonal banding because it is a fixed rotation: every
      field gets its turn on the calendar whatever it is growing. The optimized
      panel bends to each crop — wheat rows fill early and stop by July, cotton
      rows fill through July and August. Same ink, same scale, same total water.
    </div>

    <div class="ledger-wrap">
      <div class="ledger-head">
        <h2>The season as a ledger</h2>
        <span class="note">${fmt(sorted.length)} fields · ${fmt(totHa)} ha · 24 decades</span>
      </div>
      <div class="ledger-body"><canvas class="ledger" id="big-ledger"></canvas></div>
    </div>

    <h2 class="sec">What we claim, and how well it holds up</h2>
    <table class="led">
      <tr><th>Claim</th><th>Median</th><th>10th–90th percentile</th><th>Holds up?</th></tr>
      <tr>
        <td><strong>Same water, worst-served field</strong><br>
          <span style="color:var(--ink-2)">${pct(worstBase)} → ${pct(worstOpt)} in this run</span></td>
        <td class="num">${pct(p.optimized_worst)}</td>
        <td class="num">${pct(p.optimized_worst_p10)} – ${pct(p.optimized_worst_p90)}</td>
        <td>Yes — the band never approaches the baseline's ${pct(p.baseline_worst)}
          in any of the ${h.n_samples} runs.</td>
      </tr>
      <tr>
        <td>Water saved at equal average service</td>
        <td class="num">${s.saving_median_pct}%</td>
        <td class="num">${s.saving_p10_pct}% – ${s.saving_p90_pct}%</td>
        <td><strong>No.</strong> Full range ${s.saving_min_pct}% to
          ${s.saving_max_pct}% — it crosses zero.</td>
      </tr>
    </table>

    <div class="callout warn">
      <strong>Why we do not lead with a water-saving percentage.</strong>
      ${s.caveat} That makes the saving figure a measure of our seepage
      assumption rather than of the schedule, which is why it swings from
      ${s.saving_min_pct}% to ${s.saving_max_pct}%. It is shown here in full
      rather than dropped, because it is the number a reader expects to see.
    </div>

    <h2 class="sec">What moves the result</h2>
    <table class="led">
      <tr><th>Assumption</th><th>Rank correlation with water saved</th></tr>
      ${Object.entries(h.drivers).map(([k, v]) =>
        `<tr><td>${k.replace(/_/g, " ")}</td><td class="num">${(v as number) > 0 ? "+" : ""}${v}</td></tr>`).join("")}
    </table>
    <p class="hint">Seepage dominates everything else, and no reach in this
      district has ever been gauged. That is the case for instrumenting one
      season, set out on the sources tab.</p>
  </div>`;

  drawLedger(el("big-ledger") as HTMLCanvasElement, sorted, { decades });
}

/* ---------------------------------------------------- provenance view */
function buildProvenance(prov: any) {
  const order = ["measured", "reanalysis", "derived", "modeled", "synthetic"];
  const blurb: Record<string, string> = {
    measured: "A physical observation of the real world.",
    reanalysis: "Model output that assimilates observations. Not a measurement.",
    derived: "Computed from the rows above by a documented method.",
    modeled: "From published coefficients and assumptions — not observed in this district.",
    synthetic: "Invented for the demonstration.",
  };
  const counts: Record<string, number> = {};
  prov.layers.forEach((l: any) => (counts[l.class] = (counts[l.class] || 0) + 1));

  el("provenance").innerHTML = `<div class="wrapmax">
    <div class="callout warn">
      <strong>We have no gate telemetry.</strong> ${prov.statement_of_limitation
        .replace(/\n/g, " ").replace("Ariq has no gate telemetry.", "").trim()}
    </div>

    <div class="kpis">
      ${order.map((c) => `<div class="kpi">
        <div class="lab"><span class="tag ${c}">${c}</span></div>
        <div class="big">${counts[c] || 0}</div>
        <div class="sm">${blurb[c]}</div></div>`).join("")}
    </div>

    <h2 class="sec">Every layer in this tool</h2>
    <table class="led">
      <tr><th>Layer</th><th>Class</th><th>Source</th><th>What to know</th></tr>
      ${order.flatMap((c) =>
        prov.layers.filter((l: any) => l.class === c).map((l: any) => `
        <tr>
          <td><strong>${l.label}</strong></td>
          <td><span class="tag ${l.class}">${l.class}</span></td>
          <td style="color:var(--ink-2)">${l.source}</td>
          <td style="color:var(--ink-2)">${(l.notes || "").trim()}</td>
        </tr>`)).join("")}
    </table>

    <h2 class="sec">What one season of instrumentation would settle</h2>
    <div class="callout">${prov.validation_ask.replace(/\n/g, " ")}</div>
  </div>`;
}

/* ------------------------------------------------------------------ boot */
async function main() {
  const [district, network, headworks, res, prov, flds] = await Promise.all([
    j("district.geojson"), j("network.geojson"), j("headworks.geojson"),
    j("results.json"), j("provenance.json"), j("fields.geojson"),
  ]);
  fields = flds;
  results = res;
  decades = results.season.decades;

  el("place-district").textContent = `${results.district} district, Jizzakh`;
  el("place-season").textContent =
    `${results.season.start} to ${results.season.end}`;

  document.querySelectorAll<HTMLButtonElement>("#tabs button").forEach((b) => {
    b.addEventListener("click", () => {
      document.querySelectorAll("#tabs button").forEach((x) => x.classList.remove("on"));
      document.querySelectorAll(".view").forEach((x) => x.classList.remove("on"));
      b.classList.add("on");
      el("view-" + b.dataset.view!).classList.add("on");
      // the newly visible map only now has a real container size
      requestAnimationFrame(() => refits.forEach((f) => f()));
    });
  });

  await buildDemand(district, network);
  await buildNetwork(district, network, headworks);
  buildCompare();
  buildProvenance(prov);
  requestAnimationFrame(() => refits.forEach((f) => f()));
}

main();
