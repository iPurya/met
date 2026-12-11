"use strict";
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const esc = (value) => String(value ?? "").replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (n, digits = 0) => (n ?? 0).toLocaleString("en-US", { maximumFractionDigits: digits });
const pct = (used, total) => (total ? (100 * used / total).toFixed(1) : "0.0") + "%";

async function api(path, params = {}, options = {}) {
  const query = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v != null && v !== false));
  const response = await fetch(query.size ? `${path}?${query}` : path, options);
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const detail = Array.isArray(body.detail) ? body.detail.map((d) => d.msg).join("; ") : body.detail;
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return response.status === 204 ? null : response.json();
}

const send = (method, path, body) => api(path, {}, {
  method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined,
});

function toast(message, kind = "info") {
  const note = document.createElement("div");
  note.className = `toast toast-${kind}`;
  note.textContent = message;
  $("#toasts").append(note);
  setTimeout(() => note.remove(), 5000);
}

function showError(error) {
  const box = $("#page-error");
  box.textContent = `Could not load data. ${error.message}`;
  box.hidden = false;
}

/* Chart defaults. The eight series hues passed the colour-blind validator on this panel colour. */
const SERIES = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"];
const OTHER = "#6b7686";
const PLOT_CONFIG = { responsive: true, displaylogo: false, modeBarButtonsToRemove: ["lasso2d", "select2d"] };

function layout(extra = {}) {
  const axis = { gridcolor: "#2c394b", zerolinecolor: "#3b4a60", linecolor: "#3b4a60", automargin: true };
  return {
    paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
    font: { family: '"Source Sans 3", "Segoe UI", sans-serif', color: "#a9b2c0", size: 13 },
    hoverlabel: { bgcolor: "#ede7da", font: { color: "#1b2230" } },
    margin: { t: 16, r: 16, b: 48, l: 56 }, ...extra,
    xaxis: { ...axis, ...(extra.xaxis || {}) }, yaxis: { ...axis, ...(extra.yaxis || {}) },
  };
}

/* Plotly measures text once, so charts wait for the web font or their labels get clipped. */
const fontsReady = Promise.all(["13px", "600 13px"].map((f) => document.fonts.load(`${f} "Source Sans 3"`)))
  .catch(() => {});

async function fillDepartments(select) {
  const list = await api("/api/departments");
  select.insertAdjacentHTML("beforeend", list.map((d) =>
    `<option value="${esc(d.department)}">${esc(d.department)} (${fmt(d.objects)})</option>`).join(""));
}
