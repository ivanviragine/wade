// Shared building blocks. Every value from WADE, a provider or a file is plain text.
import {toolIcon} from "./icons.js";

export const $ = selector => document.querySelector(selector);

const paths = {
  system: "M12 3a9 9 0 1 0 0 18 9 9 0 1 0 0-18Z M12 3v18 M15 6v12 M18 8v8",
  light: "M12 7a5 5 0 1 0 0 10 5 5 0 1 0 0-10Z M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5",
  dark: "M20.9 13.2A9 9 0 0 1 10.8 3.1 9 9 0 1 0 20.9 13.2Z",
  terminal: "M3 4h18v16H3z M7 9l3 3-3 3m6 0h4",
  today: "M4 5h16v15H4z M8 3v4m8-4v4M4 10h16M8 14h3v2H8z",
  tasks: "M4 6l1.5 1.5L8 5M4 12l1.5 1.5L8 11M4 18l1.5 1.5L8 17M11 6h9m-9 6h9m-9 6h9",
  plans: "M6 3h9l4 4v14H6z M14 3v5h5 M9 12h7m-7 4h5",
  standup: "M5 3h14v18H5z M9 8h6m-6 4h6m-6 4h3",
  usage: "M4 20h16M6 16v-5m6 5V4m6 12V8",
  sources: "M3 12h4l3-8 4 16 3-8h4",
  settings: "M3 6h3m5 0h10M3 18h10m5 0h3M3 12h9m5 0h4M6 4h5v4H6zM12 10h5v4h-5zM13 16h5v4h-5z",
  models: "M6 5h12v14H6z M9 8h6v8H9z M9 2v3m6-3v3M9 19v3m6-3v3M3 9h3m12 0h3M3 15h3m12 0h3",
  stages: "M3 5h18v14H3zM9 5v14m6-14v14M6 9v2m6-2v5m6-5v1",
  recipes: "M3 5h7v5H3zM14 14h7v5h-7zM10 7.5h7.5V14M6.5 10v6.5H14",
  refresh: "M20 10a8 8 0 1 0-2 8 M20 4v6h-6",
  search: "M16 10a6 6 0 1 1-12 0 6 6 0 0 1 12 0M15 15l5 5",
  arrow: "M4 12h15m-6-6 6 6-6 6",
  right: "m9 6 6 6-6 6",
  back: "m15 6-6 6 6 6",
  open: "M14 4h6v6m0-6L10 14m0-9H5v14h14v-5",
  branch: "M6 3v12m0 0a3 3 0 1 1-.1 0M6 14q12 0 12-5m0 0a3 3 0 1 1 .1 0",
  pr: "M6 9a3 3 0 1 1 .1 0M6 9v6m0 0a3 3 0 1 1-.1 0M14 6h1q3 0 3 3v6m0 0a3 3 0 1 1-.1 0M16 3l-3 3 3 3",
  pause: "M9 6v12m6-12v12",
  fail: "M12 3 2 21h20z M12 10v4m0 3v.1",
  check: "m4 13 5 5L20 6",
  copy: "M8 8h12v12H8z M4 15V4h11",
  close: "M6 6l12 12M18 6 6 18",
  time: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M12 7v5l3 2",
  link: "M9 15l6-6M9 9l4-4a4.24 4.24 0 0 1 6 6l-4 4M15 15l-4 4a4.24 4.24 0 0 1-6-6l4-4",
  review: "M4 5h16v11H10l-5 4v-4H4z M8 9h8m-8 3h5",
  flask: "M9 3h6m-5 0v6l-5 9q-1 3 2 3h10q3 0 2-3l-5-9V3M8 15h8",
  compare: "M4 5h6v14H4zM14 5h6v14h-6z",
  edit: "M4 20l1-5L16 4l4 4L9 19zM13 7l4 4",
  merge: "M6 9a3 3 0 1 1 .1 0M6 9v6m0 0a3 3 0 1 1-.1 0M6 9q1 5 9 5m0 0a3 3 0 1 0 6 0 3 3 0 1 0-6 0",
  return: "M9 5 4 10l5 5M4 10h10a5 5 0 0 1 0 10h-3",
  unlock: "M6 11h12v9H6z M9 11V7a3.5 3.5 0 0 1 6.8-1.2 M12 14.5v2",
  overlap: "M4 4h11v11H4z M9 9h11v11H9z",
  box: "M3 4h18v4H3z M5 8v12h14V8 M10 12h4",
  task: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M9 12h6M12 9v6",
};

// Shapes that read better filled. This is the mask in the logo, with the eyes cut out.
const solids = {
  wade: "M12 1.8 5.8 3.8 3.6 10.4l1.2 5.9 4 5.9h6.4l4-5.9 1.2-5.9-2.2-6.6ZM6 9.5l4.7 1.5v2.6L7.1 14ZM18 9.5 16.9 14l-3.6-.4V11Z",
};

export function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "icon");
  for (const [shapes, cls] of [[paths, ""], [solids, "solid"]]) {
    if (!shapes[name]) continue;
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", shapes[name]);
    if (cls) path.setAttribute("class", cls);
    svg.append(path);
  }
  return svg;
}

// Provider titles, file names, checkpoints and report lines are always plain text.
export function el(tag, cls, ...children) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  node.append(...children.filter(v => v !== null && v !== undefined && v !== false));
  return node;
}
export const div = (cls, ...content) => el("div", cls, ...content);
export const span = (cls, ...content) => el("span", cls, ...content);
export const tag = (text, tone = "") => span("tag " + tone, text);
export const muted = text => el("p", "muted", text);
export const label = name => name.replaceAll("_", " ").replace(/^pr /, "PR ");
const ci = {SUCCESS: "CI passed", FAILURE: "CI failed", ERROR: "CI failed", PENDING: "CI running", EXPECTED: "CI running"};
export const ciLabel = checks => checks ? ci[checks] || "CI " + checks.toLowerCase() : "No CI result";
// GitHub writes its states in capitals.
export const sentence = name => name[0] + label(name.slice(1).toLowerCase());
export const countOf = (n, noun) => n + " " + noun + (n === 1 ? "" : "s");
export const clock = value => new Date(value).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
export const when = value => value ? new Date(value).toLocaleString([], {dateStyle:"medium", timeStyle:"short"}) : "No observation";
export const short = value => (value || "").slice(0, 9);
export const subhead = (name, title) => el("h2", "", icon(name), title);
export const group = (name, ...content) => el("section", "section", el("h3", "", name), ...content);

// The title leads with the number of questions waiting for an answer.
export function heading(text) {
  $("#title").textContent = text;
  document.title = (document.title.match(/^\(\d+\) /) || [""])[0] + text + " · WADE";
}

export function action(cls, handler, ...content) {
  const node = el("button", cls, ...content);
  node.type = "button";
  node.onclick = handler;
  return node;
}

export function link(text, url) {
  try {
    const parsed = new URL(url);
    if (parsed.protocol === "https:" && !parsed.username && !parsed.password) {
      const a = el("a", "external", text, icon("open"));
      a.href = parsed.href;
      a.rel = "noreferrer noopener";
      a.target = "_blank";
      return a;
    }
  } catch { /* Local evidence can be a path or commit ID. */ }
  return span("reference", text);
}

const marks = {done: "check", failed: "fail", active: "refresh", waiting: "time"};
const words = {done: "Done", failed: "Needs attention", active: "In progress", waiting: "Waiting", next: "Not started"};

export function stepList(steps, cls = "") {
  return el("ol", "steps " + cls, ...steps.map(({label: name, state, detail, lines, tools: who}) => {
    const item = el("li", "is-" + state, span("mark", marks[state] && icon(marks[state])),
      div("", el("strong", "", name), span("sr", ". " + words[state] + "."),
        detail && span("detail", ...who.map(toolIcon), detail),
        !["done", "next"].includes(state) && lines.length > 0 &&
          el("ul", "", ...lines.map(line => el("li", "", line)))));
    if (state === "active" || state === "waiting") item.setAttribute("aria-current", "step");
    return item;
  }));
}

// The same stages in one short line, for a row in a list.
export function track(steps) {
  const at = steps.findIndex(step => step.state !== "done");
  const dots = steps.map((step, i) => {
    const dot = el("i", "is-" + (step.state === "done" || i === at ? step.state : "later"));
    dot.title = step.label + (step.detail ? " · " + step.detail : "");
    return dot;
  });
  return span("track", ...dots,
    span("sr", at < 0 ? "All stages done. " : "Stage " + (at + 1) + " of " + steps.length + ", " + steps[at].label + ". "));
}

export function copyButton(value, text) {
  const button = action("secondary", async () => {
    try {
      await navigator.clipboard.writeText(value);
      button.replaceChildren(icon("check"), "Copied");
    } catch {
      button.textContent = "Select text to copy";
    }
    setTimeout(() => button.replaceChildren(icon("copy"), text), 2400);
  }, icon("copy"), text);
  return button;
}


// Form parts. The caller keeps every value, so a redraw loses nothing.
export function status() {
  const node = div("muted");
  node.setAttribute("role", "status");
  return node;
}

export function field(name, input, hint) {
  return el("label", "form-field", span("field-name", name), input, hint && muted(hint));
}

export function textField(value, change, hint = "") {
  const input = el("input");
  input.value = value;
  input.placeholder = hint;
  input.oninput = () => change(input.value);
  return input;
}

export function area(value, rows, change) {
  const input = el("textarea");
  input.rows = rows;
  input.value = value;
  input.oninput = () => change(input.value);
  return input;
}

// An entry is a value with its text, or a heading with entries of its own.
export function select(names, value, change) {
  const option = ([key, text]) => {
    if (!Array.isArray(text)) return new Option(text, key);
    const part = el("optgroup", "", ...text.map(option));
    part.label = key;
    return part;
  };
  const input = el("select", "", ...names.map(option));
  input.value = value;
  input.onchange = () => change(input.value);
  return input;
}

// Every known value, and a way to type one that the list does not have yet.
export function combo(values, value, change, {name, blank = "", hint = "", other = "Other…", max = 200} = {}) {
  const box = div("combo");
  const items = values.map(item => Array.isArray(item) ? item : [item, item]);
  const named = control => {
    if (name) control.setAttribute("aria-label", name);
    return control;
  };
  const typed = current => {
    const input = named(textField(current, text => change(text.trim()), hint));
    input.maxLength = max;
    return input;
  };
  const listed = current => {
    if (!items.length) return typed(current);
    const known = !current || items.some(([id]) => id === current);
    const own = "\u0000other";
    const list = named(select([["", blank], ...known ? items : [[current, current], ...items], [own, other]],
      current, id => {
        if (id !== own) return change(id);
        change("", true);
        const input = typed("");
        // Leaving it empty brings the list back.
        input.onblur = () => { if (!input.value.trim() && input.isConnected) box.replaceChildren(listed("")); };
        box.replaceChildren(input);
        input.focus();
      }));
    return list;
  };
  box.append(listed(value || ""));
  return box;
}

export function check(on, change, ...content) {
  const input = el("input");
  input.type = "checkbox";
  input.checked = on;
  input.onchange = () => change(input.checked);
  return el("label", "option", input, span("", ...content));
}

export const factList = facts =>
  el("dl", "", ...facts.flatMap(fact => [el("dt", "", label(fact.label)), el("dd", "", fact.value)]));
