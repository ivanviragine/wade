// Ask opens a regular terminal. WADE keeps page pointers, never a second transcript.
import {effortsOf, modelEffort, toolNames, tools} from "./ai.js";
import {toolIcon} from "./icons.js";
import {request} from "./api.js";
import {$, action, copyButton, div, el, field, icon, muted, select, span} from "./dom.js";
import {currentJob, jobById, openJob} from "./jobs.js";
import {viewSelect} from "./scope.js";
import {covers, markOf, scope, scoped, state, viewMark} from "./state.js";

function resizeChat(dialog) {
  const edge = $("#chat-resize");
  const minimum = Number(edge.getAttribute("aria-valuemin"));
  const width = () => dialog.offsetWidth;
  const resize = next => {
    const px = Math.max(minimum, Math.min(next, window.innerWidth));
    document.body.style.setProperty("--chat-width", px + "px");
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
  const excerpt = $("#chat-excerpt");
  const send = $("#chat-send");
  const note = $("#chat-status");
  const setup = $("#chat-tools");
  const indicator = $("#chat-tool-icon");
  const welcome = $("#chat-welcome");
  const chips = $("#chat-context");
  const removed = new Set();
  let info, choice, at, checkout, options, pointers, session, read, draftMark, draftPage, submitting = false;
  let navigating = Promise.resolve();
  let draftLocation, lastLocation, explicitScope = false;
  const locationKey = () => JSON.stringify([location.hash, viewMark()]);
  const ready = () => dialog.open && !dialog.classList.contains("setting-up") && info && choice;
  function followPage() {
    const here = info.repo || context().project;
    const selected = scope();
    if (!explicitScope) at = here && (info.repo || selected.kind === "all" || !covers([here], selected))
      ? {kind:"repo", id:here} : selected;
    draftMark = draftPage = checkout = null;
  }

  function useCurrentPage() {
    explicitScope = false;
    followPage();
    toolbar();
    preview();
  }

  function attached() {
    const current = currentJob();
    try {
      const id = current?.id || sessionStorage.getItem("ask-session");
      const saved = id && sessionStorage.getItem("ask-" + id);
      if (saved && current?.live !== false) session = JSON.parse(saved);
    } catch { /* Session storage is optional. */ }
    return current && session?.id !== current.id ? null : jobById(session?.id);
  }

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
      : viewSelect(at, next => { explicitScope = true; at = next; draftMark = draftPage = null; checkout = null; preview(); });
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
      Tracker: page.project_tracker ? "Project" : undefined, Worktree: row?.path, Task: page.task, PR: row ? row.pr : page.pr, Stage: row?.stage, Pending: row?.pending};
    return Object.fromEntries(Object.entries(values).filter(([, v]) => v != null && v !== "")
      .map(([k, v]) => [k, String(v)]));
  }
  const visible = all => Object.fromEntries(Object.entries(all).filter(([key]) => !removed.has(key)));

  function showPointers() {
    chips.replaceChildren();
    for (const [key, value] of Object.entries(visible(pointers))) {
      const drop = action("close", () => { removed.add(key); showPointers(); }, icon("close"));
      drop.setAttribute("aria-label", "Remove " + key);
      const path = key === "Folder" || key === "Worktree";
      const shown = path && value.length > 48 ? "…" + value.slice(-45) : value;
      const chip = div("chat-chip", span("", key + " · " + shown), drop);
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
    lastLocation = locationKey();
    if (entry.value.trim() && draftMark && draftMark !== viewMark(at)) {
      welcome.append(muted("The selected repositories changed."),
        action("secondary", useCurrentPage, "Use the current selection"));
      return;
    }
    draftMark = viewMark(at);
    if (!entry.value.trim() || !draftPage) {
      draftPage = context(at);
      draftLocation = lastLocation;
    }
    const page = draftPage;
    if (draftLocation !== lastLocation) {
      const source = [page.name, page.project, page.pr && "PR #" + page.pr, page.task && "Task " + page.task];
      welcome.append(div("actions", muted("Draft for " + source.filter(Boolean).join(" · ")),
        action("secondary", useCurrentPage, "Use current page")));
    }
    const rows = (page.checkouts || []).filter(row => covers([row.project], at));
    if (rows.length === 1) checkout = rows[0].id;
    const row = rows.find(item => item.id === checkout);
    if (rows.length > 1) {
      const picker = select([["", "Choose a worktree"], ...rows.map(item => [item.id, item.label])],
        row?.id || "", value => { checkout = value; preview(); });
      welcome.append(field("Worktree", picker));
      if (!row) return;
    }
    const selected = row && at.kind === "all" ? {kind: "repo", id: row.project} : at;
    options = {...scoped(selected), mark: selected.kind === "all" ? state.data.registered : markOf(selected),
      checkout: row?.path || null};
    const resume = attached();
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
      if (pointers.Folder === pointers.Worktree) delete pointers.Worktree;
      showPointers();
      send.disabled = submitting;
    } catch (error) {
      if (ticket === read) note.textContent = error.message;
    }
  }

  async function start() {
    if (send.disabled || submitting) return;
    submitting = send.disabled = true;
    const pending = read;
    const sent = entry.value;
    const target = options;
    const omitted = [...removed];
    note.textContent = "Starting…";
    try {
      const result = await request("ask", {action: "ask", choice, ...options,
        context: visible(pointers), question: entry.value});
      if (!result.job) {
        note.replaceChildren(muted(result.message), el("code", "", result.command),
          copyButton(result.command, "Copy command"));
        return;
      }
      const started = {id: result.job, repo: target.repo, omitted};
      try {
        sessionStorage.setItem("ask-" + started.id, JSON.stringify(started));
      } catch { /* Session storage is optional. */ }
      if (entry.value !== sent || pending !== read) {
        note.textContent = "Terminal started. Find it under Running.";
        return;
      }
      session = started;
      setQuestion("");
      dialog.close();
      openJob(result.job, true);
    } catch (error) { note.textContent = error.message; }
    finally {
      submitting = false;
      if (pending === read) send.disabled = false;
      else if (dialog.open) preview();
    }
  }

  async function open() {
    if (!state.data || dialog.open) return;
    if (matchMedia("(min-width: 1100px)").matches && !document.querySelector("dialog:modal")) dialog.show();
    else dialog.showModal();
    send.disabled = true;
    info = null;
    note.textContent = "Reading assistants…";
    try {
      info = await request("ask", {action: "read"});
      if (!dialog.open) return;
      if (!at || !entry.value.trim()) {
        explicitScope = false;
        followPage();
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

  function setQuestion(text, notice = "") {
    entry.value = text;
    excerpt.textContent = notice;
    if (notice) {
      // Set the caret before focus, including when the drawer is already open.
      entry.setSelectionRange(0, 0);
      entry.scrollTop = 0;
    }
  }

  const openWith = text => {
    if (!entry.value.trim()) { at = draftPage = draftMark = null; setQuestion(text); }
    open();
  };
  openWith.comment = async (text, project, notice) => {
    if (submitting) return;
    if (entry.value.trim() && !window.confirm("Replace your unsent question with this comment? Cancel to keep your draft.")) {
      await open();
      entry.focus();
      return;
    }
    explicitScope = false;
    draftLocation = locationKey();
    at = {kind:"repo", id:project};
    draftMark = viewMark(at);
    draftPage = context(at);
    checkout = null;
    setQuestion(text, notice);
    if (ready()) { toolbar(); await preview(); entry.focus(); }
    else await open();
  };
  openWith.page = () => {
    if (ready() && (lastLocation !== locationKey() || draftMark !== viewMark(at))) {
      if (!entry.value.trim()) { followPage(); toolbar(); }
      preview();
    }
    if (!attached()?.live) return;
    const page = context();
    const row = page.checkouts?.length === 1 ? page.checkouts[0] : null;
    const pointers = pointersOf(page, row);
    for (const key of session.omitted) delete pointers[key];
    const job = session.id;
    navigating = navigating.then(() => request("ask", {action: "page", job, context: pointers})).catch(() => {});
  };
  $("#chat-close").onclick = () => dialog.close();
  $("#chat-close").replaceChildren(icon("close"));
  $("#chat-new").onclick = () => {
    if (!ready() || submitting || (entry.value.trim() && !window.confirm("Discard your unsent question and start a new chat?"))) return;
    removed.clear();
    setQuestion("");
    useCurrentPage();
  };
  entry.oninput = () => {
    excerpt.textContent = "";
    if (ready() && !entry.value.trim() && draftLocation !== locationKey()) useCurrentPage();
  };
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
    if (event.key === "Escape" && dialog.open && !document.querySelector("dialog:modal")) dialog.close();
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      if (dialog.open) dialog.close(); else open();
    }
  });
  addEventListener("beforeunload", event => { if (entry.value.trim() || submitting) event.preventDefault(); });
  return openWith;
}
