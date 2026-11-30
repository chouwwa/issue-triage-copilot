"use strict";

const $ = (id) => document.getElementById(id);
const storageKey = "itc.savedViews.v1";
const reserved = new Set(["__proto__", "constructor", "prototype"]);
const flags = new Set(["ok", "bypass", "invalid", "missing"]);
const baseColumns = [
  { id: "number", title: "#" }, { id: "title", title: "Title" },
  { id: "state", title: "State" }, { id: "updated_at", title: "Updated" },
];
let issues = [];
let labels = [];
let columns = baseColumns;
let state = defaults();
let views = Object.create(null);
let selectedView = "";

function defaults() {
  return { filters: Object.create(null), search: "", onlyFlagged: false,
    sort: { col: "number", dir: "asc" }, hidden: [] };
}

function node(tag, text) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  return element;
}

function status(message) {
  $("status").textContent = message;
  $("status").hidden = !message;
}

async function fetchJSON(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error("Could not load " + path);
  return response.json();
}

function flagged(issue) {
  return labels.some(({ name }) => ["invalid", "missing"].includes(issue.labels[name]?.flag));
}

function labelTitle(value) {
  const words = value.replaceAll("_", " ");
  return words[0].toUpperCase() + words.slice(1);
}

function allowedName(raw) {
  const name = raw.trim().slice(0, 60);
  return name && !reserved.has(name) ? name : "";
}

function normalizeView(raw) {
  const view = defaults();
  if (!raw || typeof raw !== "object") return view;
  const ids = new Set(columns.map(({ id }) => id));
  if (typeof raw.search === "string") view.search = raw.search;
  view.onlyFlagged = raw.onlyFlagged === true;
  if (ids.has(raw.sort?.col) && ["asc", "desc"].includes(raw.sort.dir)) view.sort = raw.sort;
  if (Array.isArray(raw.hidden)) view.hidden = [...new Set(raw.hidden.filter((id) => ids.has(id)))];
  if (view.hidden.length === ids.size) view.hidden = [];
  for (const { name, values } of labels) {
    const value = raw.filters?.[name];
    if (values.includes(value)) view.filters[name] = value;
  }
  return view;
}

function loadViews() {
  try {
    const parsed = JSON.parse(localStorage.getItem(storageKey));
    for (const [key, view] of Object.entries(parsed || {})) {
      const name = allowedName(key);
      if (name) views[name] = normalizeView(view);
    }
  } catch {
    status("Saved views could not be loaded.");
  }
}

function persistViews() {
  try {
    localStorage.setItem(storageKey, JSON.stringify(views));
  } catch {
    status("Browser storage is unavailable. View changes apply for this session.");
  }
}

function selectViewOptions() {
  const select = $("view-select");
  select.replaceChildren(node("option", "Select a view"));
  select.firstChild.value = "";
  for (const name of Object.keys(views).sort()) {
    const option = node("option", name);
    option.value = name;
    select.append(option);
  }
  select.value = selectedView;
  $("view-delete").disabled = !selectedView;
}

function buildControls() {
  $("search").value = state.search;
  $("only-flagged").checked = state.onlyFlagged;
  $("filters").replaceChildren();
  for (const { name, kind, values } of labels) {
    if (kind !== "enum") continue;
    const label = node("label", labelTitle(name));
    const select = node("select");
    const options = [["", "All"], ...values.map((value) => [value, labelTitle(value)])];
    for (const [value, text] of options) {
      const option = node("option", text);
      option.value = value;
      select.append(option);
    }
    select.value = state.filters[name] || "";
    select.addEventListener("change", () => {
      if (select.value) state.filters[name] = select.value;
      else delete state.filters[name];
      render();
    });
    label.append(select);
    $("filters").append(label);
  }
  $("col-toggles").replaceChildren();
  for (const { id, title } of columns) {
    const label = node("label");
    const input = node("input");
    input.type = "checkbox";
    input.checked = !state.hidden.includes(id);
    input.addEventListener("change", () => {
      if (!input.checked && state.hidden.length === columns.length - 1) {
        input.checked = true;
        status("Keep at least one column visible.");
        return;
      }
      state.hidden = input.checked ? state.hidden.filter((item) => item !== id) : [...state.hidden, id];
      status("");
      render();
    });
    label.append(input, title);
    $("col-toggles").append(label);
  }
  selectViewOptions();
}

function values(issue, column) {
  if (column.startsWith("label:")) return issue.labels[column.slice(6)]?.value || "";
  return issue[column];
}

function cell(issue, id) {
  const td = node("td");
  if (id.startsWith("label:")) {
    const label = issue.labels[id.slice(6)];
    const flag = flags.has(label?.flag) ? label.flag : "unlabeled";
    const labelValue = label?.value || "(" + flag + ")";
    const chip = node("span", flag === "invalid" || flag === "missing"
      ? (label?.value ? labelValue + " · review" : labelValue) : labelValue);
    chip.className = "chip flag-" + flag;
    chip.title = label?.reason || flag;
    td.append(chip);
  } else if (id === "title") {
    td.className = "issue-title";
    const details = node("details");
    details.append(node("summary", issue.title), node("p", issue.body || "No description."));
    if (/^https?:\/\//i.test(issue.url)) {
      const link = node("a", "Open GitHub issue");
      link.href = issue.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      details.append(link);
    }
    td.append(details);
  } else {
    const value = values(issue, id);
    td.textContent = id === "updated_at" ? value.slice(0, 10) : value;
  }
  return td;
}

function render() {
  const query = state.search.trim().toLowerCase();
  const filtered = issues.filter((issue) =>
    (!state.onlyFlagged || flagged(issue)) &&
    (!query || (issue.title + " " + issue.body).toLowerCase().includes(query)) &&
    Object.entries(state.filters).every(([label, value]) => issue.labels[label]?.value === value));
  const { col, dir } = state.sort;
  filtered.sort((left, right) => {
    const a = values(left, col);
    const b = values(right, col);
    const order = col === "number" ? a - b : String(a).localeCompare(String(b));
    return dir === "asc" ? order : -order;
  });
  const visible = columns.filter(({ id }) => !state.hidden.includes(id));
  const header = node("tr");
  for (const { id, title } of visible) {
    const th = node("th");
    th.scope = "col";
    const active = col === id;
    if (active) th.setAttribute("aria-sort", dir === "asc" ? "ascending" : "descending");
    const button = node("button", active ? title + (dir === "asc" ? " ↑" : " ↓") : title);
    button.type = "button";
    button.addEventListener("click", () => {
      state.sort = { col: id, dir: active && dir === "asc" ? "desc" : "asc" };
      render();
      $("head").querySelectorAll("button")[visible.findIndex((item) => item.id === id)].focus();
    });
    th.append(button);
    header.append(th);
  }
  $("head").replaceChildren(header);
  $("body").replaceChildren(...filtered.map((issue) => {
    const tr = node("tr");
    tr.append(...visible.map(({ id }) => cell(issue, id)));
    return tr;
  }));
  $("count").textContent = filtered.length + " of " + issues.length + " issues";
}

function attachControls() {
  $("search").addEventListener("input", (event) => { state.search = event.target.value; render(); });
  $("only-flagged").addEventListener("change", (event) => { state.onlyFlagged = event.target.checked; render(); });
  $("refresh").addEventListener("click", () => refresh());
  $("view-select").addEventListener("change", (event) => {
    selectedView = event.target.value;
    state = normalizeView(views[selectedView]);
    buildControls();
    render();
  });
  $("reset").addEventListener("click", () => {
    selectedView = "";
    state = defaults();
    buildControls();
    render();
  });
  $("view-save").addEventListener("click", () => {
    $("view-name").value = selectedView;
    $("save-dialog").returnValue = "";
    $("save-dialog").showModal();
  });
  $("save-dialog").addEventListener("close", () => {
    if ($("save-dialog").returnValue !== "save") return;
    const name = allowedName($("view-name").value);
    if (!name) { status("Enter a valid view name."); return; }
    status("");
    views[name] = normalizeView(state);
    selectedView = name;
    persistViews();
    selectViewOptions();
  });
  $("view-delete").addEventListener("click", () => {
    delete views[selectedView];
    selectedView = "";
    status("");
    persistViews();
    selectViewOptions();
  });
}

async function refresh(initial = false) {
  $("refresh").disabled = true;
  status("");
  try {
    const [config, queue] = await Promise.all([fetchJSON("/api/config"), fetchJSON("/api/issues")]);
    issues = queue.issues;
    labels = config.labels;
    columns = [...baseColumns, ...labels.map(({ name }) => ({
      id: "label:" + name, title: labelTitle(name),
    }))];
    state = normalizeView(state);
    const repos = [...new Set(issues.map(({ repo }) => repo))];
    $("repo").textContent = repos.length ? repos.join(" · ") : "No issues ingested";
    $("k-flagged").textContent = issues.filter(flagged).length.toLocaleString();
    if (initial) loadViews();
    buildControls();
    render();
    const metric = await fetchJSON("/api/telemetry");
    $("k-calls").textContent = metric.model_calls.toLocaleString();
    $("k-fallback").textContent = metric.model_calls ? (100 * metric.fallback_rate).toFixed(1) + "%" : "—";
    const mockOnly = Object.keys(metric.per_model).length > 0 &&
      Object.keys(metric.per_model).every((model) => model === "heuristic-v1");
    $("tokens-label").textContent = mockOnly ? "Estimated tokens" : "Total tokens";
    $("k-tokens").textContent = (metric.prompt_tokens + metric.output_tokens).toLocaleString();
    $("k-p95").textContent = metric.latency_ms_p95 == null ? "—" : metric.latency_ms_p95.toFixed(2) + " ms";
  } catch (error) {
    status(error.message + ". Try refreshing.");
    if (!issues.length) $("count").textContent = "0 issues loaded";
  } finally {
    $("refresh").disabled = false;
  }
}

attachControls();
refresh(true);
