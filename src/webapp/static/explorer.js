"use strict";
const FLAG_TEXT = {
  date_order_error: "Begins after it ends", made_after_acquired: "Made after acquired",
  artist_born_after_object: "Artist born later", bce_sign_suspect: "BCE sign suspect",
  accession_year_corrected: "Accession year repaired", date_text_conflict: "Date text outside range",
};
let filters = {};
let page = 1;
let requestId = 0;

const made = (r) => {
  const year = (y) => y == null ? "?" : y < 0 ? `${-y} BCE` : y;
  if (r.object_date) return esc(r.object_date);
  return r.object_begin_date == null && r.object_end_date == null ? '<span class="muted">unknown</span>'
    : `${year(r.object_begin_date)} to ${year(r.object_end_date)}`;
};

function row(r) {
  const link = /^https?:\/\//.test(r.link_resource || "")
    ? `<a class="underline" href="${esc(r.link_resource)}" target="_blank" rel="noopener noreferrer">View on metmuseum.org</a>` : "";
  const detail = [["Medium", r.medium], ["Dimensions", r.dimensions], ["Area", r.area_cm2 && `${fmt(r.area_cm2, 1)} cm²`],
    ["Classification", r.classification_primary], ["Credit line", r.credit_line],
    ["Years", `${r.object_begin_date ?? "?"} to ${r.object_end_date ?? "?"}`]]
    .filter(([, v]) => v).map(([k, v]) => `<div><span class="muted">${k}.</span> ${esc(v)}</div>`).join("");
  return `<tr>
    <td><button type="button" class="text-left underline cursor-pointer" aria-expanded="false" data-open="${r.object_id}">${esc(r.title || r.object_name || "Untitled")}</button>
      <div class="muted">${esc(r.object_number)}</div></td>
    <td>${esc(r.artists) || '<span class="muted">not recorded</span>'}</td>
    <td>${esc(r.department)}</td><td>${esc(r.culture_primary) || '<span class="muted">none</span>'}</td>
    <td>${made(r)}</td><td class="num">${r.accession_year ?? '<span class="muted">unknown</span>'}</td>
    <td>${r.flags.map((f) => `<span class="flag">&#9888; ${FLAG_TEXT[f]}</span>`).join("")}</td></tr>
    <tr id="detail-${r.object_id}" hidden><td colspan="7">${detail}<div class="mt-1">${link}</div></td></tr>`;
}

async function run() {
  const mine = ++requestId;
  $("#summary").textContent = "Searching";
  try {
    const started = performance.now();
    const data = await api("/api/objects", { ...filters, page, page_size: 25 });
    if (mine !== requestId) return;
    $("#page-error").hidden = true;
    $("#summary").textContent = `${fmt(data.total)} objects found in ${fmt(performance.now() - started)} ms`;
    $("#results").innerHTML = data.rows.map(row).join("")
      || '<tr><td colspan="7">No object matches these filters. Remove one, or try a shorter keyword.</td></tr>';
    const pages = Math.max(1, Math.ceil(data.total / data.page_size));
    $("#pager").textContent = `Page ${fmt(data.page)} of ${fmt(pages)}`;
    $("#prev").disabled = data.page <= 1;
    $("#next").disabled = data.page >= pages;
  } catch (error) { showError(error); }
}

$("#search").addEventListener("submit", (e) => {
  e.preventDefault();
  filters = Object.fromEntries(new FormData(e.target));
  if (filters.flagged) filters.flagged = true;
  page = 1;
  run();
});
$("#search").addEventListener("reset", () => { filters = {}; page = 1; setTimeout(run); });
$("#prev").addEventListener("click", () => { page -= 1; run(); });
$("#next").addEventListener("click", () => { page += 1; run(); });
$("#results").addEventListener("click", (e) => {
  const button = e.target.closest("[data-open]");
  if (!button) return;
  const detail = $(`#detail-${button.dataset.open}`);
  detail.hidden = !detail.hidden;
  button.setAttribute("aria-expanded", String(!detail.hidden));
});

(async () => {
  try {
    await fillDepartments($("#department"));
    $("#cultures").innerHTML = (await api("/api/cultures")).map((c) => `<option value="${esc(c)}">`).join("");
  } catch (error) { showError(error); }
  run();
})();
