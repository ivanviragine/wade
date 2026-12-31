// Where the reader was on each page. Going back, or a new reading of the same page, returns there.
import {$} from "./dom.js";

const view = $("#view");
const title = $("#title");
const entries = new Map(); // By history entry, for Back and Forward.
const pages = new Map(); // By address, for the link above a title.
let entry = mark();
let shown = address();
let linkedBack = false;
let release = () => {};
let settling = false;

function address() {
  return location.hash || "#/today";
}

function mark() {
  if (!history.state?.entry) history.replaceState({entry: Date.now() + Math.random()}, "");
  return history.state.entry;
}

function note() {
  if (settling) return;
  entries.set(entry, window.scrollY);
  pages.set(shown, window.scrollY);
}

const spot = name => [...view.querySelectorAll("[data-spot]")].find(node => node.dataset.spot === name);

// Lists arrive after the page is drawn. Wait for them, unless the reader moves first.
function settle(top, name) {
  release();
  const timer = setTimeout(() => release(), 10_000);
  const watcher = new ResizeObserver(() => reach());
  const inputs = ["wheel", "touchstart", "pointerdown", "keydown"];
  const stop = () => release();
  settling = true;
  release = () => {
    release = () => {};
    settling = false;
    clearTimeout(timer);
    watcher.disconnect();
    for (const type of inputs) removeEventListener(type, stop, true);
    note();
  };
  for (const type of inputs) addEventListener(type, stop, {capture: true, passive: true});
  function reach() {
    const node = name && spot(name);
    if (node) {
      node.focus({preventScroll: true});
      name = null;
    }
    window.scrollTo(0, top);
    if (!name && window.scrollY >= top - 1) release();
  }
  reach();
  if (settling) watcher.observe(view);
}

// Replace part of a page without dropping the focus of the row someone is on.
export function swap(node, change) {
  const held = document.activeElement;
  const name = node.contains(held) && held.closest("[data-spot]")?.dataset.spot;
  change();
  if (name) spot(name)?.focus({preventScroll: true});
}

// Sections the reader opened or closed on this page. A newer reading draws them again, sometimes
// in the middle of a sentence, so each new copy starts the way the reader left the last one.
const folds = new Map();
// "1 changed path" and "2 changed paths" name the same section.
const words = node => node?.textContent.replace(/\d+/g, "#").replace(/s\b/g, "") || "";
function foldName(node) {
  const area = node.parentElement.closest("li, section, .panel, details");
  const lead = area?.querySelector(area.matches("details") ? "summary" : "h2, h3, label");
  return words(lead) + " · " + words(node.querySelector("summary"));
}
function eachFold(use) {
  const seen = new Map();
  for (const node of view.querySelectorAll("details")) {
    const name = foldName(node);
    const turn = seen.get(name) || 0;
    seen.set(name, turn + 1);
    use(node, name + " " + turn);
  }
}
view.addEventListener("toggle", e => {
  if (e.target.matches("details")) eachFold((node, name) => { if (node === e.target) folds.set(name, node.open); });
}, true);
const placed = new WeakSet();
new MutationObserver(() => eachFold((node, name) => {
  if (placed.has(node)) return;
  placed.add(node);
  if (folds.has(name) && folds.get(name) !== node.open) node.open = folds.get(name);
})).observe(view, {childList: true, subtree: true});

// A new page starts at its title. Back returns to the row that opened the page being left.
export function arrive(render) {
  release();
  const left = shown;
  entry = mark();
  folds.clear();
  render();
  shown = address();
  const known = entries.get(entry) ?? (linkedBack ? pages.get(shown) : undefined);
  linkedBack = false;
  title.focus({preventScroll: true});
  settle(known ?? 0, known === undefined ? null : left);
}

// The same page with newer content. Its height can change before the rest of it arrives.
export function redraw(render) {
  const top = window.scrollY;
  const held = document.activeElement;
  const name = view.contains(held) ? held.closest("[data-spot]")?.dataset.spot : null;
  render();
  shown = address();
  settle(top, name);
}

// Boot draws a quick snapshot, then a fresh one. Wait for the fresh page before settling.
let reload;
try {
  const saved = JSON.parse(sessionStorage.getItem("wade-position"));
  if (saved?.entry === entry && saved.work === shown) reload = saved;
  sessionStorage.removeItem("wade-position");
} catch { /* Nothing to restore. */ }
for (const type of ["wheel", "touchstart", "pointerdown", "keydown"]) {
  if (reload) addEventListener(type, () => { reload = null; }, {capture:true, once:true, passive:true});
}
export function restorePosition() {
  if (reload && shown === reload.work) settle(reload.top, null);
  reload = null;
}
addEventListener("pagehide", () => {
  if (!shown.startsWith("#/work/")) return;
  try { sessionStorage.setItem("wade-position", JSON.stringify({entry, work:shown, top:window.scrollY})); }
  catch { /* Private storage unavailable. */ }
});
history.scrollRestoration = "manual";
addEventListener("scroll", note, {passive: true});
$("#back").onclick = () => { linkedBack = true; };
