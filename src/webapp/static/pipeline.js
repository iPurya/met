"use strict";
let steps = [];
let totalRows = 0;

let samples = [];
let currentRecord = 0;

/* Characters the eye cannot see (no-break and ideographic spaces, zero-width marks, C1 controls) become visible labels. */
const INVISIBLE = /[\u0080-\u00a0\u200b-\u200f\u2028\u2029\u202f\u3000\ufeff]/g;
const reveal = (text) => esc(text).replace(INVISIBLE,
  (c) => `<mark class="codepoint">U+${c.codePointAt(0).toString(16).toUpperCase().padStart(4, "0")}</mark>`);
const show = (value) => value === null || value === undefined
  ? '<span class="muted">missing</span>' : reveal(JSON.stringify(value));

function renderFlow(overview, bench) {
  const nodes = [
    ["MetObjects.csv", `${bench.disk_mb.csv} MB raw export, never modified`],
    [`${steps.length} vectorized cleaning steps`, "Each one logged with real before and after records"],
    ["Parquet and SQLite", `${bench.disk_mb.parquet} MB columnar file, ${fmt(overview.db_mb)} MB database`],
    ["Dashboard and alerts", `${fmt(overview.objects)} objects, queried live`],
  ];
  $("#flow").innerHTML = nodes.map(([title, note]) => `<div class="flow-node"><b>${esc(title)}</b><span>${esc(note)}</span></div>`)
    .join('<span class="flow-link" aria-hidden="true">&#8594;</span>');
}

function renderList(filter = "") {
  const needle = filter.trim().toLowerCase();
  const hits = steps.filter((s) => !needle || JSON.stringify(
    [s.step_name, s.problem_description, s.impact, s.nuance_explanation, s.pandas_functions_used]).toLowerCase().includes(needle));
  $("#step-list").innerHTML = hits.map((s) => `
    <button type="button" class="step-item" role="option" data-step="${s.step_number}" aria-selected="false">
      <span class="num">${s.step_number}</span>
      <span>${esc(s.step_name)}<small class="num">${fmt(s.rows_affected)} rows</small></span>
    </button>`).join("") || '<p class="pad muted">No step matches that filter.</p>';
  if (hits.length) selectStep(hits[0].step_number);
}

function compareTable(before, after) {
  const keys = [...new Set([...Object.keys(before.values), ...Object.keys(after.values)])];
  const body = keys.map((k) => {
    const changed = JSON.stringify(before.values[k]) !== JSON.stringify(after.values[k]);
    const raw = before.raw && k in before.raw ? `<div class="value">${show(before.raw[k])}</div>` : '<span class="muted">new column</span>';
    const cell = (side) => k in side.values ? `<div class="value">${show(side.values[k])}</div>` : '<span class="muted">not shown</span>';
    return `<tr class="${changed ? "changed" : ""}"><th scope="row">${esc(k)}</th><td>${raw}</td><td>${cell(before)}</td><td>${cell(after)}</td></tr>`;
  }).join("");
  return `<h4 class="mt-4 muted">Object ${esc(before.object_id)}</h4><div class="scroll-x"><table class="table">
    <thead><tr><th scope="col">Field</th><th scope="col">Original CSV</th><th scope="col">Before this step</th><th scope="col">After</th></tr></thead>
    <tbody>${body}</tbody></table></div>`;
}

function selectStep(number) {
  const s = steps.find((x) => x.step_number === number);
  $$("#step-list .step-item").forEach((b) => b.setAttribute("aria-selected", String(Number(b.dataset.step) === number)));
  const share = totalRows ? Math.min(100, 100 * s.rows_affected / totalRows) : 0;
  $("#step-detail").innerHTML = `
    <h3 class="h2">${s.step_number}. ${esc(s.step_name)}</h3>
    <p class="mt-3 num"><strong>${fmt(s.rows_affected)}</strong> rows affected, ${share.toFixed(share < 1 ? 3 : 1)}% of the collection</p>
    <div class="meter"><i style="width:${share}%"></i></div>
    <p class="mt-4"><strong>Problem.</strong> ${esc(s.problem_description)}</p>
    <p class="mt-2"><strong>Cause.</strong> ${esc(s.cause)}</p>
    <p class="mt-2 impact"><strong>What it would break.</strong> ${esc(s.impact)}</p>
    <p class="mt-2"><strong>Judgment call.</strong> ${esc(s.nuance_explanation)}</p>
    <p class="mt-3">${s.pandas_functions_used.map((f) => `<span class="chip">${esc(f)}</span>`).join("")}</p>
    ${s.code_snippet ? `<details class="mt-3"><summary class="cursor-pointer font-bold">The code for this step</summary>
      <pre class="code mt-2"><code>${esc(s.code_snippet)}</code></pre></details>` : ""}
    ${s.before_samples.map((b, i) => compareTable(b, s.after_samples[i])).join("")}`;
}

function renderRecords() {
  $("#record-list").innerHTML = samples.map((r, i) => `
    <button type="button" class="step-item" role="option" data-record="${i}" aria-selected="false">
      <span class="num">${r.step_number}</span>
      <span>${esc(r.step_name)}<small>Object ${esc(r.object_id)}, ${r.fields.filter((f) => f.changed).length} fields changed in all</small></span>
    </button>`).join("");
  if (samples.length) selectRecord(0);
}

function selectRecord(i) {
  currentRecord = i;
  const r = samples[i];
  const only = $("#only-changed").checked;
  $$("#record-list .step-item").forEach((b) => b.setAttribute("aria-selected", String(Number(b.dataset.record) === i)));
  /* The fields this record was picked for come first and always show, changed or not. */
  const mine = (name) => r.step_fields.includes(name);
  const tag = (name) => mine(name) ? ' <span class="chip">this step</span>' : "";
  const fields = r.fields.filter((f) => !only || f.changed || mine(f.name)).sort((a, b) => mine(b.name) - mine(a.name));
  const added = Object.entries(r.added).sort(([a], [b]) => mine(b) - mine(a));
  $("#record-detail").innerHTML = `
    <h3 class="h2">${esc(r.title ?? "Untitled")}</h3>
    <p class="muted">Object ${esc(r.object_id)}, ${esc(r.department)}. Shown for step ${r.step_number}: ${esc(r.step_name)}.</p>
    <h4 class="mt-4 h3">What step ${r.step_number} did to it</h4>
    ${compareTable(r.step_sample.before, r.step_sample.after).replace(/^<h4[^>]*>.*?<\/h4>/, "")}
    <h4 class="mt-4 h3">The whole record, first line of the CSV against the end of the pipeline</h4>
    <table class="table mt-3"><thead><tr><th scope="col">Field</th><th scope="col">MetObjects.csv</th><th scope="col">Cleaned</th></tr></thead>
    <tbody>${fields.map((f) => `<tr class="${f.changed ? "changed" : ""}"><th scope="row">${esc(f.name)}${tag(f.name)}</th>
      <td><div class="value">${f.raw === "" ? '<span class="muted">blank</span>' : show(f.raw)}</div></td>
      <td><div class="value">${f.dropped ? '<span class="muted">column removed</span>' : show(f.clean)}</div></td></tr>`).join("")}</tbody></table>
    <h4 class="mt-4 h3">Columns the pipeline added</h4>
    <table class="table mt-2"><tbody>${added.map(([k, v]) => `<tr><th scope="row">${esc(k)}${tag(k)}</th><td><div class="value">${show(v)}</div></td></tr>`).join("")}</tbody></table>`;
}

function benchmarkCharts(bench) {
  const cases = [
    ["csv_full", "CSV, everything"], ["csv_pruned_filtered", "CSV, 4 columns then filter"],
    ["parquet_full", "Parquet, everything"], ["parquet_pruned", "Parquet, 4 columns"],
    ["parquet_pruned_filtered", "Parquet, 4 columns and filter"],
  ].filter(([key]) => key in bench.seconds);
  const draw = (id, source, unit) => Plotly.newPlot(id, [{
    type: "bar", orientation: "h", y: cases.map((c) => c[1]), x: cases.map((c) => source[c[0]]),
    marker: { color: cases.map((c) => c[0].startsWith("csv") ? OTHER : SERIES[0]) },
    text: cases.map((c) => `${source[c[0]]} ${unit}`), textposition: "outside", cliponaxis: false,
    hovertemplate: `%{y}: %{x} ${unit}<extra></extra>`,
  }], layout({ margin: { t: 8, r: 80, b: 36, l: 8 }, xaxis: { type: "log", title: { text: unit } },
    yaxis: { autorange: "reversed", showgrid: false } }), PLOT_CONFIG);
  draw("time-chart", bench.seconds, "s");
  draw("memory-chart", bench.memory_mb, "MB");
  const figures = [
    [`${bench.disk_mb.csv} MB to ${bench.disk_mb.parquet} MB`, "on disk, CSV to Parquet"],
    [`${bench.row_groups.read} of ${bench.row_groups.total}`, "row groups read for one department"],
    [`${fmt(bench.speedup.pruned_filtered)}×`, "faster for the filtered, 4-column read"],
  ];
  $("#parquet-figures").innerHTML = figures.map(([b, s]) => `<div class="figure"><b>${esc(b)}</b><span>${esc(s)}</span></div>`).join("");
  $("#parquet-note").innerHTML = `<strong>Where the memory saving comes from.</strong> Parquet does not make data smaller in
    memory: loading the whole file holds ${bench.memory_mb.parquet_full} MB, against ${bench.memory_mb.csv_full} MB for the whole CSV.
    The saving comes from column pruning and row filtering, which leave ${bench.memory_mb.parquet_pruned_filtered} MB for
    <code>${esc(bench.query.filter)}</code>. Times are medians of ${bench.query.repeats} runs with a warm file cache.`;
}

function inspector(tables) {
  $("#table-list").innerHTML = tables.map((t, i) => `
    <button type="button" class="step-item" role="option" data-table="${i}" aria-selected="false">
      <span aria-hidden="true">${t.kind === "summary" ? "&#931;" : t.kind === "search" ? "&#8981;" : "&#9638;"}</span>
      <span>${esc(t.name)}<small class="num">${fmt(t.rows)} rows, ${t.kind} table</small></span>
    </button>`).join("");
  const open = (i) => {
    const t = tables[i];
    $$("#table-list .step-item").forEach((b) => b.setAttribute("aria-selected", String(Number(b.dataset.table) === i)));
    $("#table-detail").innerHTML = `<h3 class="h2">${esc(t.name)}</h3>
      <p class="muted num">${fmt(t.rows)} rows, ${t.columns.length} columns</p>
      <p class="mt-2">${t.indexes.map((x) => `<span class="chip">${esc(x)}</span>`).join("") || '<span class="muted">No secondary index</span>'}</p>
      <table class="table mt-3"><thead><tr><th>Column</th><th>Type</th><th>Key</th></tr></thead><tbody>
      ${t.columns.map((c) => `<tr><td>${esc(c.name)}</td><td>${esc(c.type || "text index")}</td><td>${c.pk ? "Primary key" : ""}</td></tr>`).join("")}
      </tbody></table>`;
  };
  $("#table-list").addEventListener("click", (e) => {
    const button = e.target.closest("[data-table]");
    if (button) open(Number(button.dataset.table));
  });
  open(Math.max(0, tables.findIndex((t) => t.name === "objects")));
}

(async () => {
  try {
    const [log, bench, overview, records] = await Promise.all(
      [api("/api/pipeline"), api("/api/benchmark"), api("/api/overview"), api("/api/samples")]);
    await fontsReady;
    steps = log;
    totalRows = overview.objects;
    renderFlow(overview, bench);
    renderList();
    samples = records;
    renderRecords();
    benchmarkCharts(bench);
    inspector(await api("/api/db/schema"));
  } catch (error) { showError(error); }
})();

$("#step-filter").addEventListener("input", (e) => renderList(e.target.value));
$("#step-list").addEventListener("click", (e) => {
  const button = e.target.closest("[data-step]");
  if (button) selectStep(Number(button.dataset.step));
});
$("#record-list").addEventListener("click", (e) => {
  const button = e.target.closest("[data-record]");
  if (button) selectRecord(Number(button.dataset.record));
});
$("#only-changed").addEventListener("change", () => { if (samples.length) selectRecord(currentRecord); });
