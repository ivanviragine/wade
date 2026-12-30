// Every choice of an AI tool, model and effort, on every page. The catalog comes from WADE.
import {combo, div, select} from "./dom.js";

export const tools = {
  "claude":"Claude Code", "codex":"Codex", "copilot":"GitHub Copilot", "cursor":"Cursor",
  "antigravity":"Antigravity", "antigravity-cli":"Antigravity CLI", "opencode":"OpenCode",
  "vscode":"VS Code", "grok":"Grok Build",
};

const toolShapes = new Map(Object.entries({
  claude: "M8 1.8v12.4M1.8 8h12.4M3.5 3.5l9 9m0-9-9 9",
  codex: "M1.15-6.3a2.25 2.25 0 0 1 2.25 2.25V.05a2.25 2.25 0 0 1-4.5 0v-4.1a2.25 2.25 0 0 1 2.25-2.25Z",
}));

export function toolIcon(tool) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("class", "ai-tool-icon");
  svg.setAttribute("aria-hidden", "true");
  svg.dataset.tool = tool;

  // Match the Claude Code and Codex marks in Crossby's usage dashboard.
  const codex = tool === "codex";
  const shape = toolShapes.get(tool) || "M1.5 2.5h13v11h-13zM4 5.5 6.5 8 4 10.5M8.5 10.5h3";
  for (let i = 0; i < (codex ? 6 : 1); i++) {
    const path = document.createElementNS(svg.namespaceURI, "path");
    path.setAttribute("d", shape);
    if (codex) path.setAttribute("transform", `translate(8 8) rotate(${i * 60})`);
    svg.append(path);
  }
  return svg;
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
