// What Today points out by itself: a few tips, and what happened while nobody was looking.
import {request} from "./api.js";
import {action, clock, div, el, icon, span, subhead} from "./dom.js";
import {openJob, quietJobs} from "./jobs.js";
import {chosen, go, state} from "./state.js";

const MOST_TIPS = 3;
const MOST_EVENTS = 5;
const tipLooks = {quiet: ["time", "amber"], unblocked: ["unlock", "teal"], overlap: ["overlap", "violet"], cleanup: ["box", "blue"]};
const eventLooks = {
  merged: ["merge", "violet"], closed: ["close", ""], opened: ["pr", "blue"], approved: ["check", "teal"],
  changes: ["review", "amber"], commented: ["review", "blue"], finished: ["check", "teal"], paused: ["pause", "amber"],
  failed: ["fail", "red"], unblocked: ["unlock", "teal"],
};
// They stay in place while a new answer changes what is in them.
const summary = el("section", "panel away");
const tips = el("section", "panel tips");
summary.setAttribute("aria-label", "Since you left");
tips.setAttribute("aria-label", "Tips");
let all = false; // Whether someone asked for every event of this absence.
let absence = null;
let quiet = "";

const here = item => !chosen() || item.projects.includes(chosen());
const open = item => item.job ? openJob(item.job) : go("work/" + item.work);
const badge = ([name, tone]) => span("badge " + tone, icon(name));
const sameDay = (a, b) => a.toDateString() === b.toDateString();
function moment(value) {
  const at = new Date(value);
  return sameDay(at, new Date()) ? clock(at) : at.toLocaleDateString([], {weekday: "short"}) + " " + clock(at);
}

// Tell WADE and draw its answer. Without one, what someone closed still leaves this page.
async function tell(change) {
  try {
    const told = await request("brief", change);
    if (state.data) state.data.brief = told;
  } catch { /* It can return with the next reading. */ }
  drawBrief();
}

function dismiss(tip) {
  state.data.brief.tips = state.data.brief.tips.filter(other => other !== tip);
  drawBrief();
  (tips.querySelector(".close") || document.querySelector("#title")).focus({preventScroll: true});
  tell({dismiss: tip.key});
}

function drawTips(found) {
  // One of each kind, so that three finished checkouts never hide a tool that waits.
  const kinds = new Set();
  const shown = found.filter(tip => here(tip) && !kinds.has(tip.kind) && kinds.add(tip.kind)).slice(0, MOST_TIPS);
  tips.hidden = !shown.length;
  tips.replaceChildren(subhead("wade", "Tips"), ...shown.map(tip => {
    const close = action("close", () => dismiss(tip), icon("close"));
    close.setAttribute("aria-label", "Dismiss · " + tip.title);
    return div("tip", badge(tipLooks[tip.kind]), div("", el("strong", "", tip.title),
      el("p", "", tip.at ? "No output since " + moment(tip.at) + ". " : "", tip.text),
      action("text-button", () => open(tip), tip.label, icon("arrow"))), close);
  }));
}

function drawAway(away) {
  if (away?.left !== absence) all = false;
  absence = away?.left;
  const events = (away?.events || []).filter(here);
  summary.hidden = !events.length;
  if (!events.length) return summary.replaceChildren();
  const shown = all ? events : events.slice(0, MOST_EVENTS);
  const more = events.length - shown.length;
  summary.replaceChildren(
    div("between", subhead("return", "Since you left"), span("since", moment(away.left)),
      action("secondary", () => {
        const project = chosen() || null;
        const remaining = away.events.filter(event => !here(event));
        state.data.brief.away = remaining.length ? {...away, events: remaining} : null;
        drawBrief();
        document.querySelector("#title").focus({preventScroll: true});
        tell({read: away.left, project});
      }, "Got it")),
    el("ol", "events", ...shown.map(event => el("li", "", action("event", () => open(event),
      badge(eventLooks[event.kind]), span("event-text", el("strong", "", event.title), span("", event.text)),
      el("time", "", moment(event.at)))))),
    more > 0 ? action("text-button", () => {
      all = true;
      drawBrief();
      summary.querySelectorAll(".event")[MOST_EVENTS]?.focus();
    }, "Show " + more + " more") : "");
}

export function drawBrief() {
  const brief = state.data?.brief;
  drawTips(brief?.tips || []);
  drawAway(brief?.away);
}

export function briefing() {
  quiet = quietJobs();
  drawBrief();
  return {summary, tips};
}

// A tool stopped writing, or went on. Only the server knows whether that is worth a tip.
export function quietChanged() {
  if (!state.data || state.page !== "today" || quiet === quietJobs()) return;
  quiet = quietJobs();
  tell({});
}
