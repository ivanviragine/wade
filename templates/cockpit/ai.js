// Every choice of an AI tool, model and effort, on every page. The catalog comes from WADE.
import {combo, div, select} from "./dom.js";

export const tools = {
  "claude":"Claude Code", "codex":"Codex", "copilot":"GitHub Copilot", "cursor":"Cursor",
  "antigravity":"Antigravity", "antigravity-cli":"Antigravity CLI", "opencode":"OpenCode",
  "vscode":"VS Code", "grok":"Grok Build",
};

// The marks of Crossby's usage bar. Magoo and Comitia draw the same ones.
const stroke = (d, color, width) => ["path", {d, fill:"none", stroke:color, "stroke-width":width,
  "stroke-linecap":"round", "stroke-linejoin":"round"}];
const fill = (d, color) => ["path", {d, fill:color}];
const dot = (r, values) => ["circle", {cx:8, cy:8, r, ...values}];
const box = (x, y, width, height, rx, color, more) => ["rect", {x, y, width, height, rx, fill:color, ...more}];
const orange = "light-dark(#d96643,#f08c6a)", green = "light-dark(#059669,#34d399)";
const ink = "light-dark(#334155,#e2e8f0)", onGrok = "light-dark(#fff,#0f172a)";
const star = [fill("M8 .8C8.7 5.2 10.8 7.3 15.2 8 10.8 8.7 8.7 10.8 8 15.2 7.3 10.8 5.2 8.7.8 8 5.2 7.3 7.3 5.2 8 .8Z", "sweep")];
const marks = new Map(Object.entries({
  claude: [stroke("M8 1.8v12.4M1.8 8h12.4M3.5 3.5l9 9m0-9-9 9", orange, 1.85), dot(2.1, {fill:orange})],
  codex: Array.from({length:6}, (_, i) => box(-1.1, -6.3, 4.5, 8.6, 2.25, "none",
    {stroke:green, "stroke-width":1.25, transform:`translate(8 8) rotate(${i * 60})`})),
  copilot: [box(.8, 3, 14.4, 10, 4.8, "light-dark(#6d28d9,#8b5cf6)"),
    box(2.5, 4.9, 11, 6.2, 3.1, "#1e1b4b", {"fill-opacity":.36}),
    box(4.5, 6.3, 2.3, 3.5, 1.15, "#fff"), box(9.2, 6.3, 2.3, 3.5, 1.15, "#fff")],
  antigravity: star, "antigravity-cli": star,
  cursor: [fill("M8 1.2l6.2 3.5L8 8.2 1.8 4.7Z", "light-dark(#0284c7,#38bdf8)"),
    fill("M1.8 4.7 8 8.2v6.6l-6.2-3.5Z", "light-dark(#1e293b,#94a3b8)"),
    fill("M14.2 4.7 8 8.2v6.6l6.2-3.5Z", "light-dark(#475569,#e2e8f0)")],
  grok: [dot(6.8, {fill:"light-dark(#111827,#f8fafc)"}), dot(3.6, {fill:"none", stroke:onGrok, "stroke-width":1.6}),
    stroke("M4 12.2l8.2-8.4", onGrok, 1.85)],
  opencode: [stroke("M4 2h8v12H4zM6.5 4.5h3v7h-3z", ink, 1.55)],
  vscode: [stroke("m2 5 2-2 7 6.5v-8L14 3v10l-3 1.5v-8L4 13l-2-2 3-3-3-3Z", "light-dark(#0369a1,#38bdf8)", 1.3)],
}));
const terminal = [stroke("M1.5 2.5h13v11h-13zM4 5.5 6.5 8 4 10.5M8.5 10.5h3", ink, 1.55)];
let sweeps = 0;

// Decorative: the name of the tool is always beside it.
export function toolIcon(tool) {
  const make = (name, values, ...children) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (const [key, value] of Object.entries(values)) node.setAttribute(key, value);
    node.append(...children);
    return node;
  };
  return make("svg", {viewBox:"0 0 16 16", class:"ai-tool-icon", "aria-hidden":"true", "data-tool":tool},
    ...(marks.get(tool) || terminal).flatMap(([name, values]) => {
      if (values.fill !== "sweep") return [make(name, values)];
      // Each drawing owns its gradient. A shared one disappears with the panel it was drawn in.
      const id = `tool-sweep-${sweeps += 1}`;
      const stops = [[0, "#3b82f6"], [.55, "#6366f1"], [1, "#ec4899"]];
      return [make("linearGradient", {id, x1:0, y1:0, x2:1, y2:1},
        ...stops.map(([offset, color]) => make("stop", {offset, "stop-color":color}))),
      make(name, {...values, fill:`url(#${id})`})];
    }));
}
const levels = {low: "Low", medium: "Medium", high: "High", xhigh: "Extra high", max: "Max"};

// Names for a tool selector. `mark` says which of them are installed.
export const toolNames = (catalog, mark = false) => Object.fromEntries(Object.entries(catalog).map(
  ([id, tool]) => [id, (tools[id] || id) + (mark && tool.installed ? " · detected" : "")]));

// The efforts one tool takes with a model. A model WADE does not list may take any of them.
export function effortsOf(can, model) {
  if (!model) return can.default_efforts;
  return Object.hasOwn(can.models, model) ? can.models[model] : can.efforts;
}

// A saved level the model does not take stays visible, so it can be seen and changed.
function effortPicker(offered, value, change, name) {
  const items = offered.map(id => [id, levels[id] || id]);
  if (value && !offered.includes(value)) items.push([value, (levels[value] || value) + " · not offered"]);
  const input = select([["", "Tool default"], ...items], value || "", change);
  input.disabled = !items.length;
  if (name) input.setAttribute("aria-label", name);
  return input;
}

// The model and effort of one tool. The effort list follows the model.
export function modelEffort(can, choice, change, names = {}) {
  let {model = null, effort = null} = choice;
  const efforts = div("");
  const draw = () => efforts.replaceChildren(effortPicker(effortsOf(can, model), effort, value => {
    effort = value || null;
    change({effort});
  }, names.effort));
  const pick = (value, typing) => {
    model = value || null;
    change({model});
    // Between the list and a typed ID there is no model yet, so the effort waits.
    if (!typing && effort && !effortsOf(can, model).includes(effort)) {
      effort = null;
      change({effort});
    }
    draw();
  };
  let models;
  if (can.supports_model) {
    models = combo(Object.keys(can.models), model, pick,
      {name: names.model, blank: "Tool default", hint: "Model ID", other: "Other model ID…"});
  } else {
    models = select([["", "Tool default"]], "", () => {});
    models.disabled = true;
    if (names.model) models.setAttribute("aria-label", names.model);
  }
  draw();
  return [models, efforts];
}
