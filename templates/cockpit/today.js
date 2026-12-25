// The queue of work and what surrounds it today.
import {
  $, action, clock, countOf, div, el, group, icon, muted, span, subhead, tag, when,
} from "./dom.js";
import {describe, running, runningTag} from "./jobs.js";
import {changed, failing, go, isOpen, issues, opener, parked, projects, repos, state} from "./state.js";

let filter = "Current";
let shown = "";
let others = false; // Whether the other checkouts are unfolded. Back returns to a row among them.
const live = () => JSON.stringify(state.data.cards.map(running).map(job => job && [job.id, describe(job)]));
// An action started, asked something or ended since this page was drawn.
export const workMoved = () => live() !== shown;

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
  const job = running(card);
  const mode = job ? "live" : work.pulls.some(failing) ? "fail" : parked(work) ? "pause" : work.pulls.length ? "pr" : work.task ? "task" : "branch";
  let reason = job ? (job.question ? "WADE needs your answer · " : "WADE is working on it · ") + job.label : choice?.reason;
  if (!reason) {
    const facts = work.pulls.filter(p => p.state === "merged").map(p => "Merged into " + p.base);
    if (work.commits.length) facts.push(countOf(work.commits.length, "commit"));
    if (theirs(card)) facts.push("Opened by " + (work.pulls[0].opened_by || "someone else"));
    if (!facts.length && work.local.length) facts.push(work.local.length === 1 ? work.local[0].location.path : work.local.length + " checkouts");
    reason = facts.join(" · ") || "View evidence";
  }
  return opener(next ? "work next" : "work", "work/" + card.key,
    next ? $("#landscape").content.cloneNode(true) : span("badge " + mode, icon(job ? "refresh" : mode)),
    span("summary",
      next && span("eyebrow", icon("arrow"), "Up next"),
      span("work-title", subject),
      span("reason", !job && choice && !choice.actionable && "Blocked · ", reason),
      span("meta", runningTag(job), ...workTags(work).childNodes)
    ), !next && icon("right")
  );
}

// Someone else's open PR that asks nothing of the developer.
function theirs(card) {
  const w = card.work;
  return !card.action && !w.task && !w.local.length && !w.commits.length && w.pulls.length > 0 &&
    w.pulls.every(p => isOpen(p) && !p.author && !p.requested);
}

// Loose edits can wait. A task, a PR or saved work says what the next step is about.
const leads = ({action: choice, work}) => choice?.actionable &&
  Boolean(work.task || work.pulls.length || work.local.some(row => row.checkpoint || row.delivery));

// A clean checkout that nothing happened in. It can wait below the queue.
function idle(card) {
  const w = card.work;
  return !running(card) && !card.action && !w.task && !w.pulls.length && !w.commits.length &&
    !changed(w) && w.local.length > 0 && w.local.every(row => !row.checkpoint && !row.delivery && !row.events.length);
}

function queue() {
  const search = $("#search").value.trim().toLowerCase();
  const repo = $("#repo").value;
  const matches = state.data.cards.filter(({work, subject}) =>
    (!repo || repos(work).includes(repo)) &&
    (!search || [subject, ...repos(work), work.task?.key.task_id,
      ...work.local.flatMap(r => [r.location.branch, r.location.path]),
      ...work.pulls.flatMap(p => [p.title, p.branch, "#" + p.key.number])]
      .some(v => v && v.toLowerCase().includes(search))));
  const filters = {
    "Current": c => search || !c.ended_earlier,
    "Changes": c => changed(c.work), "Parked": c => parked(c.work), "PRs": c => c.work.pulls.length,
  };
  const filtered = matches.filter(filters[filter]);
  const tabs = div("tabs", ...Object.entries(filters).map(([name, include]) => {
    const count = matches.filter(card => include(card) && (search || !idle(card))).length;
    const label = search && name === "Current" ? "All results" : name;
    const tab = action("chip", () => {filter = name; $("#view").replaceChildren(today()); $(".chip[aria-pressed=true]").focus();}, label, span("", count));
    tab.setAttribute("aria-pressed", filter === name);
    tab.dataset.spot = name;
    return tab;
  }));
  const section = el("section", "queue", tabs);
  // Suggest something that is not already running.
  const busy = filtered.filter(running);
  const rest = filtered.filter(card => !running(card));
  const first = rest.findIndex(leads);
  const next = first >= 0 && rest.splice(first, 1)[0];
  if (next) section.append(workButton(next, true));
  const active = [], quiet = [];
  for (const card of [...busy, ...rest]) (!search && idle(card) ? quiet : active).push(workButton(card, false));
  if (active.length) section.append(div("panel list", ...active));
  if (!next && !active.length) section.append(div("panel panel-body",
    el("h2", "", quiet.length ? "No work needs attention" : "No matching work"),
    muted(quiet.length ? "Check your sources for gaps." : "Try a different filter or check your sources.")));
  if (quiet.length) {
    const list = el("details", "quiet",
      el("summary", "", countOf(quiet.length, "other checkout")), div("panel list", ...quiet));
    list.open = others;
    list.ontoggle = () => { others = list.open; };
    section.append(list);
  }
  return section;
}

export function today() {
  shown = live();
  if (!projects().length) {
    const setup = div("panel panel-body", subhead("branch","Connect your first repository"),
      muted("Open WADE in a checkout to choose a tracker, models and recipes. Register it to see your work here."),
      div("actions", action("primary", () => go("settings"), icon("settings"), "Set up a project")),
      el("code", "", "wade repo add ."));
    // A saved calendar can outlive the last repository. Its settings stay within reach.
    return state.data.availability.state === "disconnected" ? setup
      : div("layout", setup, el("aside", "rail", capacity()));
  }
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

// The calendar's own page leaves out the way to get there.
export function capacity(linked = true) {
  const {availability: calendar, quota} = state.data;
  const panel = el("section", "panel panel-body", subhead("time","Availability"));
  if (calendar.state === "current") {
    panel.append(muted("Free today · " + calendar.source + " · " + clock(calendar.observed_at)));
    for (const slot of calendar.blocks) panel.append(div("slot", clock(slot.start), " – ", clock(slot.end),
      span("", Math.floor((Date.parse(slot.end)-Date.parse(slot.start))/60000) + " min")));
    if (!calendar.blocks.length) panel.append(muted("No free time left in working hours."));
    if (linked) panel.append(action("text-button", () => go("calendar"), "Calendar settings"));
  } else if (calendar.state === "disconnected") {
    panel.append(muted("Connect your calendar to see the free time between meetings."),
      div("actions", action("secondary", () => go("calendar"), icon("link"), "Connect calendar")));
  } else {
    panel.append(muted(calendar.gap || "Calendar unavailable."));
    if (linked) {
      panel.append(action("text-button", () => go("calendar"),
        calendar.state === "offline" ? "Calendar settings" : "Check the connection"));
    }
  }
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
