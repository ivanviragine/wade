// One task, pull request or checkout: where it stands and what comes next.
import {request} from "./api.js";
import {
  $, action, clock, copyButton, countOf, div, el, group, icon, label, link, muted, short, span, stepList, subhead,
  tag, when,
} from "./dom.js";
import {describe, jobsFor, openJob} from "./jobs.js";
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
    if (result.job) {
      return openJob(result.job);
    }
    showOutcome(output, result);
    if (result.command || result.recovery) button.disabled = false;
  } catch {
    button.disabled = false;
    output.className = "gap";
    output.textContent = input ? "Check the task ID and branch. Refresh if the link changed."
      : "Could not confirm this action. Refresh before retrying.";
  } finally {
    group.disabled = false;
  }
}

function controls(options, lead) {
  const buttons = el("fieldset", "actions");
  const feedback = div("");
  feedback.setAttribute("role","status");
  for (const control of options) {
    const input = control.kind === "link" ? el("input","task-id") : null;
    const button = action(control === lead ? "primary" : "secondary",
      () => runControl(control, input, feedback, button),
      icon(input ? "link" : "arrow"), control.label);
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

const busy = card => jobsFor(card).some(job => job.live);

function guide(card, row, options) {
  const run = row.delivery.run_id;
  const body = div("", muted("Reading the current stage…"));
  let timer;
  let latest;
  let asked = 0;
  function draw() {
    if (!latest) return;
    // A running action shows its own stages above. Offer nothing else until it ends.
    const idle = !busy(card);
    const offers = latest.offers.map(kind => options.find(c => c.kind === kind)).filter(Boolean);
    const rest = options.filter(c => ["task", "pr", "resume"].includes(c.kind));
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
      latest = next;
      draw();
      const pull = card.work.pulls.find(p => p.key.number === row.delivery.pr?.number);
      const known = pull?.state;
      const mark = run + next.state;
      if (pull && next.state) {
        const {checks, decision, open_threads} = next;
        observed(pull, {checks, decision, open_threads, state: next.state === "open" ? "ready" : next.state});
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
    draw();
  });
  read();
  return body;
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

function checkout(row, options) {
  const panel = el("section", "panel panel-body",
    subhead("branch", row.project + " · " + (row.location.branch || "detached")));
  if (row.checkpoint) {
    const c = row.checkpoint;
    panel.append(div("callout", el("strong","", "Parked · " + when(c.saved_at)),
      el("p","", c.next_action || "Resume this checkout"), c.last_check && muted("Last check · " + c.last_check)));
  }
  if (options.length) panel.append(controls(options));
  panel.append(...evidence(row));
  return panel;
}

function pullDetails(p) {
  const block = el("section", "panel panel-body", subhead("pr", "Pull request"),div("between",link(p.key.repository + " #" + p.key.number,p.url),tag(p.state)),
    muted(p.branch + " → " + p.base + " · " + short(p.head)),
    div("meta",tag("CI " + (p.checks || "unknown"),failing(p) ? "red" : ""),
      tag(p.open_threads == null ? "Unknown threads" : countOf(p.open_threads, "open thread")),p.decision && tag(label(p.decision))));
  for (const signal of p.signals) {
    if (signal.head === p.head) block.append(muted(signal.name + " · " + signal.result + " · " + when(signal.at)));
  }
  return block;
}

function start(card) {
  const {work, action: choice} = card;
  const options = card.controls.filter(c => c.kind === "start");
  const notes = [
    ...(work.task?.due ? [muted("Due " + work.task.due)] : []),
    ...(work.task && work.task.blocked !== false
      ? [muted(work.task.blocked ? "Blocked" : "Prerequisites unknown")] : []),
    ...card.feedback.map(note => el("p","gap",note)),
    ...(work.waiting_for.length && !choice?.reason.includes("Waiting for") ? [muted("Waiting for " + work.waiting_for.join(", "))] : []),
  ];
  if (!options.length && !notes.length && !choice) return "";
  const panel = el("section", "panel panel-body", choice && el("p", "", choice.reason), ...notes);
  const launch = options.find(c => c.kind === "start");
  if (options.length) {
    const area = div("");
    let idle;
    updates.push(() => {
      if (idle === !busy(card)) return;
      idle = !busy(card);
      area.replaceChildren(...idle ? [controls(options, launch)] : []);
    });
    panel.append(area);
  }
  if (launch) panel.append(muted("WADE shows the plan, tools and checks first. Nothing starts before you approve it."));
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
  const pulls = work.pulls.map(pullDetails);
  const rail = el("aside", "rail", taskStatus(work, card.controls), ...pulls);
  // The stages read GitHub more often than the page. Keep the summary beside them in step.
  observed = (pull, now) => {
    if (Object.entries(now).every(([name, value]) => pull[name] === value)) return;
    Object.assign(pull, now);
    const index = work.pulls.indexOf(pull);
    const panel = pullDetails(pull);
    pulls[index].replaceWith(panel);
    pulls[index] = panel;
    tags.replaceChildren(workTags(work));
  };
  const refs = work.task && div("refs",
    link(work.task.key.provider + " · " + work.task.key.task_id, work.task.url), span("", when(work.task.observed_at)));
  main.append(jobBox(card), start(card));
  work.local.forEach((row, i) => {
    const options = card.controls.filter(c => c.row === i);
    main.append(row.delivery ? delivery(card, row, options) : checkout(row, options));
  });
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
