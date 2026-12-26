// One text field that points at a list. The focus stays in the field, so typing goes on.
import {div, el} from "./dom.js";

export function picker(entry, list, {draw, choose, leave, keepChoice = false}) {
  let options = [], at = 0, pointed = false, lost = false;

  function point(index) {
    at = lost ? -1 : Math.max(0, Math.min(index, options.length - 1));
    options.forEach(({node}, i) => node.setAttribute("aria-selected", String(i === at)));
    options[at]?.node.scrollIntoView({block: "nearest"});
    entry.setAttribute("aria-activedescendant", options[at]?.node.id || "");
  }

  // Each group is a name, or none, and choices that already know their content.
  function show(groups, same = () => false) {
    // What someone pointed at stays there while slower answers arrive.
    const held = pointed && options[at];
    options = [];
    list.replaceChildren(...groups.filter(([, found]) => found.length).map(([name, found]) => {
      const box = div("", name && el("h3", "group", name), ...found.map(choice => {
        const index = options.length;
        const node = div("option-row " + (choice.cls || ""), ...choice.content);
        node.id = list.id + "-" + index;
        node.setAttribute("role", "option");
        node.onclick = () => choose(choice);
        node.onpointermove = () => { lost = false; pointed = true; if (at !== index) point(index); };
        options.push({choice, node});
        return node;
      }));
      box.setAttribute("role", "group");
      if (name) box.setAttribute("aria-label", name);
      return box;
    }));
    const sameIndex = held ? options.findIndex(({choice}) => same(choice, held.choice)) : -1;
    if (keepChoice && held && sameIndex < 0) lost = true;
    pointed = sameIndex >= 0;
    point(pointed ? sameIndex : 0);
  }

  entry.oninput = () => { lost = false; pointed = false; draw(); };
  entry.onkeydown = event => {
    const moves = {ArrowDown: at + 1, ArrowUp: at - 1};
    if (event.key in moves) {
      event.preventDefault();
      lost = false;
      pointed = true;
      point(moves[event.key]);
    } else if (event.key === "Escape") {
      event.preventDefault(); // The browser would only clear the text.
      leave();
    } else if (event.key === "Enter" && !event.isComposing) {
      event.preventDefault();
      if (options[at]) choose(options[at].choice);
    }
  };
  return {show, reset() { lost = false; pointed = false; entry.value = ""; }};
}
