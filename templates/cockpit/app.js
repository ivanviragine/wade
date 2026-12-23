import {createSettings} from "./settings.js";

// Keep the private link out of history, page links, requests and local storage.
const $ = selector => document.querySelector(selector);
const fromLink = location.hash.slice(1);
history.replaceState(null, "", "/");
let secret = fromLink;
try {
  if (secret) sessionStorage.setItem("wade", secret);
  else secret = sessionStorage.getItem("wade");
} catch { /* Private browsing may disable storage. The current tab still works. */ }

const paths = {
  oracle: "M20 11a8 8 0 0 1-8 8H8l-5 3 1.5-6.4A8 8 0 1 1 20 11Z M12 6v2m0 6v2m-5-5h2m6 0h2M12 9l2 2-2 2-2-2Z",
  system: "M12 3a9 9 0 1 0 0 18 9 9 0 1 0 0-18Z M12 3v18 M15 6v12 M18 8v8",
  light: "M12 7a5 5 0 1 0 0 10 5 5 0 1 0 0-10Z M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5",
  dark: "M20.9 13.2A9 9 0 0 1 10.8 3.1 9 9 0 1 0 20.9 13.2Z",
  terminal: "M3 4h18v16H3z M7 9l3 3-3 3m6 0h4",
  today: "M4 5h16v15H4z M8 3v4m8-4v4M4 10h16M8 14h3v2H8z",
  standup: "M5 3h14v18H5z M9 8h6m-6 4h6m-6 4h3",
  usage: "M4 20h16M6 16v-5m6 5V4m6 12V8",
  sources: "M3 12h4l3-8 4 16 3-8h4",
  settings: "M3 6h3m5 0h10M3 18h10m5 0h3M3 12h9m5 0h4M6 4h5v4H6zM12 10h5v4h-5zM13 16h5v4h-5z",
  models: "M6 5h12v14H6z M9 8h6v8H9z M9 2v3m6-3v3M9 19v3m6-3v3M3 9h3m12 0h3M3 15h3m12 0h3",
  stages: "M3 5h18v14H3zM9 5v14m6-14v14M6 9v2m6-2v5m6-5v1",
  recipes: "M3 5h7v5H3zM14 14h7v5h-7zM10 7.5h7.5V14M6.5 10v6.5H14",
  refresh: "M20 10a8 8 0 1 0-2 8 M20 4v6h-6",
  search: "M16 10a6 6 0 1 1-12 0 6 6 0 0 1 12 0M15 15l5 5",
  arrow: "M4 12h15m-6-6 6 6-6 6",
  right: "m9 6 6 6-6 6",
  open: "M14 4h6v6m0-6L10 14m0-9H5v14h14v-5",
  branch: "M6 3v12m0 0a3 3 0 1 1-.1 0M6 14q12 0 12-5m0 0a3 3 0 1 1 .1 0",
  pr: "M6 9a3 3 0 1 1 .1 0M6 9v6m0 0a3 3 0 1 1-.1 0M14 6h1q3 0 3 3v6m0 0a3 3 0 1 1-.1 0M16 3l-3 3 3 3",
  pause: "M9 6v12m6-12v12",
  fail: "M12 3 2 21h20z M12 10v4m0 3v.1",
  check: "m4 13 5 5L20 6",
  copy: "M8 8h12v12H8z M4 15V4h11",
  close: "M6 6l12 12M18 6 6 18",
  time: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M12 7v5l3 2",
  link: "M9 15l6-6M9 9l4-4a4.24 4.24 0 0 1 6 6l-4 4M15 15l-4 4a4.24 4.24 0 0 1-6-6l4-4",
  task: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M9 12h6M12 9v6",
};

function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "icon");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", paths[name]);
  svg.append(path);
  return svg;
}

// Only save the palette for this browser origin.
const theme = $("#theme");
const systemDark = matchMedia("(prefers-color-scheme: dark)");
function showTheme() {
  const dark = theme.value === "dark" || (theme.value === "system" && systemDark.matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  const picker = $(".theme");
  picker.title = "Color theme · " + theme.selectedOptions[0].text;
  picker.querySelector("svg")?.remove();
  picker.prepend(icon(theme.value));
}
try {
  const saved = localStorage.getItem("wade-theme");
  if (saved === "dark" || saved === "light") theme.value = saved;
} catch { /* Storage is optional. */ }
showTheme();
systemDark.onchange = showTheme;
theme.onchange = () => {
  showTheme();
  try {
    if (theme.value === "system") localStorage.removeItem("wade-theme");
    else localStorage.setItem("wade-theme", theme.value);
  } catch { /* The selected palette still applies in this tab. */ }
};

// Provider titles, file names, checkpoints and report lines are always plain text.
function el(tag, cls, ...children) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  node.append(...children.filter(v => v !== null && v !== undefined && v !== false));
  return node;
}
const div = (cls, ...content) => el("div", cls, ...content);
const span = (cls, ...content) => el("span", cls, ...content);
const tag = (text, tone = "") => span("tag " + tone, text);
const muted = text => el("p", "muted", text);
const label = name => name.replaceAll("_", " ").replace(/^pr /, "PR ");
const countOf = (n, noun) => n + " " + noun + (n === 1 ? "" : "s");
const clock = value => new Date(value).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
const when = value => value ? new Date(value).toLocaleString([], {dateStyle:"medium", timeStyle:"short"}) : "No observation";
const short = value => (value || "").slice(0, 9);
const subhead = (name, title) => el("h2", "", icon(name), title);
const group = (name, ...content) => el("section", "section", el("h3", "", name), ...content);

function action(cls, handler, ...content) {
  const node = el("button", cls, ...content);
  node.type = "button";
  node.onclick = handler;
  return node;
}

function link(text, url) {
  try {
    const parsed = new URL(url);
    if (parsed.protocol === "https:" && !parsed.username && !parsed.password) {
      const a = el("a", "external", text, icon("open"));
      a.href = parsed.href;
      a.rel = "noreferrer noopener";
      a.target = "_blank";
      return a;
    }
  } catch { /* Local evidence can be a path or commit ID. */ }
  return span("reference", text);
}

function copyButton(value, text) {
  const button = action("secondary", async () => {
    try {
      await navigator.clipboard.writeText(value);
      button.replaceChildren(icon("check"), "Copied");
    } catch {
      button.textContent = "Select text to copy";
    }
    setTimeout(() => button.replaceChildren(icon("copy"), text), 2400);
  }, icon("copy"), text);
  return button;
}

const view = $("#view");
const notice = $("#notice");
const detail = $("#detail");
let page = "today";
let filter = "Current";
let data;
let reports = new Map();

async function request(route, params) {
  const res = await fetch("/api/" + route, {
    method: "POST", headers: {"Authorization": "Bearer " + secret, "Content-Type": "application/json"},
    body: JSON.stringify(params || {}), credentials: "omit", redirect: "error",
  });
  if (res.status === 403) throw new Error("link");
  if (res.status === 400 && res.headers.get("content-type")?.includes("json")) {
    throw new Error((await res.json()).message, {cause:"workflow"});
  }
  if (!res.ok) throw new Error("unavailable");
  return res.json();
}

const sources = () => data.standup.coverage;
const issues = () => sources().filter(s => s.state !== "current" || s.gaps.length);
const projects = () => sources().filter(s => s.source === "local");
const repos = work => [...new Set([work.project, ...work.local.map(row => row.project)])];
const parked = work => work.local.some(row => row.checkpoint || row.delivery?.phase === "parked");
const changed = work => work.local.some(row => row.snapshot?.changes.length);
const failing = p => ["FAILURE","ERROR"].includes(p.checks);

function navigate(target) {
  page = target;
  render();
  window.scrollTo(0, 0);
}

for (const item of document.querySelectorAll("[data-page]")) {
  item.prepend(icon(item.dataset.page));
  item.onclick = () => navigate(item.dataset.page);
}
$(".brand").onclick = () => {
  filter = "Current";
  $("#search").value = "";
  $("#repo").value = "";
  navigate("today");
};
$(".search").prepend(icon("search"));
$("#refresh").prepend(icon("refresh"));
const editor = createSettings({el, div, span, tag, muted, action, icon, copyButton, request, saved:refresh});
$("#oracle").prepend(icon("oracle"));
$("#oracle").onclick = () => {
  const target = page === "today" ? $("#repo").value : "";
  $("#detail .eyebrow").textContent = "Personal assistant";
  const title = el("h2", "", "WADE Oracle");
  title.id = "subject";
  $("#content").replaceChildren(title, editor.oracle(target, data.offline, detail));
  detail.showModal();
  detail.scrollTop = 0;
};
$("#refresh").onclick = () => {
  if (page === "settings" && !editor.reset()) return;
  refresh();
};
$("#close").replaceChildren(icon("close"));
$("#close").onclick = () => detail.close();
$("#repo").onchange = $("#search").oninput = () => render();
document.addEventListener("keydown", e => {
  if (e.key === "/" && page === "today" && !detail.open && e.target.tagName !== "INPUT" && !e.ctrlKey && !e.metaKey) {
    e.preventDefault();
    $("#search").focus();
  }
});

async function refresh() {
  if (!secret) {
    view.replaceChildren(muted("Open the private link printed by wade ui in your terminal."));
    $("#refresh").disabled = true;
    return;
  }
  const refreshButton = $("#refresh");
  refreshButton.disabled = true;
  refreshButton.classList.add("busy");
  notice.textContent = "Refreshing local work and sources…";
  try {
    const next = await request("today");
    data = next;
    reports = new Map();
    const selector = $("#repo");
    const selected = selector.value;
    selector.replaceChildren(new Option("All repositories", ""), ...projects().map(s => new Option(s.project, s.project)));
    if (projects().some(s => s.project === selected)) selector.value = selected;
    $("#fresh").replaceChildren(data.offline ? "Offline " : "Updated ", el("time", "", clock(data.refreshed)));
    $("#date").textContent = new Date(data.day + "T12:00:00").toLocaleDateString([], {weekday:"long", month:"long", day:"numeric"});
    notice.textContent = "";
    if (detail.open) detail.close();
    render();
  } catch (error) {
    // Individual stale feeds still have a timestamp. A failed snapshot has no
    // verified scope, so its previous work and reports must go away together.
    data = null;
    reports = new Map();
    detail.close();
    $("#content").replaceChildren();
    $("#filters").hidden = true;
    $("#oracle").hidden = true;
    $("#repo").replaceChildren();
    $("#fresh").textContent = "";
    view.replaceChildren();
    syncAccounts();
    notice.textContent = error.message === "link" ? "Open the current private link from your terminal."
      : "Refresh failed. Retry or check wade status in the terminal.";
  } finally {
    refreshButton.disabled = false;
    refreshButton.classList.remove("busy");
  }
}

function render() {
  if (!data) return;
  for (const item of document.querySelectorAll("[data-page]")) {
    if (item.dataset.page === page) {
      item.setAttribute("aria-current", "page");
      $("#title").textContent = item.textContent;
      document.title = item.textContent + " · WADE";
    } else item.removeAttribute("aria-current");
  }
  $("#filters").hidden = page !== "today";
  $("#oracle").hidden = page !== "today" && page !== "settings";
  $("#oracle").lastChild.textContent = page === "settings" ? "Oracle settings" : "Ask Oracle";
  $("#date").hidden = page === "settings";
  view.replaceChildren({today, standup, usage, sources: coverage,
    settings: () => editor.render(data.offline)}[page]());
  syncAccounts();
}

function workTags(work) {
  const meta = [span("repo", repos(work).join(", "))];
  if (work.task) meta.push(tag(work.task.board_status || work.task.status));
  if (work.uncertain) meta.push(tag("Verify link", "amber"));
  if (parked(work)) meta.push(tag("Parked", "amber"));
  if (work.suggestion) meta.push(tag("Suggested → " + work.suggestion, "teal"));
  for (const p of work.pulls) {
    meta.push(tag("#" + p.key.number + " · " + p.state, p.state === "merged" ? "violet" : "blue"));
    if (failing(p)) meta.push(tag("CI failed", "red"));
    if (p.open_threads) meta.push(tag(countOf(p.open_threads, "open thread"), "amber"));
  }
  return span("meta", ...meta);
}

function workButton(card, next) {
  const {work, subject, action: choice} = card;
  const mode = work.pulls.some(failing) ? "fail" : parked(work) ? "pause" : work.pulls.length ? "pr" : work.task ? "task" : "branch";
  let reason = choice?.reason;
  if (!reason) {
    const facts = [];
    if (work.commits.length) facts.push(countOf(work.commits.length, "commit"));
    if (work.local.length) facts.push(work.local.length === 1 ? work.local[0].location.path : work.local.length + " checkouts");
    reason = facts.join(" · ") || "View evidence";
  }
  return action(next ? "work next" : "work", () => openWork(card),
    next ? $("#landscape").content.cloneNode(true) : span("badge " + mode, icon(mode)),
    span("summary",
      next && span("eyebrow", icon("arrow"), "Up next"),
      span("work-title", subject),
      span("reason", choice && !choice.actionable && "Blocked · ", reason),
      workTags(work)
    ), !next && icon("right")
  );
}

function queue() {
  const search = $("#search").value.trim().toLowerCase();
  const repo = $("#repo").value;
  const matches = data.cards.filter(({work, subject}) =>
    (!repo || repos(work).includes(repo)) &&
    (!search || [subject, ...repos(work), work.task?.key.task_id,
      ...work.local.flatMap(r => [r.location.branch, r.location.path]),
      ...work.pulls.flatMap(p => [p.branch, "#" + p.key.number])]
      .some(v => v && v.toLowerCase().includes(search))));
  const filters = {
    "Current": c => search || !c.earlier_merge,
    "Changes": c => changed(c.work), "Parked": c => parked(c.work), "PRs": c => c.work.pulls.length,
  };
  const filtered = matches.filter(filters[filter]);
  const tabs = div("tabs", ...Object.entries(filters).map(([name, include]) => {
    const count = matches.filter(include).length;
    const label = search && name === "Current" ? "All results" : name;
    const tab = action("chip", () => {filter = name; render(); $(".chip[aria-pressed=true]").focus();}, label, span("", count));
    tab.setAttribute("aria-pressed", filter === name);
    return tab;
  }));
  const section = el("section", "queue", tabs);
  const next = filtered[0]?.action?.actionable && filtered.shift();
  if (next) section.append(workButton(next, true));
  const active = [], quiet = [];
  for (const card of filtered) {
    const w = card.work;
    const idle = !search && !card.action && !w.task && !w.pulls.length && !w.commits.length &&
      !changed(w) && w.local.length && w.local.every(row => !row.checkpoint && !row.delivery && !row.events.length);
    (idle ? quiet : active).push(workButton(card, false));
  }
  if (active.length) section.append(div("panel list", ...active));
  if (!next && !active.length) section.append(div("panel panel-body",
    el("h2", "", quiet.length ? "No work needs attention" : "No matching work"),
    muted(quiet.length ? "Check your sources for gaps." : "Try a different filter or check your sources.")));
  if (quiet.length) section.append(el("details", "quiet",
    el("summary", "", countOf(quiet.length, "other checkout")), div("panel list", ...quiet)));
  return section;
}

function today() {
  if (!projects().length) return div("panel panel-body", subhead("branch","Connect your first repository"),
    muted("Open WADE in a checkout to choose a tracker, models and recipes. Register it to see your work here."),
    action("primary", () => navigate("settings"), icon("settings"), "Set up a project"),
    el("code", "", "wade repo add ."));
  const rail = el("aside", "rail", digest(), capacity());
  const gaps = issues().length;
  rail.append(action("panel health", () => navigate("sources"), icon("sources"),
    gaps ? gaps + (gaps === 1 ? " source needs attention" : " sources need attention") : "All sources current",
    icon("right")));
  return div("layout", queue(), rail);
}

function digest() {
  const lines = data.standup.observed;
  return el("section", "panel panel-body", subhead("standup","Standup"),
    lines.length ? el("ul", "digest", ...lines.slice(0, 3).map(line => el("li", "", line.text)))
      : muted("No changes to report yet."),
    action("text-button", () => navigate("standup"), "View standup", icon("arrow")));
}

function capacity() {
  const {availability: calendar, quota} = data;
  const panel = el("section", "panel panel-body", subhead("time","Availability"));
  if (calendar.state === "current") {
    panel.append(muted("Free today · " + calendar.source + " · " + clock(calendar.observed_at)));
    for (const slot of calendar.blocks) panel.append(div("slot", clock(slot.start), " – ", clock(slot.end),
      span("", Math.floor((Date.parse(slot.end)-Date.parse(slot.start))/60000) + " min")));
    if (!calendar.blocks.length) panel.append(muted("No free time left in working hours."));
  } else if (calendar.state === "disconnected") {
    panel.append(muted("Calendar disconnected. Connect to see free time between meetings."),
      el("code", "", "wade calendar connect --credentials FILE"));
  } else panel.append(muted(calendar.gap || "Calendar unavailable."));
  if (!quota) return panel;
  const rows = group(quota.target, muted("Quota · " + quota.state + " · " + when(quota.observed_at)));
  for (const window of quota.windows) {
    const remaining = window.unlimited ? "Unlimited" : window.remaining_percent != null
      ? window.remaining_percent.toFixed(1) + "% left" : window.remaining_requests + " requests left";
    rows.append(div("slot", window.name, span("", remaining)));
    if (window.resets_at) rows.append(muted("Resets " + when(window.resets_at)));
  }
  for (const reading of quota.readings) rows.append(muted(
    reading.name + " · " + reading.used_percent.toFixed(1) + "% used on the account. Model capacity unknown."));
  panel.append(rows);
  return panel;
}

function coverage() {
  const rows = el("section","panel panel-body", subhead("sources","Evidence by repository"),
    muted("Refresh checks the sources again. Cached observations keep their original timestamps."));
  if (!sources().length) rows.append(muted("Register a checkout with wade repo add ."));
  for (const s of sources()) {
    rows.append(div("source", div("", el("strong","",s.project + " · " + s.source), muted(when(s.at)),
      ...s.gaps.map(gap => el("p", "gap", gap))),
      tag(s.state, s.state === "current" ? "teal" : "amber")));
  }
  return rows;
}

function standup() {
  const lines = data.standup.observed;
  const panel = el("section","panel panel-body",div("between", subhead("standup","Observed work"),
    lines.length > 0 && copyButton(lines.map(l => "• " + l.text).join("\n"), "Copy update")));
  if (!lines.length) panel.append(muted("No observed work for this day."));
  for (const line of lines) panel.append(div("entry", el("p","",line.text),
    div("refs", ...line.evidence.map(ref => link(ref,ref)))));
  return div("layout", panel, coverage());
}

const dollars = n => n == null ? "Unknown" : "$" + n.toFixed(4);

function usageEntry(entry) {
  const source = {crossby:"Crossby", local:"Local receipt", missing:"No usage reported"}[entry.source];
  const counters = [
    ["input", entry.input_tokens], ["output", entry.output_tokens], ["cached", entry.cached_tokens],
    ["total tokens", entry.total_tokens], ["premium requests", entry.premium_requests], ["tool steps", entry.tool_steps],
  ].filter(([, n]) => n != null).map(([name, n]) => n.toLocaleString() + " " + name);
  return div("usage-entry",
    div("between", el("strong", "", label(entry.stage)), tag(label(entry.outcome), entry.outcome === "succeeded" ? "teal" : "")),
    el("p", "repo", entry.actor),
    muted([when(entry.started), source, entry.scope].filter(Boolean).join(" · ")),
    entry.scope && muted([...counters, "Cost " + dollars(entry.reported_usd)].join(" · ")));
}

function usageBreakdown(usage) {
  const {entries, invocations, sessions} = usage;
  const panel = group("Crossby usage");
  panel.classList.add("usage-breakdown");
  if (!entries.length) {
    panel.append(muted("No individual tool attempts in this history."));
    return panel;
  }
  const missing = entries.length - invocations - sessions;
  panel.append(muted([countOf(invocations, "invocation"), countOf(sessions, "session snapshot"),
    missing + " without usage"].join(" · ")));
  if (invocations) {
    const metric = (name, counter) => div("token",
      span("", name), el("strong", "", counter.tokens?.toLocaleString() ?? "Unknown"),
      span("", counter.reported + " of " + invocations + " reported"));
    panel.append(div("tokens", metric("Input", usage.input), metric("Output", usage.output),
      metric("Cached", usage.cached), metric("Total tokens", usage.total)));
  }
  if (sessions) panel.append(muted("Session snapshots may overlap. Token sums include only individual invocations."));
  const list = el("details", "", el("summary", "", "View " + countOf(entries.length, "attempt")));
  let offset = 0;
  function more() {
    const batch = entries.slice(offset, offset + 10);
    offset += batch.length;
    list.append(...batch.map(usageEntry));
    if (offset < entries.length) list.append(next);
    else next.remove();
  }
  const next = action("text-button", more, "Show more attempts");
  list.ontoggle = () => { if (list.open && !offset) more(); };
  panel.append(list);
  return panel;
}

async function showReport(project, target, id) {
  try {
    const batch = reports;
    if (!batch.has(project)) batch.set(project, request("report", {project}).catch(error => {
      batch.delete(project);
      throw error;
    }));
    const report = await batch.get(project);
    if (id) {
      const reviews = report.reviews[id];
      if (!reviews) {
        target.replaceChildren(muted("No visible report for this run."));
      } else {
        target.replaceChildren(...reviews.map(r => {
          const notes = [countOf(r.rounds, "round"), r.focused + " focused", r.blockers + " blocking", r.advisory + " advisory"];
          if (r.revised) notes.push("revised");
          return div("entry", div("between", el("strong","",label(r.stage)), tag(r.result)),
            muted(notes.join(" · ")), ...Object.entries(r.reviewers).map(([actor,state]) => muted(actor + " · " + state)));
        }));
      }
    } else {
      const t = report.totals;
      const measure = (name, value) => div("metric", el("strong","",value), span("",name));
      target.replaceChildren(muted("Run history · " + when(report.at)),
        div("metrics", measure("Runs",t.samples), measure("Delivered",t.delivered), measure("Reworked",t.reworked),
          measure("Reported cost", dollars(t.reported_usd))),
        muted(countOf(t.attempts, "attempt") + " · " + t.failed_attempts + " unsuccessful · " +
          countOf(t.missing_cost, "missing cost") + " · " + countOf(t.partial_panels, "partial panel total")),
        muted(t.merged_unchanged + " merged unchanged · " + t.changed + " changed · " + countOf(t.missing_outcome, "unknown outcome")));
    }
    const usage = id ? report.run_usage[id] : report.usage;
    if (usage) target.append(usageBreakdown(usage));
    for (const gap of report.gaps) target.append(el("p","gap",gap));
  } catch {
    target.replaceChildren(muted("History unavailable. Reopen to try again."));
  }
}

function accountWindow(reading) {
  const {name, window_minutes: minutes, plan, used_percent: percent, used, limit, unlimited} = reading;
  const period = !minutes ? reading.period : minutes % 1440 === 0 ? minutes / 1440 + "d"
    : minutes % 60 === 0 ? minutes / 60 + "h" : minutes + "m";
  const title = [...new Set([name, period, plan].filter(Boolean))].join(" · ");
  const summary = unlimited ? "Unlimited" : percent == null ? null : percent.toFixed(1) + "% used";
  const row = div("account-window", div("between", el("strong", "", title), summary && tag(summary)));
  if (!unlimited && percent != null) {
    const bar = el("progress");
    bar.max = 100;
    bar.value = percent;
    bar.setAttribute("aria-label", title + " used");
    row.append(bar);
  }
  if (used != null || limit != null) {
    const unit = {usd: "USD", ai_credits: "AI credits"}[reading.unit] || reading.unit || "";
    const amount = used == null ? "Unknown" : used;
    row.append(muted([limit == null ? amount : amount + " / " + limit, unit].join(" ")));
  } else if (!summary) row.append(muted("Usage unknown"));
  const reset = reading.resets_at ? when(reading.resets_at) : reading.reset_label;
  if (reset) row.append(muted("Resets " + reset));
  return row;
}

function accountReadings({readings}) {
  const rows = div("");
  const missing = [];
  for (const account of readings) {
    if (account.status === "not_installed") {
      missing.push(account.tool);
      continue;
    }
    const status = {not_signed_in:"Sign in required", partial:"Partial reading", timed_out:"Timed out",
      unavailable:"Quota unavailable", unsupported:"Unsupported", available:"Available"}[account.status];
    const row = group(account.tool, muted([account.plan, status, account.observed_at && when(account.observed_at)]
      .filter(Boolean).join(" · ")), ...account.windows.map(accountWindow));
    if (account.paid_cents != null) row.append(muted("Paid usage · $" + (account.paid_cents / 100).toFixed(2)));
    rows.append(row);
  }
  if (missing.length) rows.append(el("details", "", el("summary", "", "Tools not installed"), muted(missing.join(", "))));
  if (!rows.childElementCount) rows.append(muted("No account readings available."));
  return rows;
}

// Reuse one in-flight read across navigation and full dashboard refreshes.
let accountRequest;
let accountTimer;
let liveAccounts = true;

function syncAccounts() {
  clearTimeout(accountTimer);
  if (page === "usage" && !document.hidden && liveAccounts) data?.accounts?.schedule();
}
document.addEventListener("visibilitychange", syncAccounts);

function accountPanel() {
  if (data.accounts) return data.accounts.panel;
  const panel = el("section", "panel panel-body accounts", subhead("usage", "Crossby accounts"));
  if (data.offline) {
    panel.append(muted("Connect to check account quotas. Local history remains available offline."));
    return panel;
  }
  let nextCheck = 0;
  let checked;
  const results = div("");
  const status = muted(liveAccounts ? "" : "Refresh now for a reading.");
  status.setAttribute("role", "status");
  const check = action("secondary", read, icon("refresh"), "Refresh now");
  const toggle = action("text-button", () => {
    liveAccounts = !liveAccounts;
    updateMode();
    syncAccounts();
  });
  const mode = span("tag");
  function updateMode() {
    mode.className = liveAccounts ? "tag teal" : "tag";
    mode.textContent = liveAccounts ? "Auto-refresh · 1 min" : "Paused";
    toggle.textContent = liveAccounts ? "Pause" : "Resume";
  }
  function schedule() {
    if (check.disabled) return;
    const delay = nextCheck - Date.now();
    if (delay > 0) accountTimer = setTimeout(syncAccounts, delay);
    else read();
  }
  async function read() {
    clearTimeout(accountTimer);
    check.disabled = true;
    check.classList.add("busy");
    status.className = "muted";
    status.textContent = "Checking account usage…";
    try {
      accountRequest ??= request("accounts").finally(() => { accountRequest = null; });
      const rows = accountReadings(await accountRequest);
      const focused = results.contains(document.activeElement);
      if (results.querySelector("details[open]")) rows.querySelector("details")?.setAttribute("open", "");
      results.replaceChildren(rows);
      if (focused) rows.querySelector("summary")?.focus({preventScroll:true});
      checked = new Date();
      status.textContent = "Last checked " + checked.toLocaleTimeString();
    } catch {
      status.className = "gap";
      status.textContent = checked ? "Refresh failed. Showing readings from " + when(checked) + "."
        : "Account readings unavailable. Try again.";
    } finally {
      check.disabled = false;
      check.classList.remove("busy");
      nextCheck = Date.now() + 60_000;
      if (panel.isConnected) syncAccounts();
    }
  }
  updateMode();
  panel.append(div("between", mode, toggle), muted("These limits apply across projects."),
    div("actions", check, status), results);
  data.accounts = {panel, schedule};
  return panel;
}

function usage() {
  const list = div("stack");
  for (const source of projects()) {
    const body = div("", muted("Reading delivery history…"));
    list.append(el("section","panel panel-body",subhead("branch",source.project),body));
    if (source.state === "current") showReport(source.project,body);
    else body.replaceChildren(muted("Repository unavailable."));
  }
  if (!list.childElementCount) list.append(muted("No registered repositories."));
  const aside = el("aside", "rail", accountPanel(), capacity());
  if (!data.quota) aside.append(div("panel panel-body",subhead("usage","Model quota"),
    muted("Choose a tool and model when opening the cockpit."),el("code","","wade ui --quota TOOL/MODEL")));
  return div("layout usage-layout", list, aside);
}

function showOutcome(node, result) {
  node.className = "callout";
  node.replaceChildren(el("p", "", result.message));
  if (result.recovery) {
    const {checkpoint, current, notices} = result.recovery;
    const saved = checkpoint.snapshot;
    const compare = s => countOf(s.changes.length, "changed path") + " · " + short(s.checkout.head);
    node.append(muted("When parked · " + compare(saved)));
    if (current) node.append(muted("Now · " + compare(current)));
    for (const text of notices) node.append(el("p", "gap", text));
  }
  if (result.command) {
    node.append(el("code", "", result.command), copyButton(result.command, "Copy command"));
  } else if (!result.running) {
    node.append(action("text-button", () => {detail.close(); refresh();}, "Refresh view", icon("refresh")));
  }
}

async function runControl(control, input, output, button) {
  const payload = {id: control.id};
  if (input) {
    if (!input.reportValidity()) return;
    payload.task_id = input.value;
  }
  const group = button.parentElement;
  group.disabled = true;
  button.disabled = true;
  output.className = "muted";
  output.textContent = "Checking the current work…";
  try {
    const result = await request("action", payload);
    showOutcome(output, result);
    // Poll only the local handoff. Never trigger a provider refresh or submit again.
    if (result.running) {
      while (detail.open && output.isConnected) {
        await new Promise(resolve => setTimeout(resolve, 1200));
        if (!detail.open || !output.isConnected) break;
        const latest = await request("progress", {id: control.id});
        if (!latest.running) {
          showOutcome(output, latest);
          break;
        }
      }
    }
    if (result.command || result.recovery) button.disabled = false;
  } catch {
    button.disabled = false;
    output.className = "gap";
    output.textContent = input ? "Check the task ID and branch. Refresh if the link changed."
      : "Could not confirm this action. Check the WADE terminal and refresh before retrying.";
  } finally {
    group.disabled = false;
  }
}

function controls(options) {
  const buttons = el("fieldset", "actions");
  const feedback = div("");
  feedback.setAttribute("role","status");
  for (const control of options) {
    const input = control.kind === "link" ? el("input","task-id") : null;
    const launch = control.kind === "start";
    const button = action(launch ? "primary" : "secondary",
      () => runControl(control, input, feedback, button),
      icon(input ? "link" : control.kind === "status" ? "check" : "arrow"), control.label);
    if (input) {
      input.placeholder = "Task ID";
      input.required = true;
      input.setAttribute("aria-label", "Task ID");
      input.onkeydown = e => {if (e.key === "Enter") button.click();};
      buttons.append(input);
    }
    buttons.append(button);
  }
  return div("commands", buttons, feedback);
}

function taskControls(work, options) {
  const offer = options.find(c => c.kind === "status");
  const manual = options.find(c => c.kind === "move");
  if (!offer && !manual) return null;
  const buttons = el("fieldset","actions");
  const feedback = div("muted");
  feedback.setAttribute("role","status");
  const box = div("task-controls", el("strong","","Task status"),
    offer && muted(work.status_reason), buttons, feedback);
  async function choose(control, kind, status) {
    if (kind === "apply" && work.status_event === "merged" &&
        !window.confirm("Does this PR deliver the whole task? Confirm the move to " + work.suggestion + ".")) return;
    buttons.disabled = true;
    feedback.className = "muted";
    feedback.textContent = kind === "choices" ? "Reading available statuses…" : "Verifying task…";
    try {
      const response = await request("status", {id:control.id, action:kind, status});
      if (kind === "choices") {
        const list = el("select");
        list.setAttribute("aria-label","Move to status");
        for (const name of response.options) list.add(new Option(name, name));
        if (!list.length) {
          feedback.textContent = "No open statuses available.";
          return;
        }
        const current = work.task.key.provider === "github" ? work.task.board_status : work.task.status;
        const placeholder = new Option("Choose status","");
        placeholder.disabled = true;
        list.prepend(placeholder);
        list.value = response.options.find(item => item.toLowerCase() === current?.toLowerCase()) || "";
        const move = action("primary", () => choose(manual, "move", list.value), "Move");
        list.onchange = () => {move.disabled = !list.value || list.value.toLowerCase() === current?.toLowerCase();};
        list.onchange();
        buttons.replaceChildren(list, move,
          action("secondary", () => box.replaceWith(taskControls(work, options)), "Cancel"));
        feedback.textContent = "Choose an open status for this task.";
        return;
      }
      detail.close();
      await refresh();
      if (data) notice.textContent = response.message;
    } catch (error) {
      feedback.className = "gap";
      feedback.textContent = error.cause === "workflow" ? error.message :
        "Could not verify this status. Check the tracker and refresh before retrying.";
    } finally {
      buttons.disabled = false;
    }
  }
  if (offer) buttons.append(
    action("primary", () => choose(offer,"apply"), icon("check"), offer.label),
    action("secondary", () => choose(offer,"snooze"), "Snooze 1 day"),
    action("secondary", () => choose(offer,"dismiss"), "Dismiss"),
  );
  if (manual) buttons.append(action("text-button", () => choose(manual,"choices"), manual.label));
  return box;
}

function localDetails(row, options) {
  const location = row.location;
  const block = group(row.project + " · " + (location.branch || "detached"), muted(location.path));
  if (row.checkpoint) {
    const c = row.checkpoint;
    block.append(div("callout", el("strong","", "Parked · " + when(c.saved_at)),
      el("p","", c.next_action || "Resume this checkout"), c.last_check && muted("Last check · " + c.last_check)));
  }
  const live = options.find(c => c.kind === "terminal");
  if (live) block.append(div("actions",action("primary", () => attach(live, row),icon("terminal"),live.label)));
  const other = options.filter(c => c !== live);
  if (other.length) block.append(controls(other));
  if (row.delivery) {
    const d = row.delivery;
    const history = div("",muted("Reading review reports…"));
    block.append(div("between",el("strong","",d.recipe),tag(label(d.phase),"teal")),
      d.question_action ? el("p", "callout", d.question_action) : "",
      muted(d.destination_branch + " → " + d.base + " · " + short(d.head)),
      muted(d.passed == null ? "No local checks yet" : "Local checks " + (d.passed ? "passed" : "failed") + " · " + when(d.checked_at)),
      d.review_limit ? muted("PR review rounds · " + d.rounds + " of " + d.review_limit) : "",
      history);
    showReport(row.project,history,d.run_id);
  }
  if (row.snapshot?.changes.length) {
    const changes = row.snapshot;
    block.append(el("details","",el("summary","", countOf(changes.changes.length, "changed path")),
      ...changes.changes.map(change => el("code","", change.status + "  " + change.path)),
      changes.omitted_paths > 0 && muted(changes.omitted_paths + " more paths omitted")));
  }
  if (row.events.length) {
    block.append(el("details","",el("summary","",countOf(row.events.length, "activity record")),
      ...row.events.map(e => div("entry",
        el("strong","",clock(e.at) + " · " + e.source + " · " + label(e.kind)),
        muted([...e.paths, e.pr && "PR #" + e.pr, e.partial && "partial"].filter(Boolean).join(" · "))))));
  }
  return block;
}

function pullDetails(p) {
  const block = group("Pull request",div("between",link(p.key.repository + " #" + p.key.number,p.url),tag(p.state)),
    muted(p.branch + " → " + p.base + " · " + short(p.head)),
    div("meta",tag("CI " + (p.checks || "unknown"),failing(p) ? "red" : ""),
      tag(p.open_threads == null ? "Unknown threads" : countOf(p.open_threads, "open thread")),p.decision && tag(label(p.decision))));
  for (const signal of p.signals) {
    if (signal.head === p.head) block.append(muted(signal.name + " · " + signal.result + " · " + when(signal.at)));
  }
  return block;
}

function openWork(card) {
  $("#detail .eyebrow").textContent = "Work details";
  const {work, subject, action: choice} = card;
  const heading = el("h2","",subject);
  heading.id = "subject";
  const body = $("#content");
  body.replaceChildren(heading,workTags(work));
  if (choice) body.append(el("p","lead",choice.reason));
  if (work.task) {
    const t = work.task;
    body.append(div("refs",link(t.key.provider + " · " + t.key.task_id,t.url),span("",when(t.observed_at))));
    if (t.due) body.append(muted("Due " + t.due));
    if (t.blocked !== false) body.append(muted(t.blocked ? "Blocked" : "Prerequisites unknown"));
  }
  const status = taskControls(work, card.controls);
  if (status) body.append(status);
  const commands = card.controls.filter(c => c.row == null && !["status","move"].includes(c.kind));
  if (commands.length) {
    body.append(controls(commands), muted("Review and confirm in your WADE terminal."));
  }
  for (const note of card.feedback) body.append(el("p","gap",note));
  if (work.waiting_for.length) body.append(muted("Waiting for " + work.waiting_for.join(", ")));
  for (const pull of work.pulls) body.append(pullDetails(pull));
  work.local.forEach((row, i) => body.append(localDetails(row, card.controls.filter(c => c.row === i))));
  if (work.commits.length) body.append(group("Local commits",...work.commits.map(e =>
    muted(when(e.at) + " · " + e.source + " · " + short(e.location.head)))));
  for (const note of work.follow_ups) body.append(group("Follow-up · " + note.title,
    muted(note.evidence), el("code","",note.command)));
  detail.showModal();
  detail.scrollTop = 0;
}

const terminal = $("#terminal");
const screenPane = $("#screen");
$("#detach").onclick = () => terminal.close();
terminal.onclose = () => {
  screenPane.replaceChildren();
  try {sessionStorage.removeItem("wade-terminal");} catch {}
};

function findRun(project, run) {
  return data?.cards.find(card => card.work.local.some(
    row => row.project === project && row.delivery?.run_id === run));
}

async function checkpoint(control, run) {
  const {project} = control;
  terminal.close();
  // Give the controller a chance to save the exit before refreshing sources once.
  try {await request("action", {id: control.id});} catch { /* stale tab */ }
  await refresh();
  const card = findRun(project, run);
  if (card) openWork(card);
  else if (data) notice.textContent = "The saved work is no longer in this view.";
}

async function attach(control, row) {
  const {project, id: session} = control;
  const run = row.delivery.run_id;
  const waiting = el("p", "", "Checking the live terminal…");
  $("#terminal-title").textContent = project + "  /  " + row.location.branch;
  screenPane.replaceChildren(waiting);
  if (!terminal.open) terminal.showModal();
  const closed = () => {
    const note = div("session-note", el("h2", "", "Terminal disconnected"),
      el("p", "", "Check the saved work or try reconnecting to this writer."),
      div("actions",
        action("primary", () => checkpoint(control, run), "View checkpoint"),
        action("secondary", () => attach(control, row), "Reconnect")));
    screenPane.replaceChildren(note);
  };
  try {
    const result = await request("action", {id: control.id});
    if (!terminal.open || !waiting.isConnected) return;
    if (!result.terminal_url) return closed();
    const url = new URL(result.terminal_url);
    if (url.protocol !== "http:" || url.hostname !== "127.0.0.1" || url.origin === location.origin)
      return closed();
    // Only the launch fingerprint goes into the tab's reload state.
    try {sessionStorage.setItem("wade-terminal", JSON.stringify({project, run, session}));} catch {}
    const frame = el("iframe");
    frame.title = "Live writer terminal";
    frame.referrerPolicy = "no-referrer";
    frame.setAttribute("sandbox", "allow-scripts allow-same-origin");
    frame.src = url.href;
    const listener = event => {
      if (event.source === frame.contentWindow && event.origin === url.origin &&
          event.data === "crossby-terminal-closed") {
        window.removeEventListener("message", listener);
        closed();
      }
    };
    window.addEventListener("message", listener);
    terminal.addEventListener("close", () => window.removeEventListener("message", listener), {once: true});
    screenPane.replaceChildren(frame);
  } catch {
    if (terminal.open && waiting.isConnected) closed();
  }
}

async function boot() {
  await refresh();
  let saved;
  try {saved = JSON.parse(sessionStorage.getItem("wade-terminal"));} catch {}
  if (!saved?.session || !data) return;
  const card = findRun(saved.project, saved.run);
  const control = card?.controls.find(c => c.kind === "terminal" && c.id === saved.session);
  if (card) openWork(card);
  if (control) await attach(control, card.work.local[control.row]);
  else try {sessionStorage.removeItem("wade-terminal");} catch {}
}

boot();
