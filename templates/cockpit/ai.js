// Every choice of an AI tool, model and effort, on every page. The catalog comes from WADE.
import {combo, div, select, span} from "./dom.js";
import {toolIcon} from "./icons.js";

export const tools = {
  "claude":"Claude Code", "codex":"Codex", "copilot":"GitHub Copilot", "cursor":"Cursor",
  "antigravity":"Antigravity", "antigravity-cli":"Antigravity CLI", "opencode":"OpenCode",
  "vscode":"VS Code", "grok":"Grok Build",
};

// A tool by its mark and name, in a line of facts.
export const byTool = id => span("by-tool", toolIcon(id), tools[id] || id);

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
