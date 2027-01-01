// Start a task, or deliver work that already exists. A launch asks for approval in its own panel.
import {request} from "./api.js";
import {
  action, check, combo, copyButton, countOf, div, el, factList, field, icon, link, muted, select, short, span, status,
  subhead, textField,
} from "./dom.js";
import {changedFile, counts} from "./diff.js";
import {jobById, openJob} from "./jobs.js";
import {outline} from "./outline.js";
import {swap} from "./place.js";
import {prose} from "./rich.js";
import {covers, everything, go, only, repoMark, state, strayed, viewMark} from "./state.js";

const problem = error => error.cause === "workflow" ? error.message
  : "WADE did not confirm this. Refresh before trying again.";

// Each new task or plan belongs to a registration. Never move a named draft when the view changes.
export function creationDrafts(kind, blank, typed) {
  const drafts = new Set();
  let current;
  const saved = draft => jobById(draft.job)?.[kind];
  const pending = draft => typed(draft) && !saved(draft) && !jobById(draft.job)?.live;
  const visible = draft => draft.project ? covers([draft.project]) && !strayed(draft)
    : draft.scope === viewMark();
  const recoverable = draft => everything() && pending(draft) && (strayed(draft) || !draft.project);
  addEventListener("beforeunload", event => {
    if ([...drafts].some(pending)) event.preventDefault();
  });
  function open(project) {
    for (const draft of drafts) {
      if (saved(draft) || (draft !== current && !typed(draft) && !draft.job)) drafts.delete(draft);
    }
    if (project === undefined) {
      if (drafts.has(current) && visible(current) && (typed(current) || current.job || current.explicit)) return current;
      // A removed registration leaves its text recoverable, with no destination or old choices.
      if (drafts.has(current) && recoverable(current)) {
        Object.assign(current, {project: "", mark: null, scope: viewMark(), assignment: {},
          base: "", recipe: "", publish: false, drafts: false});
        return current;
      }
      project = only();
    }
    current = [...drafts].find(draft => draft.project === project && visible(draft));
    if (!current) {
      current = {...blank(), project, mark: repoMark(project), scope: viewMark()};
      drafts.add(current);
    }
    return current;
  }
  function summary(draft) {
    const text = (draft.title || draft.brief || draft.body || draft.text || draft.labels || draft.options || "")
      .trim().replace(/\s+/g, " ");
    return text.length > 80 ? text.slice(0, 79) + "…" : text;
  }
  function choose(draft, project) {
    if (!draft.project && typed(draft)) {
      const other = [...drafts].find(item => item !== draft && item.project === project &&
        visible(item) && !saved(item) && (typed(item) || item.job));
      if (!other) {
        Object.assign(draft, {project, mark:repoMark(project), explicit:true});
        return draft;
      }
      if (!window.confirm("Open the existing " + kind + " draft for " + project + "?\n" +
        summary(other) + "\n\nYour current draft will stay in this tab without a repository.")) return draft;
    }
    const next = open(project);
    next.explicit = true;
    return next;
  }
  function rows() {
    return [...drafts].filter(draft => (visible(draft) && pending(draft)) || recoverable(draft)).map(draft =>
      draftRow(kind, visible(draft) ? draft.project : "", () => { current = draft; go("new-" + kind); }, () => drafts.delete(draft), summary(draft)));
  }
  return {open, choose, rows, remove: draft => drafts.delete(draft)};
}

export function draftRow(kind, destination, resume, discard, summary = "") {
  const row = div("panel panel-body between draft-row",
    div("", el("strong", "", (kind === "task" ? "Task" : "Plan") + " draft · " + (destination || "Choose a repository")),
      summary && div("", summary),
      muted("Only in this tab. Reloading clears this draft.")),
    div("actions", action("secondary", resume, "Resume draft"), action("text-button", () => {
      if (!window.confirm("Discard this " + kind + " draft?")) return;
      discard();
      row.remove();
    }, "Discard")));
  return row;
}

// User choices stay in the tab, separate from any text sent to the assistant.
export const userIds = text => text.trim() ? text.split(",").map(id => id.trim()) : [];
export const assignmentDraft = choice => choice.clear ? {assignees: []}
  : choice.users?.trim() ? {assignees: userIds(choice.users)} : {};

export function assigneeField(project, mark, choice) {
  const box = div("stack");
  box.hidden = true;
  if (project && mark && project !== "@wade" && state.data && !state.data.offline && mark === repoMark(project)) {
    request("tasks", {action: "options", project, mark}).then(options => {
      if (!options.assignment) return;
      const users = textField(choice.users || "", value => { choice.users = value; }, "me");
      users.disabled = Boolean(choice.clear);
      box.append(field("Assignees", users, "Defaults to me. Separate ClickUp user IDs with commas."),
        check(Boolean(choice.clear), on => { choice.clear = on; users.disabled = on; }, "Leave unassigned"));
      box.hidden = false;
    }, () => {}); // The creation job always shows the actual destination and assignees.
  }
  return box;
}

// WADE checks the request and opens the action, or hands over the command to run yourself.
export async function begin(route, payload, form, output, kept) {
  let sent = false;
  form.disabled = true;
  output.className = "muted";
  output.textContent = "Checking…";
  try {
    const result = await request(route, payload);
    if (result.job) {
      if (kept) kept.job = result.job;
      sent = Boolean(kept);
      output.textContent = "";
      openJob(result.job, route === "ask" && payload.action === "ask");
    } else {
      output.className = "callout";
      output.replaceChildren(el("p", "", result.message), el("code", "", result.command),
        copyButton(result.command, "Copy command"));
    }
  } catch (error) {
    output.className = "gap";
    output.textContent = problem(error);
  } finally {
    form.disabled = sent;
  }
}

// The action has its own copy of this text, so an edit made meanwhile would reach nobody.
export function hold(form, note, job) {
  form.disabled = Boolean(job?.live);
  note.replaceChildren(...job?.live ? [muted("WADE is working with this text."),
    div("actions", action("secondary", () => openJob(job.id), icon("arrow"), "Open"))]
    // A tracker can create a task and lose its answer. Say how an attempt ended before the next one.
    : job ? [el("p", job.state === "stopped" ? "muted" : "gap", job.message)] : []);
}

// Something else is in this place now. An answer on its way no longer belongs here.
export const unload = node => { node.turn = (node.turn || 0) + 1; };

// Draws what a request returns. A page the developer already left stays as it is. So does one
// that already shows this result, which `draw` tells by returning nothing.
export async function load(node, route, payload, draw, reset) {
  unload(node);
  const {turn} = node;
  const current = () => node.isConnected && node.turn === turn;
  try {
    const result = await request(route, payload);
    const parts = current() && draw(result);
    if (parts) swap(node, () => node.replaceChildren(...parts.filter(Boolean)));
  } catch (error) {
    if (!current()) return;
    node.replaceChildren(el("p", "gap", error.cause === "workflow" ? error.message : "Could not read this."),
      div("actions", action("text-button", () => load(node, route, payload, draw, reset), "Try again"),
        reset && error.cause === "workflow" && action("text-button", reset, "Start over")));
  }
}

// Refreshing the page data can change the personal tracker or its exclusions.
const taskLists = new WeakMap();
export function openTasks(project, purpose) {
  if (!taskLists.has(state.data)) taskLists.set(state.data, new Map());
  const reads = taskLists.get(state.data);
  const key = purpose + ":" + project;
  if (!reads.has(key)) {
    const reading = request("tasks", {action: "list", project, mark: repoMark(project), state: "open", purpose});
    reads.set(key, reading);
    const expire = () => { if (reads.get(key) === reading) reads.delete(key); };
    reading.catch(expire);
    setTimeout(expire, 60000);
  }
  return reads.get(key);
}

// Offers the open tasks. Until they arrive, or when they cannot, the ID is typed.
export function taskPicker(project, value, change, {purpose = "project", ...options} = {}) {
  let now = value;
  const picker = items => combo(items, now, next => { now = next; change(next); },
    {...options, other: "Other task ID…"});
  const box = div("", picker([]));
  if (project && !state.data.offline) {
    openTasks(project, purpose).then(({tasks}) => {
      const items = tasks.map(task => [task.id, task.label + " · " + task.title]);
      if (!box.contains(document.activeElement)) box.replaceChildren(picker(items));
    }, () => {});
  }
  return box;
}

// Half-made choices survive a refresh. The key names the work, never the button that was clicked.
const drafts = new Map();
function draft(key) {
  if (!drafts.has(key)) {
    drafts.set(key, {open: false, recipe: null, use_brief: false, moves: null, reviewers: "", task: "", title: ""});
  }
  return drafts.get(key);
}
// A recipe or task that no longer exists must not block the form that would replace it.
const restart = (kept, read) => () => {
  Object.assign(kept, {recipe: null, use_brief: false, moves: null, reviewers: "", task: "", title: ""});
  read();
};
const choice = ({recipe, use_brief, moves, reviewers}) => ({recipe, use_brief, moves, reviewers});

// `again` reads the offer for another recipe. Optional actions stay with the launch they belong to.
function choices(view, kept, again) {
  const picked = new Set(view.moves.filter(m => kept.moves
    ? kept.moves.some(old => old.when === m.action.when && old.status === m.action.status) : m.automatic));
  // The project can drop a status move after it was chosen here.
  if (kept.moves) kept.moves = [...picked].map(m => m.action);
  if (kept.reviewers !== view.reviewers) kept.reviewers = "";
  if (!view.may_skip_plan) kept.use_brief = false;
  const optional = [
    ...view.moves.map(move => check(picked.has(move), on => {
      if (on) picked.add(move); else picked.delete(move);
      kept.moves = view.moves.filter(m => picked.has(m)).map(m => m.action);
    }, move.text)),
    view.reviewers && check(Boolean(kept.reviewers), on => { kept.reviewers = on ? view.reviewers : ""; },
      "Request " + view.reviewers + " when the PR is ready"),
  ].filter(Boolean);
  const {picture, warnings} = outline(view.stages, {offers: true});
  return [
    field("Recipe", select(view.recipes.map(name => [name, name]), view.recipe, value => {
      Object.assign(kept, {recipe: value, use_brief: false});
      again();
    })),
    view.may_skip_plan && check(view.use_brief, on => { kept.use_brief = on; again(); },
      "Use the task as it is and skip planning"),
    ...view.warnings.map(text => el("p", "gap", text)),
    optional.length > 0 && el("p", "field-name optional", "Optional actions"), ...optional,
    picture, warnings,
    view.facts.length > 0 && el("details", "", el("summary", "", "Every detail"), factList(view.facts)),
  ].filter(Boolean);
}

// `beside` is another way to begin, next to the button that starts the task.
export function launcher(target, key, name, tone = "primary", beside = null) {
  const kept = draft(key);
  const output = status();
  const body = div("");
  const read = () => {
    body.replaceChildren(muted("Reading the recipe and its options…"));
    load(body, "launch", {action: "options", target, recipe: kept.recipe, use_brief: kept.use_brief},
      view => choices(view, kept, read), restart(kept, read));
  };
  const more = el("details", "launch-options", el("summary", "", "Recipe and optional actions"), body);
  more.open = kept.open;
  // Opening it reads the task and its base, so wait until someone asks.
  more.ontoggle = () => {
    kept.open = more.open;
    if (more.open && !body.childElementCount) read();
  };
  const form = el("fieldset", "plan-fields", div("actions", action(tone, () => begin("launch",
    {action: "start", target, choice: choice(kept)}, form, output), icon("arrow"), name), beside), more);
  return div("plan-form", form, output);
}

const lines = (noun, {total, shown}, open) => {
  if (!total) return null;
  const rest = total - shown.length;
  const list = el("details", "", el("summary", "", countOf(total, noun)),
    el("pre", "note", shown.join("\n") + (rest ? "\n… and " + rest + " more in the changes" : "")));
  list.open = open;
  return list;
};

function destination(project, kept, again, output, hint, name) {
  const task = taskPicker(project, kept.task, value => { kept.task = value; },
    {blank: hint || "Keep the current choice", hint});
  const title = textField(kept.title, value => { kept.title = value; }, name);
  title.maxLength = 200;
  return [field("Existing task", task), field("Title for a new task", title),
    div("actions", action("secondary", () => {
      kept.task = kept.task.trim();
      kept.title = kept.title.trim();
      if (kept.task && kept.title) {
        output.className = "gap";
        output.textContent = "Choose an existing task or a title for a new one.";
      } else again();
    }, "Update"))];
}

// WADE cannot deliver it as asked. The task and the recipe are what a developer can change here.
function repair(project, view, kept, again) {
  const output = status();
  if (!view.recipes.includes(kept.recipe)) kept.recipe = null;
  return [el("p", "gap", view.problem), el("fieldset", "plan-fields",
    field("Recipe", select([["", "Repository default"], ...view.recipes.map(name => [name, name])], kept.recipe || "",
      value => Object.assign(kept, {recipe: value || null, use_brief: false}))),
    ...destination(project, kept, again, output, "Existing task ID", "")), output];
}

// The patch can be long, so read it when someone opens it.
function everyLine(ask) {
  const body = div("", muted("Reading the changes…"));
  const box = el("details", "every-line", el("summary", "", "Read every change"), body);
  let started = false;
  box.addEventListener("toggle", () => {
    if (!box.open || started) return;
    started = true;
    load(body, "launch", ask, ({files, more}) => [
      ...files.map(file => changedFile(file.path, counts(file.hunks), async () => ({files: [file]}))),
      more > 0 && muted(countOf(more, "more file") + ". Open the folder in your editor to read them.")].filter(Boolean));
  });
  return box;
}

// Everything the approval will cover. The job reads it again and stops if any of it changed.
function offer(target, view, kept, again) {
  const output = status();
  const read = [kept.task, kept.title].join("\n");
  const other = el("details", "", el("summary", "", "Use another task or title"),
    ...destination(view.project, kept, again, output, view.task ? "" : "Existing task ID", view.proposed?.title || ""));
  other.open = Boolean(kept.task || kept.title);
  const form = el("fieldset", "plan-fields",
    span("meta", span("repo", (view.branch || "Detached") + " → " + view.base), muted(short(view.head)),
      view.pr && link("PR #" + view.pr.split("/").pop(), view.pr)),
    muted(view.published_only
      ? "WADE checks and reviews the published PR. Edits that exist only in this checkout stay out."
      : "WADE copies the final files to its own checkout, then checks and reviews them. This checkout stays as it is."),
    view.stat && muted(view.stat),
    lines("commit", view.commits, true),
    lines("changed file", view.paths, view.paths.total < 15),
    lines("uncommitted change", view.uncommitted, true),
    view.task ? el("p", "callout", view.task) : view.proposed && div("callout",
      el("strong", "", "New task in " + view.proposed.destination), el("p", "", view.proposed.title),
      el("details", "", el("summary", "", "Description"), prose(view.proposed.body)),
      muted("WADE asks before it creates this task, then asks again before the delivery.")),
    other, el("details", "launch-options", el("summary", "", "Recipe and optional actions"),
      ...choices(view.launch, kept, again)),
    everyLine({action: "changes", target, seen: view.seen, task: read.split("\n")[0] || null, title: read.split("\n")[1] || null,
      recipe: kept.recipe, use_brief: kept.use_brief}),
    div("actions", action("primary", () => {
      if ([kept.task.trim(), kept.title.trim()].join("\n") !== read) {
        // The approval covers what this page shows, and it still shows the earlier one.
        output.className = "gap";
        output.textContent = "Update the proposal to use the task or title you typed.";
        return;
      }
      begin("launch", {action: "adopt", target, task: kept.task || null, title: kept.title || null,
        seen: view.seen, choice: choice(kept)}, form, output);
    }, icon("arrow"), "Deliver this work")));
  const options = form.querySelector(".launch-options");
  options.open = kept.options || false;
  options.ontoggle = () => { kept.options = options.open; };
  return [form, output];
}

export function adoption(target, pageKey, project,
  why = "Made these changes outside WADE? It can check, review and open a PR for them.", label = "Deliver this work") {
  const kept = draft(JSON.stringify(["adopt", pageKey, project, repoMark(project)]));
  const box = div("follow-up plan-form");
  const read = () => {
    const body = div("", muted("Reading the changes in this work…"));
    box.replaceChildren(subhead("branch", label), body);
    load(body, "launch", {action: "adoption", target, task: kept.task || null, title: kept.title || null,
      recipe: kept.recipe, use_brief: kept.use_brief},
    view => view.problem ? repair(project, view, kept, read) : offer(target, view, kept, read),
    restart(kept, read));
  };
  const closed = () => box.replaceChildren(
    why && muted(why),
    div("actions", action("secondary", () => { kept.open = true; read(); }, icon("arrow"), label)));
  if (kept.open) queueMicrotask(read);
  else closed();
  return box;
}
