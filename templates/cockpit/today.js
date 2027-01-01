// The queue of work and what surrounds it today.
import {modelEffort, toolNames} from "./ai.js";
import {setupChat} from "./setup-chat.js";
import {begin} from "./launch.js";
import {request} from "./api.js";
import {openFailure} from "./checks.js";
import {briefing} from "./brief.js";
import {dayName, readStandup, update} from "./evidence.js";
import {
  $, action, clock, copyButton, countOf, div, el, field, group, icon, link, muted, select, span, status, subhead, tag, track, when,
} from "./dom.js";
import {away, describe, jobButton, openJob, running, sessions} from "./jobs.js";
import {dots, turnOf, waitsOutside} from "./scope.js";
import {
  inView, scoped, seenBy, viewMark, apart, cards, covers, everything, failing, go, holders, issues, nearby, opener, parked, places, repoMark, repos, repositories, state, viewName,
} from "./state.js";

let shown = "";
const unfolded = new Set(); // The folded lists someone opened. Back returns to a row among them.
const live = () => JSON.stringify(state.data.cards.map(card => running(card)).map(job => job && [job.id, describe(job), job.tool, job.steps]));
// An action started, asked something or ended since this page was drawn.
export const workMoved = () => live() !== shown;

const lists = [["you", "Waiting for you"], ["working", "WADE is working"], ["started", "In progress"],
  ["todo", "To do"], ["others", "Open PRs from others"], ["done", "Done today"]];
const folds = {quiet: "other checkout", earlier: "earlier PR"};

const only = work => work.pulls.length === 1 && work.pulls[0];
export const nameOf = ({work, subject}) => work.task?.title || only(work)?.title || subject;

// Which task, PR and repository this is. The stages say how it is going.
export function workFacts(card, ...more) {
  const {work, subject} = card;
  const id = work.task && subject.slice(0, -work.task.title.length - 3);
  const pull = only(work);
  const meta = [id && span("repo", id), pull && span("repo", "PR #" + pull.key.number),
    span("repo", (covers(places(work)) ? nearby(work) : repos(work)).join(", "))];
  meta.push(...sessions(work.local, running(card)));
  if (pull && pull.opened_by && !pull.author) meta.push(span("", "by " + pull.opened_by));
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
  if (job) return away(job) ? "WADE works on it outside " + viewName() : job.label + " · " + describe(job).text;
  if (apart(work)) return "In progress outside " + viewName();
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
  if (job) return jobButton(job, tone, "Watch");
  // A part of the work speaks for the view, so the button has to be about that part's PR.
  const same = ({key}) => key.number === choice.pr.number && key.repository === choice.pr.repository;
  const pull = choice?.pr ? work.pulls.find(same) : only(work);
  const page = text => action(tone, () => go("work/" + card.key), text);
  const outside = (text, path) => {
    const node = link(text, pull.url + path);
    node.classList.add(tone);
    return node;
  };
  if (choice?.kind === "merge") {
    const control = card.controls.find(c => {
      const selected = work.local[c.row]?.delivery?.pr;
      return c.kind === "merge" && c.project === choice.project
        && selected && choice.pr && same({key: selected});
    });
    if (!control) return pull ? outside("Open on GitHub", "") : page("Open work");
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
  if (choice?.kind === "checks" && pull) return action(tone, () => openFailure(card.key, pull), "See what failed");
  if (choice?.kind === "review" && pull) {
    const github = outside("Review", "/files");
    const project = choice.project || seenBy(work, pull);
    if (!pull.requested || state.data.saved || state.data.offline || !state.data.review_previews?.includes(project)
        || !covers([project]) || pull.state !== "ready") return github;
    const preview = reviewButton("Preview in Magoo", project, note,
      {card: card.key, head: pull.head, number: pull.key.number});
    return div("actions", github, preview);
  }
  if (choice?.kind === "feedback") return work.local.some(row => row.delivery) || !pull ? page("Read feedback") : outside("Read feedback", "");
  if (choice?.kind === "continue") return page("Continue");
  return null;
}

// Keep the result through job redraws, never across a new reading or a changed scope.
const reviewNotes = new WeakMap();
function reviewButton(text, project, note, selection = {}) {
  const mark = repoMark(project);
  const view = viewMark();
  const data = state.data;
  const fresh = () => note.isConnected && state.data === data && viewMark() === view;
  if (!reviewNotes.has(data)) reviewNotes.set(data, new Map());
  const notes = reviewNotes.get(data);
  const key = JSON.stringify([view, project, selection]);
  function show(result) {
    note.textContent = result.message;
    if (result.command) note.append(" Run in " + project + " ", el("code", "", result.command), " ",
      copyButton(result.command, "Copy Magoo command"));
  }
  if (notes.has(key)) show(notes.get(key));
  const button = action("secondary", async () => {
    if (!fresh()) return;
    button.disabled = true;
    notes.delete(key);
    note.textContent = "Checking…";
    try {
      const result = await request("reviews", {project, mark, group: scoped().group, ...selection});
      if (!fresh()) return;
      notes.set(key, result);
      show(result);
    } catch (err) {
      if (fresh()) note.textContent = err.cause === "workflow" ? err.message : "Review unavailable. Refresh and try again.";
    } finally {
      button.disabled = false;
    }
  }, text);
  return button;
}

function localReviews() {
  const projects = inView().map(source => source.project).filter(name => state.data.local_reviews?.includes(name));
  if (!projects.length) return null;
  const rows = projects.map(project => {
    const note = el("p", "muted");
    note.setAttribute("role", "status");
    return div("stack", reviewButton("Check " + project, project, note), note);
  });
  const fold = el("details", "panel panel-body", el("summary", "", "Local reviews"),
    muted("Look for unposted Magoo drafts and Comitia turns waiting for your answer."), ...rows);
  const key = "reviews/" + viewMark();
  fold.open = unfolded.has(key);
  fold.ontoggle = () => fold.open ? unfolded.add(key) : unfolded.delete(key);
  return fold;
}

function workRow(card) {
  const job = running(card);
  const steps = job?.steps.length && !away(job) ? job.steps : card.steps;
  const mode = job ? "live" : card.work.pulls.some(failing) ? "fail" : parked(card.work) ? "pause" : card.work.pulls.length ? "pr" : card.work.task ? "task" : "branch";
  const note = el("p", "gap");
  note.setAttribute("role", "status");
  const act = nextStep(card, "secondary", note);
  return div("row", opener("work", "work/" + card.key, !steps.length && span("badge " + mode, icon(job ? "refresh" : mode)),
    span("summary", span("work-title", nameOf(card)), workFacts(card),
      span("reason", steps.length > 0 && track(steps), span("", reasonFor(card, job)))), !act && icon("right")), act, note);
}

function reviewGroup(card) {
  if (card.action?.kind !== "review" || running(card)) return "";
  const pull = only(card.work);
  return pull?.requested ? "For me" : pull?.team_requested ? "My teams" : pull?.follow_up ? "Follow-ups" : "";
}

function hero(card) {
  const note = el("p", "gap");
  note.setAttribute("role", "status");
  const start = card.controls.some(c => c.kind === "start") && action("primary", () => go("work/" + card.key), "Start");
  const act = nextStep(card, "primary", note) || start;
  return div("hero", $("#landscape").content.cloneNode(true), opener("work next", "work/" + card.key,
    span("summary", span("eyebrow", icon("arrow"), "Up next", reviewGroup(card) && tag(reviewGroup(card))), span("work-title", nameOf(card)),
      span("reason", reasonFor(card)), card.steps.length > 0 && track(card.steps), workFacts(card))),
  act && (act.classList.contains("actions") ? act : div("actions", act)), note);
}

// Loose edits can wait. A task, a PR or saved work says what the next step is about.
const leads = card => !running(card) && card.action?.actionable && (card.group === "you" || Boolean(card.work.task));

function queue() {
  // A part of shared work can be more or less urgent than the whole that WADE ranked.
  const found = cards().sort((a, b) => a.rank - b.rank);
  const more = waitingElsewhere();
  const section = el("section", "queue");
  const list = (name, rows) => section.append(el("h2", "group", name, span("", rows.length)),
    div("panel list", ...rows.map(workRow)));
  const next = found.find(card => leads(card) && card.group === "you") || found.find(leads);
  if (next) section.append(hero(next));
  const placed = {};
  for (const card of found) if (card !== next) (placed[reviewGroup(card) || turnOf(card)] ??= []).push(card);
  for (const [key, name] of lists) {
    if (placed[key]) list(name, placed[key]);
    if (key === "you") {
      for (const group of ["For me", "My teams", "Follow-ups"]) if (placed[group]) list(group, placed[group]);
      if (more) section.append(more);
    }
  }
  const empty = !next && !Object.keys(placed).length;
  if (empty && state.data.saved) section.append(muted("Reading your work…"));
  else if (empty) section.append(div("panel panel-body", el("h2", "", everything() ? "Nothing waits for you" : "Nothing waits for you in " + viewName()),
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

// A filter must never hide that something waits. Each piece of work counts once.
export function waitingElsewhere() {
  shown = live();
  const hidden = state.data.cards.filter(waitsOutside);
  if (!hidden.length) return null;
  const colors = div("dots");
  for (const dot of hidden.flatMap(({work}) => holders(work).filter(name => !covers([name])).flatMap(name => [...dots(name).querySelectorAll("i")]))) {
    if (![...colors.children].some(other => other.className === dot.className)) colors.append(dot);
  }
  return div("outside", colors, span("", countOf(hidden.length, "more item") + " for you outside this view"),
    action("text-button", () => state.showAll(), "Show all", icon("arrow")));
}

const skipped = new Set();
let guide = {};
function suggestSetup(container, replace) {
  if (state.data.offline) return;
  request("settings", {action: "setup_hint"}).then(({project, mark, name, revision, choices, preferred, terminal}) => {
    if (!container.isConnected || !project) return;
    const key = "wade-setup-" + JSON.stringify([project, mark, revision]);
    if (skipped.has(key)) return;
    try { if (sessionStorage.getItem(key)) return; } catch { /* Private storage unavailable. */ }
    if (project === "." ? !everything() : !covers([project]) || mark !== repoMark(project)) return;
    const native = tool => ["claude","codex"].includes(tool);
    if (guide.revision !== revision) guide = {revision, ...(Object.hasOwn(choices,preferred?.tool) ? preferred :
      {tool:Object.keys(choices).find(native) || Object.keys(choices)[0]})};
    const manual = action("secondary", () => go("settings"), icon("settings"), "Set up a repository");
    const panel = el("section", "panel panel-body plan-form", subhead("wade", "Set up " + name + " with WADE"),
      muted("This repository has no .wade.yml yet. The WADE skill can suggest settings and walk you through the choices."));
    const later = action("text-button", () => {
      skipped.add(key);
      try { sessionStorage.setItem(key, "later"); } catch { /* Keep it until reload. */ }
      if (replace) panel.replaceWith(container);
      else panel.remove();
    }, "Maybe later");
    if (!Object.hasOwn(choices, guide.tool)) guide = {revision, tool: Object.keys(choices)[0]};
    if (guide.tool) {
      const output = status();
      const model = div("");
      const start = action("primary",() => setupChat({project,mark,revision,name},choice()),icon("wade"),"Start setup chat");
      const shell = action("secondary", () => begin("settings", {action:"guide", project, mark, revision,
        choice:choice()}, form, output), icon("terminal"), "Use terminal");
      const note = muted("");
      const choice = () => ({tool:guide.tool,model:guide.model || null,effort:guide.effort || null});
      const pickModel = () => {
        const [picker] = modelEffort(choices[guide.tool], guide, change => Object.assign(guide, change), {model:"Setup model"});
        model.replaceChildren(field("Model", picker));
        start.hidden = !native(guide.tool);
        shell.hidden = !terminal;
        note.textContent = native(guide.tool)
          ? "Chat sends messages and a short setup summary to the selected tool. Review each file before saving."
          : "Chat supports Claude and Codex. Terminal sessions use the tool’s usual permissions in this checkout.";
      };
      const tool = select(Object.entries(toolNames(choices)), guide.tool, tool => {
        guide = {revision, tool};
        pickModel();
      });
      pickModel();
      const form = el("fieldset", "plan-fields", div("task-filters", field("AI tool", tool), model),
        note, div("actions", start, shell, manual, later), output);
      panel.append(form);
    } else {
      panel.append(muted("Install an interactive AI tool to use guided setup, or configure it yourself in Settings."),
        div("actions", manual, later));
    }
    if (replace) container.replaceWith(panel);
    else container.append(panel);
  }).catch(() => {}); // Keep the ordinary setup link if the checkout cannot be verified.
}

export function today() {
  shown = live();
  if (!repositories().length) {
    const setup = div("panel panel-body", subhead("branch","Connect your first repository"),
      muted("Open WADE in a checkout to choose a tracker, models and recipes. Register it to see your work here."),
      div("actions", action("primary", () => go("settings"), icon("settings"), "Set up a repository")),
      el("code", "", "wade repo add ."));
    suggestSetup(setup, true);
    // A saved calendar can outlive the last repository. Its settings stay within reach.
    return state.data.availability.state === "disconnected" ? setup
      : div("layout", setup, el("aside", "rail", capacity()));
  }
  const {summary, tips} = briefing();
  const rail = el("aside", "rail", tips, digest(), localReviews(), capacity());
  const gaps = issues().length;
  rail.append(action("panel health", () => go("sources"), icon("sources"),
    state.data.saved ? "Checking GitHub and your tasks…" : gaps ? gaps + (gaps === 1 ? " source needs attention" : " sources need attention") : "All sources current",
    icon("right")));
  const work = queue();
  work.prepend(summary);
  suggestSetup(work, false);
  return div("layout", work, rail);
}

// Early in the day the last working day is what a standup needs.
function digest() {
  const panel = el("section", "panel panel-body");
  readStandup((days, today, note) => {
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
  });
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
