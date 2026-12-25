// One task, pull request or checkout: where it stands and what comes next.
import {request} from "./api.js";
import {
  $, action, check, ciLabel, clock, copyButton, countOf, div, el, icon, label, link, muted, sentence, short, span,
  stepList, subhead, tag, when,
} from "./dom.js";
import {describe, jobsFor, openJob} from "./jobs.js";
import {adoption, launcher, taskPicker} from "./launch.js";
import {failing, go, state} from "./state.js";
import {embed} from "./terminal.js";
import {workTags} from "./today.js";
import {showReport} from "./usage.js";

const RECHECK = 45_000;
// Redrawn with each reading of the jobs, and dropped with the page they belong to.
let updates = [];
let observed = () => {};
const refreshed = new Set();
export const jobsChanged = () => { for (const update of updates) update(); };
export function leaveWork() {
  updates = [];
  observed = () => {};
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
  } else {
    node.append(action("text-button", () => state.refresh(), "Refresh view", icon("refresh")));
  }
}

// `collect` returns what the developer entered, or nothing while it is incomplete.
async function runControl(control, collect, output, button) {
  const extra = collect ? collect() : {};
  if (!extra) return;
  const payload = {id: control.id, ...extra};
  const group = button.parentElement;
  group.disabled = true;
  button.disabled = true;
  output.className = "muted";
  output.textContent = "Checking the current work…";
  try {
    const result = await request("action", payload);
    if (result.job) {
      openJob(result.job);
      return result.job;
    }
    if (result.refused) {
      output.className = "gap";
      output.textContent = result.message;
      button.disabled = false;
      return;
    }
    showOutcome(output, result);
    if (result.command || result.recovery) button.disabled = false;
  } catch {
    button.disabled = false;
    output.className = "gap";
    output.textContent = payload.task_id ? "Check the task ID and branch. Refresh if the link changed."
      : "Could not confirm this action. Refresh before retrying.";
  } finally {
    group.disabled = false;
  }
}

// Planning has choices of its own, so it opens a page instead of an action.
function plan(control) {
  const card = state.data.cards.find(item => item.controls.includes(control));
  go("new-plan/" + card.key + "/" + control.project);
}

// Some actions need one more detail beside the button.
const entries = {link: ["task_id", "Task ID"], ask: ["recipient", "GitHub username"]};

function controls(options, lead) {
  const buttons = el("fieldset", "actions");
  const feedback = div("");
  feedback.setAttribute("role","status");
  for (const control of options) {
    const [name, hint] = entries[control.kind] || [];
    let entry = null;
    if (control.kind === "link") {
      entry = taskPicker(control.project, "", () => {},
        {purpose: "link", name: hint, blank: "Choose a task", hint});
    } else if (name) {
      entry = el("input", "task-id");
      entry.placeholder = hint;
      entry.setAttribute("aria-label", hint);
    }
    // The picker swaps its control, so look it up when the button is used.
    const collect = entry && (() => {
      const input = entry.matches("input") ? entry : entry.querySelector("input, select");
      input.required = true;
      return input.reportValidity() && {[name]: input.value.trim()};
    });
    const button = action(control === lead ? "primary" : "secondary",
      () => control.kind === "plan" ? plan(control)
        : runControl(control, collect, feedback, button),
      icon(control.kind === "link" ? "link" : control.kind === "plan" ? "plans" : "arrow"), control.label);
    if (entry) {
      entry.onkeydown = e => {if (e.key === "Enter") button.click();};
      buttons.append(entry);
    }
    buttons.append(button);
  }
  return div("commands", buttons, feedback);
}

// The action running for this work, or how the last one ended.
function jobBox(card) {
  const box = div("");
  let drawn;
  updates.push(() => {
    const [job] = jobsFor(card);
    const {text, tone} = job ? describe(job) : {};
    const next = job && JSON.stringify([job.id, text, job.message, job.steps]);
    if (next === drawn) return;
    drawn = next;
    box.replaceChildren();
    if (!job) return;
    const open = job.live && action("primary", () => openJob(job.id), icon("arrow"), job.question ? "Answer" : "Open");
    box.append(el("section", "panel panel-body" + (job.question ? " asking" : ""),
      div("between", el("h2", "", job.label), tag(text, tone)),
      job.message && el("p", "prose muted", job.message),
      job.live && job.steps.length > 0 && stepList(job.steps),
      open ? div("actions", open) : muted(when(job.updated))));
  });
  return box;
}

// Keep a half-made choice when the page is drawn again. What was typed belongs to the PR.
// The chosen findings belong to one delivery, and the next one starts a new list.
const drafts = new Map();
function draft(card, row) {
  const id = row.project + " " + row.delivery.pr?.number;
  const run = row.delivery.run_id;
  const kept = drafts.get(id) || {text: "", sent: null};
  drafts.set(id, kept);
  if (kept.run !== run) {
    Object.assign(kept, {run, read: false, ask: false, seen: new Set(), added: new Set(), skip: new Set(),
      open: new Set(), keep: new Set()});
  }
  // Once a run starts it holds the text. A declined request leaves it here.
  if (kept.sent && jobsFor(card).find(job => job.id === kept.sent)?.run_id) Object.assign(kept, {text: "", sent: null});
  return kept;
}

const toggle = (set, id, on) => on ? set.add(id) : set.delete(id);

// The first reading selects what fits in one run. Anything that arrives later waits to be chosen.
function arrive(found, kept) {
  const first = !kept.read;
  kept.read = true;
  found.items.forEach((item, i) => {
    const mark = item.id + " " + item.revision;
    // Permission to resolve needs its own choice, even in a conversation read before.
    if (item.can_resolve && !item.resolved && !kept.open.has(item.id)) {
      kept.open.add(item.id);
      if (!first) kept.keep.add(item.id);
    }
    if (kept.seen.has(mark)) return;
    kept.seen.add(mark);
    if (first && i < found.most) return;
    kept.skip.add(item.id);
    if (first) return;
    kept.keep.add(item.id);
    kept.added.add(item.id);
  });
}

function finding(item, kept) {
  const [first, ...rest] = item.text.trim().split("\n");
  const where = [item.source === "report" ? "WADE review" : "GitHub", ...item.paths].join(" · ");
  const text = rest.join("\n").trim();
  return el("li", "finding",
    check(!kept.skip.has(item.id), on => toggle(kept.skip, item.id, !on), first),
    span("meta", muted(where), kept.added.has(item.id) && tag("New since you chose", "amber"), item.outdated && tag("Outdated"), item.resolved && tag("Resolved, look again", "amber"),
      item.url && link("Open thread", item.url)),
    text && el("details", "", el("summary", "", "Full text"), el("pre", "note", text)),
    item.can_resolve && !item.resolved && check(!kept.keep.has(item.id), on => toggle(kept.keep, item.id, !on),
      "Resolve the thread after a verified fix"));
}

// What reviewers left open. The job reads it again and stops if a reply has arrived since.
function corrections(card, row, control) {
  const run = row.delivery.run_id;
  const kept = draft(card, row);
  const body = div("", muted("Reading the open feedback…"));
  let asked = 0;
  async function read() {
    const turn = ++asked;
    // A slow answer must not change the choices in a newer list.
    const late = () => !body.isConnected || turn !== asked;
    try {
      const found = await request("feedback", {project: row.project, run});
      if (late()) return;
      arrive(found, kept);
      const output = muted("");
      output.setAttribute("role", "status");
      const button = action("primary", () => runControl(control, () => {
        const findings = found.items.filter(item => !kept.skip.has(item.id)).map(({id, revision, can_resolve, resolved}) =>
          ({id, revision, resolve: can_resolve && !resolved && !kept.keep.has(id)}));
        if (!findings.length) {
          output.textContent = "Choose at least one finding.";
          return null;
        }
        if (findings.length > found.most) {
          output.textContent = "Choose up to " + found.most + " findings for one run.";
          return null;
        }
        return {follow_up: {head: found.head, findings, request_review: Boolean(found.reviewers) && kept.ask}};
      }, output, button), icon("arrow"), control.label);
      body.replaceChildren(
        ...found.previous.map(text => el("p", "gap", text)),
        found.items.length ? el("ul", "findings", ...found.items.map(item => finding(item, kept)))
          : muted("No open threads or WADE findings. Read other comments on GitHub."),
        found.reviewers && found.items.length ? check(kept.ask, on => { kept.ask = on; },
          "Ask " + found.reviewers + " to review the result · " + countOf(found.remaining, "round") + " left") : "",
        div("actions", found.items.length ? button : "", action("secondary", read, "Read again")), output);
    } catch {
      if (late()) return;
      body.replaceChildren(muted("Could not read the feedback."), action("text-button", read, "Try again"));
    }
  }
  read();
  const box = el("section", "follow-up", el("h3", "", "Feedback"), body);
  box.reread = read;
  return box;
}

function moreWork(card, row, control) {
  const kept = draft(card, row);
  const input = el("textarea");
  input.rows = 4;
  input.maxLength = 32000;
  input.required = true;
  input.value = kept.text;
  input.setAttribute("aria-label", "What should change?");
  input.oninput = () => { kept.text = input.value; };
  const output = muted("");
  output.setAttribute("role", "status");
  const collect = () => {
    input.value = input.value.trim();
    return input.reportValidity() && {follow_up: {text: input.value}};
  };
  const button = action("primary", async () => {
    kept.sent = await runControl(control, collect, output, button) || kept.sent;
  }, icon("arrow"), control.label);
  const box = el("details", "follow-up", el("summary", "", "Ask for more changes"),
    muted("Describe what to add or change. WADE continues this PR and checks the result again."), input,
    div("actions", button), output);
  box.open = Boolean(kept.text);
  return box;
}

const busy = card => jobsFor(card).some(job => job.live);

// Say and offer nothing else while an action already works on this card.
function whenIdle(card, draw) {
  const node = div("");
  let idle;
  updates.push(() => {
    if (idle === !busy(card)) return;
    idle = !busy(card);
    node.replaceChildren(...idle ? [draw()] : []);
  });
  return node;
}

function guide(card, row, options) {
  const run = row.delivery.run_id;
  const body = div("", muted("Reading the current stage…"));
  const extra = div("");
  const forms = {feedback: corrections, work: moreWork};
  let shown = "";
  let timer;
  let latest;
  let asked = 0;
  function draw() {
    if (!latest) return;
    // A running action shows its own stages above. Offer nothing else until it ends.
    const idle = !busy(card);
    const offered = latest.offers.map(kind => options.find(c => c.kind === kind)).filter(Boolean);
    const offers = offered.filter(c => !forms[c.kind]);
    // These hold the developer's own choices, so only draw them again when they come or go.
    const follow = idle ? offered.filter(c => forms[c.kind]) : [];
    const key = follow.map(c => c.id).join();
    if (key !== shown) {
      shown = key;
      extra.replaceChildren(...follow.map(c => forms[c.kind](card, row, c)));
    }
    const rest = options.filter(c => ["task", "pr", "resume", "ask", "plan"].includes(c.kind));
    const all = [...offers, ...rest];
    body.replaceChildren(stepList(latest.steps),
      ...latest.notes.map(note => el("p", "gap", note)),
      idle && all.length ? controls(all, all[0]) : "",
      div("checked", muted("Checked " + clock(latest.checked)),
        !state.data.offline && action("text-button", read, "Check again")));
  }
  async function read() {
    clearTimeout(timer);
    const turn = ++asked;
    try {
      const next = await request("guide", {project: row.project, run});
      // A slow answer must not replace a newer one.
      if (!body.isConnected || turn !== asked) return;
      const moved = latest && latest.open_threads !== next.open_threads;
      latest = next;
      draw();
      // The list must not lag behind the count above it. Earlier choices stay.
      if (moved) for (const form of extra.children) form.reread?.();
      const pull = card.work.pulls.find(p => p.key.number === row.delivery.pr?.number);
      const known = pull?.state;
      const mark = run + next.state;
      if (pull && next.state) {
        const {checks, decision, open_threads, signals} = next;
        observed(pull, {checks, decision, open_threads, signals, state: next.state === "open" ? "ready" : next.state}, next);
      }
      // GitHub moved on since the last refresh. Read the rest of the page again, once.
      if (["merged", "closed"].includes(next.state) && known && known !== next.state && !refreshed.has(mark)) {
        refreshed.add(mark);
        state.refresh();
      }
    } catch {
      if (!body.isConnected || turn !== asked) return;
      body.replaceChildren(muted("Could not read the current stage."), action("text-button", read, "Try again"));
    }
    schedule();
  }
  function schedule() {
    clearTimeout(timer);
    if (!latest?.pending) return;
    timer = setTimeout(() => {
      if (body.isConnected) document.hidden ? schedule() : read();
    }, RECHECK);
  }
  let idle = !busy(card);
  updates.push(() => {
    if (idle === !busy(card)) return;
    idle = !idle;
    const [job] = jobsFor(card);
    // It started a newer delivery. The refreshed page reads that one.
    if (idle && job?.run_id && job.run_id !== run) return;
    draw();
  });
  read();
  return div("", body, extra);
}

function delivery(card, row, options) {
  const d = row.delivery;
  const panel = el("section", "panel panel-body", subhead("branch", "Delivery"),
    span("meta", span("repo", d.destination_branch + " → " + d.base), tag(d.recipe), tag(label(d.phase), "teal")),
    d.question_action && el("p", "callout", d.question_action));
  const live = !busy(card) && options.find(c => c.kind === "terminal");
  if (live) panel.append(div("actions", action("primary", () => attach(live, row), icon("terminal"), live.label)));
  panel.append(guide(card, row, options));
  const history = div("", muted("Reading review reports…"));
  const details = el("details", "", el("summary", "", "Reviews and usage"), history);
  details.ontoggle = () => { if (details.open) showReport(row.project, history, d.run_id); };
  panel.append(details, ...evidence(row));
  return panel;
}

function evidence(row) {
  const found = [muted(row.location.path)];
  if (row.snapshot?.changes.length) {
    const changes = row.snapshot;
    found.push(el("details","",el("summary","", countOf(changes.changes.length, "changed path")),
      ...changes.changes.map(change => el("code","", change.status + "  " + change.path)),
      changes.omitted_paths > 0 && muted(changes.omitted_paths + " more paths omitted")));
  }
  if (row.events.length) {
    found.push(el("details","",el("summary","",countOf(row.events.length, "activity record")),
      ...row.events.map(e => div("entry",
        el("strong","",clock(e.at) + " · " + e.source + " · " + label(e.kind)),
        muted([...e.paths, e.pr && "PR #" + e.pr, e.partial && "partial"].filter(Boolean).join(" · "))))));
  }
  return found;
}

function checkout(card, row, all) {
  const options = all.filter(c => c.kind !== "adopt");
  const deliver = all.find(c => c.kind === "adopt");
  const panel = el("section", "panel panel-body",
    subhead("branch", row.project + " · " + (row.location.branch || "detached")));
  if (row.checkpoint) {
    const c = row.checkpoint;
    panel.append(div("callout", el("strong","", "Parked · " + when(c.saved_at)),
      el("p","", c.next_action || "Resume this checkout"), c.last_check && muted("Last check · " + c.last_check)));
  }
  if (options.length) panel.append(controls(options));
  panel.append(...evidence(row));
  if (deliver) panel.append(whenIdle(card, () => adoption(deliver.id, card.key + " " + row.location.path,
    deliver.project)));
  return panel;
}

function pullDetails(p, named) {
  const moved = p.merged_at ? "Merged " + when(p.merged_at) : p.closed_at ? "Closed " + when(p.closed_at) : "Opened " + when(p.created_at);
  const block = el("section", "panel panel-body", subhead("pr", "Pull request"), !named && p.title && el("p", "", p.title), div("between",link(p.key.repository + " #" + p.key.number,p.url),tag(p.state)),
    muted(moved + (p.opened_by && !p.author ? " · by " + p.opened_by : "")),
    muted(p.branch + " → " + p.base + " · " + short(p.head)),
    div("meta",tag(ciLabel(p.checks),failing(p) ? "red" : ""),
      tag(p.open_threads == null ? "Unknown threads" : countOf(p.open_threads, "open thread")),p.decision && tag(sentence(p.decision))));
  for (const signal of p.signals) {
    if (signal.head === p.head) block.append(muted(signal.name + " · " + signal.result + " · " + when(signal.at)));
  }
  return block;
}

function start(card) {
  const {work, action: choice} = card;
  const options = card.controls.filter(c => c.kind === "start");
  const plans = card.controls.filter(c => c.kind === "plan" && c.row == null);
  const notes = [
    ...(work.task?.due ? [muted("Due " + work.task.due)] : []),
    ...(work.task && work.task.blocked !== false
      ? [muted(work.task.blocked ? "Blocked" : "Prerequisites unknown")] : []),
    ...card.feedback.map(note => el("p","gap",note)),
    ...(work.waiting_for.length && !choice?.reason.includes("Waiting for") ? [muted("Waiting for " + work.waiting_for.join(", "))] : []),
  ];
  if (!options.length && !plans.length && !notes.length && !choice) return "";
  const panel = el("section", "panel panel-body", choice && el("p", "", choice.reason), ...notes);
  if (options.length || plans.length) {
    panel.append(...options.map((c, i) =>
      launcher(c.id, card.key + " " + c.project, c.label, i ? "secondary" : "primary")),
    plans.length ? controls(plans) : "");
  }
  if (options.length) panel.append(muted("WADE shows the plan, tools and checks first. Nothing starts before you approve it."));
  return panel;
}

// A move happens on its own button and nowhere else. WADE checks the task again first.
function taskStatus(work, options) {
  const offer = options.find(c => c.kind === "status");
  const manual = options.find(c => c.kind === "move");
  if (!offer && !manual) return null;
  const buttons = el("fieldset", "actions");
  const feedback = div("muted");
  feedback.setAttribute("role", "status");
  const panel = el("section", "panel panel-body task-controls", subhead("stages", "Task status"),
    offer && muted(work.status_reason), buttons, feedback);
  async function choose(control, kind, status) {
    if (kind === "apply" && work.status_event === "merged" &&
        !window.confirm("Does this PR deliver the whole task? Confirm the move to " + work.suggestion + ".")) return;
    buttons.disabled = true;
    feedback.className = "muted";
    feedback.textContent = kind === "choices" ? "Reading available statuses…" : "Verifying task…";
    try {
      const response = await request("status", {id: control.id, action: kind, status});
      if (kind === "choices") return pick(response.options);
      await state.refresh();
      if (state.data) $("#notice").textContent = response.message;
    } catch (error) {
      feedback.className = "gap";
      feedback.textContent = error.cause === "workflow" ? error.message :
        "Could not verify this status. Check the tracker and refresh before retrying.";
    } finally {
      buttons.disabled = false;
    }
  }
  function pick(names) {
    if (!names.length) {
      feedback.textContent = "No open statuses available.";
      return;
    }
    const current = (work.task.key.provider === "github" ? work.task.board_status : work.task.status)?.toLowerCase();
    const placeholder = new Option("Choose status", "");
    placeholder.disabled = true;
    const list = el("select", "", placeholder, ...names.map(name => new Option(name, name)));
    list.setAttribute("aria-label", "Move to status");
    list.value = names.find(name => name.toLowerCase() === current) || "";
    const move = action("primary", () => choose(manual, "move", list.value), "Move");
    list.onchange = () => { move.disabled = !list.value || list.value.toLowerCase() === current; };
    list.onchange();
    buttons.replaceChildren(list, move,
      action("secondary", () => panel.replaceWith(taskStatus(work, options)), "Cancel"));
    feedback.textContent = "Choose an open status for this task.";
  }
  if (offer) buttons.append(
    action("primary", () => choose(offer, "apply"), icon("check"), offer.label),
    action("secondary", () => choose(offer, "snooze"), "Snooze 1 day"),
    action("secondary", () => choose(offer, "dismiss"), "Dismiss"));
  if (manual) buttons.append(action("text-button", () => choose(manual, "choices"), manual.label));
  return panel;
}

export function workPage(card) {
  const {work} = card;
  const main = div("stack");
  const tags = div("", workTags(work));
  // Without a task, the page is already named after its PR.
  const details = pull => pullDetails(pull, !work.task && pull === work.pulls[0]);
  const pulls = work.pulls.map(details);
  let lead = whenIdle(card, () => start(card));
  // Without a checkout here, the PR is what this page is about.
  const alone = !work.local.length;
  const rail = el("aside", "rail", taskStatus(work, card.controls), ...alone ? [] : pulls);
  // The stages read GitHub more often than the page. Keep the summary beside them in step.
  observed = (pull, now, {action: choice, waiting_for}) => {
    const before = JSON.stringify([pull, card.action, work.waiting_for]);
    Object.assign(pull, now);
    if (["ready", "draft"].includes(now.state)) {
      card.action = choice;
      work.waiting_for = waiting_for;
    }
    if (before === JSON.stringify([pull, card.action, work.waiting_for])) return;
    state.moved = true;
    const fresh = whenIdle(card, () => start(card));
    lead.replaceWith(fresh);
    lead = fresh;
    jobsChanged();
    const index = work.pulls.indexOf(pull);
    const panel = details(pull);
    pulls[index].replaceWith(panel);
    pulls[index] = panel;
    tags.replaceChildren(workTags(work));
  };
  const refs = work.task && div("refs",
    link(work.task.key.provider + " · " + work.task.key.task_id, work.task.url), span("", when(work.task.observed_at)));
  main.append(jobBox(card), lead, ...alone ? pulls : []);
  work.local.forEach((row, i) => {
    const options = card.controls.filter(c => c.row === i);
    main.append(row.delivery ? delivery(card, row, options) : checkout(card, row, options));
  });
  // The developer's own PR, without a checkout of it on this computer.
  const deliver = card.controls.find(c => c.kind === "adopt" && c.row == null);
  if (deliver) {
    main.append(el("section", "panel panel-body", subhead("pr", "Work on GitHub"),
      whenIdle(card, () => adoption(deliver.id, card.key, deliver.project))));
  }
  if (work.commits.length) rail.append(el("section", "panel panel-body", subhead("time", "Local commits"),
    ...work.commits.map(e => muted(when(e.at) + " · " + e.source + " · " + short(e.location.head)))));
  for (const note of work.follow_ups) rail.append(el("section", "panel panel-body",
    subhead("link", "Follow-up · " + note.title), muted(note.evidence), el("code","",note.command)));
  jobsChanged();
  return div("", div("work-head", tags, refs), rail.childElementCount ? div("layout", main, rail) : main);
}

const terminal = $("#terminal");
const screenPane = $("#screen");
$("#detach").onclick = () => terminal.close();
terminal.onclose = () => {
  screenPane.replaceChildren();
  try {sessionStorage.removeItem("wade-terminal");} catch {}
};

function findRun(project, run) {
  return state.data?.cards.find(card => card.work.local.some(
    row => row.project === project && row.delivery?.run_id === run));
}

async function checkpoint(control, run) {
  const {project} = control;
  terminal.close();
  // Give the controller a chance to save the exit before refreshing sources once.
  try {await request("action", {id: control.id});} catch { /* stale tab */ }
  await state.refresh();
  const card = findRun(project, run);
  if (card) go("work/" + card.key);
  else if (state.data) $("#notice").textContent = "The saved work is no longer in this view.";
}

async function attach(control, row) {
  const {project, id: session} = control;
  const run = row.delivery.run_id;
  const waiting = el("p", "", "Checking the live terminal…");
  $("#terminal-title").textContent = project + "  /  " + row.location.branch;
  terminal.dataset.project = project;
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
    const frame = embed(result.terminal_url, "Live writer terminal", closed);
    if (!frame) return closed();
    // Only the launch fingerprint goes into the tab's reload state.
    try {sessionStorage.setItem("wade-terminal", JSON.stringify({project, run, session}));} catch {}
    screenPane.replaceChildren(frame);
  } catch {
    if (terminal.open && waiting.isConnected) closed();
  }
}

// A reload keeps the same terminal in front of the page it belongs to.
export async function restoreTerminal() {
  let saved;
  try {saved = JSON.parse(sessionStorage.getItem("wade-terminal"));} catch {}
  if (!saved?.session || !state.data) return;
  const card = findRun(saved.project, saved.run);
  const control = card?.controls.find(c => c.kind === "terminal" && c.id === saved.session);
  if (card) go("work/" + card.key);
  if (control) await attach(control, card.work.local[control.row]);
  else try {sessionStorage.removeItem("wade-terminal");} catch {}
}
