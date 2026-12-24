// The recipe builder. WADE resolves every draft and names its stages, so this page never guesses what runs.
import {toolNames, tools} from "./ai.js";
import {action, combo, copyButton, div, el, factList, icon, muted, span, tag} from "./dom.js";
import {taskPicker} from "./launch.js";

const levels = {easy: "Easy", medium: "Medium", complex: "Complex", very_complex: "Very complex"};
const plans = {new: "No plan yet", accepted: "Accepted plan", brief: "Use the task as written"};
const reviewLabels = {
  plan_review: "Plan review", implementation_review: "Implementation review", pr_review: "PR review",
};
const runners = {
  plan_review: {wade: "WADE", comitia: "Comitia"},
  implementation_review: {wade: "WADE", magoo: "Magoo"},
  pr_review: {github: "GitHub", magoo: "Magoo"},
};
const marks = {runs: "check", optional: "time", skipped: "close"};
// The project owns these two. A recipe cannot change them.
const projectStages = {prepare: "Edit setup in Project", checks: "Edit checks in Project"};
// The pr-only shortcut never runs these, so it has nothing to set there.
const beforeThePr = ["plan", "plan_review", "implementation_review"];

export function createRecipes(kit) {
  const {get, set, select, field, label, pair, panel, count, hint, ask, notify, errorText, redraw} = kit;
  let recipe, open, scenario, view, trial, flow, problem, note, result, rows;
  let turn = 0, project = 0, timer;

  const builtins = () => kit.info().defaults.definitions;
  const definitions = () => get("recipes", "definitions") || {};
  const names = () => [...new Set([...Object.keys(builtins()), ...Object.keys(definitions())])];
  const usual = key => get("recipes", "by_complexity", key) || kit.info().defaults.by_complexity[key];
  const isBuiltin = () => Object.hasOwn(builtins(), recipe);
  // Shared defaults have no name. They fill in whatever a recipe leaves out.
  const base = () => recipe ? ["recipes", "definitions", recipe] : ["recipes", "defaults"];
  const named = (...path) => [...base(), ...path];
  const shared = () => recipe ? get("recipes", "defaults") || {} : {};
  const builtin = () => recipe ? builtins()[isBuiltin() ? recipe : "feature"] : {};
  const toolName = id => tools[id] || id;
  const toolOptions = () => toolNames(kit.info().choices, true);

  // A dropdown’s options would otherwise become part of its label.
  const pick = (title, options, value, change) => label(title, select(options, value, change, title));

  function choose(name) {
    recipe = name;
    open = view = trial = null;
    // Start from the work this recipe is for. The tier decides its models.
    scenario = {task: "", plan: "new", complexity: Object.keys(levels).find(key => usual(key) === name) || ""};
  }

  // One form for each stage a recipe can change.
  function toolChoice(key, title, otherwise, optional = false) {
    const path = named(key);
    const inherited = shared()[key];
    const options = {"": "Default · " + (inherited === false ? "Off" : inherited ? toolName(inherited) : otherwise),
      ...toolOptions()};
    if (optional) options.off = "Off";
    return pick(title, options, get(...path) === false ? "off" : get(...path),
      value => set(path, value === "off" ? false : value || undefined));
  }

  function planForm() {
    const usualPlan = !recipe ? "Varies by recipe"
      : (shared().planning || builtin().planning) === "direct" ? "Direct" : "Plan if missing";
    return [pair(pick("Planning", {"": "Default · " + usualPlan, direct: "Direct", if_missing: "Plan if missing"},
      get(...named("planning")), value => set(named("planning"), value || undefined)),
    toolChoice("planner", "Planner", "Writer")),
    hint("Plan if missing reuses an accepted plan. It never plans the same task twice.")];
  }

  function writeForm() {
    return [pair(toolChoice("writer", "Writer", "Project tool"),
      label("Maximum repairs", count(named("max_repairs"), String(shared().max_repairs || 2)))),
    hint("The model and effort follow the task’s complexity, in AI & models.")];
  }

  function compareForm(refill) {
    const path = named("alternatives");
    const own = get(...path);
    const inherited = shared().alternatives;
    const change = (at, value) => set(path, get(...path).map((tool, i) => i === at ? value : tool));
    const start = () => {
      const catalog = kit.info().choices;
      const installed = Object.keys(catalog).filter(tool => catalog[tool].installed);
      const first = get(...named("writer")) || shared().writer || get("ai", "default_tool") || installed[0]
        || Object.keys(catalog)[0];
      return [first, installed.find(tool => tool !== first) || first];
    };
    return [pick("Two implementations", {
      "": "Default · " + (inherited ? inherited.map(toolName).join(" and ") : "Off"),
      off: "Off", pair: "Compare two proposals",
    }, own === false ? "off" : own ? "pair" : "", value => {
      set(path, value === "pair" ? start() : value === "off" ? false : undefined);
      refill();
    }),
    own && pair(...["A", "B"].map((letter, i) =>
      pick("Proposal " + letter, toolOptions(), own[i], value => change(i, value)))),
    hint("Adds two model calls. You choose which proposal to deliver.")];
  }

  function reviewForm(key, refill) {
    const path = named(key);
    const own = get(...path);
    const inherited = shared()[key];
    const [first] = Object.keys(runners[key]);
    const enabled = own !== false && (own || inherited !== false);
    const runner = enabled ? own?.runner || inherited?.runner || first : "off";
    // Another runner’s options would not apply.
    const usualOf = (name, otherwise) => runner === (inherited?.runner || first) && inherited?.[name] || otherwise;
    const rounds = inherited === false ? 1 : inherited?.max_rounds || builtin()[key]?.max_rounds || (recipe ? 1 : "By recipe");
    const property = name => [...path, name];
    const listed = (name, title, example) => label(title, field(get(...property(name))?.join(", "),
      usualOf(name, []).join(", ") || example, text => {
        const items = text.split(",").map(item => item.trim()).filter(Boolean);
        set(property(name), items.length ? items : undefined);
      }));
    const options = [];
    if (runner === "github") options.push(listed("bots", "Bots", "Bot names"), listed("reviewers", "Reviewers", "People or teams"));
    if (runner === "wade") {
      const tool = usualOf("tool", "");
      options.push(pick("Reviewer", {"": "Default · " + (tool ? toolName(tool) : "Author’s tool"), ...toolOptions()},
        get(...property("tool")), value => set(property("tool"), value || undefined)));
    }
    if (["comitia", "magoo"].includes(runner)) {
      const profile = usualOf("profile", runner === "magoo" ? "standard" : "prd-review");
      options.push(label("Profile", combo(runner === "comitia" ? kit.info().profiles : [], get(...property("profile")),
        value => set(property("profile"), value || undefined),
        {blank: "Default · " + profile, hint: profile, other: "Other profile…", name: "Profile"})));
    }
    return [pair(pick("Runner", {...runners[key], off: "Skip"}, runner, value => {
      const kept = get(...path)?.max_rounds;
      set(path, value === "off" ? false : kept ? {runner: value, max_rounds: kept} : {runner: value});
      refill();
    }), enabled && label("Maximum rounds", count(property("max_rounds"), String(rounds)))),
    options.length > 0 && pair(...options)];
  }

  const forms = {
    plan: {title: "Plan", keys: ["planning", "planner"], draw: planForm},
    plan_review: {title: reviewLabels.plan_review, keys: ["plan_review"], draw: again => reviewForm("plan_review", again)},
    test_first: {title: "Test first", keys: ["test_writer"], draw: () => [
      toolChoice("test_writer", "Test writer", "Off", true), hint("Needs a code check that runs the tests.")]},
    compare: {title: "Compare", keys: ["alternatives"], draw: compareForm},
    write: {title: "Write", keys: ["writer", "max_repairs"], draw: writeForm},
    implementation_review: {title: reviewLabels.implementation_review, keys: ["implementation_review"],
      draw: again => reviewForm("implementation_review", again)},
    docs: {title: "Docs check", keys: ["docs_writer"], draw: () => [
      toolChoice("docs_writer", "Docs writer", "Off", true),
      hint("WADE checks the documentation in every delivery. A docs writer only adds what is missing.")]},
    pr_review: {title: reviewLabels.pr_review, keys: ["pr_review"], draw: again => reviewForm("pr_review", again)},
  };
  const editable = key => Object.hasOwn(forms, key) && !(recipe === "pr-only" && beforeThePr.includes(key));

  function form(key) {
    const box = div("form-stack");
    const {keys, draw} = forms[key];
    const fill = () => box.replaceChildren(...draw(refill).filter(Boolean),
      div("editor-buttons", action("text-button", () => {
        for (const name of keys) set(named(name), undefined);
        refill();
      }, "Reset this stage")));
    // The choice that changed the form keeps the focus.
    const refill = () => { fill(); box.querySelector("select")?.focus(); };
    fill();
    return box;
  }

  // The drawing. Each stage keeps its place, so an update never closes the form being used.
  function stageRow({key}) {
    const node = el("li");
    const body = div("flow-form");
    const routes = el("ul", "flow-routes");
    body.id = "stage-" + key;
    body.hidden = true;
    const card = editable(key) ? action("flow-card", () => toggle(open === key ? null : key))
      : projectStages[key] ? action("flow-card", () => kit.go("project")) : div("flow-card");
    node.dataset.stage = key;
    node.append(card, routes, body);
    return {
      expand(on) {
        if (!editable(key)) return;
        card.setAttribute("aria-expanded", String(on));
        card.setAttribute("aria-controls", body.id);
        body.hidden = !on;
        body.replaceChildren(...on ? [form(key)] : []);
      },
      update(stage) {
        node.className = "flow-stage is-" + stage.state;
        card.replaceChildren(span("mark", marks[stage.state] && icon(marks[stage.state])), span("flow-text",
          span("flow-title", el("strong", "", stage.label), span("sr", ". "),
            stage.required && tag("Required by the project", "amber"), stage.fixed && tag("Always"),
            stage.state === "optional" && tag("Optional"), stage.state === "skipped" && tag("Skipped")),
          stage.detail && span("flow-detail", stage.detail),
          ...stage.lines.map(line => span("flow-line", line)),
          projectStages[key] && span("flow-link", projectStages[key])),
        ...editable(key) ? [icon("settings")] : []);
        routes.hidden = !stage.routes.length;
        routes.replaceChildren(...stage.routes.map(({when, then}) =>
          el("li", "", span("flow-when", when), span("sr", ": "), icon("arrow"), span("", then))));
      },
      node,
    };
  }

  function toggle(key) {
    open = key;
    for (const [name, row] of rows) row.expand(name === key);
  }

  function show(next) {
    view = next;
    problem.hidden = !next.problem;
    problem.textContent = next.problem || "";
    flow.removeAttribute("aria-busy");
    if (!next.stages) return;
    if (!rows) {
      rows = new Map(next.stages.map(stage => [stage.key, stageRow(stage)]));
      flow.replaceChildren(...[...rows.values()].map(row => row.node));
      toggle(open);
    }
    for (const stage of next.stages) rows.get(stage.key).update(stage);
  }

  // Ask again after a pause in typing. Only the latest answer counts.
  function schedule(delay = 250) {
    clearTimeout(timer);
    const now = ++turn;
    if (!recipe) return;
    timer = setTimeout(async () => {
      if (!flow?.isConnected) return;
      flow.setAttribute("aria-busy", "true");
      let next;
      try {
        next = await ask("recipe", {...kit.draft(), recipe, plan: scenario.plan, complexity: scenario.complexity || null});
      } catch (error) {
        // Keep the last drawing, so the stage with the bad value stays open.
        next = {problem: errorText(error), stages: view?.stages};
      }
      if (now === turn) show(next);
    }, delay);
  }

  const stale = "The settings changed. Preview the task again.";
  function say(text, tone = "gap") {
    note.className = tone;
    note.textContent = text;
  }

  function changed() {
    if (trial) {
      trial = null;
      result.replaceChildren();
      say(stale);
    }
    schedule();
  }

  function showTrial() {
    if (!trial) return;
    say("");
    result.replaceChildren(el("details", "", el("summary", "", "What WADE would do for " + trial.task), factList(trial.facts)),
      muted("Once these settings are on " + trial.base + ", this command shows the same preview."),
      el("code", "", trial.command), copyButton(trial.command, "Copy command"));
    result.querySelector("details").open = true;
  }

  // What the recipe would meet. None of it is saved. An accepted plan skips planning for that task only.
  function conditions() {
    const complexity = select({"": "Not set", ...levels}, scenario.complexity, value => {
      scenario.complexity = value;
      changed();
    }, "Task complexity");
    const plan = select(plans, scenario.plan, value => { scenario.plan = value; changed(); }, "Plan");
    const fields = [label("Task complexity", complexity), label("Plan", plan)];
    if (kit.offline()) return [pair(...fields)];
    const read = action("secondary", async () => {
      const now = project, name = recipe;
      const before = JSON.stringify([kit.draft(), scenario]);
      read.disabled = true;
      result.replaceChildren();
      say("Reading the task and its base branch…", "muted");
      const current = () => now === project && name === recipe && result.isConnected;
      try {
        const found = await ask("try_task",
          {...kit.draft(), recipe, task: scenario.task, use_brief: scenario.plan === "brief"});
        if (!current()) return;
        if (JSON.stringify([kit.draft(), scenario]) !== before) return say(stale);
        scenario.complexity = complexity.value = found.complexity || "";
        scenario.plan = plan.value = found.plan;
        trial = found;
        showTrial();
        schedule(0);
      } catch (error) {
        if (current()) say(errorText(error));
      } finally {
        read.disabled = !scenario.task.trim();
      }
    }, "Preview this task");
    read.disabled = !scenario.task.trim();
    const task = taskPicker(kit.alias(), scenario.task, value => {
      scenario.task = value;
      read.disabled = !value.trim();
      trial = null;
      result.replaceChildren();
      say("");
    }, {blank: "Any task", hint: "Task ID", name: "Task"});
    return [div("flow-conditions", label("Task", task), ...fields), div("editor-buttons", read)];
  }

  function creator() {
    const name = field("", "New recipe name", () => {});
    name.setAttribute("aria-label", "New recipe name");
    let source = recipe || "feature";
    const from = select(Object.fromEntries(names().map(key => [key, key])), source, value => { source = value; }, "Start from");
    const add = action("secondary", async () => {
      const chosen = name.value.trim();
      if (!/^[a-zA-Z0-9][a-zA-Z0-9._-]*$/.test(chosen) || names().includes(chosen)) {
        notify("Use a unique name starting with a letter or digit. Dashes, dots and underscores are allowed.", true);
        return;
      }
      const now = project;
      add.disabled = true;
      try {
        const {settings} = await ask("copy_recipe", {...kit.draft(), source});
        if (now !== project) return;
        choose(chosen);
        set(["recipes", "definitions", chosen], settings);
        redraw();
        notify("Added to your draft. Map a complexity to " + chosen + ", or choose it when you start a task.");
      } catch (error) {
        if (now === project) notify(errorText(error), true);
      } finally {
        add.disabled = false;
      }
    }, "Create recipe");
    return div("new-recipe", label("New recipe", name), label("Start from", from), add);
  }

  function remove() {
    const own = recipe && !isBuiltin();
    return action("text-button", () => {
      if (!window.confirm("Discard this recipe’s settings in the draft?")) return;
      set(base(), undefined);
      if (own) {
        for (const key of Object.keys(levels)) {
          if (get("recipes", "by_complexity", key) === recipe) set(["recipes", "by_complexity", key], undefined);
        }
        choose("feature");
      }
      redraw();
    }, own ? "Remove recipe" : "Reset overrides");
  }

  function mapping() {
    const automatic = Object.fromEntries(names().filter(name => name !== "pr-only").map(name => [name, name]));
    return Object.entries(levels).map(([key, title]) => pick(title,
      {"": "Default · " + kit.info().defaults.by_complexity[key], ...automatic}, get("recipes", "by_complexity", key),
      value => set(["recipes", "by_complexity", key], value || undefined)));
  }

  function page() {
    rows = null;
    flow = el("ol", "flow", el("li", "muted", "Reading the recipe…"));
    problem = el("p", "settings-feedback problem");
    problem.setAttribute("role", "status");
    problem.hidden = true;
    result = div("flow-result");
    note = el("p");
    note.setAttribute("role", "status");
    const edit = select({...Object.fromEntries(names().map(name => [name, name])), "": "Shared defaults"},
      recipe, value => { choose(value); redraw(); }, "Recipe");
    const parts = recipe ? [
      panel("Workflow", recipe === "pr-only"
        ? "A shortcut for trivial work. The published PR gets the first review."
        : "Select a stage to change it. WADE adds the checks and the ways back.",
      ...conditions(), note, result, problem, flow, div("editor-buttons", remove())),
    ] : [
      panel("Shared defaults", "Every recipe starts from these. A recipe’s own settings take precedence.",
        ...Object.keys(forms).map(key => div("review-stage", el("h3", "", forms[key].title), form(key))),
        div("editor-buttons", remove())),
    ];
    if (recipe && view) show(view);
    showTrial();
    queueMicrotask(() => schedule(0));
    return [
      panel("Select by complexity", "You can always override this choice when launching a run.",
        div("tier-grid", ...mapping())),
      panel("Recipes", "Edit a built-in recipe, or copy one and give it a name.", label("Recipe", edit), creator()),
      ...parts,
    ];
  }

  return {
    page, changed,
    // A different project or a discarded draft. Answers on their way no longer apply.
    reset() {
      project++;
      turn++;
      clearTimeout(timer);
      choose("feature");
    },
  };
}
