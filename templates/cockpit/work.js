// One task, pull request or checkout: where it stands and what comes next.
import {byTool, tools} from "./ai.js";
import {request} from "./api.js";
import {author, likelyCause} from "./brief.js";
import {failedChecks} from "./checks.js";
import {changedFile, counts, fileOf} from "./diff.js";
import {
  $, action, check, ciLabel, clock, copyButton, countOf, div, el, field as titled, icon, label, link, muted, select,
  sentence, short, span, stepList, subhead, tag, when,
} from "./dom.js";
import {takeAway} from "./editor.js";
import {away, describe, jobButton, jobsFor, openJob, waits} from "./jobs.js";
import {adoption, launcher, taskPicker} from "./launch.js";
import {prose} from "./rich.js";
import {aiSessions} from "./sessions.js";
import {apart, covers, deliveredBy, go, localStatus, places, repoMark, seenBy, state, taskRepository, viewName, wholeCard} from "./state.js";
import {embed} from "./terminal.js";
import {workFacts} from "./today.js";
import {showReport} from "./usage.js";

const RECHECK = 45_000;
// Redrawn with each reading of the jobs, and dropped with the page they belong to.
let updates = [];
let observed = () => {};
const refreshed = new Set();
export const jobsChanged = () => { for (const update of updates) update(); };
export function leaveWork() {
  updates = [];
  observed = () => {};
}

function showOutcome(node, result) {
  node.className = "callout";
  node.replaceChildren(el("p", "", result.message));
  if (result.recovery) {
    const {checkpoint, current, notices} = result.recovery;
    const saved = checkpoint.snapshot;
    const compare = s => countOf(s.changes.length, "changed path") + " · " + short(s.checkout.head);
    node.append(muted("When parked · " + compare(saved)));
    if (current) node.append(muted("Now · " + compare(current)));
    for (const text of notices) node.append(el("p", "gap", text));
  }
  if (result.command) {
    node.append(el("code", "", result.command), copyButton(result.command, "Copy command"));
  } else {
    node.append(action("text-button", () => state.refresh(), "Refresh view", icon("refresh")));
  }
}

// `collect` returns what the developer entered, or nothing while it is incomplete.
async function runControl(control, collect, output, button) {
  const extra = collect ? collect() : {};
  if (!extra) return;
  const payload = {id: control.id, ...extra};
  const group = button.parentElement;
  group.disabled = true;
  button.disabled = true;
  output.className = "muted";
  output.textContent = "Checking the current work…";
  try {
    const result = await request("action", payload);
    if (result.job) {
      openJob(result.job);
      return result.job;
    }
    if (result.refused) {
      output.className = "gap";
      output.textContent = result.message;
      button.disabled = false;
      return;
    }
    showOutcome(output, result);
    if (result.command || result.recovery) button.disabled = false;
  } catch {
    button.disabled = false;
    output.className = "gap";
    output.textContent = payload.task_id ? "Check the task ID and branch. Refresh if the link changed."
      : "Could not confirm this action. Refresh before retrying.";
  } finally {
    group.disabled = false;
  }
}

// Planning has choices of its own, so it opens a page instead of an action.
function plan(control) {
  const card = state.data.cards.find(item => item.controls.some(({id}) => id === control.id));
  go("new-plan/" + card.key + "/" + control.project);
}

// Some actions need one more detail beside the button.
const entries = {link: ["task_id", "Task ID"], ask: ["recipient", "GitHub username"]};

function controls(options, lead) {
  const buttons = el("fieldset", "actions");
  const feedback = div("");
  feedback.setAttribute("role","status");
  for (const control of options) {
    const [name, hint] = entries[control.kind] || [];
    let entry = null;
    if (control.kind === "link") {
      entry = taskPicker(control.project, "", () => {},
        {purpose: "link", name: hint, blank: "Choose a task", hint});
    } else if (name) {
      entry = el("input", "task-id");
      entry.placeholder = hint;
      entry.setAttribute("aria-label", hint);
    }
    // The picker swaps its control, so look it up when the button is used.
    const collect = entry && (() => {
      const input = entry.matches("input") ? entry : entry.querySelector("input, select");
      input.required = true;
      return input.reportValidity() && {[name]: input.value.trim()};
    });
    const button = action(control === lead ? "primary" : "secondary",
      () => control.kind === "plan" ? plan(control)
        : runControl(control, collect, feedback, button),
      icon(control.kind === "link" ? "link" : control.kind === "plan" ? "plans" : "arrow"), control.label);
    if (entry) {
      entry.onkeydown = e => {if (e.key === "Enter") button.click();};
      buttons.append(entry);
    }
    buttons.append(button);
  }
  return div("commands", buttons, feedback);
}

// What to know and do first, above the stages that lead there.
function leadPanel(cls, title, text, buttons, steps, ...more) {
  return el("section", "panel lead-panel " + cls,
    div("lead-head", div("", el("h2", "", title), ...text), buttons),
    steps.length > 0 && stepList(steps, "pipe"), ...more);
}

// The action running for this work, or how the last one ended.
function jobBox(card) {
  const box = div("");
  let drawn;
  updates.push(() => {
    const all = jobsFor(card);
    const job = all.find(other => other.live && !away(other))
      || all.find(other => other.live) || all.find(other => !away(other));
    const {text, tone} = job ? describe(job) : {};
    const next = job && JSON.stringify([job.id, text, job.message, job.steps]);
    if (next === drawn) return;
    drawn = next;
    box.replaceChildren();
    if (!job) return;
    if (away(job)) {
      box.append(leadPanel("", "WADE is working on it", [tag(text, tone)],
        div("actions", jobButton(job, "primary", "Open")), []));
      return;
    }
    if (!job.live) {
      box.append(el("section", "panel ended-note", div("between", el("strong", "", job.label), tag(text, tone),
        muted(when(job.updated))), job.message && el("p", "prose muted", job.message)));
      return;
    }
    box.append(leadPanel(waits(job) ? "asking" : "", waits(job) ? "WADE needs your answer" : "WADE is working",
      [span("meta", span("", job.label), tag(text, tone)), job.message && el("p", "prose muted", job.message)],
      div("actions", jobButton(job, "primary", "Open", icon("arrow"))), job.steps));
  });
  return box;
}

// Keep a half-made choice when the page is drawn again. What was typed belongs to the PR.
// The chosen findings belong to one delivery, and the next one starts a new list.
const drafts = new Map();
const filters = [["all","All findings"], ["fix","Fix"], ["push_back","Push back"], ["decide","Your call"],
  ["unclassified","Unclassified"]];
function recover(kept) {
  try {
    const saved = JSON.parse(sessionStorage.getItem(kept.key));
    if (!saved) return;
    kept.restore = new Set();
    if (saved.run !== kept.run) return;
    if (filters.some(([value]) => value === saved.filter)) kept.filter = saved.filter;
    const typed = rows => new Map(rows.filter(([id, text]) => typeof id === "string" && typeof text === "string")
      .map(([id, text]) => [id, {text, typed:true}]));
    Object.assign(kept, {text:typeof saved.text === "string" ? saved.text : "", notes:typed(saved.notes),
      replies:typed(saved.replies), restore:new Set(saved.selected), head:saved.head});
  } catch { /* An unreadable draft grants no selections. */ }
}

function save(kept) {
  const typed = texts => [...texts].filter(([, value]) => value.typed).map(([id, value]) => [id, value.text]);
  const selected = kept.restore || kept.items?.filter(item => !kept.skip.has(item.id)).map(markOf) || [];
  try {
    sessionStorage.setItem(kept.key, JSON.stringify({run:kept.run, head:kept.head, selected:[...selected],
      filter:kept.filter, text:kept.text, notes:typed(kept.notes), replies:typed(kept.replies)}));
    kept.unsaved = false;
  } catch { kept.unsaved = true; }
}
addEventListener("beforeunload", event => {
  if ([...drafts.values()].some(draft => draft.unsaved)) event.preventDefault();
});
function draft(card, row) {
  const {pr, run_id: idOfRun} = row.delivery;
  const id = JSON.stringify([row.project, repoMark(row.project), pr?.repository, pr?.number, pr ? null : idOfRun]);
  const run = row.delivery.run_id;
  const fresh = !drafts.has(id);
  const kept = drafts.get(id) || {text: "", sent: null, key:"wade-feedback-" + id};
  drafts.set(id, kept);
  if (kept.run !== run) {
    Object.assign(kept, {run, filter:"all", head:null, restore:null, items:[], read: false, ask: false, added: new Set(), skip: new Set(),
      open: new Set(), keep: new Set(),
      advised: new Map(), notes: new Map(), replies: new Map(), close: new Set()});
    if (fresh) recover(kept);
  }
  // Once a run starts it holds the text. A declined request leaves it here.
  if (kept.sent && jobsFor(card).find(job => job.id === kept.sent)?.run_id) {
    Object.assign(kept, {text: "", sent: null});
    save(kept);
  }
  return kept;
}

const toggle = (set, id, on) => on ? set.add(id) : set.delete(id);
const markOf = item => item.id + " " + item.revision;
const held = (texts, item) => texts.get(item.id)?.text || "";

// The first reading selects what fits in one run. Anything that arrives later waits to be chosen.
function arrive(found, kept) {
  const first = !kept.read;
  const restore = kept.restore;
  const same = kept.head === found.head;
  const seen = new Set(same ? kept.items.map(markOf) : []);
  kept.read = true;
  found.items.forEach((item, i) => {
    const mark = markOf(item);
    // Permission to resolve needs its own choice, even in a conversation read before.
    if (item.can_resolve && !item.resolved && !kept.open.has(item.id)) {
      kept.open.add(item.id);
      if (!first) kept.keep.add(item.id);
    }
    if (seen.has(mark)) return;
    if (first && i < found.most && !item.answered) return;
    kept.skip.add(item.id);
    if (first) return;
    kept.keep.add(item.id);
    kept.close.delete(item.id);
    if (!item.answered) kept.added.add(item.id);
  });
  // An untouched draft leaves with its suggestion. What the developer typed stays.
  const now = new Map(found.suggestions.filter(advice => advice.by).map(advice => [advice.id, advice]));
  for (const texts of [kept.notes, kept.replies]) {
    for (const [id, draft] of texts) if (!draft.typed && draft.text !== now.get(id)?.text) texts.delete(id);
  }
  for (const id of kept.advised.keys()) if (!now.has(id)) kept.advised.delete(id);
  // A new suggestion makes the first choice, and the developer can change it.
  for (const advice of now.values()) {
    const said = JSON.stringify([advice.revision, advice.verdict, advice.text]);
    if (kept.advised.get(advice.id) === said) continue;
    kept.advised.set(advice.id, said);
    if (first || seen.has(markOf(advice))) toggle(kept.skip, advice.id, advice.verdict !== "fix");
    const texts = {fix: kept.notes, push_back: kept.replies}[advice.verdict];
    if (texts && !texts.get(advice.id)?.typed) texts.set(advice.id, {text: advice.text});
  }
  if (restore) {
    for (const item of found.items) {
      kept.keep.add(item.id);
      toggle(kept.skip, item.id, !same || !restore.has(markOf(item)));
    }
    kept.restore = null;
  }
  kept.items = found.items.map(({id, revision}) => ({id, revision}));
  kept.head = found.head;
  save(kept);
}

const verdicts = {fix: ["Fix", "teal"], push_back: ["Push back", "violet"], decide: ["Your call", "amber"]};
const advised = ({verdict, why, by}) => by
  ? div("tip heads-up advice", span("badge", icon("wade")), div("", tag(...verdicts[verdict]), el("p", "", why), author(by)))
  : muted(why);

function field(name, texts, item, most) {
  const input = el("textarea");
  input.rows = 3;
  input.maxLength = most;
  input.value = held(texts, item);
  input.oninput = () => { texts.set(item.id, {text: input.value, typed: true}); };
  return {input, box: el("label", "", span("field-name", name), input)};
}

// The exact text, and a second click before anything goes to GitHub.
function replyForm(item, kept, post) {
  const {input, box} = field("Your reply", kept.replies, item, 8000);
  input.required = true;
  const output = muted("");
  output.setAttribute("role", "status");
  const buttons = div("actions");
  const ask = () => {
    input.readOnly = false;
    buttons.replaceChildren(action("secondary", () => {
      if (!input.reportValidity() || !input.value.trim()) return;
      input.readOnly = true;
      output.textContent = "";
      const send = action("primary", async () => {
        for (const button of buttons.querySelectorAll("button")) button.disabled = true;
        output.className = "muted";
        output.textContent = "Posting…";
        try {
          await post(item, {text: input.value, resolve: kept.close.has(item.id)});
          kept.replies.delete(item.id);
          save(kept);
        } catch (error) {
          output.className = "gap";
          output.textContent = error.cause === "workflow" ? error.message
            : "Could not confirm the reply. Open the thread before you send it again.";
          ask();
        }
      }, "Post now");
      buttons.replaceChildren(muted("This goes to GitHub under your name."), send, action("secondary", ask, "Cancel"));
      send.focus();
    }, icon("arrow"), "Post reply"));
  };
  ask();
  return div("prepared", box, item.can_resolve && check(kept.close.has(item.id), on => toggle(kept.close, item.id, on),
    "Resolve the thread as well"), buttons, output);
}

function quoteComment(text, where, ask) {
  const parts = text.match(/[\s\S]{1,3000}/gu) || [""];
  let index = 0;
  const label = i => "Excerpt " + (i + 1) + " of " + parts.length;
  const picker = parts.length > 1 && select(parts.map((_, i) =>
    [String(i), label(i)]), "0", value => { index = Number(value); });
  if (picker) picker.setAttribute("aria-label", "Comment excerpt for Ask");
  const quote = action("text-button", () => {
    const lines = parts[index].split("\n").map(line => "> " + line);
    if (index) lines.unshift("[Earlier text omitted]");
    if (index < parts.length - 1) lines.push("[Later text omitted]");
    const omitted = !index ? "Later" : index === parts.length - 1 ? "Earlier" : "Earlier and later";
    const notice = picker ? label(index) + " · " + omitted + " text omitted" : "";
    ask("How should I address this review comment?\n\n" + where + "\n" + lines.join("\n"), notice);
  }, "Ask about this comment");
  return picker ? div("actions", muted("Only the selected excerpt will be quoted."), picker, quote) : quote;
}

function finding(item, kept, advice, post, excerpt, ask) {
  const [first, ...rest] = item.text.trim().split("\n");
  const where = [item.source === "report" ? "WADE review" : "GitHub", ...item.paths].join(" · ") +
    (item.line ? ":" + item.line : item.source === "github" && item.paths.length ? " · No mapped line" : "");
  const text = rest.join("\n").trim();
  const more = div("");
  // Whoever gets the comment, the AI tool or the reviewer, gets the words that go with it.
  function draw(open) {
    const fixes = !kept.skip.has(item.id);
    const [name, texts] = fixes ? ["Add a note", kept.notes] : ["Reply", kept.replies];
    const note = !fixes && kept.notes.get(item.id);
    const saved = note?.typed && note.text.trim() ? el("details", "saved-note",
      el("summary", "", "Unsent note · excluded from this request"),
      el("p", "suggested", note.text),
      div("actions", copyButton(note.text, "Copy note"), action("text-button", () => {
        if (!window.confirm("Discard your unsent note for this finding?")) return;
        kept.notes.delete(item.id);
        save(kept);
        draw(open);
      }, "Discard note"))) : "";
    if (!fixes && (item.source === "report" || item.resolved)) return more.replaceChildren(saved);
    const resolves = fixes && item.can_resolve && !item.resolved && check(!kept.keep.has(item.id),
      on => toggle(kept.keep, item.id, !on), "Resolve the thread after a verified fix");
    const words = !open && !held(texts, item) ? action("text-button", () => {
      draw(true);
      more.querySelector("textarea").focus();
    }, name) : fixes ? div("prepared", field("Note for the AI tool", texts, item, 4000).box) : replyForm(item, kept, post);
    more.replaceChildren(saved, resolves || "", words);
  }
  draw();
  return el("li", "finding",
    check(!kept.skip.has(item.id), on => {
      toggle(kept.skip, item.id, !on);
      draw();
    }, first),
    span("meta", muted(where), kept.added.has(item.id) && tag("New since you chose", "amber"), item.answered && tag("You replied"),
      item.outdated && tag("Outdated"), item.resolved && tag("Resolved, look again", "amber"), item.url && link("Open thread", item.url)),
    excerpt ? div("excerpt", el("pre", "", ...excerpt.lines.map((line, index) => {
      const number = excerpt.first + index;
      return el("code", number === item.line ? "at-line" : "", String(number).padStart(String(excerpt.first + excerpt.lines.length - 1).length) + "  " + line);
    })))
      : item.line && !item.outdated && muted("Code unavailable at this commit."),
    text && el("details", "", el("summary", "", "Full text"), prose(text, "scroll")),
    div("actions finding-tools", excerpt && link("Open at line " + item.line, excerpt.url),
      ask && quoteComment(item.text, where, ask)),
    advice && advised(advice), more);
}

// One reading at a time for each delivery. It goes on while the developer looks at another page.
const reading = new Map();

// What reviewers left open. The job reads it again and stops if a reply has arrived since.
// Navigate only visible feedback. Native input and dialog shortcuts keep priority.
document.addEventListener("keydown", event => {
  if (event.defaultPrevented || event.altKey || event.metaKey || event.ctrlKey || event.shiftKey ||
      !["j","k"].includes(event.key) || event.target.isContentEditable ||
      event.target.closest("input:not([type=checkbox]), select, textarea, dialog") || document.querySelector("dialog:modal")) return;
  const rows = [...document.querySelectorAll("#view .finding:not([hidden])")];
  if (!rows.length) return;
  const index = rows.indexOf(event.target.closest(".finding"));
  const next = index < 0 ? (event.key === "j" ? 0 : rows.length - 1) : index + (event.key === "j" ? 1 : -1);
  const row = rows[next];
  if (!row) return;
  event.preventDefault();
  row.focus({preventScroll:true});
  // The sticky bar can wrap when the viewport, filter or selection changes.
  const bar = row.closest("section").querySelector(".feedback-bar");
  const reserved = bar.offsetHeight + parseFloat(getComputedStyle(bar).bottom);
  const available = document.documentElement.clientHeight - reserved;
  const {top, height} = row.getBoundingClientRect();
  // Keep the focus ring and heading in view even when the reply is taller than the page.
  window.scrollBy({top: top - Math.max(8, (available - height) / 2)});
});

function triage(found, kept, advice, post, ask, button, read, output) {
  const rows = found.items.map(item => {
    const tip = advice.get(markOf(item));
    const row = finding(item, kept, tip, post, found.excerpts?.[item.id], found.quotable?.includes(item.id) && ask);
    row.tabIndex = -1;
    row.dataset.verdict = tip?.by ? tip.verdict : "unclassified";
    return row;
  });
  const list = el("ul", "findings", ...rows);
  list.setAttribute("aria-label", "Feedback · J next, K previous");
  const count = el("strong");
  count.setAttribute("role", "status");
  const filter = select(filters, kept.filter, value => { kept.filter = value; update(); save(kept); });
  const submit = el("fieldset", "feedback-address", button);
  const empty = div("actions", muted(found.suggestions.some(item => item.by)
    ? "No findings match this filter." : "No findings match yet. Choose Suggest what to do to classify comments."),
    action("secondary", () => {
      filter.value = "all";
      filter.dispatchEvent(new Event("change"));
      filter.focus();
    }, "Show all"));
  filter.setAttribute("aria-label", "Filter feedback");
  const selected = () => found.items.filter(item => !kept.skip.has(item.id)).length;
  let choosing = false;
  function update() {
    let hidden = 0;
    let outside = 0;
    rows.forEach((row, i) => {
      row.hidden = filter.value !== "all" && row.dataset.verdict !== filter.value;
      if (row.hidden) {
        hidden++;
        if (!kept.skip.has(found.items[i].id)) outside++;
      }
    });
    submit.disabled = hidden === rows.length;
    empty.hidden = !submit.disabled;
    count.textContent = selected() + " of " + rows.length + " selected" + (hidden ? " · " + hidden + " hidden" : "") +
      (outside ? " · " + outside + " selected outside filter" : "");
    output.textContent = selected() > found.most ? "Choose up to " + found.most + " findings for one run." : "";
  }
  function choose(on) {
    choosing = true;
    let left = found.most - selected();
    for (const [index, row] of rows.entries()) {
      const box = row.querySelector("input");
      if (row.hidden || box.checked === on) continue;
      if (on && left-- <= 0) break;
      if (on) kept.keep.add(found.items[index].id);
      box.click();
    }
    choosing = false;
    update();
    save(kept);
    if (on && rows.some(row => !row.hidden && !row.querySelector("input").checked))
      output.textContent = "Run limit reached · " + found.most + " findings.";
  }
  list.onchange = () => { if (!choosing) { update(); save(kept); } };
  list.oninput = event => { if (event.target.matches("textarea")) save(kept); };
  update();
  return [list, div("feedback-bar", empty, div("actions", count, filter, action("text-button", () => choose(true), "Select visible"),
    action("text-button", () => choose(false), "Clear visible"),
    div("actions feedback-submit", submit, action("secondary", read, "Read again"))), output)];
}

function corrections(card, row, control, ask) {
  const run = row.delivery.run_id;
  const at = {project: row.project, run};
  const kept = draft(card, row);
  const body = div("", muted("Reading the open feedback…"));
  const said = muted("");
  said.setAttribute("role", "status");
  const suggest = action("secondary", () => {
    if (!reading.has(run)) {
      reading.set(run, request("comments", {action: "suggest", ...at}).finally(() => reading.delete(run)));
    }
    wait();
  }, icon("wade"), "Suggest what to do");
  suggest.hidden = true;
  const sends = muted("");
  let asked = 0;
  async function wait() {
    suggest.disabled = true;
    said.className = "muted";
    said.textContent = "Your assistant is reading the comments. This can take a minute.";
    try {
      const found = await reading.get(run);
      if (!body.isConnected) return;
      asked++;
      show(found);
      const count = verdict => found.suggestions.filter(item => item.by && item.verdict === verdict).length;
      const parts = [["to fix", "fix"], ["to push back on", "push_back"], ["for you to decide", "decide"]]
        .map(([words, verdict]) => [count(verdict), words]).filter(([n]) => n);
      said.textContent = parts.length ? parts.map(part => part.join(" ")).join(" · ") + ". Change anything you see differently."
        : "There was nothing to read.";
    } catch (error) {
      said.className = "gap";
      said.textContent = error.cause === "workflow" ? error.message : "Could not read the comments. Try again.";
    }
    suggest.disabled = false;
  }
  async function post(item, reply) {
    const {message} = await request("comments", {action: "reply", ...at, head, id: item.id, revision: item.revision, ...reply});
    said.className = "muted";
    said.textContent = message;
    read();
  }
  let head;
  function show(found) {
    head = found.head;
    arrive(found, kept);
    const advice = new Map(found.suggestions.map(item => [markOf(item), item]));
    suggest.hidden = !found.items.length;
    sends.textContent = found.items.length && found.assistant
      ? "WADE can suggest what to do. That sends the open comments and the code around them to " + found.assistant + ". It can also read the full files, project and Git history." : "";
    const output = muted("");
    output.setAttribute("role", "status");
    const button = action("primary", () => runControl(control, () => {
      const findings = found.items.filter(item => !kept.skip.has(item.id)).map(item => {
        const {id, revision, can_resolve, resolved} = item;
        const note = held(kept.notes, item).trim();
        return {id, revision, resolve: can_resolve && !resolved && !kept.keep.has(id), ...note && {note}};
      });
      if (!findings.length) {
        output.textContent = "Choose at least one finding.";
        return null;
      }
      if (findings.length > found.most) {
        output.textContent = "Choose up to " + found.most + " findings for one run.";
        return null;
      }
      return {follow_up: {head: found.head, findings, request_review: Boolean(found.reviewers) && kept.ask}};
    }, output, button), icon("arrow"), control.label);
    body.replaceChildren(
      ...found.previous.map(text => el("p", "gap", text)),
      found.reviewers && found.items.length ? check(kept.ask, on => { kept.ask = on; },
        "Ask " + found.reviewers + " to review the result · " + countOf(found.remaining, "round") + " left") : "",
      ...found.items.length ? triage(found, kept, advice, post, ask, button, read, output)
        : [muted("No open threads or WADE findings. Read other comments on GitHub."), action("secondary", read, "Read again")]);
  }
  async function read() {
    const turn = ++asked;
    // A slow answer must not change the choices in a newer list.
    const late = () => !body.isConnected || turn !== asked;
    try {
      const found = await request("feedback", at);
      if (!late()) show(found);
    } catch {
      if (late()) return;
      body.replaceChildren(muted("Could not read the feedback."), action("text-button", read, "Try again"));
    }
  }
  read();
  if (reading.has(run)) wait();
  const box = el("section", "panel panel-body", div("between", subhead("review", "Feedback"), suggest), sends, said, body);
  box.reread = read;
  return box;
}

function moreWork(card, row, control) {
  const kept = draft(card, row);
  const input = el("textarea");
  input.rows = 4;
  input.maxLength = 32000;
  input.required = true;
  input.value = kept.text;
  input.setAttribute("aria-label", "What should change?");
  input.oninput = () => { kept.text = input.value; save(kept); };
  const output = muted("");
  output.setAttribute("role", "status");
  const collect = () => {
    input.value = input.value.trim();
    return input.reportValidity() && {follow_up: {text: input.value}};
  };
  const button = action("primary", async () => {
    kept.sent = await runControl(control, collect, output, button) || kept.sent;
  }, icon("arrow"), control.label);
  const box = el("details", "panel panel-body follow-up", el("summary", "", "Ask for more changes"),
    muted("Describe what to add or change. WADE continues this PR and checks the result again."), input,
    div("actions", button), output);
  box.open = Boolean(kept.text);
  return box;
}

// WADE cannot run a writer on a PR that it did not deliver. Another tool can still use the text.
const suggestedFix = advice => likelyCause(advice, advice.instruction && div("prepared",
  span("field-name", "Suggested fix"), el("p", "suggested", advice.instruction), copyButton(advice.instruction, "Copy fix")));

// The check read the failed steps. Its words start nothing until the developer sends them.
function preparedFix(card, row, control, advice) {
  if (!control || !advice.instruction) return suggestedFix(advice);
  const kept = draft(card, row);
  // What someone wrote about an earlier failure does not fit this one.
  if (kept.fix?.seen !== advice.seen) kept.fix = {seen: advice.seen, text: advice.instruction};
  const form = whenIdle(card, () => {
    const input = el("textarea");
    input.rows = 5;
    input.maxLength = 32000;
    input.required = true;
    input.value = kept.fix.text;
    input.oninput = () => { kept.fix.text = input.value; };
    const output = muted("");
    output.setAttribute("role", "status");
    const button = action("primary", () => runControl(control, () => {
      input.value = input.value.trim();
      return input.reportValidity() && {follow_up: {head: advice.head, text: input.value}};
    }, output, button), icon("arrow"), "Fix CI with this");
    return div("prepared", el("label", "", span("field-name", "What should be fixed?"), input),
      div("actions", button, muted("Edit it first if you like. WADE sends it with the failed checks and asks you before it starts.")), output);
  });
  const box = likelyCause(advice, form);
  jobsChanged();
  return box;
}

const differentPull = (one, other) => one && other
  && (one.repository !== other.repository || one.number !== other.number);
const busy = (card, pull) => jobsFor(card).some(job => job.live && !differentPull(pull, job.adopting_pull));

// Say and offer nothing else while an action already works on this card.
function whenIdle(card, draw, pull) {
  const node = div("");
  let idle;
  updates.push(() => {
    if (idle === !busy(card, pull)) return;
    idle = !busy(card, pull);
    node.replaceChildren(...idle ? [draw()] : []);
  });
  return node;
}

const FILES = 8;
function changedFiles({files, more_files: more}, read) {
  if (!files.length) return [];
  const row = file => changedFile(file.path, counts(file), read(file.path));
  const rest = files.slice(FILES);
  return [el("section", "panel panel-body", subhead("compare", "What changed"),
    muted(countOf(files.length + more, "file") + " in this delivery"), ...files.slice(0, FILES).map(row),
    rest.length > 0 && el("details", "", el("summary", "", countOf(rest.length + more, "more file")), ...rest.map(row),
      more > 0 && muted("The PR lists the other " + more + ".")))];
}

// `lead` goes above the page's columns, `extra` into the main one.
function guide(card, row, options, ask) {
  const run = row.delivery.run_id;
  const lead = div("", muted("Reading the current stage…"));
  const extra = div("stack");
  const files = div("");
  const why = div("");
  let failure;
  let listed;
  const forms = {feedback: corrections, work: moreWork};
  let shown = "";
  let timer;
  let latest;
  let asked = 0;
  const more = options.filter(c => ["task", "pr", "resume", "ask", "plan"].includes(c.kind));
  function draw() {
    if (!latest) return;
    const [job] = jobsFor(card);
    // A running action shows its own stages above. Offer nothing else until it ends.
    const idle = !busy(card);
    const offered = latest.offers.map(kind => options.find(c => c.kind === kind)).filter(Boolean);
    const offers = offered.filter(c => !forms[c.kind]);
    // These hold the developer's own choices, so only draw them again when they come or go.
    const follow = idle ? offered.filter(c => forms[c.kind]) : [];
    const key = follow.map(c => c.id).join();
    if (key !== shown) {
      shown = key;
      extra.replaceChildren(...follow.map(c => forms[c.kind](card, row, c, (text, notice) => ask.comment(text, row.project, notice))));
    }
    // The same list again would close a file that someone is reading.
    const now = JSON.stringify([latest.files, latest.more_files]);
    if (now !== listed) files.replaceChildren(...changedFiles(latest, fileOf(row.project, {run})));
    listed = now;
    const failed = latest.steps.some(step => step.label === "CI" && step.state === "failed");
    const pull = failed && !state.data.offline && deliveredBy(card.work, row.delivery);
    if (failure !== (pull && pull.head)) why.replaceChildren(pull
      ? failedChecks(row.project, pull, advice => preparedFix(card, row,
        latest.offers.includes("ci") && options.find(c => c.kind === "ci"), advice)) : "");
    failure = pull && pull.head;
    if (!idle && job?.steps.length) return lead.replaceChildren();
    const all = [...offers, ...more];
    lead.replaceChildren(leadPanel("", latest.headline, reasons(card, latest.steps, latest.notes),
      div("lead-actions", idle && all.length > 0 && controls(all, all[0])), latest.steps,
      div("checked", muted("Checked " + clock(latest.checked)),
        !state.data.offline && action("text-button", read, "Check again"))));
  }
  async function read() {
    clearTimeout(timer);
    const turn = ++asked;
    try {
      const next = await request("guide", {project: row.project, run});
      // A slow answer must not replace a newer one.
      if (!lead.isConnected || turn !== asked) return;
      const moved = latest && latest.open_threads !== next.open_threads;
      latest = next;
      draw();
      // The list must not lag behind the count above it. Earlier choices stay.
      if (moved) for (const form of extra.children) form.reread?.();
      const pull = deliveredBy(card.work, row.delivery);
      const known = pull?.state;
      const mark = run + next.state;
      if (pull && next.state) {
        const {checks, decision, open_threads, signals} = next;
        observed(pull, {checks, decision, open_threads, signals, state: next.state === "open" ? "ready" : next.state}, next);
      }
      // GitHub moved on since the last refresh. Read the rest of the page again, once.
      if (["merged", "closed"].includes(next.state) && known && known !== next.state && !refreshed.has(mark)) {
        refreshed.add(mark);
        state.refresh();
      }
    } catch {
      if (!lead.isConnected || turn !== asked) return;
      lead.replaceChildren(muted("Could not read the current stage."), action("text-button", read, "Try again"));
    }
    schedule();
  }
  function schedule() {
    clearTimeout(timer);
    if (!latest?.pending) return;
    timer = setTimeout(() => {
      if (lead.isConnected) document.hidden ? schedule() : read();
    }, RECHECK);
  }
  let idle = !busy(card);
  updates.push(() => {
    if (idle === !busy(card)) return;
    idle = !idle;
    const [job] = jobsFor(card);
    // It started a newer delivery. The refreshed page reads that one.
    if (idle && job?.run_id && job.run_id !== run) return;
    draw();
  });
  read();
  return {lead, extra, files, why};
}

// Why the work stands there: the unfinished stage in detail, then anything else about the task.
function reasons(card, steps, notes = []) {
  const at = steps.find(step => step.state !== "done");
  const merge = steps.find(step => step.label === "Merge");
  const why = at?.lines || [];
  const other = card.action && ["due", "link", "follow_up", "blocked", "prerequisites", "resume"].includes(card.action.kind);
  const passed = steps.filter(step => ["CI", "PR review"].includes(step.label) && step.state === "done");
  return [
    !why.length && at === merge && passed.length > 0 && muted(passed.map(s => s.label + ": " + s.detail.toLowerCase()).join(" · ")),
    why.length > 0 && el("ul", "why", ...why.map(text => el("li", "", text))),
    other && muted(card.action.reason),
    ...notes.map(note => el("p", "gap", note)),
  ];
}

const named = (name, value) => value ? [el("dt", "", name), el("dd", "", value)] : [];

// Everything a developer rarely needs: names, places and past reports.
function details(row) {
  const d = row.delivery;
  const history = div("", muted("Reading review reports…"));
  const reports = el("details", "", el("summary", "", "Reviews and usage"), history);
  reports.ontoggle = () => { if (reports.open) showReport(row.project, history, d.run_id); };
  return el("section", "panel panel-body", subhead("branch", "Details"),
    el("dl", "facts", ...named("Recipe", d.recipe), ...named("AI tool", d.tool && byTool(d.tool)), ...named("Stage", sentence(label(d.phase).toUpperCase())),
      ...named("Branch", d.destination_branch + " → " + d.base), ...named("Commit", short(d.head)),
      ...named("Folder", row.location.path)), takeAway(row.project, row.location.path, d.destination_branch), reports, ...evidence(row));
}

function delivery(card, row, options, ask) {
  const live = !busy(card) && options.find(c => c.kind === "terminal");
  const parts = guide(card, row, options, ask);
  const asked = row.delivery.question_action;
  return {
    lead: div("stack", asked && el("p", "callout", asked),
      live && div("actions", action("primary", () => attach(live, row), icon("terminal"), live.label)), parts.lead),
    main: [parts.why, parts.extra, parts.files], rail: [aiSessions(row), details(row)],
  };
}

// How Git names a change, in words.
const states = {A: "New", D: "Deleted", M: "Edited", R: "Renamed", C: "Copied", "?": "New", U: "Conflict"};

function evidence(row) {
  const found = [];
  if (row.snapshot?.changes.length) {
    const changes = row.snapshot;
    found.push(el("details","",el("summary","", countOf(changes.changes.length, "changed path")),
      ...changes.changes.map(change => changedFile(change.path, span("counts", states[change.status.replace(".", "")[0]] || change.status),
        fileOf(row.project, {folder: row.location.path})(change.path))),
      changes.omitted_paths > 0 && muted(changes.omitted_paths + " more paths omitted")));
  }
  if (row.events.length) {
    found.push(el("details","",el("summary","",countOf(row.events.length, "activity record")),
      ...row.events.map(e => div("entry",
        el("strong","",clock(e.at) + " · ", ...tools[e.source] ? [byTool(e.source)] : [e.source], " · " + label(e.kind)),
        muted([...e.paths, e.pr && "PR #" + e.pr, e.partial && "partial"].filter(Boolean).join(" · "))))));
  }
  return found;
}

function checkout(card, row, all) {
  const options = all.filter(c => c.kind !== "adopt");
  const deliver = all.find(c => c.kind === "adopt");
  const panel = el("section", "panel panel-body",
    subhead("branch", row.project + " · " + (row.location.branch || "detached")));
  if (row.checkpoint) {
    const c = row.checkpoint;
    panel.append(div("callout", el("strong","", "Parked · " + when(c.saved_at)),
      el("p","", c.next_action || "Resume this checkout"), c.last_check && muted("Last check · " + c.last_check)));
  }
  if (options.length) panel.append(controls(options));
  panel.append(...evidence(row), muted(row.location.path),
    row.checkpoint ? "" : takeAway(row.project, row.location.path, row.location.branch));
  if (deliver) panel.append(whenIdle(card, () => adoption(deliver.id, card.key + " " + row.location.path,
    deliver.project), deliver.adoption_pull));
  return panel;
}

function pullDetails(p, named) {
  const moved = p.merged_at ? "Merged " + when(p.merged_at) : p.closed_at ? "Closed " + when(p.closed_at) : "Opened " + when(p.created_at);
  const size = p.files != null && countOf(p.files, "file") + " · +" + p.added + " −" + p.deleted;
  const tones = {merged: "violet", closed: "", ready: "teal", draft: "amber"};
  return el("section", "panel panel-body", div("between", subhead("pr", "Pull request"),
    tag(p.state === "ready" ? "Open" : sentence(p.state.toUpperCase()), tones[p.state])),
  !named && p.title && el("p", "", p.title), link("#" + p.key.number + " on GitHub", p.url),
  el("dl", "facts", ...pullFacts(p, moved, size)));
}

const pullFacts = (p, moved, size) => [
  ...named("Date", moved + (p.opened_by && !p.author ? " by " + p.opened_by : "")),
  ...named("Branch", p.branch + " → " + p.base), ...named("Size", size), ...named("CI", ciLabel(p.checks)),
  ...named("Comments", p.open_threads == null ? "Unknown" : countOf(p.open_threads, "open thread")),
  ...named("Decision", p.decision && sentence(p.decision)),
  ...p.signals.filter(signal => signal.head === p.head).flatMap(signal => named(signal.name, signal.result + " · " + when(signal.at))),
];

// A PR that WADE did not deliver itself. GitHub has the rest.
function pullLead(card) {
  const [pull] = card.work.pulls;
  const open = link("Open on GitHub", pull.url);
  open.classList.add("primary");
  return leadPanel("", card.headline, reasons(card, card.steps), div("actions", open), card.steps);
}

const chosen = new Map(); // Where to begin a task that three or more repositories share.
function start(card) {
  const {work} = card;
  const choice = card.action;
  const offered = kind => card.controls.filter(c => c.kind === kind && c.row == null);
  const starts = offered("start");
  const plansHere = offered("plan");
  const aliases = [...new Set([...starts, ...plansHere].map(control => control.project))];
  const picked = aliases.includes(chosen.get(card.key)) ? chosen.get(card.key) : aliases[0];
  const here = control => aliases.length <= 2 || control.project === picked;
  const options = starts.filter(here);
  const plans = plansHere.filter(here);
  const choose = aliases.length > 2 && titled("Repository", select(aliases.map(alias => [alias, alias]), picked, name => {
    chosen.set(card.key, name);
    panel.replaceWith(start(card));
  }));
  const staged = card.steps.length > 0;
  const said = choice?.reason || "";
  const notes = [
    ...(work.task?.due && !said.startsWith("Due") ? [muted("Due " + work.task.due)] : []),
    ...(work.task && work.task.blocked !== false && !["blocked", "prerequisites"].includes(choice?.kind)
      ? [muted(work.task.blocked ? "Blocked" : "Prerequisites unknown")] : []),
    ...card.feedback.map(note => el("p","gap",note)),
    ...(work.waiting_for.length && !staged && !said.includes("Waiting for") ? [muted("Waiting for " + work.waiting_for.join(", "))] : []),
  ];
  const progress = options.map(({project}) =>
    localStatus(work.local.filter(row => row.project === project)) || "Ready to start");
  const mixed = !staged && choice?.kind === "task" && new Set(progress).size > 1;
  const title = staged || !choice ? null
    : el("h2", "", mixed ? "Work by repository" : choice.kind === "task" && options.length ? progress[0] : said);
  if (!options.length && !plans.length && !notes.length && !title) return "";
  const panel = el("section", "panel panel-body", title, ...notes, choose);
  if (options.length || plans.length) {
    panel.append(...options.flatMap((c, i) => [
      ...mixed ? [muted(c.project + " · " + progress[i])] : [],
      launcher(c.id, JSON.stringify([card.key, c.project, repoMark(c.project)]), c.label, i ? "secondary" : "primary",
        !i && plans.length > 0 && controls(plans)),
    ]), !options.length && plans.length ? controls(plans) : "");
  }
  if (options.length) panel.append(muted("WADE shows the plan, tools and checks first. Nothing starts before you approve it."));
  return panel;
}

// The tracker keeps the text. It is read for this page only, and left out when it cannot be read.
function brief({key, work}) {
  const box = div("");
  const {task} = work;
  // Each repository can have its own tracker settings. Ask one in view that has this task.
  // One that only shares the PR cannot say more about it.
  const mine = covers(places(work)) ? places(work).filter(name => covers([name])) : [work.project];
  const project = taskRepository(work, mine);
  if (task && project && !state.data.offline) {
    request("tasks", {action: "read", project, mark: repoMark(project), task: task.key.task_id}).then(page => {
      if (page.task.work !== key || !page.body.trim()) return;
      box.append(el("section", "panel panel-body", subhead("task", "The task"), prose(page.body, "brief")));
    }, () => {});
  }
  return box;
}

// A move happens on its own button and nowhere else. WADE checks the task again first.
function taskStatus(work, options) {
  const offer = options.find(c => c.kind === "status");
  const moves = options.filter(c => c.kind === "move");
  const reader = taskRepository(work, moves.map(c => c.project));
  const manual = moves.find(c => c.project === reader);
  if (!offer && !manual) return null;
  const buttons = el("fieldset", "actions");
  const feedback = div("muted");
  feedback.setAttribute("role", "status");
  const panel = el("section", "panel panel-body task-controls", subhead("stages", "Task status"),
    offer && muted(work.status_reason), buttons, feedback);
  async function choose(control, kind, status) {
    if (kind === "apply" && work.status_event === "merged" &&
        !window.confirm("Does this PR deliver the whole task? Confirm the move to " + work.suggestion + ".")) return;
    buttons.disabled = true;
    feedback.className = "muted";
    feedback.textContent = kind === "choices" ? "Reading available statuses…" : "Verifying task…";
    try {
      const response = await request("status", {id: control.id, action: kind, status});
      if (kind === "choices") return pick(response.options);
      await state.refresh();
      if (state.data) $("#notice").textContent = response.message;
    } catch (error) {
      feedback.className = "gap";
      feedback.textContent = error.cause === "workflow" ? error.message :
        "Could not verify this status. Check the tracker and refresh before retrying.";
    } finally {
      buttons.disabled = false;
    }
  }
  function pick(names) {
    if (!names.length) {
      feedback.textContent = "No open statuses available.";
      return;
    }
    const current = (work.task.key.provider === "github" ? work.task.board_status : work.task.status)?.toLowerCase();
    const placeholder = new Option("Choose status", "");
    placeholder.disabled = true;
    const list = el("select", "", placeholder, ...names.map(name => new Option(name, name)));
    list.setAttribute("aria-label", "Move to status");
    list.value = names.find(name => name.toLowerCase() === current) || "";
    const move = action("primary", () => choose(manual, "move", list.value), "Move");
    list.onchange = () => { move.disabled = !list.value || list.value.toLowerCase() === current; };
    list.onchange();
    buttons.replaceChildren(list, move,
      action("secondary", () => panel.replaceWith(taskStatus(work, options)), "Cancel"));
    feedback.textContent = "Choose an open status for this task.";
  }
  if (offer) buttons.append(
    action("primary", () => choose(offer, "apply"), icon("check"), offer.label),
    action("secondary", () => choose(offer, "snooze"), "Snooze 1 day"),
    action("secondary", () => choose(offer, "dismiss"), "Dismiss"));
  if (manual) buttons.append(action("text-button", () => choose(manual, "choices"), manual.label));
  return panel;
}

export function workPage(card, ask) {
  const {work} = card;
  const facts = () => workFacts(card, work.task?.url?.startsWith("https:") && link("Open task", work.task.url));
  const head = div("work-head", facts());
  // Without a task, the page is already named after its PR.
  const pullPanel = pull => pullDetails(pull, !work.task && pull === work.pulls[0]);
  const pulls = work.pulls.map(pullPanel);
  let next = whenIdle(card, () => start(card));
  const rows = work.local.map((row, i) => [row, card.controls.filter(c => c.row === i)]);
  const delivered = rows.filter(([row]) => row.delivery).map(([row, options]) => delivery(card, row, options, ask));
  const lead = !delivered.length && card.steps.length ? pullLead(card) : "";
  // What another repository does with it stays there. Say that it exists.
  const other = apart(work);
  const beyond = card.partial && el("section", "panel panel-body",
    subhead("sources", "Outside " + viewName()), muted(other ? "Another repository already works on this task." : "Another repository also has a part of this work."),
    div("actions", action("secondary", () => state.showAll(), "Show all repositories")));
  // The stages read GitHub more often than the page. Keep the summary beside them in step.
  observed = (pull, now, {action: choice, waiting_for}) => {
    const before = JSON.stringify([pull, card.action, work.waiting_for]);
    Object.assign(pull, now);
    // That answer is about all of the work, so a view with a part of it waits for the next reading.
    if (!card.partial && ["ready", "draft"].includes(now.state)) {
      card.action = choice;
      const snapshot = state.data && wholeCard(card.key);
      if (snapshot?.work === work) snapshot.action = choice;
      work.waiting_for = waiting_for;
    }
    if (before === JSON.stringify([pull, card.action, work.waiting_for])) return;
    state.moved = true;
    state.cardRevision++;
    const fresh = whenIdle(card, () => start(card));
    next.replaceWith(fresh);
    next = fresh;
    jobsChanged();
    const index = work.pulls.indexOf(pull);
    const panel = pullPanel(pull);
    pulls[index].replaceWith(panel);
    pulls[index] = panel;
    head.replaceChildren(facts());
  };
  const top = div("stack", jobBox(card), other && beyond, ...delivered.map(part => part.lead), lead);
  // Without a checkout here, the PR is what this page is about.
  const alone = !rows.length;
  const text = brief(card);
  const red = lead && !state.data.offline && work.pulls.length === 1 &&
    card.steps.some(step => step.label === "CI" && step.state === "failed");
  const main = div("stack", next, red ? failedChecks(seenBy(work, work.pulls[0]), work.pulls[0], suggestedFix) : "", ...delivered.flatMap(part => part.main),
    ...rows.filter(([row]) => !row.delivery).map(([row, options]) => checkout(card, row, options)),
    ...alone ? pulls : [], delivered.length ? "" : text);
  const rail = el("aside", "rail", taskStatus(work, card.controls), delivered.length ? text : null, !other && beyond,
    ...alone ? [] : pulls, ...delivered.flatMap(part => part.rail),
    ...rows.filter(([row]) => !row.delivery).map(([row]) => aiSessions(row)));
  // The developer's own PR, without a checkout of it on this computer.
  const deliver = card.controls.filter(c => c.kind === "adopt" && c.row == null);
  if (deliver.length) {
    const why = "Made this PR outside WADE? It can check and review it.";
    main.append(el("section", "panel panel-body", subhead("pr", "Work on GitHub"), muted(why),
      ...deliver.map(({id, project, adoption_pull}) => whenIdle(card, () => adoption(id, card.key, project, "",
        deliver.length > 1 ? "Deliver in " + project : "Deliver this work"), adoption_pull))));
  }
  if (work.commits.length) rail.append(el("section", "panel panel-body", subhead("time", "Local commits"),
    ...work.commits.map(e => muted(when(e.at) + " · " + e.source + " · " + short(e.location.head)))));
  for (const note of work.follow_ups) rail.append(el("section", "panel panel-body",
    subhead("link", "Follow-up · " + note.title), muted(note.evidence), el("code","",note.command)));
  jobsChanged();
  return div("work-page", head, top, rail.childElementCount ? div("layout", main, rail) : main);
}

const terminal = $("#terminal");
const screenPane = $("#screen");
$("#detach").onclick = () => terminal.close();
terminal.onclose = () => {
  screenPane.replaceChildren();
  try {sessionStorage.removeItem("wade-terminal");} catch {}
};

function findRun(project, run) {
  return state.data?.cards.find(card => card.work.local.some(
    row => row.project === project && row.delivery?.run_id === run));
}

async function checkpoint(control, run) {
  const {project} = control;
  terminal.close();
  // Give the controller a chance to save the exit before refreshing sources once.
  try {await request("action", {id: control.id});} catch { /* stale tab */ }
  await state.refresh();
  const card = findRun(project, run);
  if (card) go("work/" + card.key);
  else if (state.data) $("#notice").textContent = "The saved work is no longer in this view.";
}

async function attach(control, row) {
  const {project, id: session} = control;
  const run = row.delivery.run_id;
  const waiting = el("p", "", "Checking the live terminal…");
  $("#terminal-title").replaceChildren(...row.delivery.tool ? [byTool(row.delivery.tool), " · "] : [],
    project + "  /  " + row.location.branch);
  terminal.dataset.project = project;
  screenPane.replaceChildren(waiting);
  if (!terminal.open) terminal.showModal();
  const closed = () => {
    const note = div("session-note", el("h2", "", "Terminal disconnected"),
      el("p", "", "Check the saved work or try reconnecting to this writer."),
      div("actions",
        action("primary", () => checkpoint(control, run), "View checkpoint"),
        action("secondary", () => attach(control, row), "Reconnect")));
    screenPane.replaceChildren(note);
  };
  try {
    const result = await request("action", {id: control.id});
    if (!terminal.open || !waiting.isConnected) return;
    if (!result.terminal_url) return closed();
    const frame = embed(result.terminal_url, "Live writer terminal", closed);
    if (!frame) return closed();
    // Only the launch fingerprint goes into the tab's reload state.
    try {sessionStorage.setItem("wade-terminal", JSON.stringify({project, run, session}));} catch {}
    screenPane.replaceChildren(frame);
  } catch {
    if (terminal.open && waiting.isConnected) closed();
  }
}

// A reload keeps the same terminal in front of the page it belongs to.
export async function restoreTerminal() {
  let saved;
  try {saved = JSON.parse(sessionStorage.getItem("wade-terminal"));} catch {}
  if (!saved?.session || !state.data) return;
  const card = findRun(saved.project, saved.run);
  const control = card?.controls.find(c => c.kind === "terminal" && c.id === saved.session);
  if (card) go("work/" + card.key);
  if (control) await attach(control, card.work.local[control.row]);
  else try {sessionStorage.removeItem("wade-terminal");} catch {}
}
