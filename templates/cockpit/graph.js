// A recipe drawn as a graph. WADE names the stages and the ways back, the styles place the nodes,
// and the edges follow them. Nothing here decides what runs.
import {tools} from "./ai.js";
import {toolIcon} from "./marks.js";
import {action, div, el, icon, span, tag} from "./dom.js";

export const looks = {
  prepare: ["plan", "branch"], plan: ["plan", "plans"], plan_review: ["plan", "review"],
  test_first: ["build", "flask"], compare: ["build", "compare"], write: ["build", "edit"], checks: ["build", "check"],
  implementation_review: ["review", "search"], docs: ["review", "standup"],
  publish: ["ship", "pr"], pr_review: ["ship", "review"], merge: ["ship", "merge"],
};
export const phases = {plan: "Plan", build: "Build", review: "Review", ship: "Ship"};
const runners = {wade: "WADE", comitia: "Comitia", magoo: "Magoo", github: "GitHub"};
export const whoIs = name => tools[name] || runners[name] || name;
// A recipe can make the PR review optional. The writer waits for a choice between proposals.
export const ifNeeded = stage => stage.key === "write" ? "If needed" : "Optional";
export const stageIcon = key => span("node-icon for-" + looks[key][0], icon(looks[key][1]));

function svg(name, values, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", name);
  for (const [key, value] of Object.entries(values)) node.setAttribute(key, value);
  node.append(...children);
  return node;
}

// Straight runs with rounded corners, tighter where two corners are close.
function line(points) {
  const toward = (corner, other) => {
    const x = other[0] - corner[0], y = other[1] - corner[1];
    const far = Math.hypot(x, y), step = far && Math.min(10, far / 2) / far;
    return [corner[0] + x * step, corner[1] + y * step];
  };
  return points.slice(1, -1).reduce((path, corner, i) =>
    path + "L" + toward(corner, points[i]) + "Q" + corner + " " + toward(corner, points[i + 2]), "M" + points[0])
    + "L" + points.at(-1);
}

function head([[fromX, fromY], [x, y]]) {
  const dx = Math.sign(x - fromX), dy = Math.sign(y - fromY);
  const side = turn => [x - dx * 7 + dy * 4 * turn, y - dy * 7 + dx * 4 * turn];
  return "M" + [x, y] + "L" + side(1) + "L" + side(-1) + "Z";
}

const place = ({offsetLeft: left, offsetTop: top, offsetWidth: width, offsetHeight: height}) => ({
  left, top, right: left + width, bottom: top + height, middle: left + width / 2,
  high: top + height * .3, half: top + height * .47, low: top + height * .68, end: top + height * .87,
});

// Around the stages between two in one column, on the inside of the lane that enters it.
function past(a, b) {
  const lane = b.left - 9;
  return [[a.left, a.end], [lane, a.end], [lane, b.low], [b.left, b.low]];
}

// Going on uses the lower side of a node and coming back the upper one, so the two never share a line.
function onward(a, b, adjacent) {
  if (a.left === b.left) return adjacent ? [[a.middle, a.bottom], [b.middle, b.top]] : past(a, b);
  const lane = b.left - 15;
  return [[a.right, a.low], [lane, a.low], [lane, b.low], [b.left, b.low]];
}

// Two stages take work back, so each has its own lane and its own way in.
function back(a, b, adjacent, outer) {
  if (a.left === b.left && adjacent) return [[a.right - 26, a.top], [a.right - 26, b.bottom]];
  const from = a.left === b.left ? a.right : a.left;
  const [lane, end] = outer ? [b.right + 23, b.half] : [b.right + 13, b.high];
  return [[from, a.high], [lane, a.high], [lane, end], [b.right, end]];
}

export function createGraph(choose) {
  const edges = svg("svg", {class: "flow-edges", "aria-hidden": "true"});
  const list = el("ol", "flow-stages");
  const key = (cls, text) => span("flow-key " + cls, text);
  const node = div("flow", edges, list, div("flow-legend", key("is-next", "Next stage"),
    key("is-back", "Goes back"), key("is-off", "Skipped")));
  const nodes = new Map();
  let stages = [], chosen = null, pointed = null;

  const returns = (from, to) => stages.findIndex(s => s.key === to) < stages.findIndex(s => s.key === from);

  function light() {
    const key = pointed || chosen;
    edges.classList.toggle("is-focused", Boolean(key));
    for (const edge of edges.children) {
      edge.classList.toggle("is-lit", edge.dataset.from === key || edge.dataset.to === key);
    }
  }

  function connect() {
    if (!node.isConnected) return;
    const order = stages.map(stage => stage.key);
    const at = new Map(order.map(name => [name, place(nodes.get(name).item)]));
    const near = (from, to) => Math.abs(order.indexOf(from) - order.indexOf(to)) === 1;
    const edge = (kind, from, to, points) => {
      const drawn = svg("g", {class: "edge is-" + kind}, svg("path", {d: line(points)}),
        svg("path", {d: head(points.slice(-2)), class: "edge-head"}));
      Object.assign(drawn.dataset, {from, to});
      return drawn;
    };
    // An unknown stage has no path. WADE could not say what runs.
    const path = order.filter((_, i) => ["runs", "optional"].includes(stages[i].state));
    const jumps = stages.filter(stage => stage.state !== "skipped").flatMap(({key: from, routes}) =>
      [...new Set(routes.map(route => route.to).filter(Boolean))].map(to => [from, to]));
    edges.replaceChildren(
      ...jumps.filter(([from, to]) => returns(from, to)).map(([from, to]) =>
        edge("back", from, to, back(at.get(from), at.get(to), near(from, to), to === "checks"))),
      ...jumps.filter(([from, to]) => !returns(from, to) && path.indexOf(to) > path.indexOf(from) + 1).map(([from, to]) =>
        edge("next", from, to, past(at.get(from), at.get(to)))),
      ...path.slice(1).map((to, i) =>
        edge("next", path[i], to, onward(at.get(path[i]), at.get(to), near(path[i], to)))));
    light();
  }
  const watch = new ResizeObserver(connect);
  watch.observe(list);  // A centered column can move without any node changing its size.

  function add(name) {
    const card = action("flow-card", () => choose(name));
    card.setAttribute("aria-controls", "flow-inspector");
    card.setAttribute("aria-expanded", String(name === chosen));
    const phase = span("flow-phase", phases[looks[name][0]]);
    const item = el("li", "", phase, card);
    item.dataset.stage = name;
    const point = on => () => { pointed = on ? name : null; light(); };
    item.addEventListener("pointerenter", point(true));
    item.addEventListener("pointerleave", point(false));
    nodes.set(name, {item, card, phase});
    watch.observe(item);
  }

  return {
    node,
    draw(next) {
      stages = next;
      const seen = {};
      for (const stage of next) {
        if (!nodes.has(stage.key)) add(stage.key);
        const {item, card, phase} = nodes.get(stage.key);
        // Its phase and its turn there choose the cell, so the order on screen is the order of the run.
        const [group] = looks[stage.key];
        seen[group] = (seen[group] || 0) + 1;
        item.dataset.cell = group + "-" + seen[group];
        phase.hidden = seen[group] > 1;
        const off = stage.state === "skipped";
        const facts = [stage.limit && tag(stage.limit), stage.required && !off && tag("Required", "amber"),
          stage.state === "optional" && tag(ifNeeded(stage)), off && tag("Skipped")].filter(Boolean);
        item.className = "flow-stage is-" + stage.state;
        card.replaceChildren(
          span("node-head", stageIcon(stage.key), el("strong", "", stage.label), span("sr", ". ")),
          ...stage.tools.length || stage.note ? [span("node-who",
            ...stage.tools.map(name => span("node-tool", tools[name] && toolIcon(name), whoIs(name))),
            stage.note && span("node-note", stage.note))] : [],
          ...facts.length ? [span("node-facts", ...facts)] : [],
          ...stage.routes.filter(route => route.to && returns(stage.key, route.to)).map(route =>
            span("node-way", icon("return"), span("sr", "Goes back: "), route.when)));
      }
      const items = next.map(({key: name}) => nodes.get(name).item);
      if (items.some((item, i) => list.children[i] !== item)) list.replaceChildren(...items);
      connect();
    },
    select(name) {
      chosen = name;
      for (const [other, {card}] of nodes) card.setAttribute("aria-expanded", String(other === name));
      light();
    },
    focus: name => nodes.get(name)?.card.focus(),
    // A page that is redrawn makes a new graph.
    close: () => watch.disconnect(),
  };
}
