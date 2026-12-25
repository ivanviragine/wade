import {$, action} from "./dom.js";

// What the pages share. A failed refresh drops everything that came from the last one.
// `moved` says that a page saw something newer than the rest of the data.
export const state = {data: null, moved: false, page: "today", reports: new Map(), refresh: async () => {}};

// Addresses look like #/work/KEY. The private link's fragment never contains a slash.
export const go = path => { location.hash = "/" + path; };
// A row that opens a page. Going back returns the focus to it.
export function opener(cls, path, ...content) {
  const node = action(cls, () => go(path), ...content);
  node.dataset.spot = "#/" + path;
  return node;
}

export const sources = () => state.data.standup.coverage;
export const issues = () => sources().filter(s => s.state !== "current" || s.gaps.length);
export const projects = () => sources().filter(s => s.source === "local");
// The one repository that every page shows. Empty for all of them.
export const chosen = () => $("#repo").value;
export const inView = () => projects().filter(s => !chosen() || s.project === chosen());
export const repos = work => [...new Set([work.project, ...work.local.map(row => row.project)])];
export const parked = work => work.local.some(row => row.checkpoint || row.delivery?.phase === "parked");
export const failing = p => ["FAILURE", "ERROR"].includes(p.checks);
export const cardFor = key => state.data.cards.find(card => card.key === key)
  || state.data.cards.find(card => card.aliases.includes(key));
