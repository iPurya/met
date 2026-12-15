"use strict";
let areaData = null;
let streamData = null;
let areaScale = "log";
let stackMode = "stream";
let heatView = "density";
let heatData = null;
let scatterData = null;
let requestId = 0;

const yearLabel = (y) => y < 0 ? `${-y} BCE` : String(y);

function coverage(name, { used, total }, what) {
  $(`[data-coverage="${name}"]`).innerHTML = `<strong class="num">${pct(used, total)}</strong>
    ${fmt(used)} of ${fmt(total)} objects ${what}<div class="meter"><i style="width:${total ? 100 * used / total : 0}%"></i></div>`;
}

function kpis(k) {
  const items = [[fmt(k.objects), "objects"], [pct(k.public_domain, k.objects), "public domain"],
    [fmt(k.highlights), "highlights"], [pct(k.with_artist, k.objects), "name an artist"],
    [fmt(k.female_recorded), "credit a recorded woman"], [fmt(k.flagged), "carry a quality flag"],
    [fmt(k.not_owned), "are loans or promised gifts"]];
  $("#kpis").innerHTML = items.map(([b, s]) => `<div class="figure"><b class="num">${b}</b><span>${s}</span></div>`).join("");
}

function heatmap(data) {
  const edges = data.edges;
  const columns = edges.length - 1;
  const xs = Array.from({ length: columns }, (_, i) => i);
  const ys = [...new Set(data.cells.map((c) => c.y_start))].sort((a, b) => a - b);
  const span = ys.length ? Array.from({ length: (ys.at(-1) - ys[0]) / 5 + 1 }, (_, i) => ys[0] + 5 * i) : [];
  const names = xs.map((i) => i === 0 ? "3000 BCE and earlier" : `${yearLabel(edges[i])} to ${yearLabel(edges[i + 1] - 1)}`);
  const z = span.map(() => xs.map(() => null));
  const text = span.map(() => xs.map(() => ""));
  for (const c of data.cells) {
    const row = (c.y_start - span[0]) / 5;
    z[row][c.x_index] = Math.log10(c.n);
    text[row][c.x_index] = `Made ${names[c.x_index]}<br>Acquired ${c.y_start} to ${c.y_start + 4}<br>${fmt(c.n)} objects`;
  }
  const indexOf = (year) => edges.findIndex((e, i) => i > 0 && e === year);
  const ticks = [-3000, -2000, -1000, 0, 1000, 1500, 1700, 1800, 1900, 2000];
  /* Acquired the year it was made: map each acquisition year onto the uneven column scale. */
  const position = (year) => {
    const i = edges.findIndex((e, k) => k > 0 && k < edges.length - 1 && year >= e && year < edges[k + 1]);
    return i - 0.5 + (year - edges[i]) / (edges[i + 1] - edges[i]);
  };
  const years = [1870, 1900, 1925, 1950, 1975, 2000, 2025];
  /* Scatter view: the same uneven column scale, everything before 3000 BCE at the first column's centre. */
  const dots = heatView === "scatter" && scatterData;
  const main = dots
    ? { type: "scattergl", mode: "markers", x: scatterData.made.map((y) => y < edges[1] ? 0 : position(y)),
        y: scatterData.acquired, marker: { color: SERIES[0], size: 4 }, name: `${fmt(scatterData.made.length)} random objects`,
        hovertemplate: "Made %{customdata}<br>Acquired %{y}<extra></extra>", customdata: scatterData.made.map(yearLabel) }
    : { type: "heatmap", x: xs, y: span.map((y) => y + 2), z, text, hovertemplate: "%{text}<extra></extra>",
        colorscale: [[0, "#1d3b66"], [0.5, "#2b79d4"], [1, "#d8ebff"]], hoverongaps: false,
        colorbar: { title: { text: "objects" }, tickvals: [0, 1, 2, 3, 4], ticktext: ["1", "10", "100", "1k", "10k"], thickness: 12 } };
  Plotly.react("heatmap", [
    main,
    { type: "scatter", mode: "lines", x: years.map(position), y: years, line: { color: "#d6ae62", width: 2 },
      hoverinfo: "skip", name: "Acquired the year it was made" },
  ], layout({
    showlegend: true, legend: { orientation: "h", y: 1.06 },
    xaxis: { title: { text: "Year made" }, range: [-0.5, columns - 0.5], tickvals: ticks.map(indexOf).map((i) => i - 0.5), ticktext: ticks.map(yearLabel), tickangle: -45, showgrid: false },
    yaxis: { title: { text: "Year acquired" }, showgrid: false },
    shapes: [1500, 1800].map((y) => ({ type: "line", x0: indexOf(y) - 0.5, x1: indexOf(y) - 0.5, y0: 0, y1: 1, yref: "paper",
      line: { color: "#a9b2c0", width: 1, dash: "dot" } })),
    margin: { t: 40, r: 16, b: 76, l: 60 },
  }), PLOT_CONFIG);
}

const A4_CM2 = 623.7; /* one sheet of A4 paper, a size everyone can picture */

function heatmapFinding(g, department) {
  const where = department ? `In ${esc(department)}, the` : "The";
  $("#heatmap-finding").innerHTML = !g ? "" : `${where} median object was made in <strong>${yearLabel(Math.round(g.median_made))}</strong>
    and acquired in <strong>${Math.round(g.median_acquired)}</strong>: a median wait of <strong>${fmt(g.median)} years</strong>
    (middle half ${fmt(g.q1)} to ${fmt(g.q3)} years). ${g.within_25_years < 0.01 ? "Almost nothing" : `Only <strong>${pct(g.within_25_years, 1)}</strong>`} arrived
    within 25 years of being made: the museum mostly gathers the past rather than buying new work.`;
}

function areaFinding(department) {
  const median = (g) => 10 ** g.values[Math.floor(g.values.length / 2)];
  const depts = areaData.groups.filter((g) => g.department !== "(All departments)").sort((a, b) => median(a) - median(b));
  const all = areaData.all_median;
  const a4 = (v) => v >= A4_CM2 ? `${fmt(v / A4_CM2, 1)} A4 sheets` : `${pct(v, A4_CM2)} of an A4 sheet`;
  let text = "";
  if (department && depts.length) {
    text = `In ${esc(department)} the median object covers <strong>${fmt(median(depts[0]), 1)} cm²</strong>
      (${a4(median(depts[0]))}), against ${fmt(all)} cm² across the collection.`;
  } else if (depts.length > 1) {
    text = `Across the collection the median object covers <strong>${fmt(all)} cm²</strong>, ${a4(all)}. Department
      medians run from <strong>${esc(depts[0].department)}</strong> (${fmt(median(depts[0]), 1)} cm²) to
      <strong>${esc(depts.at(-1).department)}</strong> (${fmt(median(depts.at(-1)))} cm²).`;
  }
  $("#area-finding").innerHTML = text && `${text} Medians, not means: one mistyped 18-metre print sheet would move a
    department's mean, but not its median.`;
}

function streamFinding() {
  const { decades, series } = streamData;
  if (!series.length) { $("#stream-finding").textContent = ""; return; }
  const totals = decades.map((_, i) => series.reduce((sum, s) => sum + s.values[i], 0));
  const peak = totals.indexOf(Math.max(...totals));
  const named = series.filter((s) => s.culture !== "Other");
  const leader = named.reduce((best, s) => (s.values[peak] > best.values[peak] ? s : best), named[0] || series[0]);
  $("#stream-finding").innerHTML = `The busiest decade was the <strong>${decades[peak]}s</strong>, with
    ${fmt(totals[peak])} objects that have a culture. <strong>${esc(leader.culture)}</strong> work made up
    ${pct(leader.values[peak], totals[peak])} of it: one wave of gifts can define a decade.`;
}

function areaChart() {
  const linear = areaScale === "linear";
  const median = (g) => g.values[Math.floor(g.values.length / 2)];
  const groups = [...areaData.groups].sort((a, b) => median(a) - median(b));
  const label = (g) => g.department === "(All departments)" ? "All departments" : g.department;
  const traces = groups.map((g) => ({
    type: "violin", orientation: "h", name: label(g), x: linear ? g.values.map((v) => 10 ** v) : g.values,
    y: g.values.map(() => label(g)), points: false, box: { visible: true, width: 0.25 }, spanmode: "hard", scalemode: "width",
    line: { color: g.department === "(All departments)" ? OTHER : SERIES[0], width: 1.5 }, width: 0.85,
    hoveron: "violins", hoverinfo: "x+name",
  }));
  const xaxis = linear
    ? { type: "linear", title: { text: "Area in cm², linear" } }
    : { title: { text: "Area, log scale" }, tickvals: [0, 1, 2, 3, 4, 5, 6],
        ticktext: ["1 cm²", "10 cm²", "100 cm²", "1,000 cm²", "1 m²", "10 m²", "100 m²"] };
  Plotly.react("area", traces, layout({ showlegend: false, xaxis, yaxis: { showgrid: false }, margin: { t: 8, r: 16, b: 48, l: 8 } }), PLOT_CONFIG);
}

function stream() {
  const { decades, series, global_rank: rank } = streamData;
  /* Colour follows the culture's collection-wide rank; newcomers in a filtered view take free slots. */
  const free = [...Array(12).keys()].filter((i) => !series.some((s) => rank.indexOf(s.culture) === i));
  const traces = series.map((s) => {
    let slot = rank.indexOf(s.culture);
    if (slot < 0 && s.culture !== "Other") slot = free.shift();
    const color = s.culture === "Other" ? OTHER : SERIES[slot % 8];
    return {
      type: "scatter", mode: "lines", name: s.culture, x: decades, y: s.values, stackgroup: "one",
      line: { width: 1, color: "#1b2430" }, fillcolor: color,
      fillpattern: slot >= 8 ? { shape: "/", fgcolor: "#1b2430", bgcolor: color, size: 7, solidity: 0.25 } : undefined,
      hovertemplate: `${s.culture}, %{x}s: %{customdata:,} objects<extra></extra>`, customdata: s.values,
    };
  });
  const nothing = series.length ? [] : [{ text: "No object here has both a culture and an acquisition year.<br>Some departments record period or dynasty instead.",
    xref: "paper", yref: "paper", x: 0.5, y: 0.5, showarrow: false, font: { size: 15 } }];
  if (stackMode === "share" && traces.length) traces[0].groupnorm = "percent";
  if (stackMode === "stream") {
    const base = decades.map((_, i) => -series.reduce((sum, s) => sum + s.values[i], 0) / 2);
    traces.unshift({ type: "scatter", mode: "lines", x: decades, y: base, stackgroup: "one", showlegend: false,
      hoverinfo: "skip", line: { width: 0 }, fillcolor: "rgba(0,0,0,0)" });
  }
  Plotly.react("stream", traces, layout({
    annotations: nothing,
    xaxis: { title: { text: "Decade acquired" }, dtick: 20, showgrid: false, visible: series.length > 0 },
    yaxis: { visible: series.length > 0, title: { text: stackMode === "share" ? "Share of the decade, %" : "Objects per decade" },
      showticklabels: stackMode !== "stream", zeroline: false, showgrid: stackMode !== "stream" },
    legend: { orientation: "h", y: -0.18, traceorder: "normal" }, margin: { t: 8, r: 16, b: 40, l: 60 },
  }), PLOT_CONFIG);
  $("#stream-table").innerHTML = `<table class="table num"><thead><tr><th>Culture</th>${decades.map((d) => `<th>${d}s</th>`).join("")}</tr></thead>
    <tbody>${series.map((s) => `<tr><th scope="row">${esc(s.culture)}</th>${s.values.map((v) => `<td>${fmt(v)}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
}

function nuanceCharts(data) {
  const sum = (rows) => rows.reduce((a, r) => a + r.n, 0);
  const pick = (rows, stage, bucket) => sum(rows.filter((r) => r.stage === stage && (bucket === undefined || r.bucket === bucket)));
  const small = (extra) => layout({ legend: { orientation: "h", y: 1.02, yanchor: "bottom" }, ...extra,
    margin: { r: 16, b: 44, l: 44, ...(extra.margin || {}), t: 64 } });
  const bars = (stage, name, color, x, y, orientation = "v") => ({ type: "bar", name, orientation, x, y, marker: { color },
    hovertemplate: `${stage}: %{${orientation === "v" ? "y" : "x"}:,}<extra></extra>` });

  const years = [...new Set(data.accession_year.map((r) => r.bucket))].sort();
  const byYear = (stage) => years.map((y) => pick(data.accession_year, stage, y) || null);
  Plotly.react("nu-accession", [bars("Raw", "Raw file", "#7b8798", years.map(Number), byYear("before")),
    bars("Cleaned", "Cleaned", SERIES[0], years.map(Number), byYear("after"))],
  small({ barmode: "group", yaxis: { type: "log", title: { text: "objects, log" } }, xaxis: { dtick: 10, showgrid: false },
    shapes: [{ type: "rect", x0: 2026.5, x1: 2057, y0: 0, y1: 1, yref: "paper", fillcolor: "#eb5a5b", opacity: 0.12, line: { width: 0 } }] }), PLOT_CONFIG);
  const future = sum(data.accession_year.filter((r) => r.stage === "before" && Number(r.bucket) > 2026));
  $("#nu-accession-text").textContent = future
    ? `${fmt(future)} objects are dated after 2026 (shaded). The year counts up one per row from 2027 to 2055, and the rest all read 2056. They are restored from the object number, not dropped.`
    : "This department has no impossible accession years.";

  const kinds = ["9999 living/unknown", "future placeholder", "zero"];
  Plotly.react("nu-artist", ["before", "after"].map((stage) => bars(stage === "before" ? "Raw" : "Cleaned",
    stage === "before" ? "Raw file" : "Cleaned", stage === "before" ? "#7b8798" : SERIES[0],
    kinds.map((k) => pick(data.artist_end, stage, k)), ["Value 9999", "2027 and later", "Year 0"], "h")),
  small({ barmode: "group", xaxis: { title: { text: "artist credits" } }, yaxis: { type: "category", autorange: "reversed", showgrid: false }, margin: { t: 8, r: 16, b: 44, l: 90 } }), PLOT_CONFIG);
  const sentinels = sum(data.artist_end.filter((r) => r.stage === "before" && kinds.includes(r.bucket)));
  $("#nu-artist-text").textContent = `${fmt(sentinels)} artist end years were placeholders. Averaged as numbers they would push lifespans into the thousands. All are now blank.`;

  const female = pick(data.gender, "pipeline", "Female");
  const rest = pick(data.gender, "pipeline", "Not recorded");
  const invented = pick(data.gender, "naive", "Male (fabricated)");
  const rows = ["Filling blanks", "This pipeline"];
  const part = (name, color, values) => ({ type: "bar", orientation: "h", name, y: rows, x: values, marker: { color, line: { color: "#1b2430", width: 2 } },
    text: values.map((v, i) => v ? pct(v, female + [invented, rest][i]) : ""), textposition: "inside", hovertemplate: `${name}: %{x:,}<extra></extra>` });
  Plotly.react("nu-gender", [part("Female", SERIES[0], [female, female]), part("\"Male\", invented", "#eb6263", [invented, 0]),
    part("Not recorded", "#7b8798", [0, rest])],
  small({ barmode: "stack", xaxis: { title: { text: "artist credits" } }, yaxis: { autorange: "reversed", showgrid: false }, margin: { t: 8, r: 16, b: 44, l: 90 } }), PLOT_CONFIG);
  $("#nu-gender-text").textContent = `The file only ever records "Female". Filling the blanks would assert that ${fmt(invented)} artist credits are men, with no evidence for any of them.`;
}

async function load() {
  const department = $("#department").value;
  const mine = ++requestId;
  try {
    const [k, heat, area, cultures, nu] = await Promise.all(["kpis", "heatmap", "area", "cultures", "nuances"]
      .map((name) => api(`/api/dashboard/${name}`, { department })));
    await fontsReady;
    if (mine !== requestId) return; /* a newer filter choice has already been made */
    $("#page-error").hidden = true;
    kpis(k);
    heatData = heat;
    scatterData = heatView === "scatter" ? await api("/api/dashboard/scatter", { department }) : null;
    if (mine !== requestId) return;
    heatmap(heat);
    heatmapFinding(heat.gap, department);
    scatterNote();
    areaData = area;
    areaChart();
    areaFinding(department);
    streamData = cultures;
    stream();
    streamFinding();
    nuanceCharts(nu);
    coverage("heatmap", heat.coverage, "are owned and have both years");
    coverage("area", area.coverage, "have a measurable area");
    coverage("stream", cultures.coverage, "are owned and have a culture and an acquisition year");
    coverage("nu-accession", { used: k.with_accession, total: k.objects }, "have an accession year");
    coverage("nu-artist", { used: k.with_artist, total: k.objects }, "credit an artist");
    coverage("nu-gender", { used: k.with_artist, total: k.objects }, "credit an artist");
    $("#area-missing").textContent = area.without_area.length ? `No measurable area at all: ${area.without_area.join(", ")}.` : "";
  } catch (error) { showError(error); }
}

function toggle(attribute, apply) {
  $$(`[data-${attribute}]`).forEach((button) => button.addEventListener("click", () => {
    $$(`[data-${attribute}]`).forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
    apply(button.dataset[attribute]);
  }));
}
function scatterNote() {
  $("#scatter-note").innerHTML = heatView !== "scatter" || !scatterData ? "" : `Scatter view: a fixed random
    <strong>${pct(scatterData.made.length, scatterData.population)}</strong> of the ${fmt(scatterData.population)} objects,
    so it is drawn with fewer dots than the density view counts. Even so, the dots merge into one solid block from 1800
    onward: the place where most of the collection sits looks the same as a place with a few hundred objects.`;
}

toggle("view", async (value) => {
  heatView = value;
  const department = $("#department").value;
  try {
    const points = value === "scatter" ? await api("/api/dashboard/scatter", { department }) : null;
    if (department !== $("#department").value || value !== heatView) return; /* a newer choice won */
    scatterData = points;
    if (heatData) heatmap(heatData);
    scatterNote();
  } catch (error) { showError(error); }
});
toggle("scale", (value) => { areaScale = value; if (areaData) areaChart(); });
toggle("stack", (value) => { stackMode = value; if (streamData) stream(); });
$("#department").addEventListener("change", load);
(async () => {
  try { await fillDepartments($("#department")); } catch (error) { showError(error); }
  load();
})();
