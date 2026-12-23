// World Networks front end: a force-directed network per year, plus a
// country panel. Data comes from the FastAPI back end under /api/...

const state = { year: null, k: 4, colour: "bloc", selected: null, years: [], timer: null, net: null };
const nodeById = new Map();          // keeps positions between years
const BLOC_COLOURS = ["#2563eb", "#dc2626", "#16a34a", "#d97706", "#7c3aed",
                      "#0891b2", "#db2777", "#65a30d", "#92400e", "#475569"];
const positionScale = d3.scaleDiverging([-2.5, 0, 2.5], t => d3.interpolateRdBu(t));
const PARTNER_COLOURS = ["#2563eb", "#dc2626", "#7c3aed", "#d97706", "#16a34a", "#0891b2"];

const $ = id => document.getElementById(id);
const svg = d3.select("#graph");
const root = svg.append("g");
const linkLayer = root.append("g");
const nodeLayer = root.append("g");
const labelLayer = root.append("g");

const zoom = d3.zoom().scaleExtent([0.2, 6]).on("zoom", e => root.attr("transform", e.transform));
svg.call(zoom);
let fitted = false;

// Zoom so that the whole network fits the view (done once, after first layout).
function fitView() {
  const nodes = sim.nodes();
  if (!nodes.length) return;
  const { width, height } = $("graph-wrap").getBoundingClientRect();
  const [x0, x1] = d3.extent(nodes, d => d.x), [y0, y1] = d3.extent(nodes, d => d.y);
  const scale = Math.min(2, 0.9 / Math.max((x1 - x0) / width, (y1 - y0) / height));
  svg.transition().duration(600).call(zoom.transform,
    d3.zoomIdentity.scale(scale).translate(-(x0 + x1) / 2, -(y0 + y1) / 2));
}

function resize() {
  const { width, height } = $("graph-wrap").getBoundingClientRect();
  svg.attr("viewBox", [-width / 2, -height / 2, width, height]);
}
window.addEventListener("resize", resize);
resize();

const sim = d3.forceSimulation()
  .force("link", d3.forceLink().id(d => d.id)
    .distance(l => 16 + 160 * (1 - Math.max(l.sim, 0))).strength(0.6))
  .force("charge", d3.forceManyBody().strength(-45).distanceMax(400))
  .force("collide", d3.forceCollide(d => radius(d) + 2))
  .force("x", d3.forceX(0).strength(0.04))
  .force("y", d3.forceY(0).strength(0.04))
  .on("tick", ticked)
  .on("end", () => { if (!fitted) { fitted = true; fitView(); } });

const radius = d => (d.g20 ? 7 : 4.5) + Math.min(d.degree, 14) * 0.25;

function colourOf(d) {
  if (state.colour === "position") return d.position == null ? "#c7c7c7" : positionScale(d.position);
  return BLOC_COLOURS[d.bloc % BLOC_COLOURS.length];
}

async function getJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url}: ${r.status}`);
  return r.json();
}

// ---------- network ----------
async function loadYear(year) {
  state.year = year;
  $("year").value = year;
  $("year-label").textContent = year;
  const info = state.years.find(y => y.year === year);
  $("source-badge").hidden = !(info && info.source === "live");
  let net;
  try {
    net = await getJSON(`/api/network?year=${year}&k=${state.k}`);
  } catch (e) { console.error(e); return; }
  if (net.year !== state.year) return;  // user moved on meanwhile
  state.net = net;
  draw(net);
  drawLegend(net);
  if (state.selected) showCountry(state.selected, false);
}

function draw(net) {
  // Reuse node objects (and their x/y) so countries glide between years.
  const nodes = net.nodes.map(n => {
    let old = nodeById.get(n.id);
    if (!old) {
      // New country: start next to its closest partner if we know it.
      const friend = n.closest.length && nodeById.get(n.closest[0].id);
      old = friend ? { x: friend.x + Math.random() * 10, y: friend.y + Math.random() * 10 }
                   : { x: (Math.random() - .5) * 200, y: (Math.random() - .5) * 200 };
      nodeById.set(n.id, old);
    }
    return Object.assign(old, n);
  });
  const links = net.links.map(l => ({ ...l }));

  linkLayer.selectAll("line").data(links, l => `${l.source}-${l.target}`)
    .join("line").attr("class", "link")
    .attr("stroke-width", l => 0.4 + 2 * Math.max(0, l.sim) ** 3);

  nodeLayer.selectAll("circle").data(nodes, d => d.id)
    .join(enter => enter.append("circle").attr("class", "node").attr("r", 0)
            .on("mouseenter", showTip).on("mousemove", moveTip).on("mouseleave", hideTip)
            .on("click", (e, d) => { e.stopPropagation(); showCountry(d.id, true); })
            .call(d3.drag().on("start", dragStart).on("drag", dragged).on("end", dragEnd)))
    .transition().duration(400)
    .attr("r", radius).attr("fill", colourOf);

  labelLayer.selectAll("text").data(nodes.filter(d => d.g20 || d.id === state.selected), d => d.id)
    .join("text").attr("class", "label").attr("text-anchor", "middle").text(d => d.id);

  sim.nodes(nodes);
  sim.force("link").links(links);
  sim.alpha(0.5).restart();
  highlight();
}

function ticked() {
  linkLayer.selectAll("line")
    .attr("x1", l => l.source.x).attr("y1", l => l.source.y)
    .attr("x2", l => l.target.x).attr("y2", l => l.target.y);
  nodeLayer.selectAll("circle").attr("cx", d => d.x).attr("cy", d => d.y);
  labelLayer.selectAll("text").attr("x", d => d.x).attr("y", d => d.y - radius(d) - 3);
}

function highlight() {
  const sel = state.selected;
  const neighbours = new Set([sel]);
  linkLayer.selectAll("line").each(l => {
    const s = l.source.id ?? l.source, t = l.target.id ?? l.target;
    if (s === sel) neighbours.add(t);
    if (t === sel) neighbours.add(s);
  });
  linkLayer.selectAll("line")
    .classed("hl", l => sel && ((l.source.id ?? l.source) === sel || (l.target.id ?? l.target) === sel))
    .classed("dim", l => sel && (l.source.id ?? l.source) !== sel && (l.target.id ?? l.target) !== sel);
  nodeLayer.selectAll("circle")
    .classed("sel", d => d.id === sel)
    .classed("dim", d => sel && !neighbours.has(d.id));
}

function dragStart(e, d) { if (!e.active) sim.alphaTarget(0.2).restart(); d.fx = d.x; d.fy = d.y; }
function dragged(e, d) { d.fx = e.x; d.fy = e.y; }
function dragEnd(e, d) { if (!e.active) sim.alphaTarget(0); d.fx = null; d.fy = null; }

// ---------- tooltip & legend ----------
function showTip(e, d) {
  const bloc = state.net.blocs[d.bloc];
  const pos = d.position == null ? "n/a" : d.position.toFixed(2);
  $("tooltip").innerHTML = `<b>${d.name}</b><div class="muted">${bloc.label} · position ${pos}</div>
    <div style="margin-top:6px">Votes most like:</div>` +
    d.closest.map(c => `<div class="row"><span>${c.name}</span><span>${Math.round(c.agree * 100)}%</span></div>`).join("");
  $("tooltip").hidden = false;
  moveTip(e);
}
function moveTip(e) {
  const box = $("graph-wrap").getBoundingClientRect();
  const tip = $("tooltip");
  let x = e.clientX - box.left + 14, y = e.clientY - box.top + 14;
  if (x + 270 > box.width) x -= 290;
  tip.style.left = x + "px"; tip.style.top = y + "px";
}
function hideTip() { $("tooltip").hidden = true; }

function drawLegend(net) {
  const el = $("legend");
  if (state.colour === "position") {
    const stops = d3.range(0, 1.01, 0.1).map(t => positionScale(-2.5 + 5 * t)).join(",");
    el.innerHTML = `<div><b>Position on UN votes</b></div>
      <div class="bar" style="background:linear-gradient(90deg,${stops})"></div>
      <div class="ends"><span>developing-world consensus</span><span>West</span></div>`;
    return;
  }
  el.innerHTML = `<div><b>Blocs in ${net.year}</b> <span class="muted">(${net.nodes.length} countries)</span></div>` +
    net.blocs.map(b => `<div class="item"><span class="sw" style="background:${BLOC_COLOURS[b.id % BLOC_COLOURS.length]}"></span>
      ${b.label} <span class="muted">· ${b.size}</span></div>`).join("");
}

// ---------- country panel ----------
async function showCountry(id, fetchTimeline) {
  state.selected = id;
  const node = state.net && state.net.nodes.find(n => n.id === id);
  $("intro").hidden = true;
  $("country").hidden = false;
  document.querySelectorAll(".c-year").forEach(e => e.textContent = state.year);
  $("c-closest").innerHTML = node
    ? node.closest.map(c => `<li><span>${c.name}</span><span>${Math.round(c.agree * 100)}%</span></li>`).join("")
    : `<li class="muted">Not a UN voting member in ${state.year}</li>`;
  if (node) {
    const bloc = state.net.blocs[node.bloc];
    $("c-facts").textContent = `${state.year}: ${bloc.label}` +
      (node.position == null ? "" : ` · position ${node.position.toFixed(2)}`);
  } else {
    $("c-facts").textContent = "";
  }
  labelLayer.selectAll("text")
    .data(state.net.nodes.filter(d => d.g20 || d.id === id).map(d => nodeById.get(d.id)), d => d.id)
    .join("text").attr("class", "label").attr("text-anchor", "middle").text(d => d.id);
  ticked();
  highlight();
  if (fetchTimeline) {
    const data = await getJSON(`/api/country/${id}`);
    $("c-name").textContent = data.name;
    state.timeline = data;
  }
  drawChart(state.timeline);
  loadLatest();
}

function drawChart(data) {
  const el = d3.select("#c-chart");
  el.selectAll("*").remove();
  if (!data || !data.partners.length) return;
  const W = 320, H = 170, m = { t: 6, r: 6, b: 20, l: 28 };
  const s = el.append("svg").attr("width", W).attr("height", H);
  const x = d3.scaleLinear([1946, d3.max(state.years, y => y.year)], [m.l, W - m.r]);
  const y = d3.scaleLinear([0, 1], [H - m.b, m.t]);
  s.append("g").attr("class", "axis").attr("transform", `translate(0,${H - m.b})`)
    .call(d3.axisBottom(x).ticks(6).tickFormat(d3.format("d")));
  s.append("g").attr("class", "axis").attr("transform", `translate(${m.l},0)`)
    .call(d3.axisLeft(y).ticks(4).tickFormat(d3.format(".0%")));
  const line = d3.line().x(p => x(p[0])).y(p => y(p[1]));
  data.partners.forEach((p, i) => s.append("path").attr("d", line(p.series))
    .attr("fill", "none").attr("stroke", PARTNER_COLOURS[i]).attr("stroke-width", 1.6));
  s.append("line").attr("x1", x(state.year)).attr("x2", x(state.year))
    .attr("y1", m.t).attr("y2", H - m.b).attr("stroke", "#1f2328").attr("stroke-dasharray", "3,3");
  el.append("div").attr("class", "chart-legend").html(
    data.partners.map((p, i) => `<span style="--c:${PARTNER_COLOURS[i]}">${p.name}</span>`).join(""));
}

$("c-clear").onclick = () => {
  state.selected = null;
  $("intro").hidden = false;
  $("country").hidden = true;
  if (state.net) draw(state.net);
  loadLatest();
};
svg.on("click", () => { if (state.selected) $("c-clear").onclick(); });

// ---------- latest votes ----------
async function loadLatest() {
  const who = state.selected;
  const rows = await getJSON(`/api/votes/latest?limit=8${who ? "&country=" + who : ""}`);
  $("latest-who").textContent = who ? `· how ${who} voted` : "";
  $("latest-list").innerHTML = rows.map(r => `<li>
      <div>${who ? `<span class="vote ${r.country_vote || "X"}">${r.country_vote || "–"}</span> ` : ""}${r.title}</div>
      <div class="meta"><span>${r.vote_date}</span>
        <span>Yes ${r.yes ?? "?"} · No ${r.no ?? "?"} · Abst ${r.abstain ?? "?"}</span></div></li>`).join("")
    || `<li class="muted">No live votes loaded yet.</li>`;
}

// ---------- controls ----------
function step(delta) {
  const years = state.years.map(y => y.year);
  const i = years.indexOf(state.year) + delta;
  if (i >= 0 && i < years.length) loadYear(years[i]);
  return i >= 0 && i < years.length;
}
function togglePlay() {
  if (state.timer) { clearInterval(state.timer); state.timer = null; $("play").textContent = "▶"; return; }
  if (state.year === state.years.at(-1).year) loadYear(state.years[0].year);
  $("play").textContent = "❚❚";
  state.timer = setInterval(() => { if (!step(1)) togglePlay(); }, 1100);
}
$("play").onclick = togglePlay;
$("year").oninput = e => loadYear(+e.target.value);
$("k").onchange = e => { state.k = +e.target.value; loadYear(state.year); };
$("colour").onchange = e => {
  state.colour = e.target.value;
  nodeLayer.selectAll("circle").transition().duration(300).attr("fill", colourOf);
  drawLegend(state.net);
};
document.addEventListener("keydown", e => {
  if (e.target.tagName === "SELECT") return;
  if (e.key === "ArrowRight") step(1);
  if (e.key === "ArrowLeft") step(-1);
  if (e.key === " ") { e.preventDefault(); togglePlay(); }
});

// ---------- start ----------
(async function init() {
  const meta = await getJSON("/api/meta");
  state.years = meta.years;
  if (!state.years.length) {
    $("footer").textContent = "No data yet: run  python -m worldnet.loader.refresh";
    return;
  }
  const slider = $("year");
  slider.min = state.years[0].year;
  slider.max = state.years.at(-1).year;
  const live = state.years.filter(y => y.source === "live").map(y => y.year);
  const fmt = s => s ? s.replace("T", " ").replace("Z", " UTC") : "never";
  $("footer").innerHTML =
    `History 1946–${live.length ? live[0] - 1 : slider.max}: Voeten, UNGA voting data (Harvard Dataverse v${meta.history_version}), checked ${fmt(meta.history_checked_at)}. ` +
    (live.length ? `Live ${live.join(", ")}: computed from ${meta.live_votes} recorded votes in the UN Digital Library, refreshed ${fmt(meta.live_refreshed_at)}.` : "");
  await loadYear(1960);
  loadLatest();
})();
