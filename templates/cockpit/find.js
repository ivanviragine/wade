// Any work, task, PR, plan or page from anywhere, by keyboard.
import {request} from "./api.js";
import {$, action, icon, span} from "./dom.js";
import {openTasks} from "./launch.js";
import {picker} from "./pick.js";
import {mark, placeNames, show as showView, turnOf} from "./scope.js";
import {cards, covers, cut, everything, go, groups as projects, holders, nearby, places as placesOf, repoMark, state, viewName} from "./state.js";
import {taskPath} from "./tasks.js";
import {nameOf} from "./today.js";

const dialog = $("#finder");
const entry = $("#find-text");
const list = $("#find-list");
const note = $("#find-note");
const MOST = 6;
const pages = [["Today", "today"], ["Tasks", "tasks"], ["Plans", "plans"], ["Usage", "usage"], ["Settings", "settings"],
  ["Standup", "standup"], ["Sources", "sources"], ["Calendar", "calendar", "today"], ["New task", "new-task", "task"],
  ["New plan", "new-plan", "plans"], ["Projects", "projects", "sources"], ["Assistant settings", "ask", "wade"]];
let ask = () => {};
let tasks = [], plans = [], turn = 0;
let report = () => {}, noResults = false;
let scope = null; // The reading that these lists belong to. An exclusion can come with the next one.

// `places` are its repositories. A page belongs to none of them.
const item = (name, look, details, path, places, ...words) => ({name, look, details: details.filter(Boolean), path, open: () => go(path), places,
  words: [name, ...details, ...words].filter(Boolean).map(word => String(word).toLowerCase())});

const entryOf = (card, places, names) => {
  const {task, pulls, local} = card.work;
  const numbers = pulls.map(pull => "PR #" + pull.key.number);
  return item(nameOf(card), pulls.length ? "pr" : task ? "task" : "branch", [task?.key.task_id, ...numbers, names[0]],
    "work/" + card.key, places, card.subject, ...names, ...numbers.map(name => name.slice(3)),
    ...pulls.flatMap(pull => [pull.title, pull.branch]), ...local.flatMap(row => [row.location.branch, row.location.path]));
};
const work = () => cards().map(card => entryOf(card, placesOf(card.work), nearby(card.work)));
// Work that the view does not show at all, and shared work that has a part somewhere else.
const beyond = () => state.data.cards.filter(card => !covers(placesOf(card.work)) || cut(card).partial).map(card => {
  const names = holders(card.work).filter(name => !covers([name]));
  const entry = entryOf(card, names, names);
  if (!covers(placesOf(card.work))) return entry;
  // Its page leaves out the part that was found, until it shows everything.
  return {...entry, open: () => {
    state.showAll();
    entry.open();
  }};
});

// The best match first: the exact name or number, then how the name begins, then any mention.
function rank({words}, asked) {
  if (!asked.every(part => words.some(word => word.includes(part)))) return 0;
  const whole = asked.join(" ");
  return words.some(word => word === whole || word === "#" + whole) ? 3 : words[0].startsWith(whole) ? 2 : 1;
}

const inside = ({places}) => !places || covers(places);

// Compare against the observed URL. A pasted link never selects another scope or a tracker.
function pullLink(text) {
  if (!/^https:\/\/[^\s/?#@]+\/[^/\s]+\/[^/\s]+\/pull\/[1-9]\d*(?:[/?#].*)?$/i.test(text)) return null;
  try {
    const url = new URL(text);
    const match = url.pathname.match(/^\/([^/]+\/[^/]+)\/pull\/([1-9]\d*)(?:\/|$)/i);
    return match && [url.host, match[1], match[2]].join("/").toLowerCase();
  } catch { return null; }
}

function groups(text) {
  const pull = pullLink(text);
  if (pull) {
    const matches = cards().filter(card => card.work.pulls.some(row => pullLink(row.url) === pull));
    return [["Your work", matches.map(card => entryOf(card, placesOf(card.work), nearby(card.work)))]];
  }
  const asked = text.toLowerCase().split(/\s+/).filter(Boolean);
  const goTo = pages.map(([name, path, look = path]) => item(name, look, [], path));
  const mine = work();
  const waiting = cards().filter(card => turnOf(card) === "you").length;
  if (!asked.length) return [["Your work", mine.slice(0, Math.min(MOST, waiting || 3))], ["Go to", goTo]];
  const best = items => items.map(found => [rank(found, asked), found]).filter(([score]) => score)
    .sort((a, b) => b[0] - a[0]).slice(0, MOST).map(([, found]) => found);
  const listed = tasks.map(task => task.item);
  const views = projects().map(group => ({...item(group.name, mark(group), [], ""), open: () => {
    showView({kind: "project", id: group.id});
    go("today");
  }}));
  const found = [["Your work", best(mine)], ["Tasks", best(listed.filter(inside))], ["Plans", best(plans.filter(inside))],
    ["Go to", best(goTo)], ["Show a project", best(views)]];
  // What is outside the view still turns up, after everything in it.
  const shown = new Set(mine.filter(choice => rank(choice, asked)).map(choice => choice.path));
  const others = everything() ? [] : best([...beyond().filter(({path}) => !shown.has(path)), ...[...listed, ...plans].filter(choice => !inside(choice))]);
  // Lists hold the recent open tasks. Any other one still opens by its exact ID, which is any text
  // that the tracker chose. An ordinary word is offered as one only when it finds nothing else.
  const maybe = asked.length === 1 && (/[^a-z]/i.test(text) || !others.length && !found.some(([, items]) => items.length));
  const exact = maybe ? placeNames()
    .filter(project => !tasks.some(task => task.project === project && [task.id, "#" + task.id].includes(text)))
    .map(project => item("Open task " + text, "task", [project], "task/" + taskPath(project, text), [project])) : [];
  return [...found, ["By ID", exact.filter(inside)],
    ["Outside " + viewName(), [...others, ...exact.filter(choice => !inside(choice))]],
    ["Ask", [{name: "Ask WADE: " + text, look: "wade", details: [], open: () => ask(text)}]]];
}

const options = picker(entry, list, {draw, leave: () => dialog.close(), choose(choice) {
  dialog.close();
  choice.open();
}});

function draw() {
  if (!state.data) return dialog.close();
  if (scope !== state.data) read();
  const results = groups(entry.value.trim());
  noResults = !results.some(([name, found]) => name !== "Ask" && found.length);
  options.show(results.map(([name, found]) => [name, found.map(choice => ({...choice,
    content: [typeof choice.look === "string" ? icon(choice.look) : choice.look, span("option-name", choice.name),
      span("meta", ...choice.details.map(text => span("repo", text)))]}))]),
  (a, b) => a.name === b.name && String(a.details) === String(b.details));
  report();
}

// The page has newer data, or lost it.
export const finderChanged = () => { if (dialog.open) draw(); };

function read() {
  const mine = ++turn;
  const names = placeNames();
  const missing = new Set();
  let planState = "reading";
  const current = () => mine === turn && dialog.open && scope === state.data;
  let left = 0;
  const tell = () => {
    if (!current()) return;
    const unavailable = [...missing].filter(name => covers([name]));
    const retry = planState === "failed" || unavailable.length;
    note.replaceChildren(...[
      left && "Reading tasks… ",
      planState === "reading" && "Reading plans… ",
      planState === "failed" && "Plans unavailable. ",
      unavailable.length && "Could not read the tasks of " + unavailable.join(", ") + ". ",
      retry && action("text-button", () => {
        entry.focus();
        if (planState === "failed") readPlans();
        unavailable.forEach(readTasks);
      }, "Try again"),
      !retry && !left && planState === "done" && noResults && "No matching work in this view.",
    ].filter(Boolean));
  };
  report = tell;
  const add = change => {
    if (!current()) return;
    change();
    draw();
  };
  scope = state.data;
  tasks = [];
  plans = [];
  note.replaceChildren();
  if (state.data.offline) {
    report = () => {};
    return;
  }
  function readPlans() {
    planState = "reading";
    tell();
    request("plans", {action: "list"}).then(({plans: found, marks}) => add(() => {
      plans = found.filter(plan => marks[plan.project] === repoMark(plan.project))
        .map(plan => item(plan.title || "Plan without a title", "plans", [plan.project],
          "plan/" + plan.project + "/" + plan.id, [plan.project]));
      planState = "done";
    }), () => { planState = "failed"; tell(); });
  }
  function readTasks(project) {
    missing.delete(project);
    left += 1;
    tell();
    openTasks(project, "project").then(page => add(() => {
      const shown = new Set(state.data.cards.flatMap(card => [card.key, ...card.aliases]));
      tasks.push(...page.tasks.filter(task => !shown.has(task.work)).map(task => ({project, id: task.id,
        item: item(task.title, "task", [task.label, project], "task/" + taskPath(project, task.id), [project], task.id, ...task.labels)})));
    }), () => missing.add(project)).finally(() => { left -= 1; tell(); });
  }
  readPlans();
  names.forEach(readTasks);
}

export function openFinder() {
  if (!state.data || dialog.open) return;
  options.reset();
  scope = null;
  dialog.showModal();
  draw();
}

export function initFinder(chat) {
  ask = chat;
  $("#find").prepend(icon("search"));
  $("#find").onclick = openFinder;
  $("#finder .search").prepend(icon("search"));
  // A click beside the box closes it, as Escape does.
  dialog.onclick = event => { if (event.target === dialog) dialog.close(); };
  document.addEventListener("keydown", event => {
    if (event.key !== "/" || event.ctrlKey || event.metaKey || event.altKey || document.querySelector("dialog[open]")
      || event.target.matches("input, textarea, select")) return;
    event.preventDefault();
    openFinder();
  });
}
