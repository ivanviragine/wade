// The tasks of each repository, read from its own tracker.
import {
  action, area, div, el, field, heading, icon, link, muted, select, span, status, subhead, tag, textField, when,
} from "./dom.js";
import {describe, jobById, openJob, running, runningTag} from "./jobs.js";
import {begin, hold, launcher, load} from "./launch.js";
import {swap} from "./place.js";
import {cardFor, go, opener, projects, state} from "./state.js";

const shown = {project: "", state: "open", filter: ""};
const blank = () => ({project: "", title: "", body: "", labels: "", job: null});
let kept = blank();
let update = () => {};
// The last list, so that going back shows it while WADE reads the tracker again.
let last = null;
export const forgetTasks = () => { last = null; };
export const taskJobsChanged = () => update();
export const taskProject = () => state.page === "new-task" ? kept.project : shown.project;
export const leaveTasks = () => { update = () => {}; };

const typed = () => Boolean(kept.title || kept.body || kept.labels);
// A running action holds the text that it was sent. Afterwards only a created task does.
addEventListener("beforeunload", e => {
  const job = jobById(kept.job);
  if (typed() && !(job && (job.live || job.task))) e.preventDefault();
});

export const taskPath = (alias, id) => alias + "/" + encodeURIComponent(id);

function register() {
  return el("section", "panel panel-body", subhead("tasks", "Find your first task"), muted("Register a repository first."),
    action("primary", () => go("settings"), icon("settings"), "Set up a project"));
}

const names = () => projects().map(s => s.project);
const registered = name => names().includes(name) ? name : names()[0];
const repository = (project, change) => names().length > 1
  && field("Repository", select(names().map(name => [name, name]), project, change));

export function tasksPage() {
  if (!projects().length) return register();
  if (state.data.offline) return muted("Run wade ui online to read your tasks.");
  const list = div("");
  let draw = () => {};
  let rows;
  const show = page => {
    const node = rows = div("");
    let live;
    draw = () => node.replaceChildren(...taskList(page));
    update = () => {
      const now = JSON.stringify(page.tasks.map(task => running({key: task.work})).map(job => job && describe(job)));
      if (now === live) return;
      live = now;
      swap(node, draw);
    };
    update();
    return [node];
  };
  const read = () => {
    const wanted = shown.project + " " + shown.state;
    list.replaceChildren(...last?.wanted === wanted ? show(last.page) : [muted("Reading tasks…")]);
    load(list, "tasks", {action: "list", project: shown.project, state: shown.state}, page => {
      // Replacing identical rows could swallow a click or a scroll that is under way.
      const same = rows?.isConnected && last?.wanted === wanted && JSON.stringify(last.page) === JSON.stringify(page);
      last = {wanted, page};
      return same ? null : show(page);
    });
  };
  const filter = textField(shown.filter, value => { shown.filter = value; draw(); });
  filter.type = "search";
  shown.project = registered(shown.project);
  const place = repository(shown.project, name => { shown.project = name; read(); });
  const exact = textField("", () => {});
  exact.required = true;
  exact.placeholder = "Task ID";
  const open = () => { if (exact.reportValidity()) go("task/" + taskPath(shown.project, exact.value.trim())); };
  exact.onkeydown = e => { if (e.key === "Enter") open(); };
  read();
  return div("stack", div("between", muted("Pick a task to plan or start, or write a new one."),
    action("primary", () => go("new-task"), icon("task"), "New task")),
  el("section", "panel panel-body plan-form task-filters", place,
    field("Show", select([["open", "Open tasks"], ["closed", "Closed tasks"], ["all", "All tasks"]], shown.state,
      value => { shown.state = value; read(); })),
    field("Filter this list", filter),
    div("form-field", field("Open by ID", exact), action("secondary", open, "Open"))), list);
}

function taskList({project, tracker, tasks, more}) {
  if (!tasks.length) return [div("panel panel-body", el("h2", "", "No tasks here"), muted(tracker))];
  const search = shown.filter.trim().toLowerCase();
  const found = tasks.filter(task => [task.id, task.label, task.title, ...task.labels]
    .some(text => text.toLowerCase().includes(search)));
  return [muted(tracker + (more ? " · The first " + tasks.length + ". Open any other task by its ID." : "")),
    div("panel list", ...found.length ? found.map(task => taskRow(project, task))
      : [div("panel-body", muted(more ? "None of these " + tasks.length + " tasks match. Open an older one by its ID." : "None of these tasks match."))])];
}

function taskRow(project, task) {
  const job = running({key: task.work});
  return opener("work", "task/" + taskPath(project, task.id), span("badge", icon(job ? "refresh" : "task")),
    span("summary", span("work-title", task.title),
      span("meta", runningTag(job), span("repo", task.label), task.state === "closed" && tag("Closed"),
        cardFor(task.work) && tag("In Today", "teal"), ...task.labels.map(name => tag(name)),
        task.updated && muted(when(task.updated)))), icon("right"));
}

export function taskPage(alias, id) {
  const body = div("", muted("Reading this task…"));
  load(body, "tasks", {action: "read", project: alias, task: id || ""}, page => [drawTask(page)]);
  return body;
}

function drawTask({project, tracker, task, url, body, depends_on: needs, target}) {
  heading(task.title);
  const card = cardFor(task.work);
  const busy = card?.work.local.some(row => row.delivery);
  const next = el("section", "panel panel-body");
  const today = tone => div("actions", action(tone, () => go("work/" + card.key), icon("today"), "Open in Today"));
  // Offer nothing else while an action already works on this task.
  const inProgress = job => [
    div("between", el("h2", "", job.label), runningTag(job)), muted("WADE is already working on this task."),
    div("actions", action("primary", () => openJob(job.id), icon("arrow"), job.question ? "Answer" : "Open")),
  ];
  const idle = () => [
    ...card ? [el("p", "", busy ? "WADE is already delivering this task." : "This task is part of today's work."),
      today(busy ? "primary" : "secondary")] : [],
    ...!target ? [muted("This task is closed. Reopen it in the tracker to work on it.")] : busy ? []
      : [launcher(target, project + " " + task.id, "Start task"),
        div("actions", action("secondary", () => go("plan-task/" + taskPath(project, task.id)), icon("plans"), "Plan first")),
        muted("WADE shows the plan, tools and checks first. Nothing starts before you approve it.")],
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
    ...task.labels.map(name => tag(name))), url && div("refs", link(tracker + " · " + task.label, url))),
  div("layout", div("stack", next, el("section", "panel panel-body", subhead("task", "Description"),
    body.trim() ? el("p", "prose", body) : muted("No description."))),
  needs.length > 0 && el("aside", "rail", el("section", "panel panel-body", subhead("link", "Depends on"),
    ...needs.map(ref => muted(ref))))));
}

export function newTaskPage() {
  if (!projects().length) return register();
  if (state.data.offline) return muted("Run wade ui online to create a task.");
  // The tracker confirmed it while another page was open.
  if (jobById(kept.job)?.task) kept = blank();
  // A draft stays with its repository while the list shows another one.
  kept.project = registered(typed() ? kept.project : shown.project);
  const output = status();
  const last = div("");
  const title = textField(kept.title, value => { kept.title = value; });
  title.maxLength = 256;
  title.required = true;
  const text = area(kept.body, 10, value => { kept.body = value; });
  text.maxLength = 64_000;
  const form = el("fieldset", "plan-fields", field("Title", title), field("Description", text),
    field("Labels", textField(kept.labels, value => { kept.labels = value; }), "Separate them with commas."),
    div("actions", action("primary", () => {
      if (!title.reportValidity()) return;
      begin("tasks", {action: "create", project: kept.project, draft: {title: kept.title, body: kept.body,
        labels: kept.labels.split(",").map(name => name.trim()).filter(Boolean)}}, form, output, kept);
    }, icon("arrow"), "Create task")), muted("WADE shows the tracker and asks before it creates anything."));
  const page = el("section", "panel panel-body plan-form",
    repository(kept.project, name => { kept.project = name; }), form, last, output);
  // The task has its own page as soon as the tracker confirms its number.
  update = () => {
    const job = jobById(kept.job);
    if (job && !job.task) hold(form, last, job);
    if (!job?.task || !page.isConnected) return;
    kept = blank();
    go("task/" + taskPath(job.project, job.task));
  };
  update();
  return page;
}
