// The tasks of each repository, read from its own tracker.
import {request} from "./api.js";
import {
  action, area, countOf, div, el, field, heading, icon, link, muted, select, sentence, span, status, subhead, tag, textField, when,
} from "./dom.js";
import {away, describe, jobButton, jobById, running, runningTag} from "./jobs.js";
import {begin, hold, launcher, load} from "./launch.js";
import {swap} from "./place.js";
import {prose} from "./rich.js";
import {placeOptions} from "./scope.js";
import {cardFor, go, inView, only, opener, repoMark, repositories, state, strayed, taskLinkMark, wholeCard} from "./state.js";

const shown = {state: "open", filter: ""};
const blank = () => ({project: "", title: "", body: "", labels: "", job: null});
let kept = blank();
let update = () => {};
// The last lists, so that going back shows it while WADE reads the tracker again.
let last = null;
export const forgetTasks = () => { last = null; };
export const taskJobsChanged = () => update();
export const taskProject = () => state.page === "new-task" ? kept.project
  : state.data ? only() : "";
export const leaveTasks = () => { update = () => {}; };

const typed = () => Boolean(kept.title || kept.body || kept.labels);
// A running action holds the text that it was sent. Afterwards only a created task does.
addEventListener("beforeunload", e => {
  const job = jobById(kept.job);
  if (typed() && !(job && (job.live || job.task))) e.preventDefault();
});

export const taskPath = (alias, id, mark = repoMark(alias)) =>
  alias + "/" + encodeURIComponent(id) + (mark ? "/" + mark : "");

function register() {
  return el("section", "panel panel-body", subhead("tasks", "Find your first task"), muted("Register a repository first."),
    action("primary", () => go("settings"), icon("settings"), "Set up a repository"));
}

const names = () => repositories().map(s => s.project);
const listed = project => last?.marks.get(project) === repoMark(project)
  ? last?.pages.find(page => page.project === project) : undefined;

export function tasksPage() {
  if (!repositories().length) return register();
  if (state.data.offline) return muted("Run wade ui online to read your tasks.");
  const list = div("");
  let draw = () => {};
  let rows;
  const show = pages => {
    const node = rows = div("");
    let live;
    draw = () => node.replaceChildren(...taskList(pages, read));
    update = () => {
      const now = JSON.stringify(pages.flatMap(page => page.tasks).map(task => running({key: task.work})).map(job => job && describe(job)));
      if (now === live) return;
      live = now;
      swap(node, draw);
    };
    update();
    return [node];
  };
  const chosen = inView().map(({project}) => project);
  let turn = 0;
  async function read() {
    const mine = ++turn;
    const marks = new Map(chosen.map(name => [name, repoMark(name)]));
    const wanted = JSON.stringify([[...marks], shown.state]);
    list.replaceChildren(...last?.wanted === wanted ? show(last.pages) : [muted("Reading tasks…")]);
    // One tracker that fails must not hide the tasks of the others.
    const pages = await Promise.all(chosen.map(project => request("tasks", {action: "list", project, mark: marks.get(project), state: shown.state})
      .catch(error => ({project, tasks: [], problem: error.cause === "workflow" ? error.message : "Could not read this."}))));
    if (mine !== turn || !list.isConnected) return;
    // Replacing identical rows could swallow a click or a scroll that is under way.
    const same = rows?.isConnected && last?.wanted === wanted && JSON.stringify(last.pages) === JSON.stringify(pages);
    last = {wanted, marks, pages};
    if (!same) swap(list, () => list.replaceChildren(...show(pages)));
  }
  const filter = textField(shown.filter, value => { shown.filter = value; draw(); });
  filter.type = "search";
  const exact = textField("", () => {});
  exact.required = true;
  exact.placeholder = "Task ID";
  const open = () => { if (exact.reportValidity()) go("task/" + taskPath(chosen[0], exact.value.trim())); };
  exact.onkeydown = e => { if (e.key === "Enter") open(); };
  // The page has to hold the list before an answer may replace it.
  queueMicrotask(read);
  return div("stack", div("between", muted("Pick a task to plan or start, or write a new one."),
    action("primary", () => go("new-task"), icon("task"), "New task")),
  el("section", "panel panel-body plan-form task-filters",
    field("Show", select([["open", "Open tasks"], ["closed", "Closed tasks"], ["all", "All tasks"]], shown.state,
      value => { shown.state = value; read(); })),
    field("Filter this list", filter),
    // An ID alone names no repository.
    chosen.length === 1 && div("form-field", field("Open by ID", exact), action("secondary", open, "Open"))), list);
}

function taskList(pages, again) {
  const several = pages.length > 1;
  const failed = pages.filter(page => page.problem).map(({project, problem}) => div("callout",
    el("p", "gap", (several ? project + " · " : "") + problem), action("text-button", again, "Try again")));
  const tasks = pages.flatMap(({project, tasks}) => tasks.map(task => ({project, ...task})));
  const read = pages.filter(page => !page.problem);
  if (!read.length) return failed;
  // Each tracker sorts its own tasks. Together, the latest change comes first.
  if (several) tasks.sort((a, b) => (Date.parse(b.updated) || 0) - (Date.parse(a.updated) || 0));
  const from = several ? countOf(read.length, "repository").replace(/ys$/, "ies") + " · Latest change first" : read[0].tracker;
  if (!tasks.length) return [...failed, div("panel panel-body", el("h2", "", "No tasks here"), muted(from))];
  const search = shown.filter.trim().toLowerCase();
  const found = tasks.filter(task => [task.id, task.label, task.title, task.project, ...task.labels]
    .some(text => text.toLowerCase().includes(search)));
  const long = read.filter(page => page.more).map(page => page.project);
  const more = long.length && (several ? " · Not every task of " + long.join(", ") : " · The first " + tasks.length)
    + ". Press / to open any other task by its ID.";
  return [...failed, muted(from + (more || "")),
    div("panel list", ...found.length ? found.map(task => taskRow(task.project, task, several))
      : [div("panel-body", muted("None of these tasks match." + (long.length ? " Press / to open an older one by its ID." : "")))])];
}

// Notes that WADE's tools leave on a task. They say nothing about the work itself.
const internal = /^(planned|implemented|review-addressed)-(by|model):/i;
const labelTag = name => tag(/^complexity:\s*\S/i.test(name)
  ? sentence(name.replace(/^complexity:\s*/i, "").replace(/[-_]/g, " ").toUpperCase()) : name);
const shownLabels = labels => labels.filter(name => !internal.test(name));
const MOST_LABELS = 3;
function labelTags(labels) {
  const kept = shownLabels(labels);
  const rest = kept.slice(MOST_LABELS);
  const more = rest.length > 0 && tag("+" + rest.length);
  if (more) more.title = rest.join(", ");
  return [...kept.slice(0, MOST_LABELS).map(labelTag), more];
}

function taskRow(project, task, several) {
  const job = running({key: task.work});
  return opener("work", "task/" + taskPath(project, task.id), span("badge" + (job ? " live" : ""), icon(job ? "refresh" : task.state === "closed" ? "check" : "task")),
    span("summary", span("work-title", task.title),
      span("meta", runningTag(job), several && span("repo", project), span("repo", task.label), task.state === "closed" && tag("Closed"),
        cardFor(task.work) && tag("In Today", "teal"), ...labelTags(task.labels),
        task.updated && muted(when(task.updated)))), icon("right"));
}

export function taskPage(alias, id, mark = taskLinkMark(alias)) {
  if (mark !== repoMark(alias)) {
    heading("Task");
    return muted("This task link belongs to an earlier repository. Open Tasks to choose again.");
  }
  // The list or Today may know the title already. The tracker confirms it.
  const known = listed(alias)?.tasks.find(task => task.id === id);
  // Another repository can have its PR and a tracker without this task.
  const card = state.data.cards.find(({work}) => work.task?.key.task_id === id && work.parts[alias]?.lists);
  const observed = card?.work.parts[alias]?.task || card?.work.task;
  heading(known?.title || observed?.title || "Task");
  const body = div("", muted("Reading this task…"));
  load(body, "tasks", {action: "read", project: alias, mark, task: id || ""}, page => [drawTask(page)]);
  return body;
}

function drawTask({project, tracker, task, url, body, depends_on: needs, target}) {
  heading(task.title);
  const card = wholeCard(task.work);
  const busy = card?.work.local.some(row => row.project === project && row.delivery);
  const next = el("section", "panel panel-body");
  const today = tone => action(tone, () => go("work/" + card.key), icon("today"), "Open in Today");
  const plan = () => action("secondary", () => go("plan-task/" + taskPath(project, task.id)), icon("plans"), "Plan first");
  // Offer nothing else while an action already works on this task.
  const inProgress = job => [
    div("between", el("h2", "", away(job) ? "WADE is working on it" : job.label), runningTag(job)),
    muted("WADE is already working on this task."), div("actions", jobButton(job, "primary", "Open", icon("arrow"))),
  ];
  const idle = () => [
    el("h2", "", busy ? "WADE is delivering this task" : target ? "Ready to start" : "This task is closed"),
    ...busy ? [div("actions", today("primary"))]
      : !target ? [muted("Reopen it in the tracker to work on it.")]
        : [launcher(target, JSON.stringify([project, repoMark(project), task.id]), "Start task", "primary", plan()),
          muted("WADE shows the plan, tools and checks first. Nothing starts before you approve it.")],
    ...card && !busy ? [div("actions", today("text-button"))] : [],
  ];
  let live;
  update = () => {
    const job = running({key: task.work});
    const now = JSON.stringify([job?.id, job && describe(job)]);
    if (now === live) return;
    live = now;
    next.replaceChildren(...job ? inProgress(job) : idle());
  };
  update();
  return div("", div("work-head", span("meta", span("repo", project), tag(task.state === "closed" ? "Closed" : "Open"),
    ...shownLabels(task.labels).map(labelTag)), url && div("refs", link(tracker + " · " + task.label, url))),
  div("layout task-layout", el("section", "panel panel-body", subhead("task", "Description"),
    body.trim() ? prose(body) : muted("No description.")),
  el("aside", "rail", next, needs.length > 0 && el("section", "panel panel-body", subhead("link", "Depends on"),
    ...needs.map(ref => muted(ref))))));
}

// The labels that open tasks already use. Typing still works for any other.
function labelField() {
  const names = () => kept.labels.split(",").map(name => name.trim()).filter(Boolean);
  const input = textField(kept.labels, value => { kept.labels = value; draw(); });
  const box = div("label-choices");
  let known = [];
  function draw() {
    const picked = new Set(names());
    box.replaceChildren(...known.map(name => {
      const chip = action("label-choice", () => {
        const on = picked.has(name);
        kept.labels = (on ? names().filter(other => other !== name) : [...names(), name]).join(", ");
        input.value = kept.labels;
        draw();
        [...box.children].find(node => node.textContent === name)?.focus();
      }, name);
      chip.setAttribute("aria-pressed", String(picked.has(name)));
      return chip;
    }));
  }
  const count = tasks => {
    const uses = new Map();
    // A comma separates two labels here, so a name that has one can only be set in the tracker.
    const names = tasks.flatMap(task => shownLabels(task.labels)).filter(name => !name.includes(","));
    for (const name of names) uses.set(name, (uses.get(name) || 0) + 1);
    known = [...uses].sort((a, b) => b[1] - a[1]).slice(0, 12).map(([name]) => name);
    draw();
  };
  const project = kept.project;
  if (!project) return div("", field("Labels", input, "Pick below or type them, separated by commas."), box);
  if (listed(project)) count(listed(project).tasks);
  else {
    request("tasks", {action: "list", project, mark: repoMark(project), state: "open"})
      .then(page => { if (kept.project === project) count(page.tasks); }, () => {});
  }
  return div("", field("Labels", input, "Pick below or type them, separated by commas."), box);
}

export function newTaskPage() {
  if (!repositories().length) return register();
  if (state.data.offline) return muted("Run wade ui online to create a task.");
  // The tracker confirmed it while another page was open.
  if (jobById(kept.job)?.task) kept = blank();
  // A draft stays with its repository while the list shows another one.
  if (!typed()) kept.project = only();
  // Its repository is gone. What someone wrote for it must not move to another one by itself.
  else if (strayed(kept)) kept.project = "";
  kept.mark = repoMark(kept.project);
  const output = status();
  const last = div("");
  const title = textField(kept.title, value => { kept.title = value; });
  title.maxLength = 256;
  title.required = true;
  const text = area(kept.body, 10, value => { kept.body = value; });
  text.maxLength = 64_000;
  let labels = labelField();
  const place = (names().length > 1 || !kept.project) && select(placeOptions(kept.project), kept.project, name => {
    Object.assign(kept, {project: name, mark: repoMark(name)});
    const other = labelField();
    labels.replaceWith(other);
    labels = other;
  });
  if (place) place.required = true;
  const form = el("fieldset", "plan-fields", field("Title", title), field("Description", text),
    labels,
    div("actions", action("primary", () => {
      if (place && !place.reportValidity() || !title.reportValidity()) return;
      begin("tasks", {action: "create", project: kept.project, mark: kept.mark, draft: {title: kept.title, body: kept.body,
        labels: kept.labels.split(",").map(name => name.trim()).filter(Boolean)}}, form, output, kept);
    }, icon("arrow"), "Create task")), muted("WADE shows the tracker and asks before it creates anything."));
  const page = el("section", "panel panel-body plan-form",
    place && field("Repository", place), form, last, output);
  // The task has its own page as soon as the tracker confirms its number.
  update = () => {
    const job = jobById(kept.job);
    if (job && !job.task) hold(form, last, job);
    if (!job?.task || !page.isConnected) return;
    kept = blank();
    const mark = job.marks?.[job.project];
    if (mark) go("task/" + taskPath(job.project, job.task, mark));
    else output.textContent = job.message;

  };
  update();
  return page;
}
