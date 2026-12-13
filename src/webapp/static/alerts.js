"use strict";
const ICON = { high: "&#9650;", medium: "&#9670;", low: "&#9679;" };
let page = 1;

function actions(a) {
  const button = (status, label) => `<button type="button" class="button-quiet" data-id="${a.alert_id}" data-status="${status}">${label}</button>`;
  if (a.status === "open") return button("acknowledged", "Acknowledge") + " " + button("resolved", "Resolve");
  if (a.status === "acknowledged") return button("resolved", "Resolve") + " " + button("open", "Reopen");
  return button("open", "Reopen");
}

async function loadAlerts() {
  try {
    const data = await api("/api/alerts", { ...Object.fromEntries(new FormData($("#filters"))), page });
    const pages = Math.max(1, Math.ceil(data.total / data.page_size));
    if (page > pages) { page = pages; return loadAlerts(); }
    $("#counts").innerHTML = [[data.counts.open, "open"], [data.counts.acknowledged, "acknowledged"],
      [data.counts.resolved, "resolved"], [data.spikes, "acquisition spikes"]]
      .map(([b, s]) => `<div class="figure"><b class="num">${fmt(b)}</b><span>${s}</span></div>`).join("");
    $("#banner").hidden = !data.open_high;
    $("#banner").innerHTML = `<strong>&#9650; ${fmt(data.open_high)} high-severity alerts are open.</strong> They are listed first.`;
    $("#summary").textContent = `${fmt(data.total)} alerts match`;
    $("#alerts").innerHTML = data.rows.map((a) => `<tr>
      <td><span class="severity severity-${esc(a.severity)}">${ICON[a.severity] || ""} ${esc(a.severity)}</span></td>
      <td>${esc(a.message)}<div class="muted">${esc(a.rule)}${a.object_id ? `, object ${a.object_id}` : ""}</div></td>
      <td>${esc(a.department) || '<span class="muted">whole file</span>'}</td><td class="num">${a.year ?? ""}</td>
      <td>${esc(a.status)}</td><td class="whitespace-nowrap">${actions(a)}</td></tr>`).join("")
      || '<tr><td colspan="6">No alerts match. Set Status to All to see handled ones.</td></tr>';
    $("#pager").textContent = `Page ${page} of ${pages}`;
    $("#prev").disabled = page <= 1;
    $("#next").disabled = page >= pages;
  } catch (error) { showError(error); }
}

function ruleCard(r) {
  const what = r.metric === "quality_flags" ? `flagged records (${r.flag.replaceAll("_", " ")})` : "acquisitions in one year";
  const hits = r.matches.map((m) => `<li class="num">${esc(m.department)}${m.year ? ` in ${m.year}` : ""}: ${fmt(m.value)}</li>`).join("");
  return `<article class="panel pad">
    <div class="flex justify-between gap-3"><h3 class="h3">${esc(r.name)}</h3>
      <button type="button" class="button-quiet" data-delete="${r.rule_id}">Delete rule</button></div>
    <p class="muted">Above ${fmt(r.threshold)} ${esc(what)}, ${esc(r.department || "any department")}</p>
    <p class="mt-2 severity ${r.match_count ? "severity-medium" : "severity-low"}">${r.match_count ? "&#9670; " + fmt(r.match_count) + " matches now" : "No matches now"}</p>
    <ul class="mt-1">${hits}</ul></article>`;
}

async function loadRules(announce = false) {
  try {
    const rules = await api("/api/rules");
    $("#rules").innerHTML = rules.map(ruleCard).join("")
      || '<p class="muted">No watch rules yet. Create one above to be notified when a number crosses your threshold.</p>';
    const firing = rules.filter((r) => r.match_count).length;
    if (announce && firing) toast(`${firing} of your watch rules match the current data`);
  } catch (error) { showError(error); }
}

$("#metric").addEventListener("change", (e) => { $("#flag").disabled = e.target.value !== "quality_flags"; });
$("#rule-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = Object.fromEntries(new FormData(e.target));
  try {
    const rule = await send("POST", "/api/rules", { ...form, department: form.department || null,
      flag: form.flag || null, threshold: Number(form.threshold) });
    toast(`Rule created. ${fmt(rule.match_count)} matches now.`);
    e.target.reset();
    $("#flag").disabled = true;
    loadRules();
  } catch (error) { toast(`Rule not created. ${error.message}`, "error"); }
});
$("#rules").addEventListener("click", async (e) => {
  const button = e.target.closest("[data-delete]");
  if (!button || !confirm("Delete this watch rule?")) return;
  try {
    await send("DELETE", `/api/rules/${button.dataset.delete}`);
    toast("Rule deleted");
    loadRules();
  } catch (error) { toast(`Rule not deleted. ${error.message}`, "error"); }
});
$("#alerts").addEventListener("click", async (e) => {
  const button = e.target.closest("[data-status]");
  if (!button) return;
  try {
    const alert = await send("PATCH", `/api/alerts/${button.dataset.id}`, { status: button.dataset.status });
    toast(`Alert ${alert.alert_id} is now ${alert.status}`);
    loadAlerts();
  } catch (error) { toast(`Alert not changed. ${error.message}`, "error"); }
});
$("#filters").addEventListener("change", () => { page = 1; loadAlerts(); });
$("#prev").addEventListener("click", () => { page -= 1; loadAlerts(); });
$("#next").addEventListener("click", () => { page += 1; loadAlerts(); });

(async () => {
  try { await fillDepartments($("#department")); } catch (error) { showError(error); }
  loadAlerts();
  loadRules(true);
})();
