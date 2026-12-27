// Repositories on this computer that WADE does not know yet. One approval adds the chosen ones.
import {request} from "./api.js";
import {action, check, div, el, field, icon, muted, select, span, status, subhead, textField} from "./dom.js";
import {jobById} from "./jobs.js";
import {begin, hold} from "./launch.js";
import {groups, repositories, scope} from "./state.js";

const MANY = 8; // More than this need a way to narrow them down.
const MOST = 50;
const count = n => n === 1 ? "1 repository" : n + " repositories";
// The open panel. It stays while a newer reading draws the page again, and while its action runs.
let kept = null;
let update = () => {};
export const adding = () => kept !== null;
export const addJobsChanged = () => update();

// Two folders can suggest one name, also when WADE already uses it for another repository.
function named(mine, row) {
  const used = new Set([...repositories().map(({project}) => project), ...mine.found.map(({alias}) => alias)].map(name => name.toLowerCase()));
  let alias = row.alias;
  for (let n = 2; used.has(alias.toLowerCase()); n += 1) alias = row.alias + "-" + n;
  return {...row, alias};
}

export function startAdding() {
  const {kind, id} = scope();
  const mine = kept = {found: [], picked: new Set(), looked: [], more: false, problem: "", looking: true, wanted: "", path: "", finding: false, wrong: "",
    project: kind === "project" && groups().some(group => group.id === id) ? id : "", hooks: true, chat: true, job: null};
  request("projects", {action: "find"}).then(answer => {
    // A folder that someone named meanwhile stays, with its choice.
    const known = new Set(mine.found.map(row => row.root));
    for (const row of answer.found) if (!known.has(row.root)) mine.found.push(named(mine, row));
    mine.looked = answer.looked;
    mine.more = answer.more;
  }, error => {
    mine.problem = error.cause === "workflow" ? error.message : "Could not look for repositories. Add one by its path.";
  }).finally(() => {
    mine.looking = false;
    if (kept === mine) update(true);
  });
}

export function addPanel(close) {
  const mine = kept;
  const list = el("fieldset", "members finds");
  const about = status();
  const limit = status();
  const said = mine.statusNode ??= status();
  const last = div("");
  const go = action("primary", async () => {
    if (mine.pending) return;
    mine.pending = true;
    try {
      await begin("projects", {action: "add", hooks: mine.hooks, chat_tasks: mine.chat, project: mine.project || null,
        repositories: mine.found.filter(row => mine.picked.has(row.root)).map(({root, alias, mark}) => ({root, alias, mark}))},
        form, said, mine);
    } finally {
      mine.pending = false;
      if (kept === mine) update();
    }
  }, "");
  const gone = () => Boolean(mine.project) && !groups().some(({id}) => id === mine.project);
  const selection = () => JSON.stringify([mine.project, mine.hooks, mine.chat,
    mine.found.filter(row => mine.picked.has(row.root))]);
  let picked = selection();
  const ready = () => {
    const current = selection();
    if (current !== picked) said.replaceChildren();
    picked = current;
    const n = mine.picked.size;
    go.replaceChildren(icon("task"), n ? "Add " + count(n) : "Add repositories");
    // An answer that is on its way still changes the list.
    go.disabled = !n || n > MOST || mine.finding || gone();
    limit.textContent = n > MOST ? "Choose at most " + MOST + " repositories at once." : "";
    go.title = gone() ? "Choose a project first." : "";
  };
  const draw = () => {
    const wanted = mine.wanted.trim().toLowerCase();
    // A chosen one always shows, so nothing is added without a sign of it.
    const rows = mine.found.filter(({root, alias, shown}) => mine.picked.has(root) || (alias + " " + shown).toLowerCase().includes(wanted));
    list.replaceChildren(el("legend", "field-name", "Found on this computer"), ...rows.map(({root, alias, shown}) =>
      check(mine.picked.has(root), on => {
        if (on) mine.picked.add(root); else mine.picked.delete(root);
        ready();
      }, el("strong", "", alias), span("path", shown))));
    list.hidden = !rows.length;
    narrow.hidden = mine.found.length <= MANY;
    const places = mine.looked.join(", ");
    about.className = mine.problem ? "gap" : "muted";
    about.textContent = mine.looking ? "Looking beside the repositories you have…" : mine.problem
      || (!mine.found.length ? mine.more ? "This took too long, so WADE did not see every folder. Add one by its path." : (places ? "Nothing new in " + places + "." : "Nothing to look beside yet.") + " Add one by its path."
        : rows.length ? (places && "From " + places + ".") + (mine.more ? " There are more. Add those by their path." : "")
          : "Nothing matches.");
    ready();
    find.disabled = mine.finding;
    wrong.className = mine.wrong ? "gap" : "muted";
    wrong.textContent = mine.finding ? "Looking…" : mine.wrong;
    if (path.value !== mine.path) path.value = mine.path;
  };
  const narrow = field("Narrow the list", textField(mine.wanted, value => { mine.wanted = value; draw(); }, "Name or folder"));
  const path = textField(mine.path, value => { mine.path = value; }, "~/code/api");
  path.setAttribute("aria-label", "Folder of a repository");
  path.spellcheck = false;
  const wrong = status();
  async function look() {
    if (!path.value.trim() || mine.finding) return path.focus();
    const submitted = path.value;
    Object.assign(mine, {finding: true, wrong: ""});
    draw();
    try {
      const {found: [row]} = await request("projects", {action: "look", path: submitted});
      const index = mine.found.findIndex(({root}) => root === row.root);
      if (index < 0) mine.found.unshift(named(mine, row));
      else if (mine.found[index].mark !== row.mark) mine.found[index] = {...row, alias: mine.found[index].alias};
      mine.picked.add(row.root);
      if (mine.path === submitted) mine.path = "";
    } catch (error) {
      mine.wrong = error.cause === "workflow" ? error.message : "Could not look there. Try again.";
    } finally {
      mine.finding = false;
      // A newer reading can have drawn this panel again meanwhile.
      if (kept === mine) update(true);
    }
  }
  const find = action("secondary", look, "Find");
  path.onkeydown = event => { if (event.key === "Enter" && !event.isComposing) look(); };
  const form = el("fieldset", "add-form", about, narrow, list, limit,
    div("form-field", span("field-name", "Somewhere else?"), div("between by-path", path, find), wrong),
    (groups().length > 0 || gone()) && field("Put them in", select([["", "No project"], ...groups().map(({id, name}) => [id, name]),
      ...(gone() ? [[mine.project, "A deleted project"]] : [])], mine.project, value => {
      mine.project = value;
      ready();
    })),
    div("options", check(mine.hooks, on => { mine.hooks = on; ready(); }, "Record activity from AI tools for these repositories"),
      check(mine.chat, on => { mine.chat = on; ready(); }, "Allow coding assistants to create tasks I approve in chat")),
    div("actions", go, action("secondary", () => {
      kept = null;
      close();
    }, "Cancel")), muted("You see everything that WADE sets up before you approve it."));
  const panel = el("section", "panel panel-body adding", subhead("branch", "Add repositories"), form, last, said);
  panel.setAttribute("aria-label", "Add repositories");
  // Actions are read all the time. The list changes only with an answer, so the focus stays in it.
  update = found => {
    const job = jobById(mine.job);
    if (kept !== mine) return;
    if (job?.state === "done") {
      // The page reads everything again once an action ends. They appear with it.
      kept = null;
      return close();
    }
    if (found && panel.isConnected) draw();
    if (job) hold(form, last, job);
    else form.disabled = Boolean(mine.pending);
  };
  draw();
  queueMicrotask(() => { if (panel.isConnected) update(); });
  return panel;
}
