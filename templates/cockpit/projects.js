// Repositories that belong together. A project only chooses what the pages show.
import {adding, addPanel, startAdding} from "./add.js";
import {request} from "./api.js";
import {action, check, countOf, div, el, field, icon, muted, span, status, subhead, tag, textField} from "./dom.js";
import {dots, mark, show, tallies} from "./scope.js";
import {go, groupOf, groups, repositories, state, ungrouped} from "./state.js";

const colors = {blue: "Blue", violet: "Violet", teal: "Teal", amber: "Amber", rose: "Rose", lime: "Lime"};
// The open form. It stays while a newer reading draws the page again.
let draft = null;
let draw = () => {};
let counts;
let updates = [];

export function projectsJobsChanged() {
  const next = tallies();
  if (counts === next) return;
  counts = next;
  updates.forEach(update => update());
}

// Another form must not drop what someone typed into this one, or what is still being saved.
const typed = () => JSON.stringify([draft.name, draft.color, [...draft.members].sort()]);
const unsaved = () => Boolean(draft) && (draft.busy || typed() !== draft.typed);
addEventListener("beforeunload", event => { if (unsaved()) event.preventDefault(); });
const mayLeave = () => !unsaved() || !draft.busy && window.confirm("Discard the changes to " + (draft.name || "the new project") + "?");

function begin(group, first) {
  if (!mayLeave()) return;
  const used = groups().map(({color}) => color);
  const free = Object.keys(colors).sort((a, b) => used.filter(c => c === a).length - used.filter(c => c === b).length)[0];
  draft = {id: group?.id || null, name: group?.name || "", color: group?.color || free, busy: false, leaving: false, note: status(),
    was: {name: group?.name, color: group?.color}, before: group?.repositories || [], members: new Set(group?.repositories || first),
    registered: state.data.projects.registered, membership: group?.mark, marks: state.data.marks};
  draft.typed = typed();
  draw();
  document.querySelector(".project-form input")?.focus();
}

function stop() {
  const {id} = draft;
  draft = null;
  draw();
  (document.querySelector(`[data-project="${id}"] .secondary`) || document.querySelector("#title")).focus({preventScroll: true});
}

async function send(change, done) {
  const mine = draft;
  // Whatever someone typed until the answer would be lost.
  mine.busy = true;
  mine.note.textContent = "Saving…";
  draw();
  try {
    const answer = await request("projects", change);
    // A reading that began earlier brings the projects as they were before this.
    state.saved = answer;
    // Its names can stand for other repositories than those of the work on screen. Then read both again.
    const same = state.data?.projects?.registered === answer.registered;
    if (same) state.data.projects = answer;
    if (draft === mine) draft = null;
    // The header and every count follow at once.
    state.projectsChanged();
    if (state.data && !same) state.refresh();
    done?.(answer.saved);
  } catch (error) {
    mine.busy = false;
    mine.note.textContent = error.cause === "workflow" ? error.message : "Could not save this. Try again.";
    draw();
  }
}

function form() {
  const mine = draft;
  const name = textField(mine.name, value => { mine.name = value; }, "Payments");
  name.required = true;
  name.maxLength = 60;
  const palette = div("swatches", ...Object.entries(colors).map(([color, text]) => {
    const input = el("input");
    input.type = "radio";
    input.name = "project-color";
    input.checked = mine.color === color;
    input.setAttribute("aria-label", text);
    input.onchange = () => { mine.color = color; };
    const node = el("label", "p-" + color, input);
    node.title = text;
    return node;
  }));
  palette.setAttribute("role", "radiogroup");
  palette.setAttribute("aria-label", "Color");
  const save = () => {
    if (mine.busy || !name.reportValidity()) return;
    // Someone can rename it in a terminal meanwhile, so send only what changed here.
    const changed = key => mine.id && mine[key] === mine.was[key] ? null : mine[key];
    send({action: "save", id: mine.id, name: changed("name"), color: changed("color"), registered: mine.registered,
      add: [...mine.members].filter(alias => !mine.before.includes(alias)),
      remove: mine.before.filter(alias => !mine.members.has(alias))},
    id => document.querySelector(`[data-project="${id}"] button`)?.focus({preventScroll: true}));
  };
  name.onkeydown = event => { if (event.key === "Enter" && !event.isComposing) save(); };
  const ask = div("between leaving", muted("Delete " + mine.was.name + "? Its repositories stay registered."),
    div("actions", action("danger", () => send({action: "delete", id: mine.id}), "Delete project"),
      action("text-button", () => { mine.leaving = false; draw(); }, "Keep it")));
  const area = el("fieldset", "", el("h2", "", mine.id ? "Edit project" : "New project"), field("Name", name), palette,
    el("fieldset", "members", el("legend", "field-name", "Repositories"),
      ...repositories().map(({project}) => check(mine.members.has(project), on => {
        if (on) mine.members.add(project); else mine.members.delete(project);
      }, project, dots(project, mine.id)))),
    mine.leaving ? ask : div("actions", action("primary", save, mine.id ? "Save" : "Create project"),
      action("secondary", stop, "Cancel"),
      mine.id && action("text-button remove", () => { mine.leaving = true; draw(); }, "Delete…")), mine.note);
  area.disabled = mine.busy;
  return el("section", "panel project project-form", area);
}

function stateOf(alias) {
  const at = {kind: "repo", id: alias};
  const {you, working, open, failed} = counts(at);
  if (failed) return tag("CI failed", "red");
  if (you) return tag(you + " for you", "amber");
  if (working) return tag("WADE is working", "blue");
  return open ? tag(countOf(open, "open PR"), "teal") : tag("Quiet");
}

const open = view => {
  show(view);
  go("today");
};

function card(group) {
  const sums = div("sums");
  const sum = (n, text, cls = "") => span(n ? cls : "", el("b", "", String(n)), text);
  updates.push(() => {
    const {you, working, open: pulls} = counts({kind: "project", id: group.id});
    sums.replaceChildren(sum(you, "for you", "you"), sum(working, "WADE is working"),
      sum(pulls, pulls === 1 ? "open PR" : "open PRs"));
  });
  const node = el("section", "panel project p-" + group.color,
    div("project-top", action("project-name", () => open({kind: "project", id: group.id}), mark(group),
      span("", el("strong", "", group.name), span("", countOf(group.repositories.length, "repository").replace(/ys$/, "ies")))),
    action("secondary", () => begin(group), icon("edit"), "Edit")),
    group.repositories.length ? el("ul", "tree", ...group.repositories.map(alias => {
      const row = el("li", "", action("repo", () => open({kind: "repo", id: alias}), alias), dots(alias, group.id));
      let current;
      updates.push(() => {
        const next = stateOf(alias);
        if (current) current.replaceWith(next); else row.append(next);
        current = next;
      });
      return row;
    })) : muted("No repositories yet. Edit it to choose some."), sums);
  node.dataset.project = group.id;
  node.setAttribute("aria-label", group.name);
  return node;
}

function loose() {
  if (!ungrouped().length || !groups().length) return "";
  return el("section", "panel panel-body", subhead("branch", "No project"),
    muted("They stay in All repositories. Choose one to start a project with it, or edit a project to add it."),
    div("loose", ...ungrouped().map(alias => action("chip", () => begin(null, [alias]), icon("branch"), alias))));
}

export function projectsPage() {
  updates = [];
  if (!state.data.projects) return muted("This page shows one repository. Run wade ui without --repo to use projects.");
  if (state.data.projects.problem) return div("panel panel-body", el("p", "gap", state.data.projects.problem));
  const page = div("stack");
  const add = action("secondary add", () => {
    startAdding();
    draw();
    page.querySelector(".adding input")?.focus();
  }, icon("branch"), "Add repositories");
  draw = () => {
    counts = tallies();
    updates = [];
    if (!repositories().length && !groups().length) {
      return page.replaceChildren(adding() ? addPanel(() => draw())
        : div("panel panel-body", subhead("sources", "Projects"), muted("Add your repositories first. Then group the ones that belong together."),
          div("actions", add)));
    }
    // Someone deleted it in a terminal or another tab. What was typed here can still make a new one.
    if (draft?.id && !groups().some(({id}) => id === draft.id)) {
      if (!unsaved()) draft = null;
      else {
        Object.assign(draft, {id: null, was: {}, before: [], leaving: false});
        draft.note.textContent = "Someone deleted this project. Create it again with what you see here, or cancel.";
      }
    }
    const current = draft && groupOf(draft.id);
    if (draft && (draft.registered !== state.data.projects.registered || draft.membership !== current?.mark)) {
      const add = [...draft.members].filter(alias => !draft.before.includes(alias));
      const remove = draft.before.filter(alias => !draft.members.has(alias));
      const previous = draft.marks;
      const same = alias => previous[alias] && previous[alias] === state.data.marks[alias];
      draft.registered = state.data.projects.registered;
      draft.marks = state.data.marks;
      draft.membership = current?.mark;
      draft.before = current?.repositories || [];
      if (draft.id) draft.typed = JSON.stringify([draft.was.name, draft.was.color, [...draft.before].sort()]);
      draft.members = new Set([...draft.before.filter(alias => !remove.includes(alias) || !same(alias)), ...add.filter(same)]);
      if ([...add, ...remove].some(alias => !same(alias)))
        draft.note.textContent = "Some of your selected repositories changed. Choose those again before saving.";
    }
    const fresh = action("project new-project", () => begin(null, []), icon("task"), "New project");
    page.replaceChildren(div("between intro", muted("Group the repositories that belong together, then choose a project in the header "
      + "to see only its work. Settings, trackers and recipes stay with each repository."), !adding() && add),
    adding() ? addPanel(() => draw()) : "",
    div("projects", ...groups().map(group => draft?.id === group.id ? form() : card(group)),
      draft && !draft.id ? form() : fresh), loose());
    updates.forEach(update => update());
  };
  draw();
  return page;
}
