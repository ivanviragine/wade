import {addJobsChanged} from "./add.js";
import {showAlerts} from "./alerts.js";
import {firstMark, firstProject, linked, request} from "./api.js";
import {newsChanged} from "./brief.js";
import {calendarPage} from "./calendar.js";
import {checkPage, recheckResult} from "./check.js";
import {initChat} from "./chat.js";
import {$, action, clock, copyButton, div, el, heading, icon, muted, span, tag} from "./dom.js";
import {coverage, standup} from "./evidence.js";
import {finderChanged, initFinder} from "./find.js";
import {belongs, currentJob, follow, showStrip, watchJobs} from "./jobs.js";
import {arrive, redraw, restorePosition} from "./place.js";
import {projectsJobsChanged, projectsPage} from "./projects.js";
import {drawScope, initScope, nothingHere} from "./scope.js";
import {createSettings} from "./settings.js";
import {cardFor, covers, cut, everything, go, groupOf, issues, missing, narrow, nearby, places, repoMark, repositories, scope, state,
  taskLinkMark, viewed, viewMark, viewName, wholeCard} from "./state.js";
import {askWade, askPage} from "./ask.js";
import {newPlanPage, planJobsChanged, planPage, plansPage, planTaskPage} from "./plans.js";
import {forgetTasks, leaveTasks, newTaskPage, taskJobsChanged, taskPage, taskProject, tasksPage} from "./tasks.js";
import {nameOf, today, waitingElsewhere, workMoved} from "./today.js";
import {syncAccounts, usage} from "./usage.js";
import {jobsChanged, leaveWork, restoreTerminal, workPage} from "./work.js";

// Every start of wade ui has a new address, which no browser connects with the last one. WADE
// keeps the palette and writes it into the document.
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
theme.value = document.documentElement.dataset.palette || "system";
showTheme();
systemDark.onchange = showTheme;
theme.onchange = () => {
  showTheme();
  request("page", {theme: theme.value}).catch(() => { /* The choice still applies in this tab. */ });
};

const view = $("#view");
const notice = $("#notice");
const title = $("#title");
const editor = createSettings({el, div, span, tag, muted, action, icon, copyButton, request, follow, edited(on) {
  const button = $("[data-page=settings]");
  button.classList.toggle("unsaved", on);
  button.title = on ? "Unsaved changes" : "";
}});
const pages = {today, tasks: tasksPage, plans: plansPage, usage: () => usage(ask), settings: () => editor.render(state.data.offline)};

// Pages without a tab of their own, and the tab they belong to.
const parents = {
  work: "today", projects: "today", ask: "today", calendar: "today", check: "today", standup: "today", sources: "today", plan: "plans", "new-plan": "plans", "plan-task": "plans", task: "tasks", "new-task": "tasks",
};
const inside = {
  work: key => {
    const card = cardFor(key);
    // The work gained a task or a PR since this address was made.
    if (card && card.key !== key) history.replaceState(history.state, "", "#/work/" + card.key);
    heading(card ? nameOf(card) : state.data.saved ? "Work" : "Work not found");
    return card ? workPage(card, ask) : muted(state.data.saved ? "Reading your work…"
      : "This work is no longer in the current view. It may be finished, moved or filtered out.");
  },
  ask: () => {
    heading("Assistant");
    return askPage();
  },
  standup: () => {
    heading("Standup");
    return standup();
  },
  sources: () => {
    heading("Sources");
    return coverage();
  },
  projects: () => {
    heading("Projects");
    return projectsPage();
  },
  calendar: () => {
    heading("Calendar");
    return calendarPage();
  },
  check: () => {
    heading("WADE check");
    return checkPage();
  },
  plan: planPage,
  "plan-task": (project, id, mark) => {
    heading("New plan");
    return planTaskPage(project, id, mark);
  },
  task: taskPage,
  "new-task": () => {
    heading("New task");
    return newTaskPage();
  },
  "new-plan": (key, project) => {
    heading("New plan");
    return newPlanPage(key, project);
  },
};

// Back, forward and reload all follow the address. Anything else in it is dropped.
function address() {
  let page, key, more, mark;
  try {
    // A tracker's ID can hold a slash, so each part is encoded on its own.
    if (location.hash.startsWith("#/")) [page, key, more, mark] = location.hash.slice(2).split("/").map(decodeURIComponent);
  } catch { /* A mistyped address opens Today. */ }
  if (location.hash && !page) history.replaceState(history.state, "", "/");
  return Object.hasOwn(parents, page) || Object.hasOwn(pages, page) ? {page, key, more, mark} : {page: "today"};
}

function render() {
  if (!state.data) return;
  if (waiting === again) waiting = null;
  touched = false;
  const {page, key, more, mark} = address();
  const parent = Object.hasOwn(parents, page) && parents[page];
  state.page = page;
  for (const item of document.querySelectorAll("[data-page]")) {
    if (item.dataset.page === (parent || page)) {
      item.setAttribute("aria-current", parent ? "true" : "page");
      heading(item.textContent);
      $("#back").href = "#/" + item.dataset.page;
      $("#back").replaceChildren(icon("back"), item.textContent);
    } else item.removeAttribute("aria-current");
  }
  $("#back").hidden = !parent;
  $("#date").hidden = Boolean(parent) || ["settings", "plans", "tasks"].includes(page);
  $("#ask").hidden = false;
  $("#ask-setup").hidden = page !== "settings";
  leaveWork();
  leaveTasks();
  drawScope();
  const nothing = page !== "usage" && filtered.has(page) && nothingHere();
  if (nothing && page === "standup") heading("Standup");
  if (nothing && page === "sources") heading("Sources");
  // An empty view hides everything, so this is where it matters most that something waits.
  const drawn = nothing && page === "today" ? div("nothing", nothing, waitingElsewhere() || "") : nothing || (parent ? inside[page](key, more, mark) : pages[page]());
  sayOutside(page, key, more);
  // Putting a page back that is already there would drop a click that is just under way.
  if (drawn !== view.firstChild) view.replaceChildren(drawn);
  syncAccounts();
  ask.page();
  // A pull request changed while its own page was open. Only a new reading can rank it again.
  if (page === "today" && state.moved) {
    state.moved = false;
    refresh();
  } else recheck(RETURNED);
}

// These show only what is in view. A form for new work starts with it.
const filtered = new Set(["today", "standup", "sources", "tasks", "plans", "usage"]);
// Work can be shared, so its actions depend on the view as well.
const rescoped = new Set([...filtered, "work", "projects", "new-task", "new-plan", "ask", "settings"]);

// A link still opens work outside the view, and says so.
function sayOutside(page, key, more) {
  const card = page === "work" && cardFor(key);
  const place = card ? places(card.work) : ["task", "plan", "plan-task"].includes(page) ? [key]
    : page === "new-plan" && more ? [more] : [];
  const node = $("#outside");
  node.hidden = !place.length || covers(place);
  if (!node.hidden) node.replaceChildren(icon("sources"), span("", "Outside " + viewName()),
    action("text-button", () => state.showAll(), "Show all repositories"));
}

initScope(() => {
  if (!state.data) return;
  const {page, key, more} = address();
  if (rescoped.has(page)) render();
  else {
    sayOutside(page, key, more);
    if (page === "check") recheckResult();
    planJobsChanged();
    taskJobsChanged();
  }
  // The last reading may have run out of time before it came to these.
  if (page === "today" && !state.data.offline && (state.data.saved || needsPriorityRead())) {
    if ($("#refresh").disabled) priorityReadQueued = true;
    else refresh(true);
  }
});
state.projectsChanged = () => {
  if (!state.data) return;
  accept(state.data);
  redraw(render);
};
if (firstProject) narrow(firstProject === "none" ? {kind: "none", expected: firstMark}
  : {kind: "project", id: firstProject, expected: firstMark});

// Today follows this computer and its trackers while someone can see it. More projects cost
// more of the same hourly allowance at GitHub, so they are read less often.
const RETURNED = 120_000;
const WATCHED = 300_000;
let readAt = 0;
let priorityReadQueued = false;
function needsPriorityRead() {
  return issues().some(source => source.state === "cached" || source.gaps.includes("refresh timed out"));
}
function recheck(age) {
  if (state.page !== "today" || !state.data || document.hidden || $("#refresh").disabled) return;
  if (Date.now() - readAt >= age * Math.max(1, repositories().length / 4)) refresh(true);
}
setInterval(() => recheck(WATCHED), 15_000);
document.addEventListener("visibilitychange", () => recheck(RETURNED));
addEventListener("focus", () => recheck(RETURNED));

window.onhashchange = () => {
  // A missing or rejected link leaves no reading. Pasting its replacement
  // only changes the fragment, so run the private-link startup again.
  if (!state.data && location.hash && !location.hash.startsWith("#/")) {
    location.reload();
    return;
  }
  arrive(render);
  resume();
};
for (const item of document.querySelectorAll("[data-page]")) {
  item.prepend(icon(item.dataset.page));
  item.onclick = () => go(item.dataset.page);
}
$(".brand").onclick = () => {
  go("today");
  render();
};
$("#refresh").prepend(icon("refresh"));
$("#ask-setup").onclick = () => askWade();
// Give the chat the page's identity without scraping a form, private address or terminal.
const ask = initChat((at = scope()) => {
  const {page, key, more, mark} = address();
  const job = currentJob();
  if ($("#job").open && job) return belongs(job, at)
    ? {name: "Action", project: job.projects?.length === 1 ? job.projects[0] : null, subject: job.label}
    : {name: "Action"};
  if ($("#terminal").open) return {name: "Terminal", project: $("#terminal").dataset.project};
  if (page === "settings") return {name: "Settings", ...editor.context()};
  if (page === "work") {
    const card = wholeCard(key);
    if (!card) return {name: "Work"};
    if (!covers(places(card.work), at)) return {name: "Work", project: card.work.project};
    const shown = cut(card, at);
    const checkouts = shown.work.local.map((row, i) => ({
      id: shown.checkouts?.[i], project: row.project, path: row.location.path,
      stage: row.delivery?.phase, pending: row.delivery?.question_action,
      pr: row.delivery?.pr?.number || row.pr?.number,
      label: row.project + " · " + (row.location.branch || row.location.head?.slice(0, 8) || "Detached"),
    })).filter(row => row.id);
    const owners = new Set(checkouts.map(row => row.project));
    // Never preselect the task reader when a different repository has the checkout.
    const project = owners.size > 1 ? null : checkouts[0]?.project || nearby(shown.work, at)[0];
    return {name: "Work", project, subject: shown.subject,
      task: shown.work.task?.key.task_id, pr: shown.work.pulls?.length === 1 ? shown.work.pulls[0].key.number : null, checkouts};
  }
  if (page === "task" || page === "plan-task") return taskLinkMark(key, mark) === repoMark(key)
    ? {name: "Task", project: key, task: more, subject: title.textContent, project_tracker: true} : {name: "Task"};
  if (page === "plan") return {name: "Plan", project: key, subject: title.textContent};
  if (page === "tasks" || page === "new-task") return {name: title.textContent, project: taskProject(), project_tracker: true};
  return {name: title.textContent, project: filtered.has(page) && scope().kind === "repo" && !missing() ? scope().id : null};
});
$("#refresh").onclick = () => {
  if (state.page === "settings" && !editor.reset()) return;
  refresh();
};
initFinder(ask);

const showAge = () => $("#fresh").replaceChildren(state.data.offline ? "Offline " : "Updated ",
  el("time", "", clock(state.data.refreshed)));

// A reading becomes what every page shows.
function accept(next) {
  state.data = next;
  state.moved = false;
  // A new exclusion can apply to a title in the list. On its own page, the list reads itself again.
  if (state.page !== "tasks") forgetTasks();
  state.reports = new Map();
  // Its name says which one it was, if someone deletes it later.
  const group = scope().kind === "project" && groupOf(scope().id);
  if (group) narrow({...scope(), name: group.name});
  drawScope();
  showStrip();
  $("#date").textContent = new Date(next.day + "T12:00:00").toLocaleDateString([], {weekday:"long", month:"long", day:"numeric"});
  notice.textContent = "";
  finderChanged();
}

// Someone can save a project while the sources are being read. The later one of the two counts.
// Someone can also close a tip or "Since you left". A reading from before that still has it.
async function reading(options) {
  for (;;) {
    const {saved} = state;
    let {closed} = state;
    await closed;
    const next = await request("today", options);
    while (closed !== state.closed) {
      closed = state.closed;
      await closed;
      try {
        const told = await request("brief", {});
        if (told.registered === next.brief.registered) next.brief = told;
      } catch { /* It can return with this reading. */ }
    }
    if (saved === state.saved) return next;
    if (state.saved.registered === next.projects?.registered) return {...next, projects: state.saved};
    // A name can stand for another repository by now, so both must come from one reading.
  }
}

// What this computer already knows fills the page at once. The full reading follows behind it.
async function glance() {
  if (!linked()) return;
  $("#fresh").textContent = "Updating…";
  try {
    accept(await reading({saved: true}));
    readAt = Date.now(); // The full reading comes next. Drawing this must not ask for another.
    render();
    if (!state.data.saved) showAge();
  } catch { /* The full reading explains what is wrong. */ }
}

// `unasked` is Today's own reading. It never changes a page that someone opened meanwhile.
async function refresh(unasked = false) {
  if (!linked()) {
    view.replaceChildren(muted("Open the private link printed by wade ui in your terminal."));
    $("#refresh").disabled = true;
    return;
  }
  const button = $("#refresh");
  button.disabled = true;
  button.classList.add("busy");
  notice.textContent = "";
  $("#fresh").textContent = "Updating…";
  // The buttons on screen belong to the previous reading. Nobody asked for the one behind a quick start.
  const paused = state.data?.saved ? [] : [...view.querySelectorAll("fieldset:not(:disabled)")];
  for (const area of paused) area.disabled = true;
  readAt = Date.now();
  const quick = state.data?.saved;
  const left = () => unasked && state.page !== "today";
  try {
    // The sources of what is on screen get the time first.
    const next = await reading({first: state.data && !everything() ? viewed() : []});
    if (left()) {
      readAt = 0;
      return showAge();
    }
    const previous = state.data && viewMark();
    accept(next);
    showAge();
    // Membership changes invalidate the old rows even while an input has focus.
    if (previous && previous !== viewMark()) again();
    else if (!(quick && touched)) whenFree(again);
  } catch (error) {
    if (left()) return showAge();
    // Individual stale feeds still have a timestamp. A failed snapshot has no
    // verified scope, so its previous work and reports must go away together.
    state.data = null;
    finderChanged();
    showStrip();
    state.reports = new Map();
    $("#outside").hidden = $("#ask").hidden = $("#ask-setup").hidden = true;
    drawScope();
    $("#fresh").textContent = "";
    title.textContent = "Today";
    leaveWork();
    forgetTasks();
    view.replaceChildren();
    syncAccounts();
    notice.textContent = error.message === "link" ? "Open the current private link from your terminal."
      : "Refresh failed. Retry or check wade status in the terminal.";
  } finally {
    for (const area of paused) area.disabled = false;
    for (const chat of document.querySelectorAll("[data-chat]")) chat.disabled = !state.data;
    button.disabled = false;
    button.classList.remove("busy");
    const queued = priorityReadQueued;
    priorityReadQueued = false;
    if (queued && state.page === "today" && state.data && needsPriorityRead()) refresh(true);
  }
}
state.refresh = () => refresh();

// Never draw the page again under someone who is filling in a field.
let waiting = null;
function whenFree(next) {
  const field = document.activeElement;
  const typing = view.contains(field) && field.matches("textarea, select, input:not([type=checkbox])");
  waiting = typing ? next : null;
  if (!typing) next();
}
const resume = () => { if (waiting) whenFree(waiting); };
// The next click can be this form's own button. Let it land before the page is drawn again.
view.addEventListener("focusout", () => setTimeout(resume, 500));
const again = () => redraw(render);
let touched = false; // Since this page was drawn.
view.addEventListener("input", () => { touched = true; });
// An action ended somewhere.
const settled = () => whenFree(() => refresh());

async function boot() {
  // A slow tracker must not hold back an action that waits for an answer.
  const watching = watchJobs({
    ended: settled, warned: alerts => showAlerts(alerts, ask),
    changed: () => {
      jobsChanged();
      planJobsChanged();
      taskJobsChanged();
      addJobsChanged();
      if (state.data && state.page === "projects") projectsJobsChanged();
      if (state.data && state.page === "today" && workMoved()) redraw(render);
      else newsChanged();
    },
  });
  await glance();
  if (!state.data || state.data.saved) await refresh();
  restorePosition();
  await watching;
  await restoreTerminal();
}

boot();
