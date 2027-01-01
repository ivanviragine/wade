import "./api.js"; // It drops the view of an earlier link first.
import {action} from "./dom.js";

// What the pages share. A failed refresh drops everything that came from the last one.
// `moved` says that a page saw something newer than the rest of the data.
export const state = {data: null, moved: false, cardRevision: 0, page: "today", reports: new Map(), refresh: async () => {}, projectsChanged: () => {},
  showAll: () => {},
  saved: null, // The projects that this page saved last.
  closed: null}; // What someone closed on Today, until WADE knows all of it.

// Addresses look like #/work/KEY. The private link's fragment never contains a slash.
export const go = path => { location.hash = "/" + path; };
// A row that opens a page. Going back returns the focus to it.
export function opener(cls, path, ...content) {
  const node = action(cls, () => go(path), ...content);
  node.dataset.spot = "#/" + path;
  return node;
}

export const sources = () => state.data?.standup.coverage || [];
export const issues = () => sources().filter(s => covers([s.project])).filter(s => s.state !== "current" || s.gaps.length);
export const repositories = () => sources().filter(s => s.source === "local");
// What this tab shows: everything, one project, the repositories without one, or one repository.
// A reload keeps it. A new `wade ui` has another address, so it starts with everything again.
const ALL = {kind: "all"};
const KEPT = "wade-view";
function savedView() {
  let saved;
  try { saved = sessionStorage.getItem(KEPT); } catch { return ALL; }
  if (saved === null) return ALL;
  try {
    const {kind, id, name, expected} = JSON.parse(saved);
    if (kind === "all") return ALL;
    if ((expected == null || typeof expected === "string") && (name == null || typeof name === "string")) {
      if (kind === "none") return {kind, expected};
      if ((kind === "project" || kind === "repo") && typeof id === "string" && id)
        return {kind, id, name, expected};
    }
  } catch { /* Treat a broken view like a deleted project, never as all repositories. */ }
  return {kind: "project", id: "missing", name: "This saved view"};
}
let view = savedView();
export const scope = () => view;
export const refreshScope = ({kind, id, name}) => ({kind, id, name});
export function narrow(next) {
  view = next?.kind === "repo" && next.expected === undefined
    ? {...next, expected: repoMark(next.id) || "unknown"} : next || ALL;
  try { sessionStorage.setItem(KEPT, JSON.stringify(view)); } catch { /* It lasts until a reload. */ }
}
export const groups = () => state.data?.projects?.projects || [];
export const ungrouped = () => state.data?.projects?.ungrouped || [];
export const groupOf = id => groups().find(group => group.id === id);
export const referenceChanged = (at = view) => Boolean(at.expected) && at.expected !== (
  at.kind === "repo" ? repoMark(at.id)
    : at.kind === "project" ? groupOf(at.id)?.mark : state.data?.projects?.ungrouped_mark
);
function members({kind, id}) {
  switch (kind) {
    case "all": return repositories().map(s => s.project);
    case "none": return ungrouped();
    case "project": return groupOf(id)?.repositories || [];
    case "repo": return repositories().some(s => s.project === id) ? [id] : [];
    default: return [];
  }
}
// The aliases of a view. Something that is gone or empty has none, and never means everything.
// Every row asks for them, so each view is worked out once for a reading.
let known = {};
export function aliasesOf(at) {
  const {data} = state;
  if (known.data !== data || known.projects !== data?.projects) known = {data, projects: data?.projects, views: new Map()};
  const key = viewKey(at) + "." + (at.expected || "");
  if (!known.views.has(key)) known.views.set(key, referenceChanged(at) ? [] : members(at));
  return known.views.get(key);
}
export const viewed = () => aliasesOf(view);
export const everything = () => view.kind === "all";
export const covers = (aliases, at = view) => at.kind === "all" || aliases.some(name => aliasesOf(at).includes(name));
export const inView = () => repositories().filter(s => viewed().includes(s.project));
// Only this one can be meant, so a form can start with it.
export const only = (at = view) => aliasesOf(at).length === 1 ? aliasesOf(at)[0] : "";
// Deleted, renamed away or unreadable. A project's name is kept to say which one it was.
export const missing = () => view.kind === "project" ? !groupOf(view.id)
  : view.kind === "repo" ? !repoMark(view.id) : view.kind === "none" && Boolean(state.data?.projects?.problem);
export const viewName = (at = view) => ({all: "All repositories", none: "No project", repo: at.id,
  project: groupOf(at.id)?.name || at.name || "This project"})[at.kind];
// One text for one view, for a list of choices or a cache.
export const viewKey = (at = view) => at.kind + (at.id ? ":" + at.id : "");
export const viewOf = key => {
  const [kind, ...id] = key.split(":");
  return id.length ? {kind, id: id.join(":")} : {kind};
};
// How the server names the same choice. The mark stands for the repositories that this page knows of,
// so a request never reads others that someone added meanwhile.
const marked = (id, mark) => mark ? id + "." + mark : id;
export const scoped = (at = view) => ({repo: at.kind === "repo" ? at.id : null,
  group: at.kind === "project" ? marked(at.id, at.expected || groupOf(at.id)?.mark)
    : at.kind === "none" ? marked("none", at.expected || state.data?.projects?.ungrouped_mark) : null});
// The repository that a name stands for. Another one can take the name later.
const ownEntry = (entries, name) => entries && Object.hasOwn(entries, name) ? entries[name] : undefined;
export const repoMark = alias => ownEntry(state.data?.marks, alias) || null;
export const markOf = at => at.kind === "repo" ? at.expected || repoMark(at.id) : null;
export function taskLinkMark(alias, saved) {
  const at = scope();
  return saved || (at.kind === "repo" && at.id === alias && at.expected) || repoMark(alias);
}
// Whether a draft lost the repository that it was written for.
export const strayed = ({project, mark}) => Boolean(project) && repoMark(project) !== mark;
// It also differs once other repositories belong to the same project.
export const viewMark = (at = view) => JSON.stringify([viewKey(at), scoped(at), [...aliasesOf(at)].sort().map(name => [name, repoMark(name)])]);
export const repos = work => [...new Set([work.project, ...work.local.map(row => row.project)])];
// Every repository whose own view shows this work. Some only share its tracker or its PR.
export const places = work => [...new Set([...repos(work), ...work.also, ...Object.keys(work.parts)])];
// Those with its checkout or PR. The others only list the task.
export const holders = work => {
  const found = places(work).filter(name => ownEntry(work.parts, name)?.holds);
  return found.length ? found : places(work);
};
export function taskRepository(work, candidates) {
  if (!work.task) return null;
  if (work.task_reader) return candidates.includes(work.task_reader) ? work.task_reader : null;
  for (const name of candidates) {
    const part = ownEntry(work.parts, name);
    if (part?.lists && !part.task) return name;
  }
  return !Object.keys(work.parts).length && candidates.includes(work.project) ? work.project : null;
}
export const apart = (work, at = view) => covers(places(work), at) && !covers(holders(work), at);
// The repository that can say more about this PR.
export const seenBy = (work, pull) => nearby(work).concat(places(work)).find(name =>
  ownEntry(work.parts, name)?.pulls.includes(pull.url) && (covers([name]) || !covers(places(work)))) || work.project;
// The PR of a delivery. Another repository can have one with the same number.
export const deliveredBy = (work, {pr}) => pr && work.pulls.find(({key}) => key.number === pr.number && key.repository === pr.repository);
// The ones to name for it here.
export function nearby(work, at = view) {
  const own = repos(work).filter(name => covers([name], at));
  const others = places(work).filter(name => covers([name], at));
  return own.length ? own : others;
}
// A running action or a conversation can read several repositories. It belongs where all of them do.
// One about every repository names none, because that can be more tomorrow.
export const holds = (aliases, at = view) => at.kind === "all"
  || Boolean(aliases?.every(name => aliasesOf(at).includes(name)));
const isParked = row => row.checkpoint || row.delivery?.phase === "parked";
export const parked = work => work.local.some(isParked);
export function localStatus(local) {
  if (local.some(row => row.delivery && row.delivery.phase !== "parked")) return "In progress";
  if (local.some(isParked)) return "Parked";
  return local.some(row => row.snapshot || row.delivery) ? "In progress" : "";
}
export const failing = p => ["FAILURE", "ERROR"].includes(p.checks);

const ORDER = ["you", "working", "started", "todo", "others", "done", "quiet", "earlier"];
const inactiveTask = task => task && (task.closed || task.assigned === false);
const taskControls = ["start", "plan", "move"];
const taskActions = ["task", "blocked", "prerequisites", "due"];
const controlsFor = (controls, task) => controls.filter(({kind, row}) => row != null
  || ((!inactiveTask(task) || !taskControls.includes(kind)) && (!task?.blocked || kind !== "start")));
// One piece of work as a view sees it. A checkout, a PR, a commit or a reminder of another repository
// stays out, and so does all that WADE concluded from it. Pages only draw what comes from here.
// A direct link to work outside the view opens all of it.
export function cut(card, at = view) {
  const {work, shares} = card;
  if (at.kind === "all" || !covers(places(work), at))
    return {...card, controls: controlsFor(card.controls, work.task)};
  const inside = name => covers([name], at);
  const mine = places(work).filter(inside);
  const has = (part, id) => mine.some(name => ownEntry(work.parts, name)?.[part].includes(id));
  const own = holders(work);
  // A newer closure or reassignment can come from a tracker without its own checkout or task row.
  const readers = new Set(mine.filter(name => ownEntry(work.parts, name)?.lists));
  const current = Object.entries(work.task_readings || {}).filter(([name]) => inside(name));
  const assignments = current.map(([, task]) => task).filter(task => task.assigned != null);
  for (const [name, task] of current) if (inactiveTask(task)) readers.add(name);
  const observation = name => ownEntry(work.task_readings, name) ?? ownEntry(work.parts, name).task ?? work.task;
  const [reader] = [...readers].sort((a, b) => {
    const left = observation(a), right = observation(b);
    return Date.parse(right.observed_at) - Date.parse(left.observed_at)
      || Number(Boolean(inactiveTask(right))) - Number(Boolean(inactiveTask(left)));
  });
  const observed = reader ? observation(reader) : null;
  const [assigned] = assignments.sort((a, b) => Date.parse(b.observed_at) - Date.parse(a.observed_at)
    || Number(b.assigned === false) - Number(a.assigned === false));
  const task = observed && observed.assigned == null && assigned
    ? {...observed, assigned: assigned.assigned} : observed;
  const unavailable = inactiveTask(task);
  const matchesTask = stand => {
    if (!taskActions.includes(stand.action?.kind)) return true;
    if (!task || unavailable) return false;
    const name = stand.action.project;
    const fact = stand === card ? work.task : readers.has(name) ? observation(name) : null;
    return fact && fact.blocked === task.blocked && fact.due === task.due;
  };
  const found = mine.map(name => ownEntry(shares, name) || (own.includes(name) && card))
    .filter(stand => stand && (!stand.action || inside(stand.action.project)));
  const choices = found.filter(matchesTask);
  if (mine.length === places(work).length && taskActions.includes(card.action?.kind)
      && matchesTask(card) && !choices.includes(card)) choices.push(card);
  choices
    .sort((a, b) => ORDER.indexOf(a.group) - ORDER.indexOf(b.group) || a.rank - b.rank);
  const [lead] = choices;
  const recommends = lead?.action?.pr;
  const owner = lead?.action?.project;
  const statusHere = !work.suggestion_project || inside(work.suggestion_project);
  const kept = {
    local: work.local.filter(row => inside(row.project)),
    pulls: work.pulls.flatMap(pull => {
      const readers = mine.map(name => ownEntry(work.parts, name)).filter(part => part?.pulls.includes(pull.url));
      if (!readers.length) return [];
      if (recommends?.number === pull.key.number && recommends.repository === pull.key.repository
          && owner && ownEntry(work.parts, owner)?.pulls.includes(pull.url))
        return ownEntry(work.parts, owner).observations?.[pull.url] || pull;
      const observations = readers.map(part => part.observations?.[pull.url] || pull);
      return observations.includes(pull) ? pull : observations[0];
    }),
    commits: work.commits.filter((_, i) => has("commits", i)),
    follow_ups: work.follow_ups.filter(({project}) => inside(project)),
  };
  const controls = controlsFor(card.controls.filter(({project}) => inside(project)), task);
  const complete = statusHere && task === work.task && Object.entries(kept).every(([name, rows]) =>
    rows.length === work[name].length && rows.every((row, i) => row === work[name][i]));
  if (complete && !unavailable && matchesTask(card) && (!lead || lead === card) && (!card.action || inside(card.action.project)))
    return {...card, controls, work: {...work, pulls: work.pulls.map(pull => ({...pull}))}};
  // Each repository says where its own part stands. The most urgent one speaks for the view.
  const single = lead && kept.local.length < 2 && kept.pulls.length < 2;
  const rows = work.local.flatMap((row, i) => inside(row.project) ? [i] : []);
  const every = name => [...new Set(found.flatMap(share =>
    name === "waiting_for" && share === card ? work.waiting_for : share[name]))];
  const subject = task && task !== work.task
    ? (task.key.provider === "github" ? "#" : "") + (task.custom_id || task.key.task_id) + " · " + task.title
    : task ? card.subject : lead?.subject || "";
  const status = statusHere ? {} : {suggestion: null, status_event: null, status_mode: null,
    status_reason: null, status_result: null, command: null};
  const fallbackGroup = unavailable && !kept.local.length && !kept.pulls.length
    ? task.closed ? "done" : "quiet" : ["you", "todo"].includes(card.group) ? "started" : card.group;
  return {...card, partial: !complete, subject,
    checkouts: rows.map(i => card.checkouts?.[i]),
    work: {...work, ...kept, ...status, task, task_reader: reader, waiting_for: every("waiting_for"),
      pulls: kept.pulls.map(pull => ({...pull}))},
    action: lead?.action || null, rank: lead ? lead.rank : 99, feedback: every("feedback"), steps: single ? lead.steps : [], headline: single ? lead.headline : "",
    // Where a repository only lists the task, its next step waits somewhere else.
    group: lead ? lead.group : fallbackGroup,
    controls: controls.map(control => control.row == null ? control : {...control, row: rows.indexOf(control.row)})};
}
export const cards = (at = view) => state.data.cards.filter(({work}) => covers(places(work), at)).map(card => cut(card, at));
// All of it, for the few places that act on work and do not show it.
export const wholeCard = key => state.data.cards.find(card => card.key === key)
  || state.data.cards.find(card => card.aliases.includes(key));
export function cardFor(key, at = view) {
  const card = wholeCard(key);
  return card && cut(card, at);
}
