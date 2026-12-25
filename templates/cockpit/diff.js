// Changed files that open in place, with their lines as Git tells them.
import {request} from "./api.js";
import {action, countOf, div, el, muted, span} from "./dom.js";

const kinds = {"+": "added", "-": "removed", "\\": "note"};
const spoken = {"+": "Added", "-": "Removed"};

function hunk({old, new: now, title, lines}) {
  const rows = lines.map(line => {
    const mark = line[0];
    const row = el("tr", kinds[mark] || "",
      el("td", "at", mark === "+" || mark === "\\" ? "" : old), el("td", "at", mark === "-" || mark === "\\" ? "" : now),
      el("td", "line", spoken[mark] && span("sr", spoken[mark] + ": "), mark === "\\" ? line.slice(2) : line.slice(1) || " "));
    if (mark !== "+" && mark !== "\\") old++;
    if (mark !== "-" && mark !== "\\") now++;
    return row;
  });
  return [title && el("tr", "place", el("td", "at"), el("td", "at"), el("td", "line", title)), ...rows].filter(Boolean);
}

export function patch({was, notes, hunks, cut}) {
  const body = el("tbody", "", ...hunks.flatMap((part, i) =>
    [i > 0 && el("tr", "skip", el("td", "at", "⋯"), el("td", "at"), el("td", "line")), ...hunk(part)].filter(Boolean)));
  const box = div("patch", was && muted("Was " + was), notes.length > 0 && muted(notes.join(" · ")),
    hunks.length > 0 && div("code-scroll", el("table", "code", body)),
    !hunks.length && !notes.length && !was && muted("No lines changed here now."),
    cut > 0 && muted(countOf(cut, "more line") + ". Open the folder in your editor to read them."));
  // A wide line scrolls inside its own box, which a keyboard must reach as well.
  const scroll = box.querySelector(".code-scroll");
  if (scroll) scroll.tabIndex = 0;
  return box;
}

const tally = hunks => {
  const all = hunks.flatMap(part => part.lines);
  return {added: all.filter(line => line[0] === "+").length, deleted: all.filter(line => line[0] === "-").length};
};
export const counts = (file, {added, deleted} = Array.isArray(file) ? tally(file) : file) =>
  span("counts", span("plus", "+" + added), " ", span("minus", "−" + deleted));

// One file to open. Its lines are read the first time, and again after a new reading of the page.
export function changedFile(path, extra, read) {
  const body = div("", muted("Reading the changes…"));
  const box = el("details", "file-line", el("summary", "", span("path", path), extra), body);
  let started = false;
  async function load() {
    started = true;
    body.replaceChildren(muted("Reading the changes…"));
    try {
      const {files} = await read();
      body.replaceChildren(...files.map(patch), files.length ? "" : muted("No lines changed here now."));
    } catch (error) {
      body.replaceChildren(muted(error.cause === "workflow" ? error.message : "Could not read these changes."), action("text-button", load, "Try again"));
    }
  }
  box.addEventListener("toggle", () => { if (box.open && !started) load(); });
  return box;
}

export const fileOf = (project, target) => path => () => request("read", {action: "file", project, path, ...target});
