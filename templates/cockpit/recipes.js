// The recipe builder. WADE resolves every draft and names its stages, so this page never guesses what runs.
import {toolNames, tools} from "./ai.js";
import {action, combo, copyButton, div, el, factList, icon, muted, span, tag} from "./dom.js";
import {toolIcon} from "./marks.js";
import {createGraph, ifNeeded, stageIcon} from "./graph.js";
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
// The project owns these two. A recipe cannot change them.
const projectStages = {prepare: "Edit setup in Repository", checks: "Edit checks in Repository"};
// The pr-only shortcut never runs these, so it has nothing to set there.
const beforeThePr = ["plan", "plan_review", "implementation_review"];

export function createRecipes(kit) {
  const {get, set, select, field, label, pair, panel, count, hint, ask, notify, perform, errorText,
    redraw} = kit;
  let recipe, open, scenario, view, trial, graph, facts, inspector, problem, note, result;
  let editing = false;
  let turn = 0, project = 0, reads = 0, waiting = null, timer;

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
    const timeout = count(named("helper_timeout_seconds"), String(shared().helper_timeout_seconds || 900));
    timeout.min = "0";
    timeout.step = "any";
    return [pair(toolChoice("writer", "Writer", "Default tool"),
      label("Maximum repairs", count(named("max_repairs"), String(shared().max_repairs || 2)))),
    label("Helper timeout in seconds", timeout),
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
    // An empty list means nobody, which differs from following the shared defaults.
    const listed = (name, title, example) => {
      const usual = usualOf(name, []);
      const hintFor = value => value && !value.length ? "Nobody" : usual.join(", ") || example;
      const input = field(get(...property(name))?.join(", "), hintFor(get(...property(name))), text => {
        const items = text.split(",").map(item => item.trim()).filter(Boolean);
        set(property(name), items.length || usual.length ? items : undefined);
        input.placeholder = hintFor(get(...property(name)));
      });
      return label(title, kit.setting(property(name), input));
    };
    const options = [];
    if (runner === "github") options.push(listed("bots", "Bots", "Bot names"), listed("reviewers", "Reviewers", "People or teams"));
    if (runner === "wade") {
      const tool = usualOf("tool", "");
      options.push(pick("Reviewer", {"": "Default · " + (tool ? toolName(tool) : "Author’s tool"), ...toolOptions()},
        get(...property("tool")), value => set(property("tool"), value || undefined)));
    }
    let inspection;
    if (["comitia", "magoo"].includes(runner)) {
      const profile = usualOf("profile", runner === "magoo" ? "standard" : "prd-review");
      const current = get(...property("profile"));
      const recipes = kit.info().magoo_recipes || [];
      const origins = {starters: "Built-in", project: "Committed", user: "Personal"};
      const choices = runner === "comitia" ? kit.info().profiles
        : recipes.map(item => [item.name, item.name + " · " + origins[item.source]]);
      function inspect(value) {
        if (runner === "comitia") {
          const item = kit.info().comitia_recipes?.find(info => info.name === (value || profile));
          let message = "Comitia will verify this profile in the planning checkout.";
          if (item) {
            if (item.primary_type !== "findings" || item.format === "delphi" || item.human || item.mcp) {
              message = "Choose a non-Delphi findings profile without human or MCP seats.";
            } else if (item.missing.length) {
              message = "Missing tools · " + item.missing.join(", ") + ". Install them or choose a different profile.";
            } else {
              message = item.flexible ? "Comitia checks the declared alternatives at preview." : "Required tools · " + item.tools.join(", ");
            }
          }
          inspection.replaceChildren(hint(message));
          return;
        }
        const item = recipes.find(info => info.name === (value || profile));
        inspection.replaceChildren();
        if (!item) {
          inspection.append(hint("Enter a named Magoo recipe. Delivery checks the selected base before running it."));
          return;
        }
        const roles = item.seats.map(seat => {
          const lenses = seat.lenses === "all" ? "All nine built-in lenses" : seat.lenses.join(", ");
          const settings = [seat.tool || "Default tool", seat.model || "Default model", seat.effort].filter(Boolean);
          return el("li", "", el("strong", "", seat.id), span("", tools[seat.tool] && toolIcon(seat.tool), settings.join(" · ")),
            lenses && span("muted", lenses));
        });
        const summary = (item.rigor === "strict" ? "Strict" : "Standard") + " challenge · " +
          item.priority + " and higher · ≥ " + item.confidence + "% confidence";
        const inspectLabel = roles.length === 1 ? "Inspect 1 seat" : "Inspect " + roles.length + " seats";
        inspection.append(el("strong", "", item.name + " · " + origins[item.source]), span("", item.description),
          span("", summary), el("details", "", el("summary", "", inspectLabel),
            el("ul", "", ...roles)), hint("Recipe settings at checkout HEAD. Delivery verifies the base and applied defaults. No posting."));
      }
      inspection = div("magoo-recipe");
      inspect(current);
      options.push(label("Profile", combo(choices, current, value => {
        set(property("profile"), value || undefined);
        inspect(value);
      }, {blank: "Default · " + profile, hint: profile, other: "Other profile…", name: "Profile"})));
    }
    return [pair(pick("Runner", {...runners[key], off: "Skip"}, runner, value => {
      const kept = get(...path)?.max_rounds;
      set(path, value === "off" ? false : kept ? {runner: value, max_rounds: kept} : {runner: value});
      refill();
    }), enabled && label("Maximum rounds", count(property("max_rounds"), String(rounds)))),
    inspection ? options[0] : options.length > 0 && pair(...options), inspection];
  }

  const forms = {
    plan: {title: "Plan", keys: ["planning", "planner"], draw: planForm},
    plan_review: {title: reviewLabels.plan_review, keys: ["plan_review"], draw: again => reviewForm("plan_review", again)},
    test_first: {title: "Test first", keys: ["test_writer"], draw: () => [
      toolChoice("test_writer", "Test writer", "Off", true), hint("Needs a code check that runs the tests.")]},
    compare: {title: "Compare", keys: ["alternatives"], draw: compareForm},
    write: {title: "Write", keys: ["writer", "max_repairs","helper_timeout_seconds"], draw: writeForm},
    implementation_review: {title: reviewLabels.implementation_review, keys: ["implementation_review"],
      draw: again => reviewForm("implementation_review", again)},
    docs: {title: "Docs check", keys: ["docs_writer","docs_check"], draw: () => [
      pick("Documentation advice", {"":"Default · " + (shared().docs_check === false ? "Off" : "On"), on:"On", off:"Off"},
        get(...named("docs_check")) == null ? "" : get(...named("docs_check")) ? "on" : "off",
        value => set(named("docs_check"), value ? value === "on" : undefined)),
      toolChoice("docs_writer", "Docs writer", "Off", true),
      hint("Advice never holds up publication. Task coverage and the public summary still run.")]},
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

  // The words behind the selected node. They follow each answer, and the form beside them stays as it is.
  function explain() {
    const stage = view?.stages?.find(({key}) => key === open);
    if (!stage) return;
    const before = view.stages.slice(0, view.stages.indexOf(stage)).map(({key}) => key);
    facts.replaceChildren(...[
      div("inspector-head", stageIcon(open), el("h3", "", stage.label),
        stage.required && tag("Required by the repository", "amber"), stage.fixed && tag("Always runs"),
        stage.state === "optional" && tag(ifNeeded(stage)), stage.state === "skipped" && tag("Skipped")),
      stage.detail && el("p", "", stage.detail),
      stage.lines.length > 0 && el("ul", "inspector-lines", ...stage.lines.map(text => el("li", "", text))),
      stage.routes.length > 0 && el("ul", "inspector-routes", ...stage.routes.map(({when, then, to}) =>
        el("li", before.includes(to) ? "is-back" : "", el("strong", "", when), span("sr", ": "), icon("arrow"), span("", then)))),
      editing && projectStages[open] && action("text-button", () => kit.go("project"), projectStages[open]),
      !editing && editable(open) && action("text-button", () => {
        editing = true;
        redraw();
        inspector.scrollIntoView({block: "nearest"});
        inspector.querySelector("select, input")?.focus({preventScroll: true});
      }, icon("edit"), "Edit stage"),
    ].filter(Boolean));
  }

  function toggle(key) {
    open = key;
    graph.select(key);
    inspector.hidden = !key;
    if (!key) return inspector.replaceChildren();
    const close = action("inspector-close", () => { toggle(null); graph.focus(key); }, icon("close"), span("sr", "Close"));
    inspector.replaceChildren(facts, ...editing && editable(key) ? [form(key)] : [], close);
    explain();
  }

  function show(next) {
    view = next;
    problem.hidden = !next.problem;
    problem.textContent = next.problem || "";
    if (next.needs_pr_review) problem.append(" ", action("text-button", () => {
      editing = true;
      choose("");
      redraw();
      const target = document.querySelector("#shared-pr_review");
      target.scrollIntoView({block: "center"});
      target.querySelector("select")?.focus({preventScroll: true});
    }, "Set shared PR review"));
    if (next.retry) problem.append(action("text-button", () => schedule(0), icon("refresh"), "Retry diagram"));
    graph.node.removeAttribute("aria-busy");
    graph.draw(next.stages);
    explain();
  }

  // Ask again after a pause in typing. Only the latest answer counts.
  function schedule(delay = 250) {
    clearTimeout(timer);
    const now = ++turn;
    if (!recipe) return;
    const outline = kit.info().outline;
    timer = setTimeout(async () => {
      graph.node.setAttribute("aria-busy", "true");
      let next;
      try {
        next = await ask("recipe", {...kit.draft(), recipe, plan: scenario.plan, complexity: scenario.complexity || null});
      } catch (error) {
        // The outline is always safe to explore. A previous task's details are not.
        next = {problem: errorText(error), stages: outline, retry: true};
      }
      if (now === turn) show(next);
    }, delay);
  }

  const stale = "The settings changed. Preview the task again.";
  function say(text, tone = "gap") {
    note.className = tone;
    note.textContent = text;
  }

  function clearTrial() {
    if (!trial) return false;
    // Leave the task-specific graph and redraw the draft.
    trial = view = null;
    result.replaceChildren();
    return true;
  }

  function changed() {
    if (waiting) {
      // The answer would describe the earlier draft.
      waiting();
      say(stale);
    }
    if (clearTrial()) say(stale);
    // Any setting can change the drawing, but it is only on screen here.
    if (graph?.node.isConnected) schedule();
  }

  function showTrial() {
    if (!trial) return;
    say("");
    result.replaceChildren(el("details", "", el("summary", "", "What WADE would do for " + trial.task), factList(trial.facts)),
      ...trial.command ? [muted("Once these settings are on " + trial.base + ", this command shows the same preview."),
        el("code", "", trial.command), copyButton(trial.command, "Copy command")]
        : [muted("The tracker, exclusions or knowledge settings differ between " + trial.base
          + " and this checkout or your draft, so wade implement could show something else.")]);
    result.querySelector("details").open = true;
  }

  // What the recipe would meet. None of it is saved. An accepted plan skips planning for that task only.
  function conditions(choice) {
    const complexity = select({"": "Not set", ...levels}, scenario.complexity, value => {
      scenario.complexity = value;
      changed();
    }, "Task complexity");
    const plan = select(plans, scenario.plan, value => { scenario.plan = value; changed(); }, "Plan");
    const fields = div("flow-conditions", choice, label("Task complexity", complexity), label("Plan", plan));
    if (kit.offline()) return [fields];
    const read = action("secondary", async () => {
      const box = result, mine = ++reads;
      read.disabled = true;
      if (clearTrial()) schedule(0);
      say("Reading the task and its base branch…", "muted");
      // Every redraw makes a new box and every choice a new read, so a late answer has nowhere to land.
      const current = () => mine === reads && box === result && box.isConnected;
      waiting = () => {
        waiting = null;
        reads++;
        say("");
        read.disabled = !scenario.task.trim();
      };
      try {
        const found = await ask("try_task",
          {...kit.draft(), recipe, task: scenario.task, use_brief: scenario.plan === "brief"});
        if (!current()) return;
        scenario.complexity = complexity.value = found.complexity || "";
        scenario.plan = plan.value = found.plan;
        trial = found;
        showTrial();
        // Draw what the preview used. The approved settings can differ from the draft.
        clearTimeout(timer);
        turn++;
        show({stages: found.stages});
      } catch (error) {
        if (current()) say(errorText(error));
      } finally {
        if (mine === reads) {
          read.disabled = !scenario.task.trim();
          if (box.isConnected) waiting = null;
        }
      }
    }, "Preview this task");
    read.disabled = !scenario.task.trim();
    const task = taskPicker(kit.alias(), scenario.task, value => {
      scenario.task = value;
      waiting?.();
      read.disabled = !value.trim();
      if (clearTrial()) schedule(0);
      say("");
    }, {blank: "Any task", hint: "Task ID", name: "Task"});
    return [fields, div("model-bar", label("Task", task), read)];
  }

  function creator() {
    const name = field("", "New recipe name", () => {});
    name.setAttribute("aria-label", "New recipe name");
    let source = recipe || "feature";
    const from = select(Object.fromEntries(names().map(key => [key, key])), source, value => { source = value; }, "Start from");
    const add = action("secondary", () => {
      const chosen = name.value.trim();
      if (!/^[a-zA-Z0-9][a-zA-Z0-9._-]*$/.test(chosen) || names().includes(chosen)) {
        notify("Use a unique name starting with a letter or digit. Dashes, dots and underscores are allowed.", true);
        return;
      }
      const now = project;
      // The page waits, so neither another recipe nor a review of the draft can get in between.
      perform("Copying " + source + "…", async () => {
        const {settings} = await ask("copy_recipe", {...kit.draft(), source});
        if (now !== project) return;
        choose(chosen);
        set(["recipes", "definitions", chosen], settings);
        redraw();
        notify("Added to your draft. Map a complexity to " + chosen + ", or choose it when you start a task."
          + (source === "quick-fix" ? " Only quick-fix itself leaves the PR review optional, so check that stage." : ""));
      });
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
    const automatic = Object.fromEntries(names().map(name => [name, name]));
    return Object.entries(levels).map(([key, title]) => pick(title,
      {"": "Default · " + kit.info().defaults.by_complexity[key], ...automatic}, get("recipes", "by_complexity", key),
      value => set(["recipes", "by_complexity", key], value || undefined)));
  }

  function page() {
    waiting?.();
    graph?.close();
    graph = createGraph(key => {
      toggle(open === key ? null : key);
      if (!open) return;
      inspector.scrollIntoView({block: "nearest"});
      inspector.focus({preventScroll: true});  // The next Tab reaches its first field.
    });
    facts = div("inspector-facts");
    inspector = div("flow-inspector");
    inspector.id = "flow-inspector";
    inspector.tabIndex = -1;
    problem = el("p", "settings-feedback problem");
    problem.setAttribute("role", "status");
    problem.hidden = true;
    result = div("flow-result");
    note = el("p");
    note.setAttribute("role", "status");
    const options = Object.fromEntries(names().map(name => [name, name]));
    if (editing) options[""] = "Shared defaults";
    const edit = select(options,
      recipe, value => { choose(value); redraw(); }, "Recipe");
    const mode = action("secondary", () => {
      editing = !editing;
      if (!recipe) choose("feature");
      redraw();
    }, icon(editing ? "recipes" : "edit"), editing ? "View recipe" : "Edit recipe");
    const choice = label("Recipe", edit);
    const [fields, task] = recipe ? conditions(choice) : [choice];
    const tiers = Object.keys(levels).filter(key => usual(key) === recipe).map(key => levels[key]);
    const usage = tiers.length ? "Default for " + tiers.join(", ") + ". " : "";
    const parts = recipe ? [
      panel("Recipes", usage + (editing ? "Select a stage to inspect or change it." :
        "Select a stage to see what runs. Changing the scenario leaves your settings alone."),
      div("recipe-bar", fields, mode), problem, graph.node, inspector,
      editing && div("editor-buttons", remove())),
      task && panel("Preview with a task", "Use the task’s complexity and plan for this diagram.", task, note, result),
    ] : [
      panel("Shared defaults", "Every recipe starts from these. A recipe’s own settings take precedence.",
        div("recipe-bar", fields, mode),
        ...Object.keys(forms).map(key => {
          const row = div("review-stage", el("h3", "", forms[key].title), form(key));
          row.id = "shared-" + key;
          return row;
        }),
        div("editor-buttons", remove())),
    ];
    toggle(open);
    if (recipe) show(view || {stages: kit.info().outline});
    showTrial();
    if (!trial) schedule(0);
    return [
      ...parts.filter(Boolean),
      editing && panel("Copy a recipe", "Start from an existing recipe and give it a new name.", creator()),
      editing && panel("Select by complexity", "You can always override this choice when launching a run.",
        div("tier-grid", ...mapping())),
    ].filter(Boolean);
  }

  return {
    page, changed,
    // Open the editor at the stage owning a validation error, preserving the draft.
    locate(path) {
      const [, group, name, field] = path.split(".");
      const selected = group === "defaults" ? "" : group === "definitions" ? name : recipe;
      if (selected && !names().includes(selected)) return;
      editing = true;
      choose(selected);
      if (!recipe || group !== "definitions") return;
      open = Object.keys(forms).find(key => editable(key) && forms[key].keys.includes(field)) || null;
    },
    // Back from another page. An answer to the last visit no longer applies.
    returned: () => waiting?.(),
    // A different project or a discarded draft. Answers on their way no longer apply.
    reset() {
      project++;
      turn++;
      clearTimeout(timer);
      editing = false;
      choose("feature");
    },
  };
}
