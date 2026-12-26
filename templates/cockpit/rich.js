// Formatted text. WADE sends a tree of known pieces, and this builds plain elements from it.
import {request} from "./api.js";
import {div, el, link} from "./dom.js";

// The page already has a title and section names, so the text's own headings start below them.
const names = {h1: "h3", h2: "h3", h3: "h4", h4: "h4", h5: "h4", h6: "h4"};

function build(node) {
  if (typeof node === "string") return node;
  const {tag, href, start, children = []} = node;
  const inside = children.map(build);
  if (tag === "a") {
    const known = link("", href || "");
    // Any other address, such as one inside the repository, has no page to open here.
    if (!known.matches("a")) return el("span", "", ...inside);
    known.prepend(...inside);
    return known;
  }
  const made = el(names[tag] || tag, "", ...inside);
  if (start != null) made.start = start;
  if (tag === "li" && /^[☐☑] /.test(made.textContent)) made.className = "box";
  return tag === "table" ? div("table", made) : made;
}

const known = new Map();
const marked = /[*_`#[\]<>|~]|https:|^\s*([-+]|\d+[.)])\s/m;

// Show the words at once. Their shape follows a moment later, or not at all if WADE is gone.
// A tracker keeps each new line, while a plan's file wraps them.
export function prose(text, cls = "", {wrapped = false} = {}) {
  const box = div("rich " + (wrapped ? "" : "lines ") + cls);
  const show = blocks => box.replaceChildren(...blocks.map(build));
  if (known.has(text)) show(known.get(text));
  else {
    box.append(el("p", "plain", text));
    if (marked.test(text) || /\n\s*\n/.test(text)) request("read", {action: "text", text}).then(({blocks}) => {
      if (known.size > 200) known.clear();
      known.set(text, blocks);
      show(blocks);
    }, () => {});
  }
  return box;
}
