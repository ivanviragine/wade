import {showAlerts} from "./alerts.js";
import {linked, request} from "./api.js";
import {newsChanged} from "./brief.js";
import {calendarPage} from "./calendar.js";
import {checkPage} from "./check.js";
import {initChat} from "./chat.js";
import {$, action, clock, copyButton, div, el, heading, icon, muted, span, tag} from "./dom.js";
import {coverage, standup} from "./evidence.js";
import {finderChanged, initFinder} from "./find.js";
import {currentJob, follow, watchJobs} from "./jobs.js";
import {arrive, redraw} from "./place.js";
import {createSettings} from "./settings.js";
import {cardFor, chosen, go, projects, state} from "./state.js";
import {askWade, askPage} from "./ask.js";
import {newPlanPage, planJobsChanged, planPage, plansPage, planTaskPage} from "./plans.js";
import {forgetTasks, leaveTasks, newTaskPage, taskJobsChanged, taskPage, taskProject, tasksPage} from "./tasks.js";
import {nameOf, resetToday, today, workMoved} from "./today.js";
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
const pages = {today, tasks: tasksPage, plans: plansPage, usage, settings: () => editor.render(state.data.offline)};

// Pages without a tab of their own, and the tab they belong to.
const parents = {
  work: "today", ask: "today", calendar: "today", check: "today", standup: "today", sources: "today", plan: "plans", "new-plan": "plans", "plan-task": "plans", task: "tasks", "new-task": "tasks",
};
const inside = {
  work: key => {
    const card = cardFor(key);
    // The work gained a task or a PR since this address was made.
    if (card && card.key !== key) history.replaceState(history.state, "", "#/work/" + card.key);
    heading(card ? nameOf(card) : state.data.saved ? "Work" : "Work not found");
    return card ? workPage(card) : muted(state.data.saved ? "Reading your work…"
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
  calendar: () => {
    heading("Calendar");
    return calendarPage();
  },
  check: () => {
    heading("WADE check");
    return checkPage();
  },
  plan: planPage,
  "plan-task": (project, id) => {
    heading("New plan");
    return planTaskPage(project, id);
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
  let page, key, more;
  try {
    // A tracker's ID can hold a slash, so each part is encoded on its own.
    if (location.hash.startsWith("#/")) [page, key, more] = location.hash.slice(2).split("/").map(decodeURIComponent);
  } catch { /* A mistyped address opens Today. */ }
  if (location.hash && !page) history.replaceState(history.state, "", "/");
  return Object.hasOwn(parents, page) || Object.hasOwn(pages, page) ? {page, key, more} : {page: "today"};
}

function render() {
  if (!state.data) return;
  if (waiting === again) waiting = null;
  touched = false;
  const {page, key, more} = address();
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
  $("#filters").hidden = projects().length < 2 || !["today", "standup", "tasks", "plans", "usage"].includes(page);
  $("#ask").hidden = false;
  $("#ask-setup").hidden = page !== "settings";
  leaveWork();
  leaveTasks();
  const drawn = parent ? inside[page](key, more) : pages[page]();
  // Putting a page back that is already there would drop a click that is just under way.
  if (drawn !== view.firstChild) view.replaceChildren(drawn);
  syncAccounts();
  // A pull request changed while its own page was open. Only a new reading can rank it again.
  if (page === "today" && state.moved) {
    state.moved = false;
    refresh();
  } else recheck(RETURNED);
}

// Today follows this computer and its trackers while someone can see it. More projects cost
// more of the same hourly allowance at GitHub, so they are read less often.
const RETURNED = 120_000;
const WATCHED = 300_000;
let readAt = 0;
function recheck(age) {
  if (state.page !== "today" || !state.data || document.hidden || $("#refresh").disabled) return;
  if (Date.now() - readAt >= age * Math.max(1, projects().length / 4)) refresh(true);
}
setInterval(() => recheck(WATCHED), 15_000);
document.addEventListener("visibilitychange", () => recheck(RETURNED));
addEventListener("focus", () => recheck(RETURNED));

window.onhashchange = () => {
  arrive(render);
  resume();
};
for (const item of document.querySelectorAll("[data-page]")) {
  item.prepend(icon(item.dataset.page));
  item.onclick = () => go(item.dataset.page);
}
$(".brand").onclick = () => {
  resetToday();
  go("today");
  render();
};
$("#refresh").prepend(icon("refresh"));
$("#ask-setup").onclick = () => askWade();
// Give the chat the page's identity without scraping a form, private address or terminal.
const ask = initChat(() => {
  const {page, key, more} = address();
  const job = currentJob();
  if ($("#job").open && job) return {name: "Action", project: job.project, subject: job.label};
  if ($("#terminal").open) return {name: "Terminal", project: $("#terminal").dataset.project};
  if (page === "settings") return {name: "Settings", ...editor.context()};
  if (page === "work") {
    const work = cardFor(key)?.work;
    return {name: "Work", project: work?.project, subject: title.textContent,
      task: work?.task?.key.task_id, pr: work?.pulls.length === 1 ? work.pulls[0].key.number : null};
  }
  if (page === "task" || page === "plan-task") return {name: "Task", project: key, task: more, subject: title.textContent, project_tracker: true};
  if (page === "plan") return {name: "Plan", project: key, subject: title.textContent};
  if (page === "tasks" || page === "new-task") return {name: title.textContent, project: taskProject(), project_tracker: true};
  return {name: title.textContent, project: ["today", "standup", "plans", "usage"].includes(page) ? chosen() : null};
});
$("#refresh").onclick = () => {
  if (state.page === "settings" && !editor.reset()) return;
  refresh();
};
$("#repo").onchange = render;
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
  const selector = $("#repo");
  const selected = selector.value;
  selector.replaceChildren(new Option("All repositories", ""), ...projects().map(s => new Option(s.project, s.project)));
  if (projects().some(s => s.project === selected)) selector.value = selected;
  $("#date").textContent = new Date(next.day + "T12:00:00").toLocaleDateString([], {weekday:"long", month:"long", day:"numeric"});
  notice.textContent = "";
  finderChanged();
}

// What this computer already knows fills the page at once. The full reading follows behind it.
async function glance() {
  if (!linked()) return;
  $("#fresh").textContent = "Updating…";
  try {
    accept(await request("today", {saved: true}));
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
  if (!state.data?.saved) for (const area of view.querySelectorAll("fieldset")) area.disabled = true;
  readAt = Date.now();
  const quick = state.data?.saved;
  const left = () => unasked && state.page !== "today";
  try {
    const next = await request("today");
    if (left()) {
      readAt = 0;
      return showAge();
    }
    accept(next);
    showAge();
    // Someone already chose or typed something on the page that opened first. Leave it to them.
    if (!(quick && touched)) whenFree(again);
  } catch (error) {
    if (left()) return showAge();
    // Individual stale feeds still have a timestamp. A failed snapshot has no
    // verified scope, so its previous work and reports must go away together.
    state.data = null;
    finderChanged();
    state.reports = new Map();
    $("#filters").hidden = $("#ask").hidden = $("#ask-setup").hidden = true;
    $("#repo").replaceChildren();
    $("#fresh").textContent = "";
    title.textContent = "Today";
    leaveWork();
    forgetTasks();
    view.replaceChildren();
    syncAccounts();
    notice.textContent = error.message === "link" ? "Open the current private link from your terminal."
      : "Refresh failed. Retry or check wade status in the terminal.";
  } finally {
    for (const chat of document.querySelectorAll("[data-chat]")) chat.disabled = !state.data;
    button.disabled = false;
    button.classList.remove("busy");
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
      if (state.data && state.page === "today" && workMoved()) redraw(render);
      else newsChanged();
    },
  });
  await glance();
  if (!state.data || state.data.saved) await refresh();
  await watching;
  await restoreTerminal();
}

boot();
