// Keep drafts in this tab. Only changed keys go to WADE's configuration service.
const isMap = value => value && typeof value === "object" && !Array.isArray(value);
function difference(original, draft) {
  const pairs = [];
  for (const key of new Set([...Object.keys(original), ...Object.keys(draft)])) {
    if (!Object.hasOwn(draft, key)) pairs.push([key, null]);
    else if (!Object.hasOwn(original, key)) pairs.push([key, draft[key]]);
    else if (isMap(original[key]) && isMap(draft[key])) {
      const nested = difference(original[key], draft[key]);
      if (Object.keys(nested).length) pairs.push([key, nested]);
    } else if (JSON.stringify(original[key]) !== JSON.stringify(draft[key])) pairs.push([key, draft[key]]);
  }
  return Object.fromEntries(pairs);
}

const tools = {
  "claude":"Claude Code", "codex":"Codex", "copilot":"GitHub Copilot", "cursor":"Cursor",
  "antigravity":"Antigravity", "antigravity-cli":"Antigravity CLI", "opencode":"OpenCode",
  "vscode":"VS Code", "grok":"Grok Build",
};
const levels = {easy:"Easy", medium:"Medium", complex:"Complex", very_complex:"Very complex"};
const trackers = {github:"GitHub Issues", clickup:"ClickUp", markdown:"Markdown"};
const stages = {todo:"To do", in_progress:"In progress", in_review:"In review", blocked:"Blocked", done:"Done"};
const sections = {
  project:["Project","branch"], tracker:["Task tracker","task"], statuses:["Task statuses","stages"],
  models:["AI & models","models"], recipes:["Recipes","recipes"], activity:["Activity & skill","sources"],
};
const read = (obj, path) => path.reduce((row,k) => isMap(row) && Object.hasOwn(row,k) ? row[k] : undefined, obj);
const split = (text, separator) => text.split(separator).map(s => s.trim()).filter(Boolean);

export function createSettings({el, div, span, tag, muted, action, icon, copyButton, request, saved}) {
  const host = div("settings");
  const side = el("aside","settings-side");
  const body = div("settings-body");
  const message = div("settings-feedback");
  message.setAttribute("role","status");
  const content = div("settings-content");
  const review = action("primary", preview, "Review changes", icon("arrow"));
  const discard = action("secondary", resetDraft, "Discard");
  const indicator = span("editor-state");
  let workspace, project, info, draft, offline, busy = false, generation = 0;
  let section = "project", tool, recipe, lookup, identities;
  let mounted = false;

  const get = (...path) => read(draft, path);
  const provider = () => get("provider","name") || "github";
  const currentTool = () => get("ai","default_tool");
  const dirty = () => draft && Object.keys(difference(info.config.settings, draft)).length > 0;
  const ask = (action, payload = {}) => request("settings", {action, project:project.key, ...payload});
  const hint = text => el("p","form-hint",text);
  const heading = (text, description) => div("form-heading",el("h2","",text), description && muted(description));
  const panel = (title, intro, ...rows) => el("section","panel form-panel",heading(title, intro), ...rows);
  const pair = (...nodes) => div("form-pair", ...nodes);
  const columns = (...titles) => div("form-row row-title", ...titles.map(t => span("", t)));
  const cell = (name,input) => div("field-cell",span("mobile-caption",name),input);
  const label = (text, input, detail) => el("label","form-field",span("field-name",text), input, detail && hint(detail));
  const advanced = (title, ...children) => el("details","advanced", el("summary","",title),div("form-stack",...children));

  function select(options, value, change, name) {
    const input = el("select");
    for (const [key, text] of Object.entries(options)) input.add(new Option(text, key));
    if (value != null && !Object.hasOwn(options, value)) input.add(new Option(value, value));
    input.value = value ?? "";
    if (name) input.setAttribute("aria-label", name);
    input.onchange = () => change(input.value);
    return input;
  }
  function field(value, placeholder, change, type="text") {
    const input = el(type === "lines" ? "textarea" : "input");
    if (type === "lines") input.rows = Math.max(2,Math.min(5,(value || "").split("\n").length));
    else input.type = type;
    if (type === "number") { input.min = "1"; input.step = "1"; }
    input.spellcheck = false;
    input.autocomplete = "off";
    input.value = value ?? "";
    input.placeholder = placeholder;
    input.oninput = () => change(input.value);
    return input;
  }
  function check(title, on, change) {
    const input = el("input");
    input.type = "checkbox";
    input.checked = on;
    input.onchange = () => change(input.checked);
    return el("label","check-line", input, title);
  }
  const text = (path, example="") => field(get(...path), example, v => set(path,v.trim() || undefined));
  const count = (path, example) => field(get(...path),example, v => set(path,v ? Number(v) : undefined),"number");
  const list = (path, placeholder, lines=false) => {
    const sep = lines ? "\n" : ",";
    return field((get(...path) || []).join(lines ? sep : ", "), placeholder, v => {
      const items = split(v, sep);
      set(path, items.length ? items : undefined);
    },lines ? "lines" : "text");
  };
  function set(path, value) {
    let row = draft;
    const stack = [];
    for (const segment of path.slice(0,-1)) {
      if (!Object.hasOwn(row,segment) || !isMap(row[segment])) row[segment] = {};
      stack.push([row,segment]);
      row = row[segment];
    }
    const last = path.at(-1);
    if (value === undefined) {
      delete row[last];
      for (let i = stack.length - 1; i >= 0; i--) {
        const [owner,key] = stack[i];
        if (Object.keys(owner[key]).length || read(info.config.settings,path.slice(0,i+1)) !== undefined ||
            (i === 2 && path[0] === "recipes" && path[1] === "definitions")) break;
        delete owner[key];
      }
    } else row[last] = value;
    showState();
  }
  function showState() {
    if (!draft) return;
    const edited = dirty();
    discard.hidden = !edited;
    indicator.textContent = edited ? "Unsaved changes" : !info.config.existing ? "New project" :
      info.confirmed ? "Confirmed locally" : "Awaiting confirmation";
    indicator.classList.toggle("edited",edited);
    review.disabled = busy || (!edited && info.config.existing && info.confirmed);
    review.replaceChildren(edited ? "Review changes" : info.config.existing ? "Review settings" : "Review setup",icon("arrow"));
  }
  function notify(text, error=false) {
    message.className = "settings-feedback" + (error ? " problem" : "");
    message.replaceChildren(text);
  }
  function errorText(e) {
    return e.message === "link" ? "Reopen the current private link from your WADE terminal."
      : e.message === "unavailable" ? "Could not verify these settings. Refresh and check the checkout."
      : e.message;
  }
  function changing() {
    return !busy && (!dirty() || window.confirm("Discard unsaved project changes?"));
  }
  window.addEventListener("beforeunload", e => {
    if (dirty()) { e.preventDefault(); e.returnValue = ""; }
  });

  function sidebar() {
    const options = Object.fromEntries(workspace.projects.map(p =>
      [p.key, p.alias || p.root.split("/").at(-1) + " · local"]));
    const picker = select(options,project.key,key => {
      if (!changing()) { picker.value = project.key; return; }
      load(key);
    },"Project checkout");
    picker.disabled = busy || workspace.projects.length === 1;
    side.replaceChildren(label("Repository",picker));
    const tabs = div("settings-tabs");
    for (const [key,[title,art]] of Object.entries(sections)) {
      const button = action("settings-tab", () => {
        if (busy || !draft) return;
        section = key;
        showSection();
      },icon(art), title);
      if (key === section) button.setAttribute("aria-current","page");
      tabs.append(button);
    }
    side.append(tabs,div("location",span("eyebrow","Primary checkout"), el("p","",project.root)));
  }
  function begin() {
    draft = structuredClone(info.config.settings);
    tool = currentTool() || info.config.tools.find(t => t.installed)?.tool || info.config.tools[0].tool;
    recipe = "feature";
    lookup = {};
    identities = new Map();
  }
  function resetDraft() {
    if (!changing()) return;
    begin();
    showSection();
  }
  function showSection(keepMessage=false) {
    if (!keepMessage) notify("");
    sidebar();
    const pane = {project:general, tracker:trackerPage, statuses:statusPage, models:modelPage,
      recipes:recipePage, activity:activityPage}[section];
    content.replaceChildren(...pane());
    showState();
  }

  async function load(key, success="") {
    const turn = ++generation;
    draft = info = null;
    host.replaceChildren(muted("Reading local settings…"));
    try {
      const current = await request("settings",{action:"projects"});
      if (turn !== generation) return;
      workspace = current;
      if (!workspace.projects.length) {
        host.replaceChildren(panel("Open a checkout","Run wade ui inside a Git repository to set it up here.",
          el("code","","wade ui")));
        return;
      }
      project = workspace.projects.find(item => item.key === key) || workspace.projects[0];
      sidebar();
      body.replaceChildren(muted("Checking this project…"));
      host.replaceChildren(side,body);
      const result = await ask("inspect");
      if (turn !== generation) return;
      info = result;
      begin();
      body.replaceChildren(div("settings-bar",div("file-state",el("strong","",".wade.yml"),indicator),
          div("editor-buttons",discard,review)),message,content);
      showSection();
      if (success) notify(success);
    } catch (e) {
      if (turn !== generation) return;
      body.replaceChildren(panel("Check the project",errorText(e)));
      if (!host.contains(body)) host.replaceChildren(body);
    }
  }

  // The terminal owns approval. A ticket is a read-only handle for progress.
  async function perform(progress, operation) {
    if (busy) return;
    busy = true;
    side.inert = content.inert = true;
    discard.disabled = true;
    notify(progress);
    showState();
    try {
      await operation();
    } catch (e) {
      notify(errorText(e),true);
      message.scrollIntoView({block:"nearest"});
    } finally {
      busy = false;
      side.inert = content.inert = false;
      discard.disabled = false;
      if (draft) sidebar();
      showState();
    }
  }

  async function handoff(kind, payload) {
    await perform("Checking this checkout…", async () => {
      let result = await ask(kind,payload);
      if (result.command) {
        notify(result.message + " Refresh Settings after approving.");
        message.append(el("code","command",result.command),copyButton(result.command, "Copy command"));
        message.scrollIntoView({block:"nearest"});
        return;
      }
      if (result.running) {
        notify("Confirm the exact changes in the terminal where you started wade ui.");
        message.scrollIntoView({block:"nearest"});
        while (result.running) {
          await new Promise(resolve => setTimeout(resolve, 900));
          result = await request("progress",{id:result.ticket});
        }
      }
      if (result.refresh) {
        if (kind === "apply" && !project.alias) section = "activity";
        await saved();
        await load(payload.alias || project.key,result.message);
      } else notify(result.message,!result.refresh);
    });
  }

  function preview() {
    perform("Validating settings…", async () => {
      const change = await ask("preview", {
        revision:info.config.revision, patch:difference(info.config.settings, draft),
      });
      const diff = el("pre","settings-diff");
      for (const line of change.diff.split("\n")) {
        diff.append(span(line.startsWith("+") ? "plus" : line.startsWith("-") ? "minus" : "",line + "\n"));
      }
      notify("");
      const box = panel("Review project settings",
        "Confirm in your terminal to save .wade.yml in this checkout. This leaves Git and your personal setup alone.",
        div("editor-buttons",
          action("primary", () => handoff("apply", {key:change.id}), icon("terminal"), "Continue in terminal"),
          action("secondary", () => showSection(), "Back to editing")),
        diff);
      content.replaceChildren(box);
      box.scrollIntoView({block:"nearest"});
    });
  }

  const reviewLabels = {plan_review:"Plan review", implementation_review:"Implementation review", pr_review:"PR review"};
  function general() {
    return [
      panel("Project defaults",
        "Delivery uses the committed settings on the target branch. A new project can start with a locally confirmed setup.",
        pair(label("Base branch",text(["project","base_branch"],info.config.default_branch || "Repository default"),
            "Use a shared integration branch to collect several PRs."),
          label("Check timeout in seconds",count(["checks","timeout_seconds"],"900"),
            "Applies to each check command."))),
      panel("Verification", "Enter one command per line. WADE runs checks before publishing work.",
        label("Code checks",list(["checks","code"],"./scripts/check-all.sh",true)),
        label("Documentation checks",list(["checks","docs"],"Use the code checks",true)),
        advanced("Setup commands and file paths",
          label("Worktree setup", list(["project","setup"],"One command per line",true)),
          pair(label("Documentation paths",list(["project","docs"],"docs/**, README.md")),
            label("Test paths",list(["project","tests"],"tests/**"))))),
      panel("Review requirements", "Selected stages are required even when a recipe would skip them.",
        div("check-row", ...Object.entries(reviewLabels).map(([key,title]) => {
          const path = ["project","required_reviews"];
          return check(title, (get(...path) || []).includes(key), on => {
            const items = (get(...path) || []).filter(item => item !== key);
            if (on) items.push(key);
            set(path,items.length ? items : undefined);
          });
        })),
        label("Bots that already review every push",list(["project","automatic_bots"],"GitHub bot names, separated by commas"))),
    ];
  }

  function activityPage() {
    const name = project.alias || project.root.split("/").at(-1).replace(/[^a-zA-Z0-9_.-]+/g,"-").replace(/^[_.-]+/,"") || "project";
    const alias = field(name, "Project alias", () => {});
    alias.disabled = Boolean(project.alias);
    let hooks = project.hooks, clear = false;
    alias.required = true;
    alias.pattern = "[a-zA-Z0-9][a-zA-Z0-9_.\\-]*";
    alias.title = "Start with a letter or digit. Dashes, dots and underscores are allowed.";
    const save = action("primary", () => {
      if (!alias.reportValidity()) return;
      handoff("register", {alias:alias.value, hooks, use_project_tracker:clear, revision:info.config.revision});
    }, icon("terminal"),project.alias ? "Update personal setup" : "Register project");
    save.disabled = dirty();
    const hosts = items => items.length ? items.map(id => tools[id] || id).join(", ") : "None installed";
    return [
      panel("On this computer","Personal registration connects this checkout to Today and installs the WADE skill in supported tools.",
        pair(label("Project alias",alias),
          div("field-info",span("field-name","Registration"),tag(project.alias ? "Registered" : "Local only",project.alias ? "teal" : ""))),
        check("Record activity from AI tools for this repository",hooks,v => {hooks = v;}),
        hint("Hooks record local evidence even when you work outside a WADE run."),
        project.personal_tracker && check("Clear my " + trackers[project.personal_tracker] +
          " override and use the project tracker",false,v => {clear = v;}),
        !workspace.activity && hint("Activity is paused on this computer. Run wade activity on to resume it."),
        dirty() && hint("Save or discard project changes before updating personal setup."),
        div("editor-buttons",save)),
      panel("Tool coverage","Reload your tools after installing or refreshing the skill.",
        div("field-info",span("field-name","WADE skill"),hosts(workspace.skills)),
        div("field-info",span("field-name","Activity hooks"),hosts(workspace.hooks))),
    ];
  }

  function changeProvider(name) {
    identities.set(provider(),get("provider"));
    set(["provider"],identities.has(name) ? identities.get(name) : {name});
    lookup = {};
    showSection();
  }

  function providerWarning() {
    return project.personal_tracker && div("form-note",
      "Today uses your personal " + trackers[project.personal_tracker] + " override. ",
      action("text-button",() => {section="activity"; showSection();},"Manage personal setup"));
  }

  function browse(query) {
    perform("Reading tracker options…", async () => {
      const options = provider() === "github" ?
        await ask("board",{board:get("provider","status_board")}) :
        await ask("clickup",{query});
      lookup[options.kind] = options.items;
      showSection();
      if (!options.items.length) notify("No " + options.kind + " found. Verify the selected tracker and access.");
    });
  }

  function trackerPage() {
    const rows = [panel("Task tracker","Choose the source for project tasks. Pull requests still use GitHub.",
      label("Provider",select(trackers,provider(),changeProvider)),providerWarning())];
    const target = ["provider","settings"];
    const board = ["provider","status_board"];
    const editStatuses = action("secondary",() => {
      section = "statuses"; showSection(); body.scrollIntoView({block:"start"});
    },icon("stages"),"Configure statuses");
    if (provider() === "markdown") {
      rows.push(panel("Markdown tasks","Use a file in the primary checkout for all worktrees.",
        label("Task file",text([...target,"path"],"ISSUES.md")),editStatuses));
    } else if (provider() === "github") {
      const enabled = Boolean(get(...board));
      const toggle = check("Track progress on a GitHub project board",enabled,on => {
        lookup = {};
        if (!on) {
          const rules = get("provider","status_rules");
          if ((get("provider","status_aliases") || Object.keys(rules || {}).some(k => k !== "merged")) &&
              !window.confirm("Remove the board mapping and its intermediate status rules from this draft?")) {
            showSection(); return;
          }
          set(board,undefined);
          set(["provider","status_aliases"],undefined);
          set(["provider","status_rules"],rules?.merged ? {merged:rules.merged} : undefined);
        } else set(board,{kind:"organization"});
        showSection();
      });
      const fields = enabled && div("form-stack",
        pair(label("Owner",text([...board,"owner"],"Account or organization")),
          label("Owner type",select({organization:"Organization",user:"User"},get(...board,"kind"), v => set([...board,"kind"], v)))),
        pair(label("Project number",count([...board,"number"],"7")),
          label("Single-select field",text([...board,"field"],"Status"))));
      if (fields) fields.oninput = () => {delete lookup.statuses;};
      rows.push(panel("GitHub Issues","Issues are open or closed. An optional board adds intermediate stages for existing cards.",
        toggle, fields,editStatuses));
    } else {
      const browseButton = action("secondary",() => browse({}),icon("search"),"Browse ClickUp");
      browseButton.disabled = offline;
      function pick(key, caption, group, next, clear) {
        const path = [...target,key];
        const update = v => {
          set(path,v.trim() || undefined);
          delete lookup.statuses;
          for (const [field,kind] of clear) {
            set([...target,field],undefined);
            delete lookup[kind];
          }
        };
        if (!lookup[group]?.length) {
          const entry = field(get(...path),"Enter ID",update);
          return label(caption + (key === "space_id" ? " ID (optional)" : " ID"),entry);
        }
        const names = Object.fromEntries(lookup[group].map(item =>
          [item.id, (item.folder ? item.folder + " / " : "") + item.name + " · " + item.id]));
        const control = select({"":"Choose " + caption.toLowerCase(),...names},get(...path),v => {
          update(v);
          showSection();
          if (next && v) browse({[next]:v});
        });
        // Numeric ClickUp IDs sort before a blank key in JS objects.
        control.prepend([...control.options].find(opt => !opt.value));
        return label(caption,control);
      }
      rows.push(panel("ClickUp list",
        offline ? "Enter IDs manually while offline." :
          "Enter IDs or browse using CLICKUP_API_TOKEN or your previously confirmed variable.",
        div("editor-buttons",browseButton, Object.keys(lookup).length > 0 &&
          action("text-button",() => { lookup = {}; showSection(); },"Enter IDs manually")),
        pair(pick("team_id","Workspace","workspaces","workspace",[["space_id","spaces"],["list_id","lists"]]),
          pick("space_id","Space","spaces","space",[["list_id","lists"]])),
        pick("list_id","List","lists",null,[]),
        advanced("Credentials",label("Token environment variable",text(["provider","api_token_env"],"CLICKUP_API_TOKEN"),
          "Enter only the variable name. Keep its value in your shell.")),
        editStatuses));
    }
    return rows;
  }

  function statusPage() {
    const clickup = provider() === "clickup";
    const board = get("provider","status_board");
    const listId = get("provider","settings","list_id");
    const mapped = clickup || board;
    const panels = [];
    const suggestions = el("datalist");
    suggestions.id = "native-statuses";
    for (const item of lookup.statuses || []) suggestions.append(new Option(item.type || "",item.name));
    function native(input) {
      input.setAttribute("list",suggestions.id);
      return input;
    }
    const defaults = key => board && key === "todo" ? ["Todo",...info.stages.todo] : info.stages[key];
    if (mapped) {
      const load = action("secondary",() => browse({list_id:listId}),icon("refresh"),"Load statuses");
      load.disabled = offline || (clickup ? !listId : !(board.owner && board.number));
      const rows = Object.entries(stages).map(([key,title]) => {
        const path = ["provider","status_aliases",key];
        const values = get(...path);
        const first = native(field(values?.[0],defaults(key)[0], () => update()));
        first.setAttribute("aria-label",title + " destination");
        const more = field(values?.slice(1).join(", "),values ? "Optional" :
          defaults(key).slice(1).join(", ") || "Optional",() => update());
        more.setAttribute("aria-label",title + " aliases");
        function update() {
          const names = split(more.value,",");
          const target = first.value.trim();
          set(path, target || names.length ? [target || defaults(key)[0],...names] : undefined);
          more.placeholder = target ? "Optional" : defaults(key).slice(1).join(", ") || "Optional";
          for (const input of content.querySelectorAll("[data-stage]")) {
            if (input.dataset.stage === key) input.placeholder = get(...path)?.[0] || defaults(key)[0];
          }
        }
        return div("form-row",span("field-name",title),cell("Destination",first),cell("Aliases",more));
      });
      panels.push(panel("Status mapping",
        "WADE moves tasks to the destination and recognizes any aliases already in use. Leave a row blank to keep its defaults.",
        providerWarning(), div("editor-buttons",load,
          hint(load.disabled ? offline ? "Browsing is offline." : "Complete the tracker details first." :
            clickup ? "ClickUp list " + listId : board.owner + " · Project " + board.number)),
        suggestions,
        lookup.statuses?.length > 0 && div("native-tags", ...lookup.statuses.map(item => tag(item.name))),
        div("form-grid",columns("WADE stage","Destination","Aliases, comma-separated"),...rows)));
    }
    const events = {started:["Work starts","in_progress"],ready:["PR ready","in_review"],
      draft:["Back to draft","in_progress"],merged:["PR merged","done"]};
    const actions = [];
    for (const [key,[title,stage]] of Object.entries(events)) {
      if (!mapped && key !== "merged") continue;
      const path = ["provider","status_rules",key];
      const rule = get(...path);
      const mode = rule?.mode === false ? "off" : rule?.mode || (rule ? "suggest" : "");
      const close = key === "merged" && !clickup;
      const options = {"":provider() === "github" && close ? "GitHub default" : "Default · suggest",
        suggest:"Suggest",automatic:"Automatic",off:"Off"};
      const picker = select(options,mode,value => {
        set(path,value ? {...rule,mode:value} : undefined);
        showSection();
      },title + " action");
      let target = hint(provider() === "github" ? "Close issue" : "Close task");
      if (!close) {
        const dest = [...path,"status"];
        target = native(field(get(...dest),get("provider","status_aliases",stage)?.[0] || defaults(stage)[0], v => {
          const name = v.trim();
          if (name && !picker.value) picker.value = "suggest";
          if (name && !get(...path)) set(path,{mode:"suggest"});
          set(dest,name || undefined);
        }));
        target.dataset.stage = stage;
        target.setAttribute("aria-label", title + " status");
        target.disabled = mode === "off";
      }
      actions.push(div("form-row",span("field-name",title),cell("Action",picker),cell("Destination",target)));
    }
    panels.push(panel("Status updates",
      mapped ? "Choose when to suggest or apply a move. Override a destination here for a single event." :
      trackers[provider()] + " supports completion on merge. Intermediate stages require ClickUp or a GitHub project board.",
      !mapped && providerWarning(),
      div("form-grid",columns("Event","Action","Destination"),...actions),
      hint(clickup ? "If merged work goes to QA, enter its status on the last row. Only Done aliases count as completion." :
        provider() === "github" ? "The default allows GitHub closing keywords on the repository default branch. An explicit rule gives WADE control of closure." :
        "WADE checks merge evidence before it closes a task.")));
    return panels;
  }


  const toolNames = () => Object.fromEntries(info.config.tools.map(item =>
    [item.tool, (tools[item.tool] || item.tool) + (item.installed ? " · detected" : "")]));
  function modelPage() {
    const names = toolNames();
    const defaults = info.config.tools.find(item => item.tool === tool).models;
    const selectDefault = select({"":"Choose a tool", ...names},currentTool(),value => {
      set(["ai","default_tool"],value || undefined);
      if (value) tool = value;
      showSection();
    });
    const fill = action("secondary",() => {
      for (const [level,choice] of Object.entries(defaults)) set(["models",tool,level],{...choice});
      showSection();
    },icon("models"),"Use Crossby defaults");
    fill.disabled = !Object.keys(defaults).length;
    function options(id,items) {
      const names = el("datalist");
      names.id = id;
      for (const item of new Set(items.filter(Boolean))) names.append(new Option("",item));
      return names;
    }
    function edit(level,key) {
      const input = text(["models",tool,level,key],"Tool default");
      input.setAttribute("list","known-" + key);
      input.setAttribute("aria-label",levels[level] + " " + key);
      return input;
    }
    return [
      panel("Default AI tool","Recipes can override this choice for individual roles.",
        label("Project default",selectDefault)),
      panel("Models by complexity",
        "Edit any tool your recipes use. Leave a value blank to let the tool decide.",
        div("model-bar",label("Editing models for",select(names,tool,v => {tool=v; showSection();})), fill),
        options("known-model",Object.values(defaults).map(c => c.model)),
        options("known-effort",["low","medium","high","xhigh","max",...Object.values(defaults).map(c => c.effort)]),
        div("form-grid",columns("Complexity","Model","Effort"),
          ...Object.entries(levels).map(([key,title]) =>
            div("form-row",span("field-name",title),cell("Model",edit(key,"model")),cell("Effort",edit(key,"effort")))))),
    ];
  }

  function recipePage() {
    const builtins = info.defaults.definitions;
    const definitions = get("recipes","definitions") || {};
    const names = [...new Set([...Object.keys(builtins), ...Object.keys(definitions)])];
    const automatic = Object.fromEntries(names.filter(n => n !== "pr-only").map(n => [n,n]));
    const selectDefaults = Object.entries(levels).map(([key,title]) => {
      const path = ["recipes","by_complexity",key];
      const fallback = info.defaults.by_complexity[key];
      return label(title,select({"":"Default · " + fallback,...automatic},get(...path),
        value => set(path,value || undefined)));
    });
    const shared = recipe === "";
    const simple = recipe === "pr-only";
    const base = shared ? ["recipes","defaults"] : ["recipes","definitions",recipe];
    const fallback = shared ? {} : get("recipes","defaults") || {};
    const named = key => [...base,key];
    const inherited = (key,otherwise) => fallback[key] === false ? "Off" : tools[fallback[key]] || otherwise;
    const selectTool = (key,title,otherwise,optional=false) => {
      const path = named(key);
      const options = {"":"Default · " + inherited(key,otherwise),...toolNames()};
      if (optional) options.off = "Off";
      return label(title,select(options,get(...path) === false ? "off" : get(...path), v =>
        set(path,v === "off" ? false : v || undefined)));
    };

    const name = field("", "New recipe name",() => {});
    name.setAttribute("aria-label","New recipe name");
    const add = action("secondary",() => {
      const chosen = name.value.trim();
      if (!/^[a-zA-Z0-9][a-zA-Z0-9._-]*$/.test(chosen) || names.includes(chosen)) {
        notify("Use a unique name starting with a letter or digit. Dashes, dots and underscores are allowed.",true);
        return;
      }
      recipe = chosen;
      set(["recipes","definitions",recipe],{});
      showSection();
    },"Add recipe");
    const edit = select({"":"Shared defaults",...Object.fromEntries(names.map(n => [n,n]))},
      recipe,v => { recipe = v; showSection(); });
    const builtin = !shared && (Object.hasOwn(builtins,recipe) ? builtins[recipe] : builtins.feature);
    const plan = shared ? "Varies by recipe" : (fallback.planning || builtin.planning) === "direct" ? "Direct" : "Plan if missing";
    const strategy = select({"":"Default · " + plan,direct:"Direct",if_missing:"Plan if missing"},
      get(...named("planning")),v => set(named("planning"),v || undefined));
    const reset = action("text-button",() => {
      if (!window.confirm("Discard this recipe’s settings in the draft?")) return;
      set(base,undefined);
      if (!shared && !Object.hasOwn(builtins,recipe)) {
        for (const key of Object.keys(levels)) {
          const path = ["recipes","by_complexity",key];
          if (get(...path) === recipe) set(path,undefined);
        }
        recipe = "feature";
      }
      showSection();
    }, shared || Object.hasOwn(builtins,recipe) ? "Reset overrides" : "Remove recipe");
    const actors = div("form-stack",
      pair(selectTool("writer","Writer","Project tool"),
        label("Maximum repairs",count(named("max_repairs"),String(fallback.max_repairs || 2)))),
      !simple && pair(label("Planning",strategy),selectTool("planner","Planner","Writer")),
      advanced("Specialist writers",pair(selectTool("test_writer","Test writer","Off",true),
        selectTool("docs_writer","Docs writer","Off",true)),hint("A separate test writer requires a code check.")));

    function reviewStep(key,title) {
      const runners = {
        plan_review:{wade:"WADE",comitia:"Comitia"},
        implementation_review:{wade:"WADE",magoo:"Magoo"},
        pr_review:{github:"GitHub",magoo:"Magoo"},
      }[key];
      const path = named(key);
      const baseRunner = Object.keys(runners)[0];
      const existing = get(...path);
      const enabled = existing !== false && (existing || fallback[key] !== false);
      const runner = enabled ? existing?.runner || fallback[key]?.runner || baseRunner : "off";
      const fallbackRounds = fallback[key] === false ? 1 :
        fallback[key]?.max_rounds || builtin?.[key]?.max_rounds || (shared ? "By recipe" : 1);
      const choice = select({...runners,off:"Skip"},runner,v => {
        if (v === "off") set(path,false);
        else {
          const rounds = existing?.max_rounds;
          set(path,rounds ? {runner:v,max_rounds:rounds} : {runner:v});
        }
        showSection();
      });
      const inherit = (k,d) => runner === (fallback[key]?.runner || baseRunner) && fallback[key]?.[k] || d;
      const property = name => [...path,name];
      const options = [];
      if (runner === "github") {
        for (const [name,msg] of [["bots","Bot names"],["reviewers","People or teams"]]) {
          const fallback = inherit(name,[]).join(", ");
          const input = field(get(...property(name))?.join(", "),fallback || msg,
            v => set(property(name),split(v,",")));
          options.push(label(name === "bots" ? "Bots" : "Reviewers",input));
        }
      }
      if (runner === "wade") {
        const selected = inherit("tool","");
        options.push(label("Reviewer",select({"":"Default · " + (tools[selected] || "Author’s tool"),...toolNames()},
          get(...property("tool")),v => set(property("tool"),v || undefined))));
      }
      if (["comitia","magoo"].includes(runner)) {
        options.push(label("Profile",text(property("profile"),inherit("profile",runner === "magoo" ? "standard" : "prd-review"))));
      }
      return div("review-stage",div("stage-head",el("h3","",title),
        action("text-button",() => {set(path,undefined); showSection();},"Reset")),
        pair(label("Runner",choice), enabled && label("Maximum rounds",count(property("max_rounds"),String(fallbackRounds)))),
        options.length > 0 && pair(...options));
    }

    return [
      panel("Select by complexity","You can always override this choice when launching a run.",
        div("tier-grid",...selectDefaults)),
      panel("Recipe settings",simple ? "PR-only is an explicit shortcut. Name a PR reviewer, bot or Magoo profile." :
        "Named recipes take precedence over shared defaults. New recipes start from feature.",
        pair(label("Editing",edit),label("Create a recipe",div("new-recipe",name,add))),actors,
        ...Object.entries(reviewLabels).filter(([key]) => !simple || key === "pr_review")
          .map(([key,title]) => reviewStep(key,title)),
        div("editor-buttons",reset)),
    ];
  }

  // Oracle's personal choice is independent of the project draft and its review button.
  function oracle(target, isOffline, dialog) {
    const pane = div("settings oracle-panel", muted("Reading available tools…"));
    const result = div("callout");
    result.setAttribute("role","status");
    const error = e => e.cause === "workflow" ? e.message : "Check your WADE terminal and reopen Oracle.";
    request("settings",{action:"oracle"}).then(({settings,repo}) => {
      const alias = repo || target;
      let preferred = settings.default;
      const installed = Object.keys(settings.tools);
      pane.replaceChildren(muted("Weigh priorities, trace blockers and decide what to do next. Your conversation opens in the WADE terminal."));
      if (!installed.length) {
        pane.append(hint("Install an interactive AI tool or use the Oracle skill in your current assistant."));
        return;
      }
      const options = Object.fromEntries(installed.map(id => [id,tools[id] || id]));
      const model = field("","Tool default",() => {});
      const levels = {low:"Low",medium:"Medium",high:"High",xhigh:"Extra high",max:"Max"};
      const effort = el("select");
      const picker = select(options,preferred?.tool || installed[0],syncTool);
      const save = action("secondary",() => submit(true),"Save as default");
      const launch = action("primary",() => submit(false),icon("terminal"),"Open in terminal");
      function enableControls() {
        const caps = settings.tools[picker.value];
        picker.disabled = false;
        model.disabled = !caps?.supports_model;
        effort.disabled = !caps?.efforts.length;
        save.disabled = !caps;
        launch.disabled = isOffline || !caps;
      }
      function syncTool() {
        const current = picker.value === preferred?.tool ? preferred : null;
        const values = settings.tools[picker.value]?.efforts || [];
        effort.replaceChildren(new Option("Tool default",""),...values.map(id => new Option(levels[id] || id,id)));
        model.value = current?.model || "";
        effort.value = current?.effort || "";
        enableControls();
      }
      syncTool();
      if (save.disabled) pane.append(hint("Your saved tool is unavailable. Choose an installed tool."));
      pane.append(div("meta",icon("branch"),alias || "All registered repositories"),
        label("AI tool",picker), pair(label("Model ID",model),label("Effort",effort)),
        hint("Changes apply to this conversation. Save as default to use these choices across projects."),
        div("editor-buttons",launch,save),result);
      if (isOffline) pane.append(hint("Start wade ui online to launch an assistant."));

      async function submit(remember) {
        const choice = {tool:picker.value,model:model.disabled ? null : model.value.trim() || null,effort:effort.value || null};
        const payload = {action:remember ? "oracle-save" : "oracle-launch",choice};
        if (!remember && alias) payload.repo = alias;
        const inputs = [picker,model,effort,launch,save];
        inputs.forEach(item => item.disabled = true);
        result.textContent = "Checking tool settings…";
        try {
          let response = await request("settings",payload);
          if (response.running) result.textContent = "Continue in the terminal where you started wade ui.";
          while (response.running) {
            await new Promise(resolve => setTimeout(resolve,1200));
            if (!dialog.open || !pane.isConnected) return;
            response = await request("progress",{id:response.ticket});
          }
          result.textContent = response.message;
          if (response.command) result.append(el("code","command",response.command),copyButton(response.command,"Copy command"));
          else if (remember) preferred = (await request("settings",{action:"oracle"})).settings.default;
        } catch (e) {
          result.textContent = error(e);
        } finally {
          enableControls();
        }
      }
    }).catch(e => pane.replaceChildren(muted(error(e))));
    return pane;
  }

  return {
    oracle,
    render(isOffline) {
      offline = isOffline;
      if (!mounted) {
        mounted = true;
        load(project?.key);
      }
      return host;
    },
    reset() {
      if (!changing()) return false;
      generation++;
      mounted = false;
      draft = null;
      return true;
    },
  };
}
