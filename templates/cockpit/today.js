// The queue of work and what surrounds it today.
import {
  $, action, clock, countOf, div, el, group, icon, muted, span, subhead, tag, when,
} from "./dom.js";
import {changed, failing, go, issues, parked, projects, repos, state} from "./state.js";

let filter = "Current";

export function resetToday() {
  filter = "Current";
  $("#search").value = "";
  $("#repo").value = "";
}

export function workTags(work) {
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
  return action(next ? "work next" : "work", () => go("work/" + card.key),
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
  const matches = state.data.cards.filter(({work, subject}) =>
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
    const tab = action("chip", () => {filter = name; $("#view").replaceChildren(today()); $(".chip[aria-pressed=true]").focus();}, label, span("", count));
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

export function today() {
  if (!projects().length) return div("panel panel-body", subhead("branch","Connect your first repository"),
    muted("Open WADE in a checkout to choose a tracker, models and recipes. Register it to see your work here."),
    action("primary", () => go("settings"), icon("settings"), "Set up a project"),
    el("code", "", "wade repo add ."));
  const rail = el("aside", "rail", digest(), capacity());
  const gaps = issues().length;
  rail.append(action("panel health", () => go("sources"), icon("sources"),
    gaps ? gaps + (gaps === 1 ? " source needs attention" : " sources need attention") : "All sources current",
    icon("right")));
  return div("layout", queue(), rail);
}

function digest() {
  const lines = state.data.standup.observed;
  return el("section", "panel panel-body", subhead("standup","Standup"),
    lines.length ? el("ul", "digest", ...lines.slice(0, 3).map(line => el("li", "", line.text)))
      : muted("No changes to report yet."),
    action("text-button", () => go("standup"), "View standup", icon("arrow")));
}

export function capacity() {
  const {availability: calendar, quota} = state.data;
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
