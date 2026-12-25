// Any work, task, PR, plan or page from anywhere, by keyboard.
import {request} from "./api.js";
import {$, action, div, el, icon, muted, span} from "./dom.js";
import {openTasks} from "./launch.js";
import {go, projects, repos, state} from "./state.js";
import {taskPath} from "./tasks.js";
import {nameOf} from "./today.js";

const dialog = $("#finder");
const entry = $("#find-text");
const list = $("#find-list");
const note = $("#find-note");
const MOST = 6;
const pages = [["Today", "today"], ["Tasks", "tasks"], ["Plans", "plans"], ["Usage", "usage"], ["Settings", "settings"],
  ["Standup", "standup"], ["Sources", "sources"], ["Calendar", "calendar", "today"], ["New task", "new-task", "task"],
  ["New plan", "new-plan", "plans"], ["Assistant settings", "ask", "wade"]];
let ask = () => {};
let tasks = [], plans = [], options = [], at = 0, turn = 0;
let scope = null; // The reading that these lists belong to. An exclusion can come with the next one.

const item = (name, look, details, path, ...words) => ({name, look, details: details.filter(Boolean), open: () => go(path),
  words: [name, ...details, ...words].filter(Boolean).map(word => String(word).toLowerCase())});

const work = () => state.data.cards.map(card => {
  const {task, pulls, local} = card.work;
  const numbers = pulls.map(pull => "PR #" + pull.key.number);
  return item(nameOf(card), pulls.length ? "pr" : task ? "task" : "branch", [task?.key.task_id, ...numbers, card.work.project],
    "work/" + card.key, card.subject, ...repos(card.work), ...numbers.map(name => name.slice(3)),
    ...pulls.flatMap(pull => [pull.title, pull.branch]), ...local.flatMap(row => [row.location.branch, row.location.path]));
});

// The best match first: the exact name or number, then how the name begins, then any mention.
function rank({words}, asked) {
  if (!asked.every(part => words.some(word => word.includes(part)))) return 0;
  const whole = asked.join(" ");
  return words.some(word => word === whole || word === "#" + whole) ? 3 : words[0].startsWith(whole) ? 2 : 1;
}

function groups(text) {
  const asked = text.toLowerCase().split(/\s+/).filter(Boolean);
  const goTo = pages.map(([name, path, look = path]) => item(name, look, [], path));
  const waiting = state.data.cards.filter(card => card.group === "you").length;
  if (!asked.length) return [["Your work", work().slice(0, Math.min(MOST, waiting || 3))], ["Go to", goTo]];
  const best = items => items.map(found => [rank(found, asked), found]).filter(([score]) => score)
    .sort((a, b) => b[0] - a[0]).slice(0, MOST).map(([, found]) => found);
  const found = [["Your work", best(work())], ["Tasks", best(tasks.map(task => task.item))], ["Plans", best(plans)], ["Go to", best(goTo)]];
  // Lists hold the recent open tasks. Any other one still opens by its exact ID, which is any text
  // that the tracker chose. An ordinary word is offered as one only when it finds nothing else.
  const maybe = asked.length === 1 && (/[^a-z]/i.test(text) || !found.some(([, items]) => items.length));
  const exact = maybe ? projects().filter(({project}) => !tasks.some(task => task.project === project && [task.id, "#" + task.id].includes(text)))
    .map(({project}) => item("Open task " + text, "task", [project], "task/" + taskPath(project, text))) : [];
  return [...found, ["By ID", exact], ["Ask", [{name: "Ask WADE: " + text, look: "wade", details: [], open: () => ask(text)}]]];
}

function point(index) {
  at = Math.max(0, Math.min(index, options.length - 1));
  options.forEach(({node}, i) => node.setAttribute("aria-selected", String(i === at)));
  options[at]?.node.scrollIntoView({block: "nearest"});
  entry.setAttribute("aria-activedescendant", options[at]?.node.id || "");
}

function choose(index) {
  dialog.close();
  options[index]?.open();
}

function draw() {
  if (!state.data) return dialog.close();
  if (scope !== state.data) read();
  // What someone pointed at stays there while the slower trackers answer.
  const held = at && options[at];
  options = [];
  list.replaceChildren(...groups(entry.value.trim()).filter(([, found]) => found.length).map(([name, found]) => {
    const box = div("", el("h3", "group", name), ...found.map(choice => {
      const index = options.length;
      const node = div("find-option", icon(choice.look), span("find-name", choice.name), span("meta", ...choice.details.map(text => span("repo", text))));
      node.id = "find-" + index;
      node.setAttribute("role", "option");
      node.onclick = () => choose(index);
      node.onpointermove = () => { if (at !== index) point(index); };
      options.push({...choice, node});
      return node;
    }));
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", name);
    return box;
  }));
  const same = held ? options.findIndex(({name, details}) => name === held.name && String(details) === String(held.details)) : 0;
  point(Math.max(0, same));
}

// The page has newer data, or lost it.
export const finderChanged = () => { if (dialog.open) draw(); };

async function read() {
  const mine = ++turn;
  const names = projects().map(({project}) => project);
  const missing = [];
  let left = names.length;
  const tell = () => {
    if (mine !== turn) return;
    note.replaceChildren(left ? "Reading tasks…" : missing.length ? "Could not read the tasks of " + missing.join(", ") + "." : "");
  };
  const add = change => {
    if (mine !== turn || !dialog.open || scope !== state.data) return;
    change();
    draw();
  };
  scope = state.data;
  tasks = [];
  plans = [];
  note.replaceChildren();
  if (state.data.offline) return;
  tell();
  request("plans", {action: "list"}).then(({plans: found}) => add(() => {
    plans = found.map(plan => item(plan.title || "Plan without a title", "plans", [plan.project], "plan/" + plan.project + "/" + plan.id));
  }), () => {});
  await Promise.all(names.map(project => openTasks(project, "project").then(page => add(() => {
    const shown = new Set(state.data.cards.flatMap(card => [card.key, ...card.aliases]));
    tasks.push(...page.tasks.filter(task => !shown.has(task.work)).map(task => ({project, id: task.id,
      item: item(task.title, "task", [task.label, project], "task/" + taskPath(project, task.id), task.id, ...task.labels)})));
  }), () => { missing.push(project); }).finally(() => { left -= 1; tell(); })));
}

export function openFinder() {
  if (!state.data || dialog.open) return;
  entry.value = "";
  scope = null;
  at = 0;
  dialog.showModal();
  draw();
}

export function initFinder(chat) {
  ask = chat;
  $("#find").prepend(icon("search"));
  $("#find").onclick = openFinder;
  $("#finder .search").prepend(icon("search"));
  entry.oninput = () => { at = 0; draw(); };
  entry.onkeydown = event => {
    const moves = {ArrowDown: at + 1, ArrowUp: at - 1};
    if (event.key in moves) {
      event.preventDefault();
      point(moves[event.key]);
    } else if (event.key === "Escape") {
      event.preventDefault(); // The browser would only clear the text.
      dialog.close();
    } else if (event.key === "Enter" && !event.isComposing) {
      event.preventDefault();
      choose(at);
    }
  };
  // A click beside the box closes it, as Escape does.
  dialog.onclick = event => { if (event.target === dialog) dialog.close(); };
  document.addEventListener("keydown", event => {
    if (event.key !== "/" || event.ctrlKey || event.metaKey || event.altKey || document.querySelector("dialog[open]")
      || event.target.matches("input, textarea, select")) return;
    event.preventDefault();
    openFinder();
  });
}
