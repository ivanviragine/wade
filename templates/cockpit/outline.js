// A launch before it starts: its stages in order, who does each one and who is nearly out of quota.
import {request} from "./api.js";
import {tools} from "./ai.js";
import {action, div, el, muted, span, tag} from "./dom.js";
import {ifNeeded, looks, phases, stageIcon, whoIs} from "./graph.js";
import {toolIcon} from "./icons.js";
import {go, state} from "./state.js";

// Every launch gets its own checkout, and docs often belong to the review. Neither is a choice.
const worthShowing = stage => stage.key !== "prepare" && stage.state !== "skipped"
  && (stage.key !== "docs" || stage.tools.length > 0);

function step(stage) {
  const who = stage.tools.flatMap((name, i) => [i > 0 && " / ", tools[name] && toolIcon(name), whoIs(name)]);
  const node = el("li", "", stageIcon(stage.key), div("", el("strong", "", stage.label),
    span("outline-who", who.length > 0 && el("b", "", ...who), stage.note !== "Tool default" && span("", stage.note)),
    stage.state === "optional" && tag(ifNeeded(stage))));
  node.dataset.tools = stage.tools.join(" ");
  return node;
}

const offer = () => div("outline-offer", muted("WADE can mark a tool here when it is nearly out of quota."),
  action("text-button", () => go("usage"), "Choose a level under Usage"));

async function room(names, node, warnings, offers) {
  const checking = muted("Checking how much quota these tools have left…");
  warnings.append(checking);
  try {
    const {percent, tight} = await request("alerts", {action: "room", tools: names});
    checking.remove();
    if (percent === null && offers) warnings.append(offer());
    for (const {tool, used, title, body} of tight) {
      for (const item of node.querySelectorAll('[data-tools~="' + tool + '"]')) {
        item.append(tag(used >= 100 ? "No quota left" : used + "% used", used >= 100 ? "red" : "amber"));
      }
      warnings.append(div("callout tight", el("strong", "", toolIcon(tool), title), el("p", "", body)));
    }
  } catch {
    checking.textContent = "Could not check how much quota these tools have left.";
  }
}

// The warnings go below the buttons, so that a slow answer never moves what someone is about to click.
export function outline(stages, {offers = false} = {}) {
  const shown = stages.filter(worthShowing);
  const warnings = div("outline-room");
  if (!shown.length) return {picture: null, warnings};
  const node = el("ol", "outline", ...Object.entries(phases).map(([key, name]) => {
    const found = shown.filter(stage => looks[stage.key][0] === key);
    return found.length > 0 && el("li", "for-" + key, span("outline-phase", name), el("ol", "", ...found.map(step)));
  }));
  const names = [...new Set(shown.flatMap(stage => stage.tools))].filter(name => Object.hasOwn(tools, name));
  if (names.length && !state.data?.offline) room(names, node, warnings, offers);
  const without = stages.filter(stage => stage.state === "skipped").map(stage => stage.label);
  return {picture: div("outline-box", node, without.length > 0 && muted("Not part of this: " + without.join(", ") + ".")), warnings};
}
