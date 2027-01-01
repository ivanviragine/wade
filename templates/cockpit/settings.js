// Keep drafts in this tab. Only changed keys go to WADE's configuration service.
import {modelEffort, toolNames, tools} from "./ai.js";
import {combo} from "./dom.js";
import {toolIcon} from "./icons.js";
import {createRecipes} from "./recipes.js";
import {nothingHere} from "./scope.js";
import {covers, everything, go, repoMark, viewMark, viewName} from "./state.js";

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

const levels = {easy:"Easy", medium:"Medium", complex:"Complex", very_complex:"Very complex"};
const trackers = {github:"GitHub Issues", clickup:"ClickUp", markdown:"Markdown"};
const stages = {todo:"To do", in_progress:"In progress", in_review:"In review", blocked:"Blocked", done:"Done"};
const sections = {
  project:["Repository","branch"], tracker:["Task tracker","task"], statuses:["Task statuses","stages"],
  personal:["Personal defaults","models"], models:["AI & models","models"], recipes:["Recipes","recipes"], activity:["Activity & skill","sources"],
};
// What the form calls each setting that a refusal can name.
const fields = {
  "project.base_branch":"Base branch", "checks.timeout_seconds":"Check timeout", "checks.code":"Code checks",
  "checks.docs":"Documentation checks", "project.setup":"Worktree setup", "project.docs":"Documentation paths",
  "project.tests":"Test paths", "project.automatic_bots":"Bots that already review every push",
};
function explain(line) {
  const [path, reason] = line.split(" — ");
  const [, key, row] = path.match(/^(.*?)(?:\.(\d+))?$/);
  if (!reason || !Object.hasOwn(fields, key)) return line;
  return fields[key] + (row ? ", entry " + (Number(row) + 1) : "") + " — " +
    (reason.startsWith("String should match") ? "This value isn't allowed here" : reason.replace("Input should", "This should"));
}
const read = (obj, path) => path.reduce((row,k) => isMap(row) && Object.hasOwn(row,k) ? row[k] : undefined, obj);
const split = (text, separator) => text.split(separator).map(s => s.trim()).filter(Boolean);

export function createSettings({el, div, span, tag, muted, action, icon, copyButton, request, follow, edited: mark, guide}) {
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
  let section = "project", tool, lookup, identities;
  let browseToken; // Only for ClickUp directory requests in this checkout. Never part of draft.
  let github, personal, scope = "global";
  let mounted = false;
  let under = ""; // What the header showed when this repository was opened.
  const near = item => item.alias ? covers([item.alias]) && item.mark === repoMark(item.alias) : everything();

  const get = (...path) => read(draft, path);
  const provider = () => get("provider","name") || "github";
  const currentTool = () => get("ai","default_tool");
  const sharedDirty = () => draft && Object.keys(difference(info.config.settings, draft)).length > 0;
  const personalDirty = () => draft && Object.keys(difference(info.layers, personal)).length > 0;
  const dirty = () => sharedDirty() || personalDirty();
  const unsaved = () => ({revision:info.config.revision, patch:difference(info.config.settings, draft)});
  const ask = (action, payload = {}) => request("settings", {action, project:project.key, mark:project.mark, ...payload});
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
  const setting = (path, input) => {
    input.dataset.setting = path.join(".");
    return input;
  };
  const text = (path, example="") => setting(path, field(get(...path), example, v => set(path,v.trim() || undefined)));
  const count = (path, example, most) => {
    const input = field(get(...path),example, v => set(path,v ? Number(v) : undefined),"number");
    if (most) input.max = most;
    return setting(path, input);
  };
  const list = (path, placeholder, lines=false) => {
    const sep = lines ? "\n" : ",";
    return setting(path, field((get(...path) || []).join(lines ? sep : ", "), placeholder, v => {
      const items = split(v, sep);
      const initial = read(info.config.settings, path);
      set(path, items.length || initial?.length === 0 ? items : undefined);
    },lines ? "lines" : "text"));
  };
  const recipes = createRecipes({
    get, set, setting, select, field, label, pair, panel, count, hint, ask, notify, perform, errorText,
    info:() => info, draft:unsaved, alias:() => project.alias, offline:() => offline,
    redraw:() => showSection(), go:name => { section = name; showSection(); },
  });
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
    recipes.changed();
    if (path.join(".") === "checks.code") updateChecks();
  }
  function showState() {
    if (!draft) return;
    const edited = sharedDirty();
    mark(dirty());
    discard.hidden = !edited;
    indicator.textContent = edited ? "Unsaved changes" : !info.config.existing ? "New repository" :
      info.confirmed ? "Confirmed locally" : "Awaiting confirmation";
    indicator.classList.toggle("edited",edited);
    review.disabled = busy || personalDirty() || (!edited && info.config.existing && info.confirmed);
    review.replaceChildren(edited ? "Review changes" : info.config.existing ? "Review settings" : "Review setup",icon("arrow"));
  }
  function notify(text, error=false) {
    message.className = "settings-feedback" + (error ? " problem" : "");
    message.replaceChildren(text);
  }
  function errorText(e) {
    return e.message === "link" ? "Reopen the current private link from your WADE terminal."
      : e.message === "unavailable" ? "Could not verify these settings. Refresh and check the checkout."
      : e.message.split("\n").map(explain).join("\n");
  }
  function focusSetting(key, destination) {
    const [group, name] = key.split(".");
    if (group === "recipes") recipes.locate(key);
    if (group === "models" && info.config.tools.some(item => item.tool === name)) tool = name;
    if (section !== destination || group === "recipes" || group === "models") {
      section = destination;
      showSection(true);
    }
    const choices = [...content.querySelectorAll("[data-setting]")];
    const target = choices.find(node => node.dataset.setting === key)
      || choices.find(node => node.dataset.setting.startsWith(key + "."));
    const controls = "input:not(:disabled), textarea:not(:disabled), select:not(:disabled), button:not(:disabled)";
    const input = target?.matches(controls) ? target : target?.querySelector(controls);
    if (!input) {
      const heading = content.querySelector("h2");
      if (heading) {
        heading.tabIndex = -1;
        heading.focus();
      }
      return;
    }
    for (let node = input.parentElement; node; node = node.parentElement) {
      if (node.tagName === "DETAILS") node.open = true;
    }
    input.focus({preventScroll:true});
    input.scrollIntoView({block:"center"});
  }
  function validation(error) {
    notify(errorText(error), true);
    if (!error.message?.startsWith("Invalid .wade.yml\n")) return;
    message.replaceChildren(...error.message.split("\n").map(line => {
      const path = line.split(" — ")[0].replace(/\.\d+$/, "");
      const [group, name] = path.split(".");
      const destination = {project:"project", checks:"project", recipes:"recipes", ai:"models", models:"models",
        provider:["status_aliases","status_rules"].includes(name) ? "statuses" : "tracker"}[group];
      if (!destination || !line.includes(" — ")) return div("", line);
      return action("text-button setting-error", () => focusSetting(path, destination),
        explain(line), span("", "Go to " + sections[destination][0], icon("arrow")));
    }));
  }
  function changing() {
    return !busy && (!dirty() || window.confirm("Discard unsaved settings?"));
  }
  if (!guide) window.addEventListener("beforeunload", e => {
    if (dirty()) { e.preventDefault(); e.returnValue = ""; }
  });

  const checkouts = () => Object.fromEntries(workspace.projects.map(p =>
    [p.key, p.alias || p.root.split("/").at(-1) + " · local"]));
  function sidebar() {
    const options = checkouts();
    const picker = select(options,project.key,key => {
      if (!changing()) { picker.value = project.key; return; }
      load(key);
    },"Repository checkout");
    picker.disabled = busy || workspace.projects.length === 1;
    const others = workspace.projects.filter(item => !near(item)).map(item => item.key);
    if (others.length && others.length < workspace.projects.length) {
      const part = el("optgroup");
      part.label = "Outside " + viewName();
      part.append(...[...picker.options].filter(option => others.includes(option.value)));
      picker.append(part);
      picker.value = project.key;
    }
    side.replaceChildren(label("Repository",picker));
    const tabs = div("settings-tabs");
    for (const [key,[title,art]] of Object.entries(sections)) {
      const button = action("settings-tab", () => {
        if (busy || !draft) return;
        if (section === "personal" && key !== section && personalDirty()) {
          if (!window.confirm("Discard unsaved personal defaults?")) return;
          personal = structuredClone(info.layers);
        }
        section = key;
        showSection();
      },icon(art), title);
      button.disabled = !draft;
      if (key === section) button.setAttribute("aria-current","page");
      button.disabled = !draft;  // Nothing to show until the project has been read.
      tabs.append(button);
    }
    side.append(tabs,div("location",span("eyebrow","Primary checkout"), el("p","",project.root)));
  }
  function begin() {
    browseToken = undefined;
    draft = structuredClone(info.config.settings);
    personal = structuredClone(info.layers);
    github = null;
    tool = currentTool() || info.layers.effective?.tool || info.config.tools.find(t => t.installed)?.tool || info.config.tools[0].tool;
    lookup = {};
    identities = new Map();
    recipes.reset();
  }
  function resetDraft() {
    if (!changing()) return;
    begin();
    showSection();
  }
  function showSection(keepMessage=false) {
    if (!keepMessage) notify("");
    if (!guide) {
      sidebar();
      body.querySelector(".settings-bar").hidden = section === "personal";
    }
    const pane = {personal:personalPage, project:general, tracker:trackerPage, statuses:statusPage, models:modelPage,
      recipes:recipes.page, activity:activityPage}[section];
    content.replaceChildren(...pane());
    guide?.step(section, provider() === "clickup" || !!get("provider","status_board"));
    showState();
  }

  async function load(key, success="") {
    browseToken = undefined;
    const selectedScope = viewMark();
    const expected = !success && workspace?.projects.find(item => item.key === key)?.mark;
    const turn = ++generation;
    draft = info = null;
    mark(false);
    host.replaceChildren(muted("Reading local settings…"));
    try {
      const current = await request("settings",{action:"projects"});
      if (turn !== generation) return;
      workspace = current;
      if (!workspace.projects.length) {
        host.replaceChildren(panel("No repositories yet","Add the ones you work on. Their settings show here afterwards.",
          div("editor-buttons",action("primary",() => go("projects"),icon("branch"),"Add repositories"))));
        return;
      }
      project = (selectedScope === viewMark() && workspace.projects.find(item =>
        item.key === key && (!expected || expected === item.mark))) || workspace.projects.find(near);
      under = viewMark();
      if (!project) {
        // Another repository opens only if someone asks for it.
        host.replaceChildren(nothingHere() || "", panel("Open another repository", "It is outside " + viewName() + ".",
          label("Repository", select({"": "Choose a repository", ...checkouts()}, "", next => next && load(next),
            "Repository checkout"))));
        return;
      }
      sidebar();
      body.replaceChildren(muted("Checking this repository…"));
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
      body.replaceChildren(panel("Check the repository",errorText(e)));
      if (!host.contains(body)) host.replaceChildren(body);
    }
  }

  // An action asks for approval in its own panel. This page only waits for its result.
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
      validation(e);
      message.scrollIntoView({block:"nearest"});
    } finally {
      busy = false;
      side.inert = content.inert = false;
      discard.disabled = false;
      if (draft && !guide) sidebar();
      showState();
    }
  }

  async function handoff(kind, payload) {
    await perform("Checking this checkout…", async () => {
      const result = await ask(kind,payload);
      if (result.command) {
        notify(result.message + " Refresh Settings after approving.");
        message.append(el("code","command",result.command),copyButton(result.command, "Copy command"));
        message.scrollIntoView({block:"nearest"});
        return;
      }
      notify("Review and approve the exact changes. Reopen them from Running if you close the panel.");
      const job = await follow(result.job);
      if (job.state !== "done") return notify(job.message || "This action ended. Check the settings again.",job.state !== "stopped");
      if (guide) {
        browseToken = undefined;
        guide.saved(job.message, info.layers, project.alias, ask);
        return;
      }
      if (kind === "apply" && !project.alias) section = "activity";
      await load(payload.alias || project.key,job.message);
    });
  }

  function preview() {
    if (guide && provider() === "clickup" && (!get("provider","settings","team_id") || !get("provider","settings","list_id"))) {
      section = "tracker";
      showSection();
      notify("Choose a ClickUp workspace and list before reviewing. Connect with a token or enter IDs manually.",true);
      return;
    }
    perform("Validating settings…", async () => {
      const change = await ask("preview", unsaved());
      const diff = el("pre","settings-diff");
      for (const line of change.diff.split("\n")) {
        diff.append(span(line.startsWith("+") ? "plus" : line.startsWith("-") ? "minus" : "",line + "\n"));
      }
      notify("");
      const box = panel("Review repository settings",
        "Review the exact .wade.yml below. Saving leaves Git, tracker data and personal preferences unchanged.",
        guide && hint([trackers[provider()], (get("checks","code") || []).length + " code checks",
          (get("project","required_reviews") || []).map(key => reviewLabels[key]).join(" + ") || "Recipe review rules",
          "Default tool · " + (tools[info.layers.checkout.assistant?.tool || currentTool() ||
            info.layers.everywhere.assistant?.tool] || "Choose under AI")].join("   /   ")) ,
        div("editor-buttons",
          action("primary", () => handoff("apply", {key:change.id}), icon("arrow"), "Continue"),
          action("secondary", () => showSection(), "Back to editing")),
        diff);
      content.replaceChildren(box);
      guide?.step("review");
      box.scrollIntoView({block:"nearest"});
    });
  }

  const reviewLabels = {plan_review:"Plan review", implementation_review:"Implementation review", pr_review:"PR review"};
  // Keep the initial detection separate from the checks in the editable draft.
  function checksLine() {
    const checks = get("checks","code") || [];
    return el("li", "draft-checks" + (checks.length ? "" : " missing"), icon(checks.length ? "check" : "fail"),
      div("", el("strong", "", checks.length ? checks.length + (checks.length === 1 ? " code check" : " code checks") : "No check commands"),
        muted(checks.length ? "In your current draft." : "Add a test or lint command so WADE can check the code before publishing."),
        action("text-button", () => focusSetting("checks.code","project"), checks.length ? "Edit checks" : "Add a check")));
  }
  function updateChecks() {
    content.querySelector(".draft-checks")?.replaceWith(checksLine());
  }
  function starting() {
    if (info.config.existing) return [];
    const found = info.config.tools.filter(t => t.installed).map(t => tools[t.tool] || t.tool);
    const picked = info.layers.checkout.assistant?.tool || currentTool() || info.layers.everywhere.assistant?.tool;
    const name = tools[picked] || picked;
    const installed = found.includes(name);
    const initial = info.config.settings.checks?.code || [];
    const detected = initial.length ? "Detected in the repository docs · " + initial.join(", ")
      : "WADE found no check commands in the repository docs.";
    return [panel("Setup draft", detected + " Review and approve your choices before saving.",
      el("ul", "found",
        el("li", installed ? "" : "missing", icon(installed ? "check" : "fail"),
          div("", el("strong", "", picked && toolIcon(picked), name || "No supported tool"),
            muted(installed ? found.length > 1 ? "Installed tools · " + found.join(", ") : "The supported tool installed here."
              : "Install a supported tool or choose another one."),
            !installed && action("text-button", () => focusSetting("ai.default_tool","models"), "Choose a tool"))),
        checksLine(),
        el("li", "", icon("task"), div("", el("strong", "", trackers[provider()]),
          action("text-button", () => focusSetting("provider.name","tracker"), "Change tracker")))))];
  }
  function prerequisitePanel() {
    const result = div("");
    result.setAttribute("role", "status");
    result.hidden = true;
    const check = action("secondary", () => perform("Checking local prerequisites…", async () => {
      const tool = info.layers.checkout.assistant?.tool || currentTool() || info.layers.everywhere.assistant?.tool;
      const report = await ask("prerequisites", {tool});
      result.replaceChildren(el("pre", "settings-diff", report.summary));
      result.hidden = false;
      notify("");
    }), icon("terminal"), "Check prerequisites");
    return panel("Local prerequisites",
      "Check this platform, Git and coding tools without starting a model. For sign-in signals, run wade init --check-only --accounts in a terminal.",
      div("editor-buttons", check), result);
  }
  function general() {
    return [
      ...(guide ? [] : starting()),
      prerequisitePanel(),
      panel("Repository defaults",
        "Delivery uses the committed settings on the target branch. A new repository can start with a locally confirmed setup.",
        pair(label("Base branch",setting(["project","base_branch"],combo(info.branches,get("project","base_branch"),
            value => set(["project","base_branch"],value || undefined),
            {blank:info.config.default_branch ? "Default · " + info.config.default_branch : "Repository default",
              hint:"Branch name", other:"Other branch…"})),
            "Use a shared integration branch to collect several PRs."),
          label("Check timeout in seconds",count(["checks","timeout_seconds"],"900",86400),
            "Applies to each check command. One day at most."))),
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
    const alias = field(name, "Repository alias", () => {});
    alias.disabled = Boolean(project.alias);
    let hooks = project.hooks, clear = false;
    alias.required = true;
    alias.pattern = "[a-zA-Z0-9][a-zA-Z0-9_.\\-]*";
    alias.title = "Start with a letter or digit. Dashes, dots and underscores are allowed.";
    const save = action("primary", () => {
      if (!alias.reportValidity()) return;
      handoff("register", {alias:alias.value, hooks, use_project_tracker:clear, revision:info.config.revision});
    }, icon("terminal"),project.alias ? "Update personal setup" : "Register repository");
    save.disabled = dirty();
    const hosts = items => items.length ? items.map(id => tools[id] || id).join(", ") : "None installed";
    return [
      panel("On this computer","Personal registration connects this checkout to Today and installs the WADE skill in supported tools.",
        pair(label("Repository alias",alias),
          div("field-info",span("field-name","Registration"),tag(project.alias ? "Registered" : "Local only",project.alias ? "teal" : ""))),
        check("Record activity from AI tools for this repository",hooks,v => {hooks = v;}),
        hint("Hooks record local evidence even when you work outside a WADE run."),
        project.personal_tracker && check("Clear my " + trackers[project.personal_tracker] +
          " override and use the repository tracker",false,v => {clear = v;}),
        !workspace.activity && hint("Activity is paused on this computer. Run wade activity on to resume it."),
        dirty() && hint("Save or discard repository changes before updating personal setup."),
        div("editor-buttons",save)),
      panel("Tool coverage","Reload your tools after installing or refreshing the skill.",
        div("field-info",span("field-name","WADE skill"),hosts(workspace.skills)),
        div("field-info",span("field-name","Activity hooks"),hosts(workspace.hooks))),
    ];
  }

  function changeProvider(name) {
    browseToken = undefined;
    identities.set(provider(),get("provider"));
    set(["provider"],identities.has(name) ? identities.get(name) : {name});
    lookup = {};
    showSection();
  }

  function providerWarning() {
    return !guide && project.personal_tracker && div("form-note",
      "Today uses your personal " + trackers[project.personal_tracker] + " override. ",
      action("text-button",() => {section="activity"; showSection();},"Manage personal setup"));
  }

  function browse(query, token = browseToken) {
    perform("Reading tracker options…", async () => {
      const options = provider() === "github" ?
        await ask("board",{board:get("provider","status_board")}) :
        await ask("clickup",{query,token});
      if (options.kind === "workspaces") {
        lookup = {};
        browseToken = options.items.length ? token : undefined;
      }
      lookup[options.kind] = options.items;
      showSection();
      if (!options.items.length) notify("No " + options.kind + " found. Verify the selected tracker and access.");
    });
  }

  function trackerPage() {
    const rows = [panel("Task tracker","Choose the source for this repository's tasks. Pull requests still use GitHub.",
      label("Provider",setting(["provider","name"],select(trackers,provider(),changeProvider))),providerWarning())];
    if (!offline) {
      const access = action("secondary",() => perform("Checking GitHub…",async () => {
        github = await ask("check_github",{revision:info.config.revision});
        showSection();
      }), icon("branch"), github ? "Retry GitHub check" : "Check GitHub access");
      const origin = info.repository || "No origin detected. Set a GitHub origin before checking access.";
      const details = div("form-stack",hint("Uses gh to read your account and repository access. No changes to GitHub."),
        div("editor-buttons",access), github && hint(github.message));
      if (provider() === "github") rows[0].append(hint(origin), details);
      else rows[0].append(advanced("GitHub for pull requests · " + origin, details));
    }
    const target = ["provider","settings"];
    const board = ["provider","status_board"];
    const editStatuses = action("secondary",() => {
      section = "statuses"; showSection(); body.scrollIntoView({block:"start"});
    },icon("stages"),"Configure statuses");
    if (provider() === "markdown") {
      rows.push(panel("Markdown tasks","All worktrees share this file in the primary checkout. Changing a status edits the file.",
        label("Task file",text([...target,"path"],"ISSUES.md")),!guide && editStatuses));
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
        pair(label("Board number",count([...board,"number"],"7")),
          label("Single-select field",text([...board,"field"],"Status"))));
      if (fields) fields.oninput = () => {delete lookup.statuses;};
      rows.push(panel("GitHub Issues","Issues are open or closed. An optional board adds intermediate stages for existing cards.",
        toggle, fields, enabled && hint("To allow project reads, run gh auth refresh -h github.com -s read:project in a terminal, then load statuses."), !guide && editStatuses));
    } else {
      const browsing = lookup.workspaces?.length;
      const manual = offline || lookup.manual || (!browsing && (get(...target,"team_id") || get(...target,"list_id")));
      const variable = get("provider","api_token_env") || "CLICKUP_API_TOKEN";
      const tokenHelp = advanced("Use your token for regular task access",
        hint("Before starting WADE, set " + variable + " in your shell. For Bash or Zsh, run this, paste the token at the blank prompt and press Enter."),
        el("code","command","read -rs CLICKUP_API_TOKEN && export CLICKUP_API_TOKEN && wade ui"),
        hint("If your repository uses a custom variable, substitute its confirmed name. Reopen the private link and choose Use environment token."));
      const manualButton = action("text-button",() => {
        lookup = {manual:true};
        showSection();
      },"Enter IDs manually");
      const forget = action("text-button",() => {
        browseToken = undefined;
        lookup = {};
        showSection();
      },"Change connection");
      if (browsing || browseToken) {
        rows.push(panel("ClickUp connection", browseToken
          ? "Using a temporary token for setup. Export " + variable + " before starting WADE for regular task access."
          : "Using the token from your WADE environment.",
          div("editor-buttons",forget, !manual && manualButton), browseToken && tokenHelp));
      } else if (!offline) {
        const token = field("","Paste your API token",() => {},"password");
        token.maxLength = 4096;
        const connect = action("primary",() => {
          const key = token.value.trim();
          token.value = "";
          connect.disabled = true;
          if (key) browse({},key);
        },"Connect ClickUp");
        token.oninput = () => { connect.disabled = !token.value.trim(); };
        token.onkeydown = e => { if (e.key === "Enter") connect.click(); };
        connect.disabled = true;
        rows.push(panel("Connect ClickUp",
          "Copy your personal API token from ClickUp settings. Connect to choose a workspace, space and list.",
          label("ClickUp API token",token,"Used only to browse lists and statuses in this tab. WADE does not save it."),
          div("editor-buttons",connect,action("secondary",() => {
            token.value = "";
            connect.disabled = true;
            browse({});
          },"Use environment token"), !manual && manualButton),
          hint("Use environment token reads CLICKUP_API_TOKEN or the variable you previously confirmed."), tokenHelp));
      }
      if (!manual && !browsing) return rows;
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
        if (manual) {
          const entry = field(get(...path),"Enter ID",update);
          return label(caption + (key === "space_id" ? " ID (optional)" : " ID"),setting(path,entry));
        }
        if (!lookup[group]?.length) return null;
        const names = Object.fromEntries(lookup[group].map(item =>
          [item.id, (item.folder ? item.folder + " / " : "") + item.name + " · " + item.id]));
        // An existing selection must be selectable again to fetch its children.
        const children = next === "workspace" ? lookup.spaces : lookup.lists;
        const chosen = next && !children?.length ? "" : get(...path);
        const control = select({"":"Choose " + caption.toLowerCase(),...names},chosen,v => {
          update(v);
          showSection();
          if (next && v) browse({[next]:v});
        }, caption);
        // Numeric ClickUp IDs sort before a blank key in JS objects.
        control.prepend([...control.options].find(opt => !opt.value));
        return label(caption,setting(path,control));
      }
      rows.push(panel("ClickUp list", manual ? "Enter the workspace and list IDs. The space ID is optional." :
          "Select a workspace, then a space to see its lists.",
        pair(pick("team_id","Workspace","workspaces","workspace",[["space_id","spaces"],["list_id","lists"]]),
          pick("space_id","Space","spaces","space",[["list_id","lists"]])),
        pick("list_id","List","lists",null,[]),
        advanced("Token for regular task access",label("Token environment variable",text(["provider","api_token_env"],"CLICKUP_API_TOKEN"),
          "Enter only the variable name. A new name takes effect after confirming settings.")),
        !guide && editStatuses));
    }
    return rows;
  }

  // Each picked name stays intact, even if the tracker uses commas in its statuses.
  function statusAliases(title, known, defaults, values, change) {
    const listed = div("native-tags");
    const box = div("status-aliases", listed);
    const names = values?.slice(1) || [];
    let destination = values?.[0] || "";
    const picker = combo(known, "", () => {}, {name:title + " aliases", other:"Other status…"});
    const current = () => destination || defaults[0];
    const same = (a,b) => a.toLowerCase() === b.toLowerCase();
    const available = name => !same(name,current()) && !names.some(other => same(name,other));
    function update() {
      change(destination || names.length ? [current(),...names] : undefined);
      draw();
    }
    function add(input) {
      const name = input.tagName === "SELECT" ? input.value : input.value.trim();
      input.value = "";
      if (name && available(name)) {
        names.push(name);
        update();
      }
    }
    function draw() {
      listed.replaceChildren(...names.map((name,i) => {
        const remove = action("status-alias", () => {
          names.splice(i,1);
          update();
          (listed.children[i] || picker.firstChild).focus();
        }, name, icon("close"));
        remove.setAttribute("aria-label","Remove " + name + " from " + title);
        return remove;
      }));
      const hint = !destination && !names.length && defaults.length > 1
        ? "Default · " + defaults.slice(1).join(", ") : "Add status…";
      const entry = picker.firstChild;
      if (entry.tagName === "SELECT") {
        entry.options[0].textContent = hint;
        for (const option of Array.from(entry.options).slice(1,-1)) option.disabled = !available(option.value);
      } else entry.placeholder = hint;
    }
    // Other status replaces the select with a text field. Commit only a finished name.
    picker.onfocusin = draw;
    picker.onkeydown = event => {
      if (event.key === "Enter" && event.target.tagName === "INPUT" && !event.isComposing) {
        event.preventDefault();
        add(event.target);
      }
    };
    picker.onchange = event => {
      if (picker.contains(event.target)) add(event.target);
    };
    box.append(picker);
    draw();
    return {box, move(name) {
      destination = name;
      const index = names.findIndex(alias => same(alias,current()));
      if (index >= 0) names.splice(index,1);
      update();
    }};
  }

  function statusPage() {
    const clickup = provider() === "clickup";
    const board = get("provider","status_board");
    const listId = get("provider","settings","list_id");
    const mapped = clickup || board;
    const panels = [];
    const known = (lookup.statuses || []).map(item => item.name);
    const native = (value, fallback, change, name) =>
      combo(known,value,change,{name, blank:"Default · " + fallback, hint:fallback, other:"Other status…"});
    const defaults = key => board && key === "todo" ? ["Todo",...info.stages.todo] : info.stages[key];
    if (mapped) {
      const load = action("secondary",() => browse({list_id:listId}),icon("refresh"),"Load statuses");
      load.disabled = offline || (clickup ? !listId : !(board.owner && board.number));
      const rows = Object.entries(stages).map(([key,title]) => {
        const path = ["provider","status_aliases",key];
        const values = get(...path);
        const aliases = statusAliases(title,known,defaults(key),values, names => {
          set(path,names);
          for (const box of content.querySelectorAll("[data-stage]")) {
            if (box.dataset.stage !== key) continue;
            const now = get(...path)?.[0] || defaults(key)[0];
            const control = box.firstChild;
            if (control.tagName === "SELECT") control.options[0].textContent = "Default · " + now;
            else control.placeholder = now;
          }
        });
        const first = setting(path,native(values?.[0],defaults(key)[0],aliases.move,title + " destination"));
        return div("form-row",span("field-name",title),cell("Destination",first),cell("Also recognize",aliases.box));
      });
      panels.push(panel("Status mapping",
        "Choose one destination for moves. Add as many other statuses as you need for the same stage. Press Enter after typing each name.",
        providerWarning(), div("editor-buttons",load,
          hint(load.disabled ? offline ? "Browsing is offline." : "Complete the tracker details first." :
            clickup ? "ClickUp list " + listId : board.owner + " · Board " + board.number)),
        div("form-grid",columns("WADE stage","Destination","Also recognize"),...rows)));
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
        if (value || get(...path,"status")) set([...path,"mode"],value || "suggest");
        else set(path,undefined);
        showSection();
      },title + " action");
      let target = hint(provider() === "github" ? "Close issue" : "Close task");
      if (!close) {
        const dest = [...path,"status"];
        target = native(get(...dest),get("provider","status_aliases",stage)?.[0] || defaults(stage)[0], name => {
          if (name && !picker.value) picker.value = "suggest";
          if (name && !get(...path)) set(path,{mode:"suggest"});
          set(dest,name || undefined);
        },title + " status");
        setting(dest, target);
        target.dataset.stage = stage;
        target.firstChild.disabled = mode === "off";
      }
      actions.push(div("form-row",span("field-name",title),cell("Action",setting([...path,"mode"],picker)),cell("Destination",target)));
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


  function personalPage() {
    const global = scope === "global";
    const values = global ? personal.everywhere : personal.checkout;
    const source = {global:"global defaults",local:"checkout override",repository:info.config.existing ?
      "repository" : "suggested repository settings",detected:"automatic detection"};
    const active = info.layers.effective;
    const assistant = active ? [tools[active.tool] || active.tool, active.model, active.effort].filter(Boolean).join(" · ") : "Tool default";
    const file = global ? "~/.wade/config.yml" : ".wade.local.yml";
    const save = action("primary",() => handoff("save_defaults",{scope, revision:info.layers.revision, values}),
      "Review personal changes",icon("arrow"));
    const reset = action("secondary",() => {personal = structuredClone(info.layers); showSection();},"Discard");
    function changed() {
      reset.disabled = !personalDirty();
      save.disabled = sharedDirty() || !personalDirty();
      mark(dirty());
    }
    changed();
    const where = select({global:"All repositories",local:"This checkout"},scope,next => {
      if (personalDirty() && !window.confirm("Discard unsaved personal changes before switching files?")) {
        where.value = scope;
        return;
      }
      personal = structuredClone(info.layers);
      scope = next;
      showSection();
    });
    const ai = select({"":"Inherit",...toolNames(info.choices,true)},values.assistant?.tool,value => {
      if (value) values.assistant = {tool:value}; else delete values.assistant;
      showSection();
    });
    const controls = [label("Preferred AI tool",ai)];
    if (values.assistant) {
      const [model,effort] = modelEffort(info.choices[values.assistant.tool],values.assistant,edit => {
        Object.assign(values.assistant,edit);
        changed();
      },{model:"Preferred model",effort:"Preferred effort"});
      controls.push(pair(label("Model",model),label("Effort",effort)));
    }
    const timeout = key => {
      const fallback = !global && personal.everywhere.timeouts[key];
      const input = field(values.timeouts[key],fallback ? "Global · " + fallback : "Default · 10",v => {
        if (v) values.timeouts[key] = Number(v); else delete values.timeouts[key];
        changed();
      },"number");
      input.max = 120;
      return label(trackers[key] + " seconds",input);
    };
    const starter = ([key,title]) => label(title,select({"":"Use built-in mapping","quick-fix":"Quick fix",
      feature:"Feature",rigorous:"Rigorous"},values.recipes[key],v => {
        if (v) values.recipes[key] = v; else delete values.recipes[key];
        changed();
      }));
    return [
      panel("Personal defaults", "Review requirements, checks and tracker settings stay in the repository.",
        label("Apply to",where), el("code","command",file),
        hint(global ? "Defaults fill in missing choices. A repository can select its own tool." :
          "Overrides the default delivery tool here. WADE keeps this file private using Git’s local exclude rules."),
        hint("Current default for medium tasks · " + assistant + " · " + source[info.layers.source])),
      panel("AI tool and model","A recipe can still specify the tool for a role.",...controls),
      panel("Refresh timeouts","Each provider gets 1–120 seconds. Environment variables take precedence.",
        pair(timeout("github"),timeout("clickup"))),
      global && panel("Starter recipes and reviewers","Copied into new repository drafts for review. Existing files stay as they are.",
        pair(...Object.entries(levels).slice(0,2).map(starter)), pair(...Object.entries(levels).slice(2).map(starter)),
        label("GitHub reviewers",field(values.reviewers.join(", "),"User or org/team, separated by commas",v => {
          values.reviewers = split(v,","); changed();
        }))),
      sharedDirty() && hint("Save or discard shared changes before saving personal defaults."),
      div("editor-buttons",reset,save),
    ].filter(Boolean);
  }

  function modelPage() {
    const names = toolNames(info.choices,true);
    const defaults = info.config.tools.find(item => item.tool === tool).models;
    const selectDefault = select({"":"Inherit personal tool", ...names},currentTool(),value => {
      set(["ai","default_tool"],value || undefined);
      if (value) tool = value;
      showSection();
    });
    const fill = action("secondary",() => {
      for (const [level,choice] of Object.entries(defaults)) set(["models",tool,level],{...choice});
      showSection();
    },icon("models"),"Use Crossby defaults");
    fill.disabled = !Object.keys(defaults).length;
    function row(level,title) {
      const path = ["models",tool,level];
      const [models, efforts] = modelEffort(info.choices[tool],get(...path) || {},change => {
        for (const [key,value] of Object.entries(change)) set([...path,key],value || undefined);
      },{model:title + " model", effort:title + " effort"});
      return div("form-row",span("field-name",title),cell("Model",setting([...path,"model"],models)),
        cell("Effort",setting([...path,"effort"],efforts)));
    }
    return [
      panel("Default AI tool","Recipes can override this choice for individual roles.",
        info.layers.source === "local" && hint("Your checkout override takes precedence here. Other developers use their own defaults."),
        info.layers.source === "global" && !currentTool() && hint("Using " + tools[info.layers.effective.tool] + " from global defaults. Other developers use their own defaults."),
        label("Repository default",setting(["ai","default_tool"],selectDefault))),
      panel("Models by complexity",
        "Edit any tool your recipes use. Leave a value blank to let the tool decide.",
        div("model-bar",label("Editing models for",select(names,tool,v => {tool=v; showSection();})), fill),
        div("form-grid",columns("Complexity","Model","Effort"),
          ...Object.entries(levels).map(([key,title]) => row(key,title)))),
    ];
  }

  return {
    async start(target) {
      // A second instance owns the setup draft, separate from Settings and normal Ask WADE.
      workspace = await request("settings",{action:"projects"});
      project = workspace.projects.find(p => p.key === target.project && p.mark === target.mark && near(p));
      if (!project) throw new Error("Reopen Today for this repository.");
      info = await ask("inspect");
      if (info.config.existing) throw new Error("Settings already exist. Open Settings to review them.");
      begin();
      section = "tracker";
      body.replaceChildren(message,content);
      showSection();
      return {
        body,
        summary: () => ({
          step:guide.current, tracker:provider(), checks:!!get("checks","code")?.length,
          delivery_tool:info.layers.checkout.assistant?.tool || currentTool() || info.layers.everywhere.assistant?.tool,
          required_reviews:get("project","required_reviews") || [],
          has_reviewer:!!(get("recipes","defaults","pr_review","reviewers")?.length ||
            get("recipes","defaults","pr_review","bots")?.length || get("recipes","defaults","pr_review","runner") === "magoo"),
          connected_list:!!get("provider","settings","list_id"), board:!!get("provider","status_board"),
          statuses:!!(get("provider","status_rules") || get("provider","status_aliases")),
          github_access:github?.state,
        }),
        show(key, suggestion={}) {
          if (busy) return;
          if (key === "review") return preview();
          section = key;
          if (suggestion.tracker && suggestion.tracker !== provider()) return changeProvider(suggestion.tracker);
          if (suggestion.complexity && suggestion.recipe) {
            set(["recipes","by_complexity",suggestion.complexity],suggestion.recipe);
          }
          showSection();
        },
        dispose() {
          browseToken = undefined;
          body.replaceChildren();
          recipes.reset();
        },
      };
    },
    context: () => ({project: project?.alias, subject: sections[section]?.[0]}),
    render(isOffline) {
      offline = isOffline;
      // Another choice in the header opens one of its repositories. Unsaved changes stay in place.
      const moved = mounted && under && under !== viewMark() && !busy && !dirty() && !(project && near(project));
      if (!mounted || moved) {
        // A choice made on this page stays until the header changes.
        const key = project && (near(project) || under === viewMark()) ? project.key : undefined;
        mounted = true;
        load(key);
      } else {
        // What stands under "Outside" can differ, also for a repository that stays open.
        if (project && side.parentNode === host) sidebar();
        // It belongs to this view now, so the next one can replace it.
        if (project && near(project)) under = viewMark();
        if (!host.isConnected) recipes.returned();
      }
      return host;
    },
    reset() {
      if (!changing()) return false;
      browseToken = undefined;
      generation++;
      mounted = false;
      draft = null;
      mark(false);
      return true;
    },
  };
}
