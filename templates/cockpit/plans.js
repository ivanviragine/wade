// Plans say what to build. WADE can review one before any code and create its tasks.
import {
  action, area, combo, check, copyButton, countOf, div, el, field, heading, icon, link, muted, select, span, status, subhead,
  tag, when,
} from "./dom.js";
import {describe, jobById, openJob, planJob} from "./jobs.js";
import {swap} from "./place.js";
import {begin, hold, launcher, load, unload} from "./launch.js";
import {prose} from "./rich.js";
import {placeOptions} from "./scope.js";
import {covers, everything, go, only, opener, repoMark, repositories, state, strayed, taskLinkMark, viewName, wholeCard} from "./state.js";

const levels = {easy: "Easy", medium: "Medium", complex: "Complex", very_complex: "Very complex"};
const stages = {
  planning: ["In progress", "blue"], blocked: ["Needs changes", "amber"], ready: ["Ready", "teal"],
  publishing: ["Tasks incomplete", "amber"], published: ["Tasks created", "teal"],
};

// Unsent text survives a refresh and a visit to another page. A new version never replaces it silently.
const forms = new Map();
const edits = new Map();
let update = () => {};
export const planJobsChanged = () => update();

const typed = kept => Boolean(kept.brief || kept.text || kept.options || (kept.note || "") !== (kept.saved || "")
  || Object.keys({...kept.members, ...kept.levels}).length);
// A running action holds the text that it was sent. Afterwards only the plan does.
const unsaved = (kept, saved) => {
  const job = jobById(kept.job);
  return typed(kept) && !(job && (job.live || job[saved]));
};
addEventListener("beforeunload", e => {
  if ([...forms.values()].some(kept => unsaved(kept, "plan"))
    || [...edits.values()].flatMap(kept => [kept, ...kept.stale]).some(kept => unsaved(kept, "applied"))) {
    e.preventDefault();
  }
});

export function plansPage() {
  const list = div("", muted("Reading your plans…"));
  update = () => {};
  if (!repositories().length) {
    return div("panel panel-body", subhead("plans", "Plan your first change"),
      muted("Register a repository first."),
      action("primary", () => go("settings"), icon("settings"), "Set up a repository"));
  }
  load(list, "plans", {action: "list"}, ({plans, marks}) => {
    const found = plans.filter(plan => covers([plan.project]) && marks[plan.project] === repoMark(plan.project));
    if (!found.length) {
      return [div("panel panel-body", el("h2", "", everything() ? "No plans yet" : "No plans in " + viewName() + " yet"),
        muted("Describe a change. WADE plans it, reviews the plan and can create its tasks."))];
    }
    const rows = div("panel list");
    let drawn;
    update = () => {
      const now = JSON.stringify(found.map(plan => planJob(plan.id)).map(job => job && describe(job)));
      if (now === drawn) return;
      drawn = now;
      swap(rows, () => rows.replaceChildren(...found.map(planRow)));
    };
    update();
    return [rows];
  });
  return div("stack", div("between", muted("Plan a change before anyone writes code."),
    action("primary", () => go("new-plan"), icon("plans"), "New plan")), list);
}

function planRow(plan) {
  const job = planJob(plan.id);
  const {text, tone} = job ? describe(job) : {text: stages[plan.state][0], tone: stages[plan.state][1]};
  return opener("work", "plan/" + plan.project + "/" + plan.id, span("badge", icon("plans")),
    span("summary", span("work-title", plan.title || "Open to read this plan"),
      span("meta", span("repo", plan.project), tag(text, tone),
        plan.tasks > 0 && tag(countOf(plan.tasks, "task")), muted(when(plan.updated)))), icon("right"));
}

// Any task by its exact ID, including one that Today does not show.
export function planTaskPage(alias, task, saved) {
  update = () => {};
  const mark = taskLinkMark(alias, saved);
  if (mark !== repoMark(alias)) return muted("This task link belongs to an earlier repository. Open Tasks to choose again.");
  if (state.data.offline) return muted("Run wade ui online to plan a change.");
  const body = div("", muted("Reading this task…"));
  load(body, "tasks", {action: "read", project: alias, mark, task: task || ""}, page => [page.target
    ? planning("task/" + alias + "/" + page.task.id, alias, page.target) : muted("This task is closed.")]);
  return body;
}

export function newPlanPage(key, alias) {
  update = () => {};
  const card = key && wholeCard(key);
  const control = card?.controls.find(c => c.kind === "plan" && c.project === alias);
  if (state.data.offline) return muted("Run wade ui online to plan a change.");
  if (key && !control) return muted("This task has no plan to start right now. Open it from Today to see why.");
  if (!repositories().length) return plansPage();
  return planning(key ? key + "/" + alias : "", alias, control?.id);
}

// `target` selects the task on the server. Without one, the developer writes the brief.
function planning(id, alias, target) {
  const names = repositories().map(s => s.project);
  const mark = target ? repoMark(alias) : null;
  const formKey = JSON.stringify([id, mark]);
  let kept = forms.get(formKey);
  if (!kept || jobById(kept.job)?.plan) {
    kept = {project: target ? alias : only(), brief: "", base: "", recipe: "", options: "", text: "", publish: false,
      drafts: false, explicit: false, job: null};
    kept.mark = mark;
    forms.set(formKey, kept);
  }
  // Text that someone already wrote stays with its repository.
  if (!target) {
    // Once that one is gone, the text must not move to another one by itself.
    const gone = strayed(kept);
    const same = gone ? "" : kept.project;
    const project = typed(kept) || (kept.explicit && covers([same])) ? same : only();
    // A branch or a recipe of one repository says nothing in another one.
    if (gone || project !== kept.project)
      Object.assign(kept, {project, base: "", recipe: "", publish: false, drafts: false, explicit: false});
    kept.mark = repoMark(project);
  }
  const body = div("", muted(kept.project ? "Reading the choices for this repository…" : "Choose where to plan this change."));
  const last = div("");
  const choose = () => load(body, "plans", {action: "form", project: kept.project, mark: kept.mark, task: target}, info => {
    queueMicrotask(() => update());
    return planForm(info, kept, target);
  });
  const place = !target && (names.length > 1 || !kept.project) && field("Repository", select(placeOptions(kept.project), kept.project,
    name => {
      Object.assign(kept, {project: name, mark: repoMark(name), base: "", recipe: "", publish: false, drafts: false, explicit: true});
      unload(body);
      if (!name) return body.replaceChildren(muted("Choose where to plan this change."));
      body.replaceChildren(muted("Reading the choices for this repository…"));
      choose();
    }));
  if (kept.project) choose();
  // The plan has its own page as soon as WADE saves it, behind the open panel.
  update = () => {
    const job = jobById(kept.job);
    const form = body.querySelector("fieldset");
    if (job && !job.plan && form) hold(form, last, job);
    if (!body.isConnected || !job?.plan) return;
    forms.delete(formKey);
    go("plan/" + job.project + "/" + job.plan);
  };
  return el("section", "panel panel-body plan-form", place, body, last);
}

function planForm(info, kept, target) {
  const output = status();
  const auto = info.recipe ? "Automatic · " + info.recipe : "Automatic";
  const people = muted("");
  const show = () => {
    const chosen = info.recipes.find(r => r.name === (kept.recipe || info.recipe));
    people.textContent = chosen ? "Planner · " + chosen.planner + ". Review · " + chosen.review + "."
      : "The task's complexity decides who plans and reviews.";
  };
  if (!info.recipes.some(r => r.name === kept.recipe)) kept.recipe = "";
  show();
  const base = combo(info.branches, kept.base, value => { kept.base = value; },
    {blank: "Default · " + info.base, hint: info.base, other: "Other branch…"});
  const brief = area(kept.brief, 7, value => { kept.brief = value; });
  brief.maxLength = 64_000;
  const own = el("details", "", el("summary", "", "Use a plan you already have"),
    field("Plan", area(kept.text, 10, value => { kept.text = value; }),
      "Paste one plan, or several with their file names. WADE checks and reviews it without a planner."));
  own.open = Boolean(kept.text);
  const more = el("details", "", el("summary", "", "Base, recipe and approaches"),
    field("Base branch", base),
    field("Recipe", select([["", auto], ...info.recipes.map(r => [r.name, r.name])], kept.recipe,
      value => { kept.recipe = value; show(); })), people,
    info.comitia && field("Approaches to compare",
      area(kept.options, 3, value => { kept.options = value; }), "One per line. You choose after the discussion."));
  more.open = Boolean(kept.base || kept.recipe || kept.options);
  const drafts = check(kept.drafts, on => { kept.drafts = on; }, "Also open an empty draft PR for each task");
  drafts.hidden = !kept.publish;
  const submit = action("primary", () => {
    if (!info.task && !kept.brief.trim() && !kept.text.trim()) return brief.focus();
    begin("plans", {action: "start", project: info.project, mark: kept.mark, task: target, brief: info.task ? "" : kept.brief,
      base: kept.base.trim() || null, recipe: kept.recipe || null,
      options: kept.options.split("\n").map(line => line.trim()).filter(Boolean),
      text: kept.text.trim() ? kept.text : null, publish: kept.publish, drafts: info.drafts && kept.publish && kept.drafts,
    }, form, output, kept);
  }, icon("arrow"), "Plan");
  const form = el("fieldset", "plan-fields",
    info.task ? el("p", "callout", info.task) : field("What should this accomplish?", brief), own, more,
    check(kept.publish, on => { kept.publish = on; drafts.hidden = !on; }, "Ask to create the tasks after the review"),
    info.drafts && drafts, div("actions", submit),
    muted("WADE shows the planner, reviewers and base first. Nothing starts before you approve it."));
  return [form, output];
}

export function planPage(alias, id) {
  update = () => {};
  const body = div("", muted("Reading this plan…"));
  load(body, "plans", {action: "read", project: alias, mark: repoMark(alias), plan: id}, plan => [drawPlan(plan)]);
  return body;
}

// What the developer typed for the version on screen. Text for an older one is offered back.
function unsent(plan) {
  let kept = edits.get(plan.id);
  let stale = kept?.stale || [];
  if (kept && kept.updated !== plan.updated) {
    if (typed(kept)) stale = [...stale, kept];
    kept = null;
  }
  if (!kept) {
    kept = {updated: plan.updated, members: {}, levels: {}, note: plan.note, saved: plan.note, text: "", open: false,
      drafts: false, job: null};
    edits.set(plan.id, kept);
  }
  // An action can own the plan, save a new version and still fail before it uses this text.
  kept.stale = stale.filter(old => !jobById(old.job)?.applied);
  // An action that ended without a new version changed nothing. The text counts as unsent again.
  if (kept.job && jobById(kept.job)?.live === false) kept.job = null;
  return kept;
}

function drawPlan(plan) {
  heading(plan.title);
  const kept = unsent(plan);
  const offers = new Set(plan.offers);
  const target = {mark: repoMark(plan.project), project: plan.project, plan: plan.id, updated: plan.updated};
  const running = div("");
  const main = div("stack");
  const [text, tone] = stages[plan.state];
  const canEdit = offers.has("revise") && !state.data.offline;
  const next = nextStep(plan, kept, offers, target);
  const tasks = div("stack");
  const showTasks = () => {
    const editing = canEdit && kept.open && plan.tasks.length > 0;
    tasks.replaceChildren(...plan.tasks.map(task => planTask(plan, task, kept, editing)),
      ...canEdit ? [revision(plan, kept, target, editing, showTasks)] : []);
    lock();
  };
  // Offer nothing else while an action works on this plan.
  const lock = () => {
    for (const node of main.querySelectorAll("fieldset")) node.disabled = Boolean(planJob(plan.id));
  };
  main.append(running, ...staleText(kept),
    plan.feedback && el("section", "panel panel-body", subhead("fail", "What to change"),
      prose(plan.feedback)), next, tasks);
  showTasks();
  const rail = el("aside", "rail",
    el("section", "panel panel-body", subhead("task", "Brief"), prose(plan.brief),
      plan.approach && el("p", "", "Chosen approach · " + plan.approach)),
    el("section", "panel panel-body", subhead("branch", "Setup"),
      muted("Base · " + plan.base), muted("Recipe · " + plan.recipe), muted("Review · " + plan.review),
      el("details", "", el("summary", "", "Planning checkout"), el("code", "", plan.checkout))),
    (plan.history.length || plan.discussion.length) > 0 && el("section", "panel panel-body", subhead("time", "Rounds"),
      ...plan.history.map(muted),
      plan.discussion.length > 0 && el("details", "", el("summary", "", "Reviewers' discussion"),
        ...plan.discussion.map(line => prose(line, "said")))));
  let drawn;
  update = () => {
    if (!running.isConnected && drawn !== undefined) return;
    const job = planJob(plan.id);
    const shown = job ? JSON.stringify([job.id, describe(job).text, job.message]) : "";
    if (shown === drawn) return;
    drawn = shown;
    lock();
    next.hidden = Boolean(job);
    if (!job) return running.replaceChildren();
    const {text: now, tone: color} = describe(job);
    running.replaceChildren(el("section", "panel panel-body" + (job.question ? " asking" : ""),
      div("between", el("h2", "", job.label), tag(now, color)), job.message && el("p", "prose muted", job.message),
      div("actions", action("primary", () => openJob(job.id), icon("arrow"), job.question ? "Answer" : "Open"))));
  };
  update();
  return div("", div("work-head", span("meta", span("repo", plan.project), tag(text, tone),
    plan.tasks.length > 0 && tag(countOf(plan.tasks.length, "task")), muted("Saved " + when(plan.updated)))),
  div("layout", main, rail));
}

function staleText(kept) {
  // A running action can still use its text. The page reads the plan again once it ends.
  return kept.stale.filter(old => !jobById(old.job)?.live).map(old => staleBox(kept, old));
}

function staleBox(kept, old) {
  const estimates = Object.entries(old.levels).map(([name, level]) => name + " · " + levels[level]).join("\n");
  const parts = [["Pasted plan", old.text], ["Note", old.note !== old.saved && old.note],
    ...Object.entries(old.members), ["Estimates", estimates]].filter(([, text]) => text);
  const box = el("section", "panel panel-body asking", el("h2", "", "This plan changed while you were editing"),
    muted("Your earlier text is below. Copy what you still need into the current version."),
    ...parts.map(([name, text]) => el("details", "", el("summary", "", name), el("pre", "note", text),
      copyButton(text, "Copy text"))),
    div("actions", action("secondary", () => {
      kept.stale = kept.stale.filter(other => other !== old);
      box.remove();
    }, "Discard my earlier text")));
  return box;
}

function nextStep(plan, kept, offers, target) {
  if (plan.delivery) {
    return el("section", "panel panel-body", muted("This plan belongs to a delivery. Continue it from its task in Today."));
  }
  if (state.data.offline || !["continue", "publish"].some(name => offers.has(name))) return div("");
  const output = status();
  const buttons = el("fieldset", "actions");
  const lines = [];
  if (offers.has("continue")) {
    lines.push(muted("The planner continues from the saved plan and the open findings, with the tools you approved."));
    buttons.append(action("primary", () => begin("plans", {action: "continue", ...target}, buttons, output),
      icon("arrow"), "Continue planning"));
  }
  if (offers.has("publish")) {
    const resumed = plan.state === "publishing";
    const missing = plan.tasks.filter(task => !task.task).map(task => task.title);
    const single = !resumed && plan.tasks.some(task => task.target);
    lines.push(resumed
      ? el("p", "gap", missing.length ? "Still missing · " + missing.join(", ")
        : "The tasks exist. Their links or draft PRs still need a check.")
      : muted(single ? "The task already exists. Start it below, or publish the plan with a draft PR."
        : "Nobody else sees this plan until you create its tasks."));
    if (resumed) lines.push(muted("WADE checks what exists and adds only the rest. You can start tasks once all are ready."));
    else if (plan.drafts) {
      buttons.append(check(kept.drafts, on => { kept.drafts = on; }, "Also open an empty draft PR for each task"));
    }
    buttons.append(action(single ? "secondary" : "primary",
      () => begin("plans", {action: "publish", ...target, drafts: kept.drafts}, buttons, output), icon("task"),
      resumed ? "Resume publication" : single ? "Publish this plan" : "Create tasks"));
  }
  return el("section", "panel panel-body", ...lines, buttons, output);
}

// One task is what this page is about. Several are easier to compare while closed.
function fullPlan({title, markdown}, open) {
  const body = markdown.trim().replace(/^# (.+)\n+/, (all, name) => name.trim() === title ? "" : all);
  const box = el("details", "", el("summary", "", "Full plan"), prose(body, "plan-text", {wrapped: true}),
    copyButton(markdown, "Copy plan"));
  box.open = open;
  return box;
}

function planTask(plan, task, kept, editing) {
  const start = task.target && !state.data.offline && !editing
    && launcher(task.target, plan.id + " " + task.filename, "Start implementation");
  const now = kept.members[task.filename] ?? task.markdown;
  const level = kept.levels[task.filename] ?? task.complexity;
  const waits = task.after.length ? "Start after " + task.after.join(", ") + (task.after.length > 1 ? " are" : " is")
    + " closed." : task.depends_on.length > 0 && "Depends on " + task.depends_on.join(", ");
  const input = editing && area(now, Math.min(30, now.split("\n").length + 2), value => {
    if (value === task.markdown) delete kept.members[task.filename];
    else kept.members[task.filename] = value;
  });
  if (input) input.setAttribute("aria-label", "Plan for " + task.title);
  return el("section", "panel panel-body plan-form", subhead("task", task.title),
    span("meta", tag(levels[task.complexity]), span("repo", task.base), task.task && tag(task.task, "teal"),
      task.draft && link("Draft PR", task.draft)),
    waits && muted(waits), start,
    editing ? el("fieldset", "plan-fields", field("Estimate", select(Object.entries(levels), level, value => {
      if (value === task.complexity) delete kept.levels[task.filename];
      else kept.levels[task.filename] = value;
    })), input) : fullPlan(task, plan.tasks.length === 1));
}

// One edited version goes to the reviewers as a whole, like `wade plan --resume ID --from`.
function revision(plan, kept, target, editing, redraw) {
  if (!editing && plan.tasks.length) {
    return div("actions", action("secondary", () => { kept.open = true; redraw(); }, icon("standup"), "Edit this plan"));
  }
  const output = status();
  const pasted = !plan.tasks.length;
  const input = pasted ? area(kept.text, 10, value => { kept.text = value; })
    : area(kept.note, 3, value => { kept.note = value; });
  input.maxLength = pasted ? 4_000_000 : 16_000;
  const send = action(pasted ? "secondary" : "primary", () => {
    if (pasted && !kept.text.trim()) return input.focus();
    const members = plan.tasks.map(task => ({filename: task.filename,
      markdown: kept.members[task.filename] ?? task.markdown, complexity: kept.levels[task.filename] || null}));
    begin("plans", {action: "revise", ...target, ...pasted ? {text: kept.text} : {members, note: kept.note}}, form, output, kept);
  }, icon("check"), pasted ? "Use this plan" : "Review these changes");
  const form = el("fieldset", "plan-fields", field(pasted ? "Use a plan you already have" : "Note for the reviewers", input,
    pasted ? "" : "Explain why a finding does not apply, or leave it empty."),
  muted("The reviewers you approved read the new version. WADE asks before an extra round."),
  div("actions", send, !pasted && action("secondary", () => {
    Object.assign(kept, {open: false, members: {}, levels: {}, note: plan.note});
    redraw();
  }, "Discard changes")));
  return el("section", "panel panel-body plan-form", form, output);
}
