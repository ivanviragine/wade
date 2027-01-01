// What Today points out by itself: a few tips, and what happened while nobody was looking.
import {tools as names} from "./ai.js";
import {request} from "./api.js";
import {action, clock, div, el, icon, span, subhead} from "./dom.js";
import {toolIcon} from "./icons.js";
import {belongs, news, openJob} from "./jobs.js";
import {cardFor, covers, everything, go, repoMark, state, viewed} from "./state.js";

const MOST_TIPS = 3;
const MOST_EVENTS = 5;
export const often = {15: "15 minutes", 30: "30 minutes", 60: "hour", 120: "2 hours", 240: "4 hours"};
const tipLooks = {quiet: ["time", "amber"], unblocked: ["unlock", "teal"], overlap: ["overlap", "violet"], cleanup: ["box", "blue"]};
const eventLooks = {
  merged: ["merge", "violet"], closed: ["close", ""], opened: ["pr", "blue"], approved: ["check", "teal"],
  changes: ["review", "amber"], commented: ["review", "blue"], finished: ["check", "teal"], paused: ["pause", "amber"],
  declined: ["close", ""], failed: ["fail", "red"], unblocked: ["unlock", "teal"],
};
// They stay in place while a new answer changes what is in them.
const summary = el("section", "panel away");
const tips = el("section", "panel tips");
summary.setAttribute("aria-label", "Since you left");
tips.setAttribute("aria-label", "Tips");
let all = false; // Whether someone asked for every event of this absence.
let absence = null;
let heard = "";
let lastTell = 0;

// An action can read several repositories, and work can be shared by them.
export const here = item => {
  const reader = item.advice?.project;
  if (reader && (!covers([reader]) || repoMark(reader) !== item.marks?.[reader])) return false;
  if (item.job || item.together) return belongs(item);
  return covers(item.projects) && (!item.also?.length || covers(item.also))
    && (everything() || !Object.keys(item.marks || {}).length || viewed().some(name => item.marks[name] === repoMark(name)));
};
async function open(item) {
  if (item.job) return openJob(item.job);
  // The check read this work after the page did.
  if (!cardFor(item.work)) await state.refresh();
  go("work/" + item.work);
}
const badge = ([name, tone]) => span("badge " + tone, icon(name));
const sameDay = (a, b) => a.toDateString() === b.toDateString();
function moment(value) {
  const at = new Date(value);
  return sameDay(at, new Date()) ? clock(at) : at.toLocaleDateString([], {weekday: "short"}) + " " + clock(at);
}

// Tell WADE and draw its answer. Without one, what someone closed still leaves this page.
export function tell(change) {
  const told = send(change);
  if (change.read || change.dismiss) state.closed = Promise.all([state.closed, told]).then(() => {});
  return told;
}
async function send(change) {
  const view = state.data;
  const registered = view?.brief.registered;
  const turn = ++lastTell;
  try {
    const told = await request("brief", change);
    if (view && view === state.data && turn === lastTell && told.registered === registered) {
      view.brief = told;
      drawBrief();
    }
  } catch { /* It can return with the next reading. */ }
}

function dismiss(tip) {
  const {brief} = state.data;
  brief.tips = brief.tips.filter(other => other.key !== tip.key);
  brief.heads_up = brief.heads_up.filter(other => other.key !== tip.key);
  drawBrief();
  (tips.querySelector(".close") || document.querySelector("#title")).focus({preventScroll: true});
  tell({dismiss: tip.key});
}

const closing = (item, done) => {
  const close = action("close", done, icon("close"));
  close.setAttribute("aria-label", "Dismiss · " + item.title);
  return close;
};

export const author = (by, at) => span("by", "Suggested by ", toolIcon(by), (names[by] || by) + (at ? " · " + moment(at) : ""));

// Why CI probably failed, as an assistant read it. `form` lets the developer act on it.
export function likelyCause({by, cause}, form) {
  return div("tip heads-up cause", span("badge", icon("wade")),
    div("", el("strong", "", "Likely cause"), el("p", "", cause), author(by), form));
}

// An opinion, so it names its author and stands beside the facts that WADE checked.
export function headsUp(item, done) {
  const {advice} = item;
  return div("tip heads-up", span("badge", icon("wade")), div("", el("strong", "", item.title), el("p", "", item.text),
    advice && el("p", "", el("b", "", "Likely cause: "), advice.cause),
    el("ul", "proof", el("li", "about", item.about), ...item.facts.map(fact => el("li", "", icon("check"), fact))),
    action("text-button", () => open(item), advice?.instruction ? "See the prepared fix" : item.label, icon("arrow")),
    author(item.by, item.at)),
  done && closing(item, done));
}

function checkLine(check) {
  const text = !check.every ? "Want a heads-up about what matters most?"
    : check.running ? "Checking your work…"
    : "Checks every " + often[check.every] + (check.at ? " · last at " + moment(check.at) : "") + (check.note ? " · " + check.note : "");
  return div("check-foot", icon("wade"), span("", text),
    action("text-button", () => go("check"), check.every ? "Change" : "Set up"));
}

function drawTips(found, heads, check) {
  // One of each kind, so that three finished checkouts never hide a tool that waits.
  const kinds = new Set();
  const shown = found.filter(tip => here(tip) && !kinds.has(tip.kind) && kinds.add(tip.kind)).slice(0, MOST_TIPS);
  tips.hidden = !shown.length && !check;
  tips.replaceChildren(subhead("wade", "Tips"), ...heads.filter(here).map(item => headsUp(item, () => dismiss(item))),
    ...shown.map(tip => div("tip", badge(tipLooks[tip.kind]), div("", el("strong", "", tip.title),
      el("p", "", tip.at ? "No output since " + moment(tip.at) + ". " : "", tip.text),
      action("text-button", () => open(tip), tip.label, icon("arrow"))), closing(tip, () => dismiss(tip)))),
    check ? checkLine(check) : "");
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
        // Exactly what is on screen. The rest waits for another look.
        const projects = everything() ? null : viewed();
        const remaining = away.events.filter(event => !here(event));
        state.data.brief.away = remaining.length ? {...away, events: remaining} : null;
        drawBrief();
        document.querySelector("#title").focus({preventScroll: true});
        const marks = projects === null ? null : Object.fromEntries(projects.map(name => [name, repoMark(name)]));
        tell({read: away.left, projects, marks, registered: state.data.registered});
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
  drawTips(brief?.tips || [], brief?.heads_up || [], brief?.check);
  drawAway(brief?.away);
}

export function briefing() {
  heard = news();
  drawBrief();
  return {summary, tips};
}

// A tool stopped writing or went on, or a check ended. Only the server knows what that is worth.
export function newsChanged() {
  if (!state.data || state.page !== "today" || heard === news()) return;
  heard = news();
  tell({});
}
