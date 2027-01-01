// Actions run in their own processes. This page only watches, answers and asks them to stop.
import {byTool, tools} from "./ai.js";
import {linked, request} from "./api.js";
import {$, action, check, countOf, div, el, factList, icon, link, muted, span, stepList, tag} from "./dom.js";
import {outline} from "./outline.js";
import {everything, go, holds, repoMark, scope, state, viewName} from "./state.js";
import {embed} from "./terminal.js";

const dialog = $("#job");
const body = $("#job-body");
const screenPane = $("#job-screen");
const strip = $("#running");
const phases = {
  planning: "Planning", preparing: "Preparing the checkout", writing: "Writing",
  closing: "Checking and reviewing", decision: "Waiting for you", published: "Published", parked: "Parked",
};
const states = {
  starting: "Starting", working: "Working", waiting: "Waiting for you", done: "Finished",
  failed: "Failed", stopped: "Stopped", interrupted: "Interrupted",
};
// Most WADE questions open with what happens next. Name the button after it.
const verbs = /^(Add|Start|Merge|Remove|Request|Run|Publish|Plan|Move|Post|Resolve|Close|Create|Adopt|Update|Apply|Save|Connect)\b/;
// Keep no details from an earlier read. An exclusion may be why it left the list.
const unlisted = {
  project: "WADE", projects: [], label: "Action", subject: "No longer listed", live: false, state: "interrupted",
  question: null, sign_in: null, terminal: null, facts: [], stages: [], steps: [], work: "", plan: null, applied: false, unfinished: false, task: null, branch: null,
  pr: null,
  message: "WADE no longer lists this action. Check the task for its current state.",
};
const followers = new Map();
const observers = new Map();
// Unsent answers belong only to this tab and this exact question.
const answers = new Map();
let jobs = [];
let checked = "";
let current = null;
let settled = () => {};
let changed = () => {};
let warned = () => {};
let failures = 0;
let timer;
let reading;
let drawn = {};
// Actions that ended while their panel was closed, until someone looks.
let unseen = [];

// Forget the panel at once. The close event can arrive after a quick reload.
function remember(id) {
  current = id;
  try {
    if (id && sessionStorage.getItem("ask-" + id)) sessionStorage.setItem("ask-session", id);
    if (id) sessionStorage.setItem("wade-job", id);
    else sessionStorage.removeItem("wade-job");
  } catch { /* Storage is optional. */ }
}

const seen = id => { unseen = unseen.filter(other => other !== id); };

function leave() {
  remember(null);
  dialog.close();
}

export const waits = job => Boolean(job.question || job.sign_in);
const paused = job => job.state === "done" && job.unfinished;
const status = job => job.launch === "pending" ? "Waiting for launch approval"
  : job.launch === "declined" ? "Launch declined"
  : waits(job) ? "Waiting for you" : job.live && phases[job.phase]
  || (paused(job) ? "Paused" : states[job.state]);
const tones = {interrupted: "amber", failed: "red", stopped: ""};
const tone = job => job.launch === "declined" ? ""
  : waits(job) || paused(job) ? "amber" : tones[job.state] ?? "teal";
// Work can be shared, but an action on it belongs to its own repository. Elsewhere, only say that it runs.
export const belongs = (job, at = scope()) => at.kind === "all" || (
  holds(job.projects, at) && job.projects.every(name => job.marks?.[name] && job.marks[name] === repoMark(name))
);
export const away = job => !belongs(job);
export const describe = job => away(job) ? {text: (job.live ? "Running outside " : "Outside ") + viewName(), tone: ""}
  : {text: status(job), tone: tone(job)};
export const jobButton = (job, cls, open, ...art) => away(job) ? action(cls, () => state.showAll(), "Show all repositories")
  : action(cls, () => openJob(job.id), ...art, waits(job) ? "Answer" : open);
// Running first, then the latest result.
export const liveJobs = () => jobs.filter(job => job.live);
export const jobById = id => jobs.find(job => job.id === id);
export const currentJob = () => jobById(current);

// An inline creation must not replace a running terminal or another job's question.
export function observeJob(id, show) {
  observers.set(id, show);
  poll();
}
export const planJob = plan => jobs.find(job => job.live && job.plan === plan);
export const jobsFor = ({key, aliases = []}) => jobs.filter(job => job.work === key || aliases.includes(job.work))
  .sort((a, b) => b.live - a.live || waits(b) - waits(a));
// Work in progress looks different on every page that lists it.
export function running(card, at = scope()) {
  const live = jobsFor(card).filter(job => job.live);
  return live.find(job => belongs(job, at)) || live[0];
}
// Which open tools wrote nothing for a while, and the state of the WADE check.
export const news = () => checked + jobs.filter(job => job.quiet).map(job => job.id + job.terminal).join(" ");
// Whose sessions this work has: its deliveries and what the activity hooks saw, or what runs now.
export function sessions(rows, job) {
  const found = new Set(rows.flatMap(row => [row.delivery?.tool, ...row.events.map(event => event.source)]));
  const known = [...found].filter(id => Object.hasOwn(tools, id));
  return (known.length ? known : job?.tool && !away(job) ? [job.tool] : []).map(byTool);
}
export const runningTag = job => job && tag(describe(job).text, describe(job).tone);

// Keep focus, typed text and the live terminal in place while the rest of the panel changes.
function redraw(name, key, node, content) {
  if (drawn[name] === key) return;
  drawn[name] = key;
  node.replaceChildren(...content().filter(Boolean));
}

// What runs outside the view. One line, so that a question never waits without a sign of it.
function elsewhere(live, ended) {
  const asks = live.filter(waits).length;
  const rest = live.length - asks;
  const text = [asks && countOf(asks, "question") + " for you", rest && rest + " running", ended && ended + " ended"]
    .filter(Boolean).join(", ");
  return div("beyond" + (asks ? " waiting" : ""), span("", text + (state.data ? " outside " + viewName() : "")),
    action("text-button", () => state.showAll(), "Show all"));
}

const what = job => span("", el("strong", "", job.subject),
  span("reason", job.project + " · " + job.label, job.tool && byTool(job.tool)));

export function showStrip() {
  // Without a reading, nobody knows what belongs to this view. Then only count.
  const here = job => state.data ? belongs(job) : everything();
  const every = jobs.filter(job => job.live).sort((a, b) => waits(b) - waits(a));
  const over = unseen.map(jobById).filter(Boolean);
  const live = every.filter(here), ended = over.filter(here);
  const others = every.filter(job => !here(job)), gone = over.length - ended.length;
  const lost = failures > 1;
  strip.hidden = !every.length && !lost && !over.length;
  const waiting = live.filter(waits).length;
  const count = waiting + ended.length;
  document.title = (count ? "(" + count + ") " : "") + document.title.replace(/^\(\d+\) /, "");
  const key = [lost, [...ended, ...live].map(job => [job.id, job.subject, job.tool, status(job)]),
    others.length + gone && [others.length, others.filter(waits).length, gone, viewName(), !state.data]];
  redraw("strip", JSON.stringify(key), strip, () => [
    lost && el("p", "gap", "WADE stopped responding. Running actions continue. Run wade ui again to reach them."),
    live.length > 0 && el("strong", "", waiting ? countOf(waiting, "question") + " for you" : "Running"),
    ...live.map(job => action("running" + (waits(job) ? " waiting" : ""), () => openJob(job.id),
      what(job), tag(status(job), tone(job)))),
    ended.length > 0 && el("strong", "", "Ended"),
    ...ended.map(job => {
      const close = action("close", () => { seen(job.id); showStrip(); }, icon("close"));
      close.setAttribute("aria-label", "Dismiss · " + job.subject);
      return div("ended", action("running", () => openJob(job.id),
        what(job), tag(status(job), tone(job))), close);
    }),
    others.length + gone > 0 && elsewhere(others, gone),
  ]);
}

async function send(route, payload, area, output) {
  area.disabled = true;
  output.className = "muted";
  output.textContent = "Sending…";
  try {
    const result = await request(route, payload);
    output.className = result.refused ? "gap" : "muted";
    output.textContent = result.message;
    if (result.refused) area.disabled = false;
    else await poll();
  } catch {
    area.disabled = false;
    output.className = "gap";
    output.textContent = "WADE did not confirm this. Try again.";
  }
}

// The answer belongs to another service, so only its own page can take it.
function signIn(url) {
  const open = link("Continue to Google", url);
  open.classList.add("primary");
  return div("question", el("strong", "", "Approve in your Google account"),
    muted("Come back here afterwards. WADE waits three minutes and connects nothing before you approve."),
    div("actions", open));
}

export function questionForm(job) {
  const asked = job.question;
  const area = el("fieldset", "question");
  const {picture, warnings} = outline(job.stages);
  const output = muted("");
  output.setAttribute("role", "status");
  const reply = value => send("answer", {job: job.id, answer: {question: asked.id, ...value}}, area, output);
  area.append(el("legend", "", "WADE needs your answer"),
    ...asked.notes.map(note => el("pre", "note", note)), el("p", "ask", asked.text));
  if (asked.kind === "confirm") {
    area.append(div("actions",
      action("primary", () => reply({approved: true}), (asked.text.match(verbs) || ["Yes"])[0]),
      action("secondary", () => reply({approved: false}), "No")));
  } else {
    let value;
    if (asked.kind === "text") {
      const input = el("textarea");
      input.rows = 5;
      input.maxLength = 32000;
      input.setAttribute("aria-label", asked.text);
      const draft = answers.get(job.id);
      if (draft?.question === asked.id) input.value = draft.text;
      input.oninput = () => {
        if (input.value) answers.set(job.id, {question: asked.id, text: input.value});
        else answers.delete(job.id);
      };
      area.append(input);
      value = () => asked.optional || input.value.trim() ? {text: input.value} : input.focus();
    } else {
      const inputs = asked.options.map((option, index) => {
        const input = el("input");
        input.type = asked.kind === "pick" ? "checkbox" : "radio";
        input.name = asked.id;
        input.checked = asked.selected.includes(index);
        area.append(el("label", "option", input, span("", option)));
        return input;
      });
      value = () => ({picks: inputs.flatMap((input, index) => input.checked ? [index] : [])});
    }
    area.append(div("actions",
      action("primary", () => {
        const answer = value();
        if (answer) reply({approved: true, ...answer});
      }, "Continue"),
      action("secondary", () => reply({approved: false}), "Cancel this action")));
  }
  area.append(warnings, picture || "",
    asked.details && el("details", "exact", el("summary", "", "Exact details"), el("p", "ask", asked.details)),
    muted(asked.kind === "text"
    ? "Hide the panel to keep your draft in this tab. Reloading clears it."
    : "Hiding this panel keeps the question open."), output);
  return area;
}

function commands(job) {
  const area = el("fieldset", "actions");
  const output = muted("");
  output.setAttribute("role", "status");
  const run = name => send("job", {job: job.id, action: name, terminal: job.terminal}, area, output);
  const stop = action("secondary", () => {
    area.replaceChildren(span("ask", "Stop this action and close its tool? Your files stay in place."),
      action("danger", () => run("stop"), "Stop"),
      action("secondary", () => { drawn.commands = null; showPanel(); }, "Keep running"));
  }, "Stop");
  if (job.can_finish) {
    area.append(action(job.ready ? "primary" : "secondary", () => run("finish"),
      job.ready && icon("check"), job.ready ? "Finish session" : "Close session"));
  }
  area.append(stop);
  const hint = !job.terminal ? "" : !job.can_finish ? "Hide panel keeps the tool running."
    : job.ready ? "Finish session closes the tool and lets WADE continue with its result."
    : job.phase === "writing" ? "Close session ends the writer. Without a submission, WADE parks the work."
    : "Close session ends the tool. Hide panel keeps it running.";
  return div("", area, hint && muted(hint), output);
}

async function showTerminal(job) {
  const id = job.terminal;
  if (drawn.terminal === id) return;
  drawn.terminal = id;
  dialog.classList.toggle("with-terminal", Boolean(id));
  screenPane.hidden = !id;
  if (!id) return screenPane.replaceChildren();
  const message = text => div("session-note", el("p", "", text),
    action("secondary", () => { drawn.terminal = null; showPanel(); }, "Reconnect"));
  screenPane.replaceChildren(el("p", "", "Connecting to the terminal…"));
  try {
    const result = await request("job", {job: job.id, action: "terminal", terminal: id});
    if (drawn.terminal !== id) return;
    const frame = result.terminal_url && embed(result.terminal_url, "Terminal for " + job.subject,
      () => { if (drawn.terminal === id) screenPane.replaceChildren(message("The session closed. WADE is continuing…")); });
    screenPane.replaceChildren(frame || message("The terminal is not available."));
  } catch {
    if (drawn.terminal === id) screenPane.replaceChildren(message("Could not reach the terminal."));
  }
}

// The page of what an action made.
const placeOf = job => job.projects?.length === 1 && (job.plan ? "plan/" + job.project + "/" + job.plan
  : job.task && job.marks?.[job.project] && "task/" + job.project + "/" + encodeURIComponent(job.task) + "/" + job.marks[job.project]);

let fading;
function hideToast() {
  clearTimeout(fading);
  $("#toast").hidden = true;
}

// Say how it ended without asking for one more click.
function toast(job) {
  const box = $("#toast");
  const close = action("close", hideToast, icon("close"));
  close.setAttribute("aria-label", "Dismiss");
  const declined = job.launch === "declined";
  const title = declined ? status(job) : job.label + " · " + status(job);
  const detail = declined ? job.subject + " · No worktree created." : job.message;
  box.replaceChildren(declined ? "" : icon(job.state === "done" ? "check" : "close"),
    div("", el("strong", "", title), detail && el("p", "prose muted", detail)), close);
  box.hidden = false;
  const fade = () => { clearTimeout(fading); fading = setTimeout(hideToast, 12_000); };
  box.onmouseenter = box.onfocusin = () => clearTimeout(fading);
  box.onmouseleave = box.onfocusout = fade;
  fade();
}

// A failure or paused work holds something to read, so its panel stays open. Whoever said no
// or pressed Stop knows how it ended.
const settledWell = job => job.state === "stopped" || job.state === "done" && !job.unfinished;
function finish(job) {
  const place = job.state === "done" && placeOf(job);
  leave();
  if (place && location.hash !== "#/" + place) go(place);
  toast(job);
}

function showPanel() {
  const job = jobs.find(item => item.id === current);
  if (!dialog.open || !job) return;
  $("#job-kind").textContent = job.project + " · " + job.label;
  const place = placeOf(job);
  const visit = () => { leave(); go(place); };
  const name = job.plan ? "Open plan" : "Open task";
  redraw("head", JSON.stringify([job.subject, status(job), job.tool, job.branch, job.pr, place]), $("#job-head"), () => [
    Object.assign(el("h2", "", job.subject), {id: "job-subject"}),
    span("meta", tag(status(job), tone(job)), job.tool && byTool(job.tool), job.branch && span("repo", job.branch),
      job.pr && link("PR #" + job.pr.split("/").pop(), job.pr),
      job.live && place && action("text-button", visit, name, icon("arrow"))),
  ]);
  redraw("question", job.question?.id || job.sign_in, $("#job-question"),
    () => [job.question ? questionForm(job) : job.sign_in && signIn(job.sign_in)]);
  redraw("message", JSON.stringify([job.message, job.live, place]), $("#job-message"), () => [
    job.message && el("p", "callout prose", job.message),
    !job.live && action("primary", place ? visit : leave, place ? name : "Back to work"),
  ]);
  redraw("commands", JSON.stringify([job.live, job.terminal, job.can_finish, job.ready, job.phase]), $("#job-commands"),
    () => [job.live && commands(job)]);
  redraw("steps", JSON.stringify(job.steps), $("#job-steps"), () => [job.steps.length > 0 && stepList(job.steps)]);
  redraw("notify", job.live && notify !== "none", $("#job-notify"), () => [job.live && notify !== "none" && notices()]);
  redraw("facts", JSON.stringify([job.facts, Boolean(job.question)]), $("#job-facts"), () => {
    if (!job.facts.length) return [];
    const drawn = job.stages.length > 0;
    const list = el("details", "", el("summary", "", drawn ? "Every detail" : "What this action will do"), factList(job.facts));
    list.open = Boolean(job.question) && !drawn;
    return [list];
  });
  showTerminal(job);
}

// WADE sends a notification about an action only while nobody looks at one of its pages.
const viewer = crypto.randomUUID().replaceAll("-", "");
async function read() {
  const open = [...new Set([current, ...followers.keys(), ...observers.keys()])].filter(Boolean);
  const {jobs: next, ...more} = await request("jobs", {open, viewer, watching: !document.hidden && document.hasFocus()});
  return {open, next, more};
}

export async function poll() {
  if (!linked()) return;
  clearTimeout(timer);
  reading ??= read().finally(() => { reading = null; });
  try {
    const {open, next, more} = await reading;
    warned(more.alerts);
    checked = more.checked;
    for (const id of open) {
      if (!next.some(job => job.id === id)) next.push({...unlisted, id});
    }
    // A quick action can end before any read sees it running.
    const ended = next.filter(job => !job.live &&
      (jobs.find(old => old.id === job.id)?.live ?? open.includes(job.id)));
    // Say so unless its panel or its own form shows the result. A panel can close during the read.
    const watched = id => id === current || observers.has(id) || followers.has(id);
    unseen = [...unseen, ...ended.map(job => job.id).filter(id => !watched(id))].slice(-3);
    jobs = next;
    for (const [id, draft] of answers) {
      const job = jobById(id);
      if (!job?.live || job.question?.id !== draft.question) answers.delete(id);
    }
    failures = 0;
    showPanel();
    const over = ended.find(job => job.id === current);
    if (over && dialog.open && settledWell(over) && !observers.has(over.id) && !followers.has(over.id)) finish(over);
    changed();
    for (const [id, show] of observers) {
      const job = jobById(id);
      if (!job || !open.includes(id)) continue;
      if (!job.live) observers.delete(id);
      show(job);
    }
    if (ended.length) settled();
    for (const [id, resolve] of followers) {
      const job = jobs.find(item => item.id === id && !item.live);
      if (job && followers.delete(id)) resolve(job);
    }
  } catch {
    failures += 1;
  }
  showStrip();
  clearTimeout(timer);
  const busy = observers.size || dialog.open || jobs.some(job => job.live);
  timer = setTimeout(poll, busy && !document.hidden ? 1200 : 8000);
}

const conversations = new Set();
export async function openJob(id, conversation = false) {
  if (conversation) conversations.add(id);
  // Opening a different action from the side panel must restore its own focus mode.
  if (dialog.open && current !== id) dialog.close();
  remember(id);
  dialog.dataset.job = id;
  seen(id);
  drawn = {strip: drawn.strip};
  for (const part of body.children) part.replaceChildren();
  screenPane.replaceChildren();
  if (!dialog.open) {
    conversation = conversations.has(id);
    try { conversation ||= Boolean(sessionStorage.getItem("ask-" + id)); } catch { /* Use the full panel. */ }
    if (conversation && matchMedia("(min-width: 1100px)").matches && !document.querySelector("dialog:modal")) dialog.show();
    else dialog.showModal();
  }
  showPanel();
  await poll();
}

// Resolve with the finished action, whether or not its panel stays open. The caller shows how it
// ended, so the panel closes unless it holds the reason for a failure.
export async function follow(id) {
  const ended = new Promise(resolve => followers.set(id, resolve));
  await openJob(id);
  const job = await ended;
  if (settledWell(job) && current === id) leave();
  return job;
}

// The page refreshes its evidence once an action ends, never on every tick.
export async function watchJobs(on) {
  settled = on.ended;
  changed = on.changed;
  warned = on.warned;
  await poll();
  let saved;
  try { saved = sessionStorage.getItem("wade-job"); } catch { /* Storage is optional. */ }
  if (jobs.some(job => job.id === saved && job.live)) await openJob(saved);
}

// Say at once that someone left or came back. A read under way still holds the earlier answer.
async function look() {
  if (reading) await reading.catch(() => {});
  if (jobs.some(job => job.live) || !document.hidden) poll();
}
document.addEventListener("visibilitychange", look);
addEventListener("blur", look);
addEventListener("focus", look);

// One choice for every action, offered where someone is about to leave one alone.
let notify = document.documentElement.dataset.notify;
function notices() {
  const said = muted("");
  said.setAttribute("role", "status");
  return div("notify", check(notify === "on", async on => {
    notify = on ? "on" : "off";
    said.textContent = "";
    try { await request("page", {notify: on}); } catch { said.textContent = "Could not save this choice."; }
  }, "Notify me on this computer when an action needs me or ends"), said);
}
$("#job-close").onclick = leave;
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && dialog.open && !document.querySelector("dialog:modal, #chat[open]")) dialog.close();
});

dialog.onclose = () => {
  if (dialog.open) return;
  const id = dialog.dataset.job;
  // A job poll can replace the control that opened the panel.
  const view = $("#view");
  const events = new AbortController();
  const watcher = new MutationObserver(restore);
  const stop = () => { watcher.disconnect(); clearTimeout(timer); events.abort(); };
  const timer = setTimeout(stop, 5000);
  for (const type of ["pointerdown", "keydown", "wheel", "touchstart"]) {
    addEventListener(type, stop, {capture:true, passive:true, signal:events.signal});
  }
  function restore() {
    const field = document.activeElement;
    if (dialog.open || (field !== document.body && field.dataset.returnJob !== id)) return stop();
    const button = [...view.querySelectorAll("[data-return-job]")].find(node => node.dataset.returnJob === id);
    // The immediate job update and the fresh task read may each replace this button.
    if (button && button !== field && !button.matches(":disabled")) button.focus();
  }
  watcher.observe(view, {childList:true, subtree:true, attributes:true, attributeFilter:["disabled"]});
  restore();
  remember(null);
  $("#job-question").replaceChildren();
  drawn = {strip: drawn.strip};
  dialog.classList.remove("with-terminal");
  screenPane.replaceChildren();
  screenPane.hidden = true;
};
