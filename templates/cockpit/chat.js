// Ask opens a regular terminal. WADE keeps page pointers, never a second transcript.
import {effortsOf, modelEffort, toolIcon, toolNames, tools} from "./ai.js";
import {request} from "./api.js";
import {$, action, copyButton, div, el, field, icon, muted, select, span} from "./dom.js";
import {jobById, openJob} from "./jobs.js";
import {viewSelect} from "./scope.js";
import {covers, markOf, scope, scoped, state} from "./state.js";

function resizeChat(dialog) {
  const edge = $("#chat-resize");
  const minimum = Number(edge.getAttribute("aria-valuemin"));
  const width = () => dialog.offsetWidth;
  const resize = next => {
    const px = Math.max(minimum, Math.min(next, window.innerWidth));
    dialog.style.setProperty("--chat-width", px + "px");
  };
  let start;
  edge.onpointerdown = event => {
    if (!event.isPrimary || event.button !== 0) return;
    edge.setPointerCapture(event.pointerId);
    start = event.clientX + width();
  };
  edge.onpointermove = event => {
    if (edge.hasPointerCapture(event.pointerId)) resize(start - event.clientX);
  };
  edge.onkeydown = event => {
    const sizes = {ArrowLeft: width() + 32, ArrowRight: width() - 32, Home: minimum, End: window.innerWidth};
    if (!Object.hasOwn(sizes, event.key)) return;
    event.preventDefault();
    resize(sizes[event.key]);
  };
  const describe = () => {
    if (!dialog.open) return;
    edge.setAttribute("aria-valuemax", window.innerWidth);
    edge.setAttribute("aria-valuenow", width());
    edge.setAttribute("aria-valuetext", width() + " pixels wide");
  };
  new ResizeObserver(describe).observe(dialog);
  window.addEventListener("resize", describe);
}

export function initChat(context) {
  const dialog = $("#chat");
  resizeChat(dialog);
  const entry = $("#chat-question");
  const send = $("#chat-send");
  const note = $("#chat-status");
  const setup = $("#chat-tools");
  const indicator = $("#chat-tool-icon");
  const welcome = $("#chat-welcome");
  const chips = $("#chat-context");
  const removed = new Set();
  let info, choice, at, checkout, options, pointers, session, read, submitting = false;

  function choose(tool) {
    const saved = info.settings.default?.tool === tool && info.settings.default;
    choice = tool ? {tool, model: saved?.model || null, effort: saved?.effort || null} : null;
  }

  function toolbar() {
    const settings = info.settings;
    const caps = settings.tools[choice.tool];
    const name = tools[choice.tool] || choice.tool;
    indicator.hidden = false;
    indicator.title = name;
    indicator.setAttribute("aria-label", name);
    indicator.replaceChildren(toolIcon(choice.tool));
    const names = toolNames(settings.tools);
    const assistant = select(info.chat_tools.map(id => [id, names[id]]), choice.tool, tool => {
      choose(tool);
      toolbar();
      preview();
    });
    assistant.setAttribute("aria-label", "Chat assistant");
    const about = info.repo ? select([[info.repo, info.repo]], info.repo, () => {})
      : viewSelect(at, next => { at = next; checkout = null; preview(); });
    about.setAttribute("aria-label", "Chat scope");
    if (!caps.supports_model) choice.model = null;
    if (!effortsOf(caps, choice.model).includes(choice.effort)) choice.effort = null;
    const [model, effort] = modelEffort(caps, choice, update => Object.assign(choice, update),
      {model: "Chat model", effort: "Chat effort"});
    const toggle = el("summary", "", icon("settings"));
    toggle.setAttribute("aria-label", "Chat model and effort");
    setup.replaceChildren(assistant, about, el("details", "chat-options", toggle, div("plan-form",
      caps.supports_model && field("Chat model", model), caps.efforts.length > 0 && field("Chat effort", effort),
      muted("For this session. Save defaults in Settings."))));
  }

  function pointersOf(page, row) {
    const values = {Page: page.name, Repository: row?.project || page.project,
      Worktree: row?.path, Task: page.task, PR: page.pr, Stage: row?.stage, Pending: row?.pending};
    return Object.fromEntries(Object.entries(values).filter(([, v]) => v != null && v !== "")
      .map(([k, v]) => [k, String(v)]));
  }
  const visible = all => Object.fromEntries(Object.entries(all).filter(([key]) => !removed.has(key)));

  function showPointers() {
    chips.replaceChildren();
    for (const [key, value] of Object.entries(visible(pointers))) {
      const drop = action("close", () => { removed.add(key); showPointers(); }, icon("close"));
      drop.setAttribute("aria-label", "Remove " + key);
      const chip = div("chat-chip", span("", key + " · " + value), drop);
      chip.title = key + " · " + value;
      chips.append(chip);
    }
  }

  async function preview() {
    const ticket = read = Symbol();
    send.disabled = true;
    note.replaceChildren();
    welcome.replaceChildren();
    chips.replaceChildren();
    const page = context(at);
    const rows = (page.checkouts || []).filter(row => covers([row.project], at));
    if (rows.length === 1) checkout = rows[0].id;
    const row = rows.find(item => item.id === checkout);
    if (rows.length > 1) {
      const picker = select([["", "Choose a worktree"], ...rows.map(item => [item.id, item.label])],
        row?.id || "", value => { checkout = value; preview(); });
      welcome.append(field("Worktree", picker));
      if (!row) return;
    }
    const selected = row ? {kind: "repo", id: row.project} : at;
    options = {...scoped(selected), mark: selected.kind === "all" ? state.data.registered : markOf(selected),
      checkout: row?.path || null};
    const resume = jobById(session?.id);
    if (resume?.live) {
      const old = session.repo && options.repo && session.repo !== options.repo;
      welcome.append(div("actions", action("secondary", () => { dialog.close(); openJob(resume.id); },
        icon("terminal"), "Continue session"), muted(old ? "Start a new session here or return to " + session.repo + "." : resume.subject)));
    }
    if (state.data.offline) { note.textContent = "Run wade ui online to start a session."; return; }
    try {
      const target = await request("ask", {action: "context", choice, ...options});
      if (ticket !== read) return;
      const here = !page.project || covers([page.project], selected);
      pointers = {...target.pointers, ...pointersOf(here ? page : {name: page.name}, row)};
      showPointers();
      send.disabled = submitting;
    } catch (error) {
      if (ticket === read) note.textContent = error.message;
    }
  }

  async function start() {
    if (send.disabled || submitting) return;
    submitting = send.disabled = true;
    note.textContent = "Starting…";
    try {
      const result = await request("ask", {action: "ask", choice, ...options,
        context: visible(pointers), question: entry.value});
      if (!result.job) {
        note.replaceChildren(muted(result.message), el("code", "", result.command),
          copyButton(result.command, "Copy command"));
        return;
      }
      session = {id: result.job, repo: options.repo, omitted: new Set(removed)};
      entry.value = "";
      dialog.close();
      openJob(result.job);
    } catch (error) { note.textContent = error.message; }
    finally { submitting = send.disabled = false; }
  }

  async function open() {
    if (!state.data || dialog.open) return;
    dialog.showModal();
    send.disabled = true;
    note.textContent = "Reading assistants…";
    try {
      info = await request("ask", {action: "read"});
      if (!dialog.open) return;
      const active = context();
      if (!at || !entry.value.trim()) {
        const here = info.repo || active.project;
        at = here ? {kind: "repo", id: here} : scope();
        checkout = null;
      }
      if (!choice || !info.chat_tools.includes(choice.tool)) {
        choose(info.chat_tools.includes(info.settings.default?.tool) ? info.settings.default.tool : info.chat_tools[0]);
      }
      if (!choice) {
        note.textContent = "Install Claude Code or Codex to open a terminal.";
        return;
      }
      toolbar();
      await preview();
      entry.focus();
    } catch (error) { note.textContent = error.message; }
  }

  const openWith = text => {
    if (!entry.value.trim()) entry.value = text;
    open();
  };
  openWith.page = () => {
    if (!session || !jobById(session.id)?.live) return;
    const page = context();
    const row = page.checkouts?.length === 1 ? page.checkouts[0] : null;
    const pointers = pointersOf(page, row);
    for (const key of session.omitted) delete pointers[key];
    request("ask", {action: "page", job: session.id, context: pointers}).catch(() => {});
  };
  $("#chat-close").onclick = () => dialog.close();
  $("#chat-close").replaceChildren(icon("close"));
  $("#chat-new").onclick = () => { removed.clear(); entry.value = ""; checkout = null; preview(); };
  $(".chat-foot").textContent = "The terminal uses your assistant’s normal tools and permissions. Start without a question to wait for input.";
  send.onclick = start;
  entry.onkeydown = event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); start(); }
  };
  for (const button of document.querySelectorAll("[data-chat]")) {
    button.disabled = true;
    button.prepend(icon("wade"));
    button.setAttribute("aria-haspopup", "dialog");
    button.title = "Ask WADE (⌘ / Ctrl + K)";
    button.onclick = open;
  }
  document.addEventListener("keydown", event => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      if (dialog.open) dialog.close(); else open();
    }
  });
  addEventListener("beforeunload", event => { if (entry.value.trim() || submitting) event.preventDefault(); });
  return openWith;
}
