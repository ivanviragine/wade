// The AI sessions behind a task, and the way back into each of them.
import {byTool, tools} from "./ai.js";
import {request} from "./api.js";
import {action, copyButton, countOf, div, el, icon, label, muted, sentence, span, subhead, tag, when} from "./dom.js";
import {openJob} from "./jobs.js";

const SHOWN = 4;
const stages = {
  writer: "Write", planner: "Plan", test_writer: "Test first", alternative: "Compare", docs_writer: "Docs",
  plan_review: "Plan review", implementation_review: "Review", pr_review: "PR review",
};
const latest = new Map(); // The last answer stays on screen while the page reads again.

export function aiSessions(row) {
  const place = {project: row.project, folder: row.location.path, branch: row.location.branch};
  const key = JSON.stringify(place);
  const panel = el("section", "panel panel-body ai-sessions");
  panel.hidden = true;
  const draw = ({found, more, unread}) => {
    panel.hidden = !found.length && !unread.length;
    const entries = found.map(session => entry(place, session));
    const rest = entries.splice(SHOWN);
    panel.replaceChildren(subhead("terminal", "AI sessions"), ...entries,
      rest.length ? el("details", "", el("summary", "", "Show " + rest.length + " more"), ...rest) : "",
      more ? muted(countOf(more, "older session") + " not shown.") : "",
      ...unread.map(tool => el("p", "gap", "Could not read the sessions of " + (tools[tool] || tool) + ".")),
      found.some(session => session.opens) ? muted("Continue opens the tool itself, with its usual permissions. "
        + "If the session is still open somewhere else, close it there first.") : "");
  };
  if (latest.has(key)) draw(latest.get(key));
  request("sessions", {action: "read", ...place}).then(next => {
    latest.set(key, next);
    draw(next);
  }, () => { /* The rest of the page does not depend on it. */ });
  return panel;
}

function entry(place, {tool, id, stage, started, command, opens}) {
  const said = div("");
  said.setAttribute("role", "status");
  const open = opens && action("secondary", async () => {
    open.disabled = true;
    said.replaceChildren();
    try {
      const result = await request("sessions", {action: "continue", ...place, tool, session: id});
      if (result.job) return openJob(result.job);
      said.replaceChildren(muted(result.message), el("code", "", result.command));
    } catch (error) {
      said.replaceChildren(el("p", "gap", error.cause === "workflow" ? error.message : "Could not open this session. Try again."));
    } finally {
      open.disabled = false;
    }
  }, icon("terminal"), "Continue");
  return div("ai-session", div("between", el("strong", "", byTool(tool)),
    stage && tag(stages[stage] || sentence(label(stage).toUpperCase()), "teal")),
  el("code", "session-id", id), muted("Started " + when(started)),
  command && div("actions", open, copyButton(command, "Copy command")), said);
}
