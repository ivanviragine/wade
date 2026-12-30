// One editable draft. Actual creation always uses the Tasks job and its own fresh question.
import {request} from "./api.js";
import {$, action, area, copyButton, div, el, factList, field, icon, muted, select, span, status, tag, textField} from "./dom.js";
import {observeJob, questionForm} from "./jobs.js";
import {assigneeField, assignmentDraft} from "./launch.js";
import {prose} from "./rich.js";
import {placeOptions} from "./scope.js";
import {repositories, repoMark, state} from "./state.js";

export function taskCard(changed, created) {
  const host = $("#chat-draft");
  const note = status();
  let draft = null;
  let assignment = {};
  let mark = null;
  let destinationChosen = false;
  let editing = false;
  let reviewing = false;
  let version = "";
  let registered = null;
  let form;
  const names = () => state.data ? repositories().map(item => item.project) : [];

  function set(value, edit = false, binding = repoMark(value?.project)) {
    // A follow-up can rewrite the text. Only the developer can change their own selection.
    if (value && draft && destinationChosen) value.project = draft.project;
    else {
      if (!value || value.project !== draft?.project || binding !== mark) assignment = {};
      mark = binding;
    }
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
    registered = state.data?.registered ?? null;
    const report = draft.project === "@wade";
    const stale = state.data && draft.project && !report && mark !== repoMark(draft.project);
    const choices = new Map(names().map(name => [name, repoMark(name)]));
    if (stale) {
      note.className = "gap";
      note.textContent = "The repository changed. Choose a destination for this draft again.";
    }
    // Without a reading nobody knows the others, and the choice stays.
    const alone = !state.data && draft.project && !report && [draft.project, draft.project];
    const picker = select([["", "Choose a repository"], ...(alone ? [alone] : placeOptions("any")),
      ["@wade", "WADE · public GitHub bug report"]],
      stale ? "" : draft.project || "", value => {
        if (value && value !== "@wade" && choices.get(value) !== repoMark(value)) {
          draw();
          return;
        }
        assignment = {};
        draft.project = value || null;
        mark = choices.get(value) || null;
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
      !report && !stale && assigneeField(draft.project, mark, assignment),
      report && el("p", "gap", "Remove private details first. Opening the form sends the title, description and WADE version to GitHub. Submit the public report there."),
      !report && !names().length && muted("Register a repository to create a task here."),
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
    if (!mark || mark !== repoMark(project)) {
      note.className = "gap";
      note.textContent = "The repository changed. Choose a destination for this draft again.";
      return;
    }
    form.disabled = reviewing = true;
    changed();
    note.className = "muted";
    note.textContent = "Checking the destination…";
    try {
      const result = await request("tasks", {action: "create", project, mark, draft: {...contents, ...assignmentDraft(assignment)}});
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
    refresh() {
      if (draft && !reviewing && registered !== (state.data?.registered ?? null)) draw();
    },
    lock: value => { if (form) form.disabled = value || reviewing; },
  };
}
