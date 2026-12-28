// What every page shows: everything, one project or one repository. The choice stands in the header.
import {$, div, el, icon, span} from "./dom.js";
import {belongs, liveJobs, running, showStrip, waits} from "./jobs.js";
import {picker} from "./pick.js";
import {
  aliasesOf, covers, cut, failing, go, groups, holders, missing, narrow, places, referenceChanged, repositories, scope, state, ungrouped, viewed, viewKey, viewName, viewOf,
} from "./state.js";

const button = $("#scope");
const menu = $("#scope-menu");
const nativePopover = typeof menu.showPopover === "function";
const opened = () => nativePopover ? menu.matches(":popover-open") : !menu.hidden;
let changed = () => {};

export const mark = ({name, color}) => span("project-mark p-" + color, [...name][0].toUpperCase());
// The projects of a repository, by color and for a screen reader by name.
export function dots(alias, except) {
  const found = groups().filter(group => group.repositories.includes(alias) && group.id !== except);
  const names = found.map(group => group.name).join(", ");
  const node = span("dots", ...found.map(group => el("i", "p-" + group.color)), names && span("sr", "In " + names));
  if (names) node.title = names;
  return node;
}

// Whose turn it is. A running action moves its work out of the list where the reading put it.
// Its question waits only where someone can answer it.
export function turnOf(card, at = scope()) {
  const job = running(card, at);
  return job ? waits(job) && belongs(job, at) ? "you" : "working" : card.group;
}

// Whether the view leaves out something that waits for the developer, also of a task that it shows.
export function waitsOutside(card) {
  if (!covers(places(card.work)))
    return turnOf(card, {kind: "all"}) === "you"
      || (!running(card) && Object.values(card.shares).some(share => share.group === "you"));
  const shown = cut(card);
  if (running(card)) return false;
  // A task is due everywhere at once, and two clones have the same PR. Neither is news here.
  const about = ({action: choice}) => choice && JSON.stringify([choice.kind,
    ["due", "status"].includes(choice.kind) || choice.pr || choice.project]);
  return holders(card.work).filter(name => !covers([name])).map(name => card.shares[name] || card)
    .some(share => share.group === "you" && about(share) !== about(shown));
}

// Each piece of work counts once, also when two of these repositories share it.
function tally(at, found) {
  const pulls = new Set(found.flatMap(({work}) => work.pulls.filter(pull => ["draft", "ready"].includes(pull.state)).map(pull => pull.url)));
  return {you: found.filter(card => turnOf(card, at) === "you").length, open: pulls.size,
    failed: found.some(({work, group}) => group !== "others" && work.pulls.some(failing)),
    working: liveJobs().filter(job => !waits(job) && job.projects?.length && belongs(job, at)).length};
}

let projectedView = {};
function projectCards(data, projects, revision) {
  if (projectedView.data === data && projectedView.projects === projects && projectedView.revision === revision)
    return projectedView.cards;
  const byRepository = new Map();
  for (const card of data?.cards || []) {
    for (const alias of places(card.work)) {
      if (!byRepository.has(alias)) byRepository.set(alias, []);
      byRepository.get(alias).push(card);
    }
  }
  const views = new Map();
  const cards = at => {
    const key = viewKey(at) + "." + (at.expected || "");
    if (!views.has(key)) {
      const selected = at.kind === "all" ? data.cards : aliasesOf(at).flatMap(alias => byRepository.get(alias) || []);
      views.set(key, at.kind === "all" ? selected : [...new Set(selected)].map(card => cut(card, at)));
    }
    return views.get(key);
  };
  projectedView = {data, projects, revision, cards};
  return cards;
}

let countedView = {};
export function tallies() {
  const data = state.data;
  const projects = data?.projects;
  const revision = state.cardRevision;
  const jobs = JSON.stringify(liveJobs().map(job => [job.id, job.work, waits(job), job.projects, job.marks]));
  if (countedView.data === data && countedView.projects === projects && countedView.revision === revision && countedView.jobs === jobs)
    return countedView.count;
  const found = new Map();
  const cards = projectCards(data, projects, revision);
  const count = at => {
    const key = viewKey(at) + "." + (at.expected || "");
    if (!found.has(key)) found.set(key, tally(at, cards(at)));
    return found.get(key);
  };
  countedView = {data, projects, revision, jobs, count};
  return count;
}

function count(at, counts) {
  const {you, working} = counts(at);
  return you ? span("count you", you + " for you") : working ? span("count", working + " working") : "";
}

export function show(view) {
  if (view.kind === "project") view = {...view, name: viewName(view)};
  narrow(view);
  drawScope();
  showStrip();
  changed();
}
state.showAll = () => show({kind: "all"});

function choices(text) {
  const asked = text.trim().toLowerCase();
  const option = (view, look, tail, cls = "") => ({name: viewName(view), row: () => ({
    view, name: viewName(view), cls: cls + (viewKey(view) === viewKey() ? " on" : ""),
    content: [look, span("option-name", viewName(view)), viewKey(view) === viewKey() && span("sr", "Showing now"), tail()]})});
  const counts = tallies();
  const counted = (view, look) => option(view, look, () => count(view, counts));
  const projects = groups().map(group => counted({kind: "project", id: group.id}, mark(group)));
  if (ungrouped().length) projects.push(counted({kind: "none"}, span("project-mark", "–")));
  return [["", [counted({kind: "all"}, icon("sources"))]], ["Projects", projects],
    ["Repositories", repositories().map(({project}) => option({kind: "repo", id: project}, "", () => dots(project), "mono"))]]
    .map(([name, found]) => [name, found.filter(choice => choice.name.toLowerCase().includes(asked)).map(choice => choice.row())]);
}

const entry = $("#scope-text");
const list = picker(entry, $("#scope-list"), {draw: drawMenu, leave: closeMenu, keepChoice: true, choose({view}) {
  closeMenu();
  show(view);
}});

function drawMenu() {
  const found = choices(entry.value);
  list.show(found, (a, b) => viewKey(a.view) === viewKey(b.view));
  $("#scope-note").textContent = state.data.projects?.problem || (found.some(([, some]) => some.length) ? "" : "Nothing has this name.");
}

export function drawScope() {
  // A page for one repository, or for none, has nothing to choose.
  button.hidden = !state.data?.projects || (!repositories().length && !groups().length && scope().kind === "all");
  if (button.hidden) return closeMenu();
  const group = scope().kind === "project" && groups().find(({id}) => id === scope().id);
  button.replaceChildren(group ? mark(group) : icon(scope().kind === "repo" ? "branch" : "sources"),
    span("option-name", viewName()), icon("right"));
  button.setAttribute("aria-label", "Showing " + viewName() + ". Change what WADE shows");
  if (opened()) drawMenu();
}

// One list of everything that a question can be about.
export function viewSelect(value, change) {
  const option = view => new Option(viewName(view), viewKey(view));
  const part = (name, views) => {
    const node = el("optgroup", "", ...views.map(option));
    node.label = name;
    return views.length > 0 && node;
  };
  const projects = groups().map(({id}) => ({kind: "project", id}));
  if (ungrouped().length) projects.push({kind: "none"});
  const alone = names => names.map(id => ({kind: "repo", id}));
  const [mine, others] = sides();
  const node = el("select", "", option({kind: "all"}), part("Projects", projects),
    part("Repositories", alone(mine)), part(mine.length ? "Outside " + viewName() : "Repositories", alone(others)));
  // A project that is gone stays the choice until someone makes another one.
  if (![...node.options].some(({value: key}) => key === viewKey(value))) node.prepend(option(value));
  node.value = viewKey(value);
  node.onchange = () => change(viewOf(node.value));
  return node;
}

// The repositories in view, then the others. A form starts with one only if no other can be meant.
function sides() {
  const all = repositories().map(s => s.project);
  return [all.filter(name => covers([name])), all.filter(name => !covers([name]))];
}
export const placeNames = () => sides().flat();
export function placeOptions(value) {
  const option = name => [name, name];
  const [mine, others] = sides();
  return [...(value ? [] : [["", "Choose a repository"]]), ...mine.map(option),
    ...(mine.length && others.length ? [["Outside " + viewName(), others.map(option)]] : others.map(option))];
}

// The view has nothing to show. Say why, because an empty page could look like finished work.
export function nothingHere() {
  if ((!repositories().length && scope().kind === "all") || viewed().length) return null;
  const stale = referenceChanged();
  const gone = missing();
  const all = el("button", "primary", "Show all repositories");
  all.type = "button";
  all.onclick = state.showAll;
  const fix = el("button", "secondary", stale ? "Choose again" : gone ? "Choose another" : "Add repositories to it");
  fix.type = "button";
  fix.onclick = event => {
    event.stopPropagation();
    if (gone || stale) openMenu(); else go("projects");
  };
  return div("panel panel-body", el("h2", "", icon("sources"),
    state.data.projects?.problem && scope().kind !== "repo" ? "WADE cannot read your projects"
      : gone ? viewName() + (scope().kind === "repo" ? " is no longer registered" : " no longer exists")
      : stale ? viewName() + (scope().kind === "repo" ? " is a different repository now" : " has different repositories now")
      : viewName() + " has no repositories yet"),
  el("p", "muted", state.data?.projects?.problem || (stale ? "Choose it again to see its current work."
    : gone ? "Nothing is shown, so that you do not take other work for it." : "Choose which of your repositories belong to it.")),
    div("actions", all, (stale || scope().kind !== "none") && fix));
}

function place() {
  if (!opened()) return;
  const box = button.getBoundingClientRect();
  menu.style.top = box.bottom + scrollY + 8 + "px";
  menu.style.left = Math.max(8, Math.min(box.left, document.documentElement.clientWidth - menu.offsetWidth - 8)) + "px";
}

function openMenu() {
  if (nativePopover) return menu.showPopover();
  menu.hidden = false;
  prepareMenu();
  button.setAttribute("aria-expanded", "true");
  entry.focus();
}

function closeMenu() {
  if (nativePopover) return menu.hidePopover();
  const hadFocus = menu.contains(document.activeElement);
  menu.hidden = true;
  button.setAttribute("aria-expanded", "false");
  if (hadFocus && !button.hidden) button.focus();
}

function prepareMenu() {
  list.reset();
  drawMenu();
  requestAnimationFrame(place);
}

export function initScope(redraw) {
  changed = redraw;
  $("#scope-menu .search").prepend(icon("search"));
  $("#scope-manage").prepend(icon("settings"));
  $("#scope-manage").onclick = () => {
    closeMenu();
    go("projects");
  };
  addEventListener("resize", place);
  if (nativePopover) {
    menu.addEventListener("beforetoggle", event => {
      if (event.newState === "open") prepareMenu();
    });
    menu.addEventListener("toggle", event => {
      button.setAttribute("aria-expanded", String(event.newState === "open"));
      if (event.newState === "open") entry.focus();
    });
  } else {
    menu.removeAttribute("popover");
    menu.hidden = true;
    button.onclick = () => opened() ? closeMenu() : openMenu();
    document.addEventListener("click", event => {
      if (opened() && !menu.contains(event.target) && !button.contains(event.target)) closeMenu();
    });
  }
}
