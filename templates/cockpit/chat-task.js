// One editable draft. Actual creation always uses the Tasks job and its own fresh question.
import {request} from "./api.js";
import {$, action, area, copyButton, div, el, factList, field, icon, muted, select, span, status, tag, textField} from "./dom.js";
import {observeJob, questionForm} from "./jobs.js";
import {prose} from "./rich.js";
import {projects, state} from "./state.js";

export function taskCard(changed, created) {
  const host = $("#chat-draft");
  const note = status();
  let draft = null;
  let destinationChosen = false;
  let editing = false;
  let reviewing = false;
  let version = "";
  let form;
  const names = () => state.data ? projects().map(item => item.project) : [];

  function set(value, edit = false) {
    // A follow-up can rewrite the text. Only the developer can change their own selection.
    if (value && draft && destinationChosen) value.project = draft.project;
    if (!value) destinationChosen = false;
    draft = value;
    editing = edit;
    note.replaceChildren();
    host.hidden = !draft;
    if (draft) draw();
    else host.replaceChildren();
    changed();
  }

  function draw() {
    const report = draft.project === "@wade";
    const picker = select([["", "Choose a project"], ...names().map(name => [name, name]),
      ["@wade", "WADE · public GitHub bug report"]],
      draft.project || "", value => {
        draft.project = value || null;
        destinationChosen = true;
        note.replaceChildren();
        draw();
      });
    picker.required = true;
    const title = textField(draft.title, value => { draft.title = value; }, "Short task title");
    title.maxLength = 256;
    title.required = true;
    const body = area(draft.body, 6, value => { draft.body = value; });
    body.maxLength = 64000;
    const labels = textField(draft.labels.join(", "), value => {
      draft.labels = value.split(",").map(s => s.trim()).filter(Boolean);
    }, "Separate with commas");
    const parts = editing
      ? [field("Title", title), field("Description", body), !report && field("Labels", labels)]
      : [el("h3", "", draft.title), draft.body && prose(draft.body),
        !report && draft.labels.length > 0 && div("meta", ...draft.labels.map(label => tag(label)))];
    const review = action("primary", () => {
      if (editing && !title.reportValidity()) return;
      if (picker.reportValidity()) report ? openReport() : submit();
    }, report ? "Open GitHub draft" : "Review task", icon(report ? "open" : "arrow"));
    review.disabled = !state.data || state.data.offline || !picker.value && !names().length;
    const edit = action("text-button", () => {
      if (editing && !title.reportValidity()) return;
      editing = !editing;
      draw();
      form.querySelector("input")?.focus();
    }, editing ? "Preview" : "Edit");
    form = el("fieldset", "plan-fields", div("between", span("eyebrow", icon("task"), "Task draft"), edit),
      ...parts, field("Destination", picker),
      report && el("p", "gap", "Remove private details first. Opening the form sends the title, description and WADE version to GitHub. Submit the public report there."),
      !report && !names().length && muted("Register a project to create a task here."),
      state.data?.offline && muted("Run wade ui online to create tasks."),
      div("between", action("text-button", () => set(null), "Discard"), review));
    host.replaceChildren(div("plan-form", form), note);
  }

  function openReport() {
    // This destination is fixed and can only open a form. No automatic posting or project writes.
    const url = new URL("https://github.com/ivanviragine/wade/issues/new");
    url.searchParams.set("template", "bug_report.yml");
    url.searchParams.set("version", version);
    url.searchParams.set("title", draft.title);
    url.searchParams.set("reproduce", draft.body);
    if (url.href.length > 7500) {
      url.searchParams.delete("reproduce");
      note.replaceChildren(muted("The description is too long for a link. Copy it into the GitHub form."),
        copyButton(draft.body, "Copy description"));
    }
    window.open(url.href, "_blank", "noopener,noreferrer");
  }

  function finished() {
    reviewing = false;
    form.disabled = false;
    host.replaceChildren(div("plan-form", form), note);
    changed();
  }

  async function submit() {
    if (reviewing || !draft?.project) return;
    const {project, ...contents} = draft;
    form.disabled = reviewing = true;
    changed();
    note.className = "muted";
    note.textContent = "Checking the destination…";
    try {
      const result = await request("tasks", {action: "create", project, draft: contents});
      if (!result.job) {
        note.replaceChildren(el("p", "", result.message), copyButton(result.command, "Copy command"));
        finished();
        return;
      }
      let showing;
      observeJob(result.job, job => {
        if (!job.live) {
          if (job.task) {
            reviewing = false;
            set(null);
            created(job);
          } else {
            note.className = job.state === "stopped" ? "muted" : "gap";
            note.textContent = job.message;
            finished();
          }
        } else if (job.question && job.facts.length && showing !== job.question.id) {
          showing = job.question.id;
          host.replaceChildren(span("eyebrow", "Review · " + job.project), factList(job.facts), questionForm(job));
          host.scrollIntoView({block: "nearest"});
        } else if (showing && !job.question) {
          host.replaceChildren(muted("Waiting for the tracker…"));
        }
      });
    } catch (error) {
      note.className = "gap";
      note.textContent = error.cause === "workflow" ? error.message : "Check Running before retrying this request.";
      finished();
    }
  }

  return {
    set version(value) { version = value; },
    get value() { return draft; },
    get busy() { return reviewing; },
    set,
    lock: value => { if (form) form.disabled = value || reviewing; },
  };
}
