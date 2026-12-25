// The queue of work and what surrounds it today.
import {request} from "./api.js";
import {dayName, pastDays, update} from "./evidence.js";
import {
  $, action, clock, copyButton, countOf, div, el, group, icon, link, muted, span, subhead, tag, track, when,
} from "./dom.js";
import {describe, openJob, running, waits} from "./jobs.js";
import {failing, go, issues, opener, parked, projects, repos, state} from "./state.js";

let shown = "";
const unfolded = new Set(); // The folded lists someone opened. Back returns to a row among them.
const live = () => JSON.stringify(state.data.cards.map(running).map(job => job && [job.id, describe(job), job.steps]));
// An action started, asked something or ended since this page was drawn.
export const workMoved = () => live() !== shown;

export function resetToday() {
  $("#search").value = "";
  $("#repo").value = "";
}

const lists = [["you", "Waiting for you"], ["working", "WADE is working"], ["started", "In progress"],
  ["todo", "To do"], ["others", "Open PRs from others"], ["done", "Done today"]];
const folds = {quiet: "other checkout", earlier: "earlier PR"};

const only = work => work.pulls.length === 1 && work.pulls[0];
export const nameOf = ({work, subject}) => work.task?.title || only(work)?.title || subject;
const place = card => {
  const job = running(card);
  return job ? waits(job) ? "you" : "working" : card.group;
};

// Which task, PR and repository this is. The stages say how it is going.
export function workFacts({work, subject}, ...more) {
  const id = work.task && subject.slice(0, -work.task.title.length - 3);
  const [pull] = work.pulls;
  const meta = [id && span("repo", id), only(work) && span("repo", "PR #" + pull.key.number),
    span("repo", repos(work).join(", "))];
  if (only(work) && pull.opened_by && !pull.author) meta.push(span("", "by " + pull.opened_by));
  const status = work.task && (work.task.board_status || work.task.status);
  if (status && !["open", "closed", "last seen open"].includes(status)) meta.push(tag(status));
  if (work.uncertain) meta.push(tag("Verify link", "amber"));
  if (parked(work)) meta.push(tag("Parked", "amber"));
  if (work.pulls.length > 1) for (const p of work.pulls) {
    meta.push(tag("#" + p.key.number + " · " + p.state, p.state === "merged" ? "violet" : "blue"));
    if (failing(p)) meta.push(tag("CI failed", "red"));
    if (p.open_threads) meta.push(tag(countOf(p.open_threads, "open thread"), "amber"));
  }
  return span("meta", ...meta, ...more);
}

// One sentence. A delivery in progress says its own stage.
function reasonFor(card, job) {
  const {work, action: choice} = card;
  if (job) return job.label + " · " + describe(job).text;
  const merged = work.pulls.filter(p => p.state === "merged").map(p => "Merged into " + p.base);
  if (choice && !(choice.kind === "task" && card.headline)) return (choice.actionable || choice.kind === "waiting" ? "" : "Blocked · ") + choice.reason;
  if (card.headline && !merged.length) return card.headline;
  if (work.commits.length) merged.push(countOf(work.commits.length, "commit"));
  if (!merged.length && work.local.length) merged.push(work.local.length === 1 ? work.local[0].location.path : work.local.length + " checkouts");
  return merged.join(" · ") || "View details";
}

// The next step, when one click can take it. Everything else is on the work's own page.
function nextStep(card, tone, note) {
  const {work, action: choice} = card;
  const job = running(card);
  if (job) return action(tone, () => openJob(job.id), waits(job) ? "Answer" : "Watch");
  const pull = only(work);
  const page = text => action(tone, () => go("work/" + card.key), text);
  const outside = (text, path) => {
    const node = link(text, pull.url + path);
    node.classList.add(tone);
    return node;
  };
  if (choice?.kind === "merge") {
    const control = card.controls.find(c => c.kind === "merge");
    if (!control) return outside("Open on GitHub", "");
    const button = action(tone, async () => {
      button.disabled = true;
      try {
        const result = await request("action", {id: control.id});
        if (result.job) openJob(result.job);
        else if (result.command) go("work/" + card.key);
        else note.textContent = result.message;
      } catch {
        note.textContent = "Could not confirm this action. Refresh before retrying.";
      } finally {
        button.disabled = false;
      }
    }, "Merge");
    return button;
  }
  if (choice?.kind === "checks" && pull) return outside("See what failed", "/checks");
  if (choice?.kind === "review" && pull) return outside("Review", "/files");
  if (choice?.kind === "feedback") return work.local.some(row => row.delivery) || !pull ? page("Read feedback") : outside("Read feedback", "");
  if (choice?.kind === "continue") return page("Continue");
  return null;
}

function workRow(card) {
  const job = running(card);
  const steps = job?.steps.length ? job.steps : card.steps;
  const mode = job ? "live" : card.work.pulls.some(failing) ? "fail" : parked(card.work) ? "pause" : card.work.pulls.length ? "pr" : card.work.task ? "task" : "branch";
  const note = el("p", "gap");
  note.setAttribute("role", "status");
  const act = nextStep(card, "secondary", note);
  return div("row", opener("work", "work/" + card.key, !steps.length && span("badge " + mode, icon(job ? "refresh" : mode)),
    span("summary", span("work-title", nameOf(card)), workFacts(card),
      span("reason", steps.length > 0 && track(steps), span("", reasonFor(card, job)))), !act && icon("right")), act, note);
}

function hero(card) {
  const note = el("p", "gap");
  note.setAttribute("role", "status");
  const start = card.controls.some(c => c.kind === "start") && action("primary", () => go("work/" + card.key), "Start");
  const act = nextStep(card, "primary", note) || start;
  return div("hero", $("#landscape").content.cloneNode(true), opener("work next", "work/" + card.key,
    span("summary", span("eyebrow", icon("arrow"), "Up next"), span("work-title", nameOf(card)),
      span("reason", reasonFor(card)), card.steps.length > 0 && track(card.steps), workFacts(card))),
  act && div("actions", act), note);
}

// Loose edits can wait. A task, a PR or saved work says what the next step is about.
const leads = card => !running(card) && card.action?.actionable && (card.group === "you" || Boolean(card.work.task));

function queue() {
  const search = $("#search").value.trim().toLowerCase();
  const repo = $("#repo").value;
  const found = state.data.cards.filter(({work, subject}) =>
    (!repo || repos(work).includes(repo)) &&
    (!search || [subject, ...repos(work), work.task?.key.task_id,
      ...work.local.flatMap(r => [r.location.branch, r.location.path]),
      ...work.pulls.flatMap(p => [p.title, p.branch, "#" + p.key.number])]
      .some(v => v && v.toLowerCase().includes(search))));
  const section = el("section", "queue");
  const list = (name, cards) => section.append(el("h2", "group", name, span("", cards.length)),
    div("panel list", ...cards.map(workRow)));
  if (search) {
    if (found.length) list("Results", found);
    else section.append(div("panel panel-body", el("h2", "", "No matching work"),
      muted("Try other words, or look for a task under Tasks.")));
    return section;
  }
  const next = found.find(card => leads(card) && card.group === "you") || found.find(leads);
  if (next) section.append(hero(next));
  const placed = {};
  for (const card of found) if (card !== next) (placed[place(card)] ??= []).push(card);
  for (const [key, name] of lists) if (placed[key]) list(name, placed[key]);
  if (!section.childElementCount && state.data.saved) section.append(muted("Reading your work…"));
  else if (!section.childElementCount) section.append(div("panel panel-body", el("h2", "", "Nothing waits for you"),
    muted("Start a task, or check that WADE can read your repositories."),
    div("actions", action("primary", () => go("tasks"), icon("tasks"), "Choose a task"))));
  for (const [key, noun] of Object.entries(folds)) {
    if (!placed[key]) continue;
    const fold = el("details", "quiet", el("summary", "", countOf(placed[key].length, noun)),
      div("panel list", ...placed[key].map(workRow)));
    fold.open = unfolded.has(key);
    fold.ontoggle = () => fold.open ? unfolded.add(key) : unfolded.delete(key);
    section.append(fold);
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
    state.data.saved ? "Checking GitHub and your tasks…" : gaps ? gaps + (gaps === 1 ? " source needs attention" : " sources need attention") : "All sources current",
    icon("right")));
  return div("layout", queue(), rail);
}

// Early in the day the last working day is what a standup needs.
function digest() {
  const today = state.data.standup.observed;
  const panel = el("section", "panel panel-body");
  const draw = (days, note) => {
    const last = !today.length && days.at(-1);
    const lines = last ? last.observed : today;
    const text = update(days, today);
    const total = days.reduce((sum, day) => sum + day.observed.length, today.length);
    panel.replaceChildren(div("between", subhead("standup", "Standup"), text ? copyButton(text, "Copy") : ""),
      last ? muted(dayName(last.day)) : "",
      lines.length ? el("ul", "digest", ...lines.slice(0, 3).map(line => el("li", "", line.text)))
        : muted(note || "No changes to report yet."),
      action("text-button", () => go("standup"),
        total > 3 ? "View all " + total + " with their sources" : "View standup", icon("arrow")));
  };
  draw([], "Reading the last working day…");
  pastDays().then(days => draw(days), () => draw([]));
  return panel;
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
  } else if (state.data.saved) panel.append(muted("Checking your calendar…"));
  else {
    panel.append(muted(calendar.gap || "Calendar unavailable."));
    if (linked) {
      panel.append(action("text-button", () => go("calendar"),
        calendar.state === "offline" ? "Calendar settings" : "Check the connection"));
    }
  }
  if (quota) panel.append(modelQuota(quota));
  return panel;
}

export function modelQuota(quota) {
  const rows = group(quota.target, muted("Quota · " + quota.state + " · " + when(quota.observed_at)));
  for (const window of quota.windows) {
    const remaining = window.unlimited ? "Unlimited" : window.remaining_percent != null
      ? window.remaining_percent.toFixed(1) + "% left" : window.remaining_requests + " requests left";
    rows.append(div("slot", window.name, span("", remaining)));
    if (window.resets_at) rows.append(muted("Resets " + when(window.resets_at)));
  }
  for (const reading of quota.readings) rows.append(muted(
    reading.name + " · " + reading.used_percent.toFixed(1) + "% used on the account. Model capacity unknown."));
  return rows;
}
