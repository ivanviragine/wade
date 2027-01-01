// Weigh priorities with an assistant. The conversation opens in the terminal of its own action.
import {effortsOf, modelEffort, toolNames, tools} from "./ai.js";
import {toolIcon} from "./marks.js";
import {$, action, area, div, el, field, icon, muted, select, status} from "./dom.js";
import {jobById} from "./jobs.js";
import {begin, load} from "./launch.js";
import {viewSelect} from "./scope.js";
import {aliasesOf, go, markOf, scope, scoped, state, viewKey, viewMark, viewName} from "./state.js";

// `choice` stays null until someone changes the saved assistant for this conversation. `view` stays
// null while the question is about what the header shows. Another choice there replaces it.
const kept = {question: "", view: null, under: "", asked: {}, choice: null, open: false, job: null, sent: {}};
const look = view => { kept.view = view; kept.under = viewKey(); };
const about = () => kept.view && kept.under === viewKey() ? kept.view : scope();
// A question is about the repositories that its view had when someone wrote it. Another choice in the
// header, or another repository in that view, needs a word from them first.
function moved(at) {
  const now = {key: viewKey(at), mark: viewMark(at), name: viewName(at)};
  if (!kept.question.trim() || !kept.asked.key) kept.asked = now;
  return kept.asked.mark !== now.mark;
}

// A running action holds the question it was sent. Afterwards only a conversation that took place does.
addEventListener("beforeunload", e => {
  const job = jobById(kept.job);
  const held = job && (job.live || job.state === "done") && kept.question === kept.sent.question;
  if (kept.question.trim() && !held) e.preventDefault();
});

// The chat hands over what it is about. Settings opens the page with the assistant's options showing.
export function askWade(options) {
  if (options) {
    look(options.view);
    kept.choice = options.choice;
    if (options.question) {
      kept.question = options.question;
      kept.asked = {key: viewKey(options.view), mark: options.mark, name: viewName(options.view)};
    }
  } else {
    kept.open = true;
  }
  go("ask");
}

export function askPage() {
  const job = jobById(kept.job);
  if (job && !job.live) {
    // It used this question and assistant. Anything entered since then is for the next conversation.
    if (job.state === "done" && kept.question === kept.sent.question) kept.question = "";
    if (job.state === "done" && JSON.stringify(kept.choice) === kept.sent.choice) kept.choice = null;
    kept.job = null;
  }
  const body = div("", muted("Reading your assistants…"));
  load(body, "ask", {action: "read"}, draw);
  return el("section", "panel panel-body plan-form", div("stack", muted("Ask what to pick up next, what blocks a release "
    + "or which AI tool has room left. WADE starts from the ranking in Today."), body));
}

function draw({settings, repo}) {
  const installed = Object.keys(settings.tools);
  if (!installed.length) {
    return [el("p", "gap", "Install an interactive AI tool first, or use the wade-ask skill in your current assistant.")];
  }
  const usable = settings.default && settings.tools[settings.default.tool];
  if (!settings.tools[kept.choice?.tool]) kept.choice = null;
  const choice = {model: null, effort: null, ...kept.choice || (usable ? settings.default : {tool: installed[0]})};
  const keep = change => { kept.choice = Object.assign(choice, change); };
  const output = status();

  const question = area(kept.question, 5, value => {
    kept.question = value;
    ready();
  });
  question.placeholder = "What should I do next and why?";
  const model = div("");
  const effort = div("");
  const summary = el("summary", "");
  const show = () => {
    const can = settings.tools[choice.tool];
    // An update of the tool can drop what was saved for it.
    if (!can.supports_model) choice.model = null;
    if (!effortsOf(can, choice.model).includes(choice.effort)) choice.effort = null;
    const [models, efforts] = modelEffort(can, choice, keep, {model: "Model ID", effort: "Effort"});
    model.replaceChildren(field("Model ID", models));
    effort.replaceChildren(field("Effort", efforts));
    summary.replaceChildren(toolIcon(choice.tool), "Assistant · " + (tools[choice.tool] || choice.tool));
  };
  // A model or effort belongs to its tool, so another tool starts from its own defaults.
  const picker = select(Object.entries(toolNames(settings.tools)), choice.tool, tool => {
    const saved = settings.default?.tool === tool ? settings.default : {model: null, effort: null};
    keep({...saved, tool});
    show();
  });
  show();
  const send = async (name, extra) => {
    if (name === "ask") kept.sent = {question: kept.question, choice: JSON.stringify(kept.choice)};
    await begin("ask", {action: name, choice, ...extra}, form, output, name === "ask" && kept);
    form.disabled = false;  // A second conversation can start beside the first.
  };
  const options = el("details", "", summary, field("AI tool", picker), model, effort,
    div("actions", action("secondary", () => send("save", {}), "Save as default")),
    muted("Changes apply to this conversation. Save them to use them every time."));
  options.open = kept.open || Boolean(settings.default && !usable);
  options.ontoggle = () => { kept.open = options.open; };
  const ask = action("primary", () => {
    ready();
    const view = place();
    const mark = view.kind === "all" ? state.data.registered : markOf(view);
    if (!ask.disabled) send("ask", {question: kept.question, ...scoped(view), mark});
  },
    icon("terminal"), "Start terminal");
  const place = () => repo ? {kind: "repo", id: repo} : about();
  const empty = () => !repo && about().kind !== "all" && !aliasesOf(about()).length;
  const again = name => action("text-button", () => { kept.asked = {}; ready(); }, name);
  const ready = () => {
    const unavailable = empty();
    const other = moved(place()) && !unavailable;
    ask.disabled = state.data.offline || unavailable || other;
    gap.hidden = !unavailable && !other;
    gap.replaceChildren(...unavailable ? [viewName(about()) + " has no repositories to ask about. Choose something else."]
      : !other ? [] : kept.asked.key !== viewKey(place())
        ? ["You wrote this about " + kept.asked.name + ". ", again("Ask about " + viewName(place()))]
        : [viewName(place()) + (place().kind === "repo" ? " is another repository" : " has other repositories") + " now. ",
          again("Ask about it as it is now")]);
  };
  const gap = el("p", "gap");
  ready();
  const form = el("fieldset", "plan-fields",
    settings.default && !usable && el("p", "gap", "Your saved assistant is not available. Choose an installed one."),
    field("Your question", question),
    !repo && field("Repositories", viewSelect(about(), value => {
      look(value);
      kept.asked = {}; // Chosen right here, for this question.
      ready();
    })), gap,
    options, div("actions", ask),
    muted(state.data.offline ? "Run wade ui online to start a conversation."
      : "Use your assistant’s normal tools and permissions. Leave the question blank to open an idle session."));
  return [form, output];
}
