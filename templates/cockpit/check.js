// The WADE check: how often it runs and what it looks at. Every change here is saved at once.
import {tools as names} from "./ai.js";
import {request} from "./api.js";
import {askWade} from "./ask.js";
import {headsUp, here, often, tell} from "./brief.js";
import {action, div, el, icon, muted, span, status, subhead, tag, textField} from "./dom.js";
import {load} from "./launch.js";
import {repositories, state, viewMark, viewName} from "./state.js";

const topics = {
  ci: ["fail", "red", "CI failures", "A check fails on one of your PRs"],
  reviews: ["review", "violet", "Reviews and approvals", "Answers to your PRs, and PRs that wait for you"],
  merge: ["merge", "teal", "Merging", "A PR is ready, behind or in conflict"],
  agents: ["terminal", "amber", "AI tools at work", "One waits for you, went quiet or failed"],
  tasks: ["task", "blue", "Next tasks", "What to start, by due date and priority"],
};
const intervals = {0: "Off", 15: "15 min", 30: "30 min", 60: "1 hour", 120: "2 hours", 240: "4 hours"};
const problem = error => error.cause === "workflow" ? error.message : "WADE did not confirm this. Try again.";
// A slow check goes on when someone leaves this page. Coming back shows that it still runs.
let checking = null;
let saving = Promise.resolve(); // One change after the other, so the last one stays.
let page = null;

export function checkPage() {
  // A new reading of the work changes nothing here, and could take away a click or a text.
  if (page?.isConnected) {
    if (shownScope !== viewMark()) recheckResult();
    return page;
  }
  page = div("", muted("Reading your choices…"));
  load(page, "check", {action: "read"}, draw);
  return page;
}

function tile(input, tone, name, title, detail) {
  return el("label", "tile", input, span("badge " + tone, icon(name)),
    span("", el("strong", "", title), span("", detail)), span("mark", icon("check")));
}

// The header changed while the last result is still on the page.
let again = () => {};
let shownScope;
export const recheckResult = () => {
  shownScope = viewMark();
  again();
};

function draw(panel) {
  again = () => {};
  let {choice} = panel;
  let kept = choice; // What WADE confirmed.
  let turn = 0;
  const said = status();
  const result = div("");
  const mode = span("");
  const now = action("secondary", () => run(), icon("refresh"), "Check now");

  const show = () => {
    mode.replaceChildren(choice.every ? tag("Every " + often[choice.every], "teal") : tag("Off"));
    for (const input of form.querySelectorAll("[name=topic]")) {
      input.checked = choice.topics.includes(input.value);
      // It needs something to look at.
      input.disabled = input.checked && choice.topics.length === 1;
    }
    logs.disabled = !choice.topics.includes("ci");
    logs.checked = choice.logs && !logs.disabled;
    const destination = state.data?.projects ? "all registered repositories" : repositories()[0]?.project || "this repository";
    sends.textContent = "Titles, dates and states from " + destination
      + (logs.checked ? ", plus excerpts from failed checks." : ".");

    for (const input of form.querySelectorAll("[name=every]")) input.checked = Number(input.value) === (choice.every || 0);
  };
  // Answers can arrive out of order. Only the last one says what is saved.
  async function save(change) {
    const mine = turn += 1;
    choice = {...choice, ...change};
    show();
    said.className = "muted";
    said.textContent = "Saving…";
    try {
      const write = saving.then(() => request("check", {action: "save", change}));
      saving = write.catch(() => {});
      kept = (await write).choice;
      if (mine !== turn) return;
      choice = kept;
      said.textContent = !choice.every ? "Saved. The check is off."
        : "Saved. WADE checks every " + often[choice.every] + " while wade ui is open.";
      tell({});
    } catch (error) {
      if (mine !== turn) return;
      choice = kept;
      said.className = "gap";
      said.textContent = problem(error);
    }
    show();
  }
  async function run() {
    checking ??= saving.then(() => request("check", {action: "run"})).finally(() => { checking = null; });
    now.disabled = true;
    now.classList.add("busy");
    said.className = "muted";
    said.textContent = "Checking. This can take a minute.";
    try {
      const {status: {note}} = await checking;
      await tell({});
      const key = state.data?.brief.heads_up[0]?.key;
      again = () => {
        const current = state.data?.brief.heads_up.find(item => item.key === key);
        report(current ? [current] : [], key && !current ? "The last result is no longer current." : note);
      };
      recheckResult();
    } catch (error) {
      said.className = "gap";
      said.textContent = problem(error);
    } finally {
      now.classList.remove("busy");
      now.disabled = false;
    }
  }
  // It weighs everything. Its answer still follows the header, as in Today.
  const report = (found, note) => {
    const shown = found.filter(here);
    said.className = "muted";
    if (shown.length < found.length) {
      said.replaceChildren("WADE found something outside " + viewName() + ". ",
        action("text-button", () => state.showAll(), "Show all repositories"));
    } else {
      // A scheduled check can have found it a moment ago.
      said.textContent = !note ? "One thing deserves your attention." : found.length ? note + " WADE found this earlier:" : note;
    }
    result.className = shown.length ? "tips latest" : "";
    result.replaceChildren(...shown.map(item => headsUp(item)));
  };

  const input = (type, name, value, change) => {
    const node = el("input", "sr");
    node.type = type;
    node.name = name;
    node.value = value;
    node.onchange = () => change(node.checked);
    return node;
  };
  const logs = input("checkbox", "logs", "logs", on => save({logs: on}));
  const sends = muted("");
  const wish = textField(choice.wish, () => {}, "PRs that wait more than a day");
  wish.maxLength = 300;
  wish.onchange = () => save({wish: wish.value.trim()});
  const form = el("section", "panel panel-body plan-form check",
    div("between", subhead("wade", "What should WADE look at?"), mode),
    div("tiles", ...Object.entries(topics).map(([key, [name, tone, title, detail]]) => tile(
      input("checkbox", "topic", key, on => save({
        topics: Object.keys(topics).filter(id => id === key ? on : choice.topics.includes(id)),
      })), tone, name, title, detail)),
      el("label", "tile own", span("badge", icon("edit")), span("", el("strong", "", "Anything else?"), wish))),
    el("fieldset", "", el("legend", "field-name", "Go deeper?"),
      tile(logs, "red", "terminal", "Find out why CI failed",
        "Your assistant reads the output of failed checks, names the likely cause and prepares the fix for you to edit and send")),
    el("fieldset", "", el("legend", "field-name", "How often?"),
      div("pills", ...Object.keys(intervals).map(Number).sort((a, b) => a - b).map(minutes =>
        el("label", "pill", input("radio", "every", minutes, () => save({every: minutes || null})), span("", intervals[minutes]))))),
    div("actions", now), said, result);
  if (panel.problem) {
    now.disabled = true;
    said.className = "gap";
    said.textContent = panel.problem;
  } else if (checking || panel.status.running) {
    if (checking) run();
    else said.textContent = "A check is running.";
  }
  show();

  const step = (name, title, detail) => el("li", "", span("badge teal", icon(name)),
    div("", el("strong", "", title), typeof detail === "string" ? muted(detail) : detail));
  const about = el("section", "panel panel-body", subhead("stages", "How it works"),
    el("ol", "how",
      step("sources", "WADE collects the facts", sends),
      step("wade", "Your assistant weighs them", panel.tool
        ? panel.assistant.replace(panel.tool, names[panel.tool]) : "Choose Claude Code or Codex first."),
      step("time", "You hear about one thing at most", "Usually nothing. It shows in Today"
        + (panel.desktop ? ", and on your desktop when it can't wait and you are elsewhere." : "."))),
    action("text-button", () => askWade(), "Change assistant", icon("arrow")),
    muted("It never starts, answers or merges anything. It waits while you are away for an hour, "
      + "and while the assistant's account has used 80% of a limit or WADE cannot read it."));
  return [div("layout", form, el("aside", "rail", about))];
}
