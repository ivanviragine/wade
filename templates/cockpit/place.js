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

// A new page starts at its title. Back returns to the row that opened the page being left.
export function arrive(render) {
  release();
  const left = shown;
  entry = mark();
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

history.scrollRestoration = "manual";
addEventListener("scroll", note, {passive: true});
$("#back").onclick = () => { linkedBack = true; };
