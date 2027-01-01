// The tasks of each repository, read from its own tracker.
import {byTool} from "./ai.js";
import {request} from "./api.js";
import {
  action, area, check, copyButton, countOf, div, el, field, heading, icon, link, muted, select, sentence, span, status, subhead, tag, textField, when,
} from "./dom.js";
import {away, describe, jobButton, jobById, jobsFor, running, runningTag, sessions, waits} from "./jobs.js";
import {assigneeField, assignmentDraft, begin, creationDrafts, hold, launcher, load, userIds} from "./launch.js";
import {swap} from "./place.js";
import {prose} from "./rich.js";
import {placeOptions, show} from "./scope.js";
import {aiSessions} from "./sessions.js";
import {cardFor, cards, go, inView, localStatus, only, opener, repoMark, repositories, state, taskLinkMark, viewMark} from "./state.js";

const defaults = {filter: "", project: "", status: "", priority: "", due: "", kind: "", sort: "updated"};
const ownershipOptions = [
  ["all", "All tasks"], ["assigned", "Assigned to me"], ["created", "Created by me"],
  ["mine", "Assigned to or created by me"], ["unassigned", "Unassigned"],
];
// One personal choice across repositories and cockpit launches. Keep rapid changes in order.
let ownership;
let saving = Promise.resolve(true);
let shown = {};
const blank = () => ({project: "", title: "", body: "", labels: "", assignment: {}, job: null});
let active;
let update = () => {};
// The last lists, so that going back shows it while WADE reads the tracker again.
let last = null;
export const forgetTasks = () => { last = null; };
export const taskJobsChanged = () => update();
export const taskProject = () => state.page === "new-task" ? active?.project
  : state.data ? only() : "";
export const leaveTasks = () => { update = () => {}; };

const typed = kept => Boolean(kept.title || kept.body || kept.labels || kept.assignment.users || kept.assignment.clear);
const drafts = creationDrafts("task", blank, typed);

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
  // Keep the selection when returning from a task, never across different registrations.
  if (shown.scope !== viewMark()) shown = {...defaults, scope: viewMark(), state: "open", limit: 50};
  const list = div("");
  const filters = div("task-facets");
  filters.id = "task-facets";
  const expand = action("text-button task-expand", () => {
    expand.setAttribute("aria-expanded", expand.getAttribute("aria-expanded") !== "true");
  }, "Filters and sort");
  expand.setAttribute("aria-expanded", "false");
  expand.setAttribute("aria-controls", filters.id);
  let draw = () => {};
  const progress = status();
  let reveal = false;
  const notice = status();
  const owner = select(ownershipOptions, ownership ?? "mine", value => {
    ownership = value;
    reveal = false;
    notice.textContent = "";
    draw();
    saving = saving.then(() => request("tasks", {action: "ownership", ownership: value}, {keepalive: true}))
      .then(() => true, () => {
        if (ownership === value) notice.textContent = "Could not save Ownership. This choice applies in this tab only.";
        return false;
      });
  });
  owner.setAttribute("aria-label", "Ownership");
  owner.disabled = true;
  const chosen = inView().map(({project}) => project);
  const show = (pages, retry, loading) => {
    const focused = filters.contains(document.activeElement) && document.activeElement;
    const saved = pages.find(page => page.ownership_filter)?.ownership_filter;
    owner.value = ownership ?? saved ?? "mine";
    owner.disabled = false;
    const tasks = pages.flatMap(({project, tasks}) => tasks.map(task => ({...task, project,
      status: task.status || sentence(task.state.replaceAll("_", " ").toUpperCase())})));
    const choices = (key, sort) => [...new Set(tasks.map(task => task[key]).filter(Boolean))]
      .sort(sort).map(value => [value, value]);
    const byList = pages.map(page => [page.project, page.project + (page.list_name ? " · " + page.list_name : "")]);
    const controls = {};
    function facet(key, title, options) {
      if (!options.some(([value]) => value === shown[key])) {
        if (loading || pages.some(page => page.problem)) options.push([shown[key], shown[key]]);
        else shown[key] = options[0][0];
      }
      controls[key] = select(options, shown[key], value => { shown[key] = value; draw(); });
      controls[key].setAttribute("aria-label", title);
      return field(title, controls[key]);
    }
    const reset = action("text-button", () => {
      Object.assign(shown, defaults);
      filter.value = "";
      for (const [key, control] of Object.entries(controls)) control.value = shown[key];
      draw();
      filter.focus();
    }, "Clear filters");
    filters.replaceChildren(...[
      chosen.length > 1 && facet("project", "List or repository", [["", "All lists"], ...byList]),
      facet("status", "Status", [["", "All statuses"], ...choices("status")]),
      facet("priority", "Priority", [["", "All priorities"], ...choices("priority", byPriority), ["-", "No priority"]]),
      facet("due", "Due date", [["", "Any date"], ["late", "Overdue"], ["today", "Today"],
        ["week", "Next 7 days"], ["none", "No due date"]]),
      facet("kind", "Task type", [["", "All types"], ["is_parent", "Parents"], ["is_subtask", "Subtasks"]]),
      facet("sort", "Sort by", [["updated", "Recently updated"], ["due", "Earliest due"],
        ["priority", "Highest priority"], ["created", "Newest first"], ["title", "Alphabetical"]]),
      reset,
    ].filter(Boolean));
    if (focused) {
      const target = focused.tagName === "BUTTON" ? reset
        : Object.values(controls).find(input => input.getAttribute("aria-label") === focused.getAttribute("aria-label"));
      target?.focus({preventScroll:true});
    }
    const node = div("");
    let live;
    draw = () => {
      reset.disabled = Object.keys(defaults).every(key => shown[key] === defaults[key]);
      const active = Object.keys(controls).filter(key => shown[key] !== defaults[key]).length;
      expand.textContent = "Filters and sort" + (active ? " (" + active + ")" : "");
      node.replaceChildren(...taskList(pages, tasks, {
        again: read, retry, total: chosen.length, loading, ownershipFilter: owner.value, reveal,
        toggle() {
          reveal = !reveal;
          draw();
          node.querySelector(".task-reveal")?.focus({preventScroll:true});
        },
      }));
    };
    update = () => {
      const now = JSON.stringify(pages.flatMap(page => page.tasks).map(task => running({key: task.work})).map(job => job && describe(job)));
      if (now === live) return;
      live = now;
      swap(node, draw);
    };
    update();
    return [node];
  };
  let turn = 0;
  async function read() {
    const mine = ++turn;
    const marks = new Map(chosen.map(name => [name, repoMark(name)]));
    const wanted = JSON.stringify([[...marks], shown.state, shown.limit]);
    const cached = last?.wanted === wanted ? last.pages.filter(page => !page.problem) : [];
    const results = new Map(cached.map(page => [page.project, page]));
    const loading = new Set(chosen);
    const scope = shown.scope;
    const current = () => mine === turn && list.isConnected && scope === viewMark();
    let scheduled = false;
    function redraw() {
      if (scheduled) return;
      scheduled = true;
      requestAnimationFrame(() => {
        scheduled = false;
        if (current()) display();
      });
    }
    const pending = saving;
    let saved = false, previous;
    function display() {
      const pages = chosen.map(name => results.get(name)).filter(Boolean);
      const loaded = pages.filter(page => !page.problem && !loading.has(page.project)).length;
      progress.hidden = chosen.length < 2 || (!loading.size && loaded === chosen.length);
      progress.textContent = progress.hidden ? "" : loaded + " of " + chosen.length + " repositories loaded";
      if (!pages.length) {
        previous = null;
        update = draw = () => {};
        filters.replaceChildren();
        list.replaceChildren(muted("Reading tasks…"));
        return;
      }
      const choice = pages.find(page => !loading.has(page.project) && page.ownership_filter)?.ownership_filter;
      if (choice && saved && pending === saving) ownership = choice;
      // Preserve the mounted rows and controls on identical background reads.
      const snapshot = JSON.stringify([pages, ownership, !pages.some(page => page.tasks.length) && loading.size > 0]);
      if (previous === snapshot) return;
      previous = snapshot;
      last = {wanted, marks, pages};
      swap(list, () => list.replaceChildren(...show(pages, fetchPage, loading.size)));
    }
    async function fetchPage(project) {
      if (!current()) return;
      if (!loading.has(project)) {
        loading.add(project);
        results.delete(project);
        display();
      }
      const page = await request("tasks", {action: "list", purpose: "browse",
        project, mark: marks.get(project), state: shown.state, limit: shown.limit})
        .catch(error => ({project, tasks: [], problem: error.cause === "workflow" ? error.message : "Could not read this."}));
      if (!current()) return;
      loading.delete(project);
      results.set(project, page);
      redraw();
    }
    if (!current()) return;
    display();
    saved = await pending;
    if (current()) chosen.forEach(fetchPage);
  }
  const filter = textField(shown.filter, value => { shown.filter = value; draw(); });
  filter.type = "search";
  filter.placeholder = "Title, exact ID, label or repository";
  const exact = textField("", () => {});
  exact.required = true;
  exact.placeholder = "Task ID";
  const open = () => { if (exact.reportValidity()) go("task/" + taskPath(chosen[0], exact.value.trim())); };
  exact.onkeydown = e => { if (e.key === "Enter") open(); };
  // The page has to hold the list before an answer may replace it.
  queueMicrotask(read);
  const view = select([["open", "Open tasks"], ["snoozed", "Snoozed"], ["closed", "Closed tasks"], ["all", "All tasks"]],
    shown.state, value => { shown.state = value; shown.limit = 50; reveal = false; read(); });
  view.setAttribute("aria-label", "Show");
  return div("stack", ...drafts.rows(), el("section", "panel plan-form task-tools", div("task-filters",
    field("Show", view),
    field("Ownership", owner),
    field("Filter this list", filter),
    // An ID alone names no repository.
    chosen.length === 1 && div("form-field", field("Open by ID", exact), action("secondary", open, "Open")),
    action("primary", () => go("new-task"), icon("task"), "New task")), expand, filters, notice), progress, list);
}

const rank = value => ({Urgent: 0, P0: 0, High: 1, P1: 1, Normal: 2, Medium: 2, P2: 2, Low: 3, P3: 3, P4: 4})[value] ?? (value ? 5 : 6);
const byPriority = (a,b) => rank(a) - rank(b);
const updated = task => Date.parse(task.updated || task.created) || 0;
const by = {
  updated: (a,b) => updated(b) - updated(a),
  created: (a,b) => (Date.parse(b.created) || 0) - (Date.parse(a.created) || 0),
  due: (a,b) => a.due && b.due ? a.due.localeCompare(b.due) : Number(!a.due) - Number(!b.due),
  priority: (a,b) => byPriority(a.priority, b.priority),
  title: (a,b) => a.title.localeCompare(b.title),
};

function dueMatches(task) {
  if (!shown.due) return true;
  if (!task.due) return shown.due === "none";
  const days = (Date.parse(task.due) - Date.parse(state.data.day)) / 86400000;
  if (shown.due === "late") return days < 0 && task.state !== "closed";
  if (shown.due === "today") return days === 0;
  return shown.due === "week" && days >= 0 && days < 7;
}

function owned(who, filter) {
  if (filter === "all") return true;
  // Markdown has no account identities. Keep local task files visible in the default view.
  if (!who) return filter === "mine";
  if (filter === "unassigned") return who.unassigned;
  if (filter === "assigned") return who.assigned_to_me;
  if (filter === "created") return who.created_by_me;
  if (who.assigned_to_me || who.created_by_me) return true;
  return who.assigned_to_me == null || who.created_by_me == null ? null : false;
}

function taskList(pages, tasks, {again, retry, total, loading, ownershipFilter, reveal, toggle}) {
  const several = total > 1;
  const failed = pages.filter(page => page.problem).map(({project, problem}) => div("callout",
    el("p", "gap", (several ? project + " · " : "") + problem), action("text-button", () => retry(project), "Try again")));
  const read = pages.filter(page => !page.problem);
  if (read.some(page => page.snoozed_unavailable)) failed.push(muted("Some snoozed tasks could not be verified."));
  if (!read.length) return failed;
  const from = several ? countOf(read.length, "repository").replace(/ys$/, "ies")
    : [read[0].list_name, read[0].tracker].filter(Boolean).join(" · ");
  if (!tasks.length && loading) return [...failed, muted("Reading tasks…")];
  if (!tasks.length && read.length < total) return [...failed, muted("No tasks in the repositories that loaded.")];
  if (!tasks.length) return [...failed, div("panel panel-body", el("h2", "", shown.state === "snoozed" ? "No snoozed tasks" : "No tasks here"), muted(from))];
  if (!reveal && ownershipFilter !== "all") {
    if (tasks.some(task => !task.ownership)) failed.push(muted(ownershipFilter === "mine"
      ? "Markdown tasks have no ownership information and are included here."
      : "Markdown tasks have no ownership information. Choose All tasks to include them."));
    const unknown = tasks.some(task => owned(task.ownership, ownershipFilter) == null);
    if (unknown) failed.push(muted("Some ownership details are unavailable. Choose All tasks to see the full list."));
  }
  const query = shown.filter.trim();
  const search = query.toLowerCase();
  const matches = tasks.filter(task =>
    (!shown.project || task.project === shown.project) &&
    (!shown.status || task.status === shown.status) &&
    (!shown.kind || task[shown.kind]) &&
    (!shown.priority || (task.priority || "-") === shown.priority) && dueMatches(task) &&
    (!query || task.id === query || task.label === query ||
      [task.title, task.project, task.status, task.priority, ...shownLabels(task.labels)]
        .some(text => text?.toLowerCase().includes(search))));
  const visible = matches.filter(task => owned(task.ownership, ownershipFilter));
  const hidden = matches.length - visible.length;
  const found = reveal ? matches : visible;
  if (hidden || reveal) failed.push(div("between ownership-note",
    muted(reveal ? "Showing all owners in this view. Your preference is unchanged."
      : "Ownership hides " + countOf(hidden, "matching task") + "."),
    action("text-button task-reveal", toggle, reveal ? "Use saved ownership" : "Show all owners here")));
  found.sort((a,b) => by[shown.sort](a,b) || by.updated(a,b));
  const long = read.filter(page => page.more).map(page => page.project);
  const missing = read.filter(page => page.board_unavailable).map(page => page.project);
  const count = span("task-count", el("strong", "", found.length + " of " + countOf(tasks.length, "task")), " · ", from);
  count.setAttribute("role", "status");
  const info = div("between task-results", count, long.length > 0 && div("editor-buttons",
    span("muted", "Partial list for " + long.join(", ")),
    shown.limit < 250 ? action("text-button", () => { shown.limit += 50; again(); }, "Load more")
      : hintById()));
  const columns = div("task-columns task-head", ...["Task", "Status", "Priority", "Due", "Updated"].map(name => span("", name)));
  columns.setAttribute("aria-hidden","true");
  return [...failed, ...missing.length ? [muted("Showing issue states. Board status unavailable for " + missing.join(", ") + ".")] : [],
    info, div("panel list task-list", ...found.length ? [columns, ...found.map(task => taskRow(task.project, task, several, again))]
      : [div("panel-body", muted(hidden ? "No matches for the selected ownership." : "None of these tasks match."), long.length > 0 && hintById())])];
}

const hintById = () => muted("Press / to open another task by ID.");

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

function taskStatus(task) {
  const tone = {blocked:"red", done:"teal", in_progress:"blue", in_review:"violet"}[task.stage];
  const text = task.status || sentence(task.state.replaceAll("_", " ").toUpperCase());
  return tag(text, "task-status " + (task.state === "closed" ? "teal" : tone || ""));
}

function priorityTag(value) {
  const tone = ["red", "amber", "blue", "", ""][rank(value)] || "";
  return span("task-priority " + tone, span("sr", "Priority "), value);
}

function taskDate(task, due) {
  const value = due ? task.due : task.updated;
  if (!value) return span("task-empty", "—");
  const date = new Date(due ? value + "T12:00:00" : value);
  const late = due && value < state.data.day && task.state !== "closed";
  const label = due && value === state.data.day ? "Today" : date.toLocaleDateString([], {
    month:"short", day:"numeric", year:date.getFullYear() === new Date().getFullYear() ? undefined : "numeric",
  });
  const text = el("time", "task-date" + (late ? " overdue" : ""),
    span("date-caption", due ? "Due " : "Updated "), label, late && span("", "Overdue"));
  text.dateTime = value;
  text.title = due ? value : when(value);
  return text;
}

function taskTags(task) {
  return [task.is_parent && tag("Parent", "blue"), task.is_subtask && tag("Subtask", "violet"),
    task.snoozed_until && tag("Snoozed until " + dayLabel(task.snoozed_until), "amber")];
}

const dayLabel = value => new Date(value + "T12:00:00").toLocaleDateString([], {month:"short", day:"numeric"});

function snooze(project, task, again, detail = false) {
  if (task.state === "closed" && !task.snoozed_until) return [];
  const mark = repoMark(project);
  const undo = Boolean(task.snoozed_until);
  const title = undo ? "Restore" : "Snooze";
  const note = status();
  const options = el("fieldset", "task-delay", muted("Only in your Tasks list"),
    action("secondary", () => save("tomorrow"), "Until tomorrow"),
    action("secondary", () => save("week"), "For a week"),
    action("text-button", () => { toggle(false); trigger.focus(); }, "Cancel"));
  options.hidden = true;
  function toggle(open) {
    trigger.setAttribute("aria-expanded", String(open));
    options.hidden = !open;
    if (open) options.querySelector("button").focus();
  }
  const trigger = action(detail ? "secondary" : "task-snooze", () => undo ? save("restore") : toggle(options.hidden),
    icon(undo ? "return" : "time"), detail && title);
  trigger.title = title + " " + task.label;
  trigger.setAttribute("aria-label", trigger.title);
  if (!undo) trigger.setAttribute("aria-expanded", "false");
  async function save(duration) {
    options.disabled = trigger.disabled = true;
    note.textContent = "Saving…";
    try {
      const changed = await request("tasks", {action:"snooze", task:task.id, work:task.work, duration, project, mark});
      forgetTasks();
      if (!note.isConnected || mark !== repoMark(project)) return;
      if (detail) again(changed.until);
      else again();
    } catch (error) {
      note.textContent = error.cause === "workflow" ? error.message : "Could not confirm this change. Refresh Tasks.";
      options.disabled = trigger.disabled = false;
    }
  }
  return [trigger, options, note];
}

// A shared task can already have a checkout in just one of its repositories.
const localRows = (card, project) => card?.work.local.filter(row => row.project === project) || [];

function taskRow(project, task, several, again) {
  const job = running({key: task.work});
  const card = cardFor(task.work);
  const status = task.state !== "closed" && localStatus(localRows(card, project));
  const open = opener("work task-columns", "task/" + taskPath(project, task.id),
    span("summary", span("work-title", task.title),
      span("meta", runningTag(job), several && span("repo", project), span("repo", task.label),
        ...sessions(localRows(card, project), job), ...taskTags(task), card && !job && tag(status || "In Today", status === "Parked" ? "amber" : "teal"), ...labelTags(task.labels))),
    taskStatus(task), task.priority ? priorityTag(task.priority) : span("task-empty", "—"),
    taskDate(task, true), taskDate(task, false), icon("right"));
  return div("row task-line", open, ...snooze(project, task, again));
}

export function taskPage(alias, id, mark = taskLinkMark(alias)) {
  if (mark !== repoMark(alias)) {
    heading("Task");
    return muted("This task link belongs to an earlier repository. Open Tasks to choose again.");
  }
  // The list or Today may know the title already. The tracker confirms it.
  const known = listed(alias)?.tasks.find(task => task.id === id);
  // Another repository can have its PR and a tracker without this task.
  const card = cards({kind: "repo", id: alias}).find(({work}) => work.task?.key.task_id === id && work.parts[alias]?.lists);
  const observed = card?.work.parts[alias]?.task || card?.work.task;
  heading(known?.title || observed?.title || "Task");
  const body = div("", muted("Reading this task…"));
  load(body, "tasks", {action: "read", project: alias, mark, task: id || ""}, page => [drawTask(page)]);
  return body;
}

function assignmentPanel(project, target) {
  const mark = repoMark(project);
  const output = status();
  const add = textField("", () => {}, "me, 123");
  const remove = textField("", () => {}, "456");
  let clear = false;
  const form = el("fieldset", "plan-fields",
    field("Add assignees", add), field("Remove assignees", remove),
    muted("Enter me or ClickUp user IDs separated by commas."),
    check(false, on => { clear = add.disabled = remove.disabled = on; }, "Remove all assignees"),
    action("secondary", () => {
      const assignment = clear ? {clear} : {add: userIds(add.value), remove: userIds(remove.value)};
      begin("tasks", {action: "assign", project, mark, target, assignment}, form, output);
    }, "Review changes"), output);
  return el("details", "panel panel-body", el("summary", "", "Change assignees"), form);
}

function drawTask({project, tracker, task, url, body, depends_on: needs, target, assignment}) {
  heading(task.title);
  const card = cardFor(task.work, {kind: "repo", id: project});
  const local = localRows(card, project);
  const busy = local.some(row => row.delivery);
  const status = localStatus(local);
  const next = el("section", "panel panel-body");
  const today = tone => action(tone, () => {
    // A direct link outside the current view can share its card with an in-view repository.
    if (local.length && !inView().some(item => item.project === project)) show({kind: "repo", id: project});
    go("work/" + card.key);
  }, icon("today"), "Open in Today");
  const plan = () => action("secondary", () => go("plan-task/" + taskPath(project, task.id)), icon("plans"), "Plan first");
  // Offer nothing else while an action already works on this task.
  const inProgress = job => [
    div("between", el("h2", "", away(job) ? "WADE is working on it" : job.label), runningTag(job)),
    !away(job) && !waits(job) && muted("WADE is already working on this task."),
    !away(job) && job.tool && span("meta", byTool(job.tool)),
    div("actions", jobButton(job, "primary", "Open", icon("arrow"))),
  ];
  const idle = () => {
    if (busy || (target && status)) return [
      el("h2", "", busy && status !== "Parked" ? "WADE is delivering this task" : status),
      ...local.filter(row => row.snapshot || row.checkpoint).map(({location}) =>
        muted(location.branch || (location.head ? "Detached at " + location.head.slice(0, 8) : "Detached"))),
      div("actions", today("primary")),
    ];
    return [
      el("h2", "", target ? "Ready to start" : "This task is closed"),
      ...target ? [launcher(target, JSON.stringify([project, repoMark(project), task.id]), "Start task", "primary", plan()),
        muted("WADE shows the plan, tools and checks first. Nothing starts before you approve it.")]
        : [muted("Reopen it in the tracker to work on it.")],
      ...card ? [div("actions", today("text-button"))] : [],
    ];
  };
  let live;
  update = () => {
    const job = running({key: task.work});
    const latest = !job && task.work && jobsFor({key: task.work}).find(item =>
      item.project === project && !away(item) && item.marks?.[project] === repoMark(project));
    const declined = latest?.launch === "declined" && !busy;
    const now = JSON.stringify([job?.id, job && describe(job), declined]);
    if (now === live) return;
    live = now;
    next.replaceChildren(...(job ? inProgress(job) : idle()).filter(Boolean));
    const button = next.querySelector("button.primary");
    if (button && (job || declined)) {
      button.dataset.returnJob = (job || latest).id;
      button.dataset.spot = "launch-" + button.dataset.returnJob;
    }
    if (declined) next.append(muted("Last launch declined. No worktree created."));
  };
  update();
  const delay = div("panel panel-body");
  function drawDelay(until) {
    task.snoozed_until = until;
    delay.replaceChildren(...until ? [muted("Snoozed until " + dayLabel(until))] : [],
      ...snooze(project, task, drawDelay, true));
  }
  drawDelay(task.snoozed_until);
  return div("", div("work-head", span("meta", span("repo", project),
    url ? link(task.label, url) : span("repo", task.label), copyButton(task.id, "Copy ID"), taskStatus(task),
    ...taskTags(task).slice(0, 2),
    task.priority && priorityTag(task.priority), task.due && taskDate(task, true),
    task.created && span("", "Created " + when(task.created)), task.updated && span("", "Updated " + when(task.updated)),
    ...shownLabels(task.labels).map(labelTag)), url && muted(tracker)),
  div("layout task-layout", el("section", "panel panel-body", subhead("task", "Description"),
    body.trim() ? prose(body) : muted("No description.")),
  el("aside", "rail", next, ...local.map(aiSessions), assignment && target && assignmentPanel(project, target), delay, needs.length > 0 && el("section", "panel panel-body", subhead("link", "Depends on"),
    ...needs.map(ref => muted(ref))))));
}

// The labels that open tasks already use. Typing still works for any other.
function labelField(kept) {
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
  return taskForm(drafts.open());
}

function taskForm(kept) {
  active = kept;
  const output = status();
  const last = div("");
  const title = textField(kept.title, value => { kept.title = value; });
  title.maxLength = 256;
  title.required = true;
  const text = area(kept.body, 10, value => { kept.body = value; });
  text.maxLength = 64_000;
  const labels = labelField(kept);
  const users = assigneeField(kept.project, kept.mark, kept.assignment);
  const place = (names().length > 1 || !kept.project) && select(placeOptions(kept.project), kept.project, name => {
    const next = taskForm(drafts.choose(kept, name));
    page.replaceWith(next);
    next.querySelector("select")?.focus({preventScroll:true});
  });
  if (place) place.required = true;
  const form = el("fieldset", "plan-fields", field("Title", title), field("Description", text),
    labels, users,
    div("actions", action("primary", () => {
      if (place && !place.reportValidity() || !title.reportValidity()) return;
      begin("tasks", {action: "create", project: kept.project, mark: kept.mark, draft: {title: kept.title, body: kept.body, ...assignmentDraft(kept.assignment),
        labels: kept.labels.split(",").map(name => name.trim()).filter(Boolean)}}, form, output, kept);
    }, icon("arrow"), "Create task")), muted("WADE shows the tracker and asks before it creates anything."));
  const page = el("section", "panel panel-body plan-form",
    place && field("Repository", place), form, last, output);
  // The task has its own page as soon as the tracker confirms its number.
  update = () => {
    const job = jobById(kept.job);
    if (job && !job.task) hold(form, last, job);
    if (!job?.task || !page.isConnected) return;
    drafts.remove(kept);
    const mark = job.marks?.[job.project];
    if (mark) go("task/" + taskPath(job.project, job.task, mark));
    else output.textContent = job.message;

  };
  update();
  return page;
}
