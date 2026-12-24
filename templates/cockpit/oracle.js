// Weigh priorities with an assistant. The conversation opens in the terminal of its own action.
import {$, action, area, div, el, field, icon, muted, select, status, textField} from "./dom.js";
import {jobById} from "./jobs.js";
import {begin, load} from "./launch.js";
import {go, projects, state} from "./state.js";
import {tools} from "./settings.js";

export const efforts = {low: "Low", medium: "Medium", high: "High", xhigh: "Extra high", max: "Max"};
// `choice` stays null until someone changes the saved assistant for this conversation.
const kept = {question: "", repo: null, choice: null, open: false, job: null, sent: {}};

// A running action holds the question it was sent. Afterwards only a conversation that took place does.
addEventListener("beforeunload", e => {
  const job = jobById(kept.job);
  const held = job && (job.live || job.state === "done") && kept.question === kept.sent.question;
  if (kept.question.trim() && !held) e.preventDefault();
});

// The Today filter carries over. Settings opens the same page with the assistant's options showing.
export function askOracle(options) {
  if (options) {
    kept.repo = options.repo;
    kept.choice = options.choice;
    if (options.question) kept.question = options.question;
  } else {
    kept.open = true;
  }
  go("oracle");
}

export function oraclePage() {
  const job = jobById(kept.job);
  if (job && !job.live) {
    // It used this question and assistant. Anything entered since then is for the next conversation.
    if (job.state === "done" && kept.question === kept.sent.question) kept.question = "";
    if (job.state === "done" && JSON.stringify(kept.choice) === kept.sent.choice) kept.choice = null;
    kept.job = null;
  }
  const body = div("", muted("Reading your assistants…"));
  load(body, "oracle", {action: "read"}, draw);
  return el("section", "panel panel-body plan-form", div("stack", muted("Ask what to pick up next, what blocks a release "
    + "or how to use a free hour. Oracle starts from the ranking in Today."), body));
}

function draw({settings, repo}) {
  const installed = Object.keys(settings.tools);
  if (!installed.length) {
    return [el("p", "gap", "Install an interactive AI tool first, or use the Oracle skill in your current assistant.")];
  }
  const names = projects().map(source => source.project);
  if (!names.includes(kept.repo)) kept.repo = "";
  const usable = settings.default && settings.tools[settings.default.tool];
  if (!settings.tools[kept.choice?.tool]) kept.choice = null;
  const choice = {model: null, effort: null, ...kept.choice || (usable ? settings.default : {tool: installed[0]})};
  const keep = change => { kept.choice = Object.assign(choice, change); };
  const output = status();

  const question = area(kept.question, 5, value => { kept.question = value; });
  question.maxLength = 8000;
  question.placeholder = "What should I do next and why?";
  const model = textField(choice.model || "", value => keep({model: value.trim() || null}), "Tool default");
  model.maxLength = 200;
  const effort = select([], "", value => keep({effort: value || null}));
  const summary = el("summary", "");
  const show = () => {
    const can = settings.tools[choice.tool];
    // An update of the tool can drop what was saved for it.
    if (!can.supports_model) model.value = choice.model = null;
    if (!can.efforts.includes(choice.effort)) choice.effort = null;
    model.disabled = !can.supports_model;
    effort.disabled = !can.efforts.length;
    effort.replaceChildren(new Option("Tool default", ""), ...can.efforts.map(id => new Option(efforts[id] || id, id)));
    effort.value = choice.effort || "";
    summary.textContent = "Assistant · " + (tools[choice.tool] || choice.tool);
  };
  // A model or effort belongs to its tool, so another tool starts from its own defaults.
  const picker = select(installed.map(id => [id, tools[id] || id]), choice.tool, tool => {
    const saved = settings.default?.tool === tool ? settings.default : {model: null, effort: null};
    keep({...saved, tool});
    model.value = choice.model || "";
    show();
  });
  show();
  const send = async (name, extra) => {
    if (name === "ask") kept.sent = {question: kept.question, choice: JSON.stringify(kept.choice)};
    await begin("oracle", {action: name, choice, ...extra}, form, output, name === "ask" && kept);
    form.disabled = false;  // A second conversation can start beside the first.
  };
  const options = el("details", "", summary, field("AI tool", picker), field("Model ID", model), field("Effort", effort),
    div("actions", action("secondary", () => send("save", {}), "Save as default")),
    muted("Changes apply to this conversation. Save them to use them every time."));
  options.open = kept.open || Boolean(settings.default && !usable);
  options.ontoggle = () => { kept.open = options.open; };
  const ask = action("primary", () => send("ask", {question: kept.question, repo: repo || kept.repo || null}),
    icon("terminal"), "Start terminal");
  ask.disabled = state.data.offline;
  const form = el("fieldset", "plan-fields",
    settings.default && !usable && el("p", "gap", "Your saved assistant is not available. Choose an installed one."),
    field("Your question", question),
    !repo && names.length > 0 && field("Repositories", select([["", "All repositories"], ...names.map(name => [name, name])],
      kept.repo, value => { kept.repo = value; })),
    options, div("actions", ask),
    muted(state.data.offline ? "Run wade ui online to start a conversation."
      : "The assistant can read your tasks and PRs through WADE. It cannot approve anything for you."));
  return [form, output];
}
