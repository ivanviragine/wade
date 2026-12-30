// The transcript lives in this tab. Closing the drawer or moving to another page keeps the draft.
import {effortsOf, modelEffort, toolIcon, toolNames, tools} from "./ai.js";
import {request} from "./api.js";
import {taskCard} from "./chat-task.js";
import {$, action, div, el, field, icon, muted, select, span} from "./dom.js";
import {askWade} from "./ask.js";
import {prose} from "./rich.js";
import {viewSelect} from "./scope.js";
import {cardFor, covers, go, markOf, only, refreshScope, repositories, scope, scoped, state, viewKey, viewMark, viewName} from "./state.js";
import {taskPath} from "./tasks.js";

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
  const log = $("#chat-log");
  const scroll = $("#chat-scroll");
  const welcome = $("#chat-welcome");
  const send = $("#chat-send");
  const note = $("#chat-status");
  const setup = $("#chat-tools");
  const indicator = $("#chat-tool-icon");
  const fresh = $("#chat-new");
  const add = $("#chat-task");
  const fromChanges = action("chat-starter", () => hint(
    "Create a task for the work already done in this worktree. Summarize the changes and any evidence of testing."
  ), icon("branch"), span("", "Draft task from changes"), icon("arrow"));
  fromChanges.hidden = true;
  const history = [];
  let page, choice, at, under, among, pending, settings, fixed, loading, available = [];
  let ready = false;
  const task = taskCard(controls, created);

  function controls() {
    const locked = Boolean(pending || task.busy || loading);
    $("#chat-compose").hidden = task.busy;
    fresh.disabled = locked;
    entry.disabled = Boolean(!ready || !choice || task.busy || state.data?.offline);
    send.disabled = !pending && (entry.disabled || !entry.value.trim());
    send.replaceChildren(...(pending ? [icon("close"), "Stop"] : ["Send", icon("arrow")]));
    add.disabled = locked;
    add.hidden = Boolean(task.value);
    welcome.hidden = Boolean(task.value || log.childElementCount || entry.disabled);
    for (const field of setup.querySelectorAll("input, select, button")) field.disabled = locked;
    task.lock(Boolean(pending));
  }

  function hint(text) {
    entry.value = text;
    controls();
    entry.focus();
  }

  function visit(path) {
    dialog.close();
    if ($("#job").open) $("#job-close").click();
    if ($("#terminal").open) $("#detach").click();
    go(path);
  }

  // An answer is an assistant's opinion, so name the tool. WADE signs its own results alone.
  function message(text, {user = false, tool = null} = {}) {
    const via = tool && span("", " · via " + (tools[tool] || tool));
    const node = div(user ? "chat-user" : "chat-reply",
      user ? span("sr", "You") : span("by", tool && toolIcon(tool), "WADE", via),
      user ? el("p", "prose", text) : prose(text));
    log.append(node);
    return node;
  }

  function created(job) {
    const result = message(job.message);
    if (job.state === "done") {
      history.push({question: "", answer: job.message});
    }
    const mark = job.marks?.[job.project];
    if (mark) result.append(action("text-button", () => visit("task/" + taskPath(job.project, job.task, mark)),
      job.state === "done" ? "Open task" : "Verify task", icon("arrow")));
    scroll.scrollTop = scroll.scrollHeight;
    controls();
  }

  function currentPage() {
    const active = context(at);
    const previous = active.work?.[0] && page?.work?.[0] === active.work[0] ? page.checkout : null;
    // Never carry a title from a different repository into an existing scoped thread.
    const outside = active.project && !(covers([active.project], at)
      && repositories().some(item => item.project === active.project));
    page = outside ? {name: active.name} : {...active, project: active.project || null};
    if (page.subject) page.subject = [...page.subject].slice(0, 350).join("");
    const clear = action("close", () => {
      page = {name: "Workspace"};
      fromChanges.hidden = true;
      $("#chat-context").replaceChildren();
      entry.focus();
    }, icon("close"));
    clear.setAttribute("aria-label", "Remove page context");
    const rows = page.checkouts || [];
    const pick = id => {
      const row = rows.find(item => item.id === id);
      page.checkout = row?.id;
      page.project = row?.project || active.project;
      fromChanges.hidden = !row;
    };
    fromChanges.hidden = true;
    if (rows.length === 1) pick(rows[0].id);
    const label = rows.length === 1 ? "Read-only · " + rows[0].label
      : [page.name, page.subject, page.task, page.pr && "PR #" + page.pr].filter(Boolean).join(" · ");
    const chip = div("chat-chip", icon("link"), span("", label), clear);
    $("#chat-context").replaceChildren(chip);
    if (rows.length > 1) {
      if (previous && rows.some(row => row.id === previous)) pick(previous);
      const picker = select([["", "Choose a worktree"], ...rows.map(row => [row.id, row.label])], page.checkout || "", pick);
      picker.setAttribute("aria-label", "Read-only worktree");
      $("#chat-context").append(div("chat-chip", icon("branch"), span("", "Read-only"), picker));
    }
  }

  function choose(tool) {
    const saved = settings.default?.tool === tool && settings.default;
    choice = tool ? {tool, model: saved?.model || null, effort: saved?.effort || null} : null;
  }

  function reset() {
    if ((task.value || entry.value) && !window.confirm("Discard this draft and start a new chat?")) return;
    history.length = 0;
    log.replaceChildren();
    note.replaceChildren();
    task.set(null);
    entry.value = "";
    choice = null;
    page = null;
    loadTools();
  }

  // A new scope or assistant starts with no text from the previous conversation.
  function change(update, clearQuestion = false) {
    if ((task.value || history.length || (clearQuestion && entry.value.trim())) && !window.confirm("Start a new chat and discard the current conversation and draft?")) {
      toolbar();
      return;
    }
    task.set(null);
    history.length = 0;
    log.replaceChildren();
    note.replaceChildren();
    if (clearQuestion) entry.value = "";
    update();
    currentPage();
    toolbar();
    controls();
  }

  function aim(next) {
    at = next;
    under = viewKey();
    among = viewMark(at);
  }

  // The project has other repositories now. What was said about the earlier ones only goes along if someone agrees.
  function changed() {
    if (!state.data) {
      note.replaceChildren(muted("Refresh first, so that this chat stays in " + viewName(at) + "."));
      return true;
    }
    // Without the mark of its repositories, WADE could read others.
    const renewed = refreshScope(at);
    if (at.kind === "repo" ? !markOf(renewed) : at.kind !== "all" && !scoped(renewed).group.includes(".")) {
      note.replaceChildren(muted(state.data && (at.kind === "repo" || !state.data.projects?.problem)
        ? viewName(at) + (at.kind === "repo" ? " is no longer registered." : " no longer exists.") + " Choose something else for this chat."
        : "WADE could not read your repositories. Refresh first, so that this chat stays in " + viewName(at) + "."));
      return true;
    }
    const now = viewMark(at);
    if (now === among) return false;
    if (!history.length && !task.value && !entry.value.trim()) {
      aim(renewed);
      currentPage();
      return false;
    }
    note.replaceChildren(muted(viewName(at) + (at.kind === "repo" ? " is another repository now. This chat is about the earlier one."
      : " has other repositories now. This chat is about the earlier ones.")),
      action("text-button", () => change(() => aim(renewed), true), "Start a new chat"),
      action("text-button", () => {
        aim(renewed);
        currentPage(); // The page behind this chat can be about a repository that has left.
        note.replaceChildren();
        entry.focus();
      }, "Continue this one"));
    return true;
  }

  function toolbar() {
    const options = [];
    indicator.hidden = !choice;
    if (choice) {
      const name = tools[choice.tool] || choice.tool;
      indicator.title = name;
      indicator.setAttribute("aria-label", name);
      indicator.replaceChildren(toolIcon(choice.tool));
      const names = toolNames(settings.tools);
      const assistant = select(available.map(id => [id, names[id]]), choice.tool, value => change(() => choose(value)));
      assistant.setAttribute("aria-label", "Chat assistant");
      const about = fixed ? select([[fixed, fixed]], fixed, () => {}) : viewSelect(at, next => change(() => aim(next), true));
      about.setAttribute("aria-label", "Chat scope");
      const caps = settings.tools[choice.tool];
      // An update of the tool can drop what was saved for it.
      if (!caps.supports_model) choice.model = null;
      if (!effortsOf(caps, choice.model).includes(choice.effort)) choice.effort = null;
      const [model, effort] = modelEffort(caps, choice, update => Object.assign(choice, update),
        {model: "Chat model", effort: "Chat effort"});
      const toggle = el("summary", "", icon("settings"));
      toggle.setAttribute("aria-label", "Chat model and effort");
      toggle.title = "Chat model and effort";
      const details = el("details", "chat-options", toggle, div("plan-form",
        caps.supports_model && field("Chat model", model), caps.efforts.length > 0 && field("Chat effort", effort),
        muted("Applies to this chat. Save defaults in Settings.")));
      options.push(assistant, about, details);
    }
    if (!$("#job").open && !$("#terminal").open && state.page !== "ask") {
      const terminal = action("text-button", () => {
        if (entry.value.trim() && changed()) return;
        dialog.close();
        askWade({view: at, mark: among, choice, question: entry.value});
      }, icon("terminal"), "Terminal");
      terminal.title = "Open the assistant in its own terminal";
      options.push(terminal);
    }
    setup.replaceChildren(...options);
  }

  async function loadTools() {
    const ticket = loading = Symbol();
    ready = false;
    indicator.hidden = true;
    setup.replaceChildren(muted("Reading your assistants…"));
    controls();
    try {
      const info = await request("ask", {action: "read"});
      if (ticket !== loading || !state.data) return;
      settings = info.settings;
      task.version = info.version;
      available = info.chat_tools;
      fixed = info.repo;
      const active = context();
      const here = repositories().find(item => item.project === active.project)?.project;
      if (!at || !history.length && !task.value && !entry.value && !pending) {
        // A page about other work asks about its own repository.
        aim(fixed ? {kind: "repo", id: fixed} : here && (!covers([here]) || scope().kind === "all")
          ? {kind: "repo", id: here} : scope());
      }
      if (!choice) choose(available.includes(settings.default?.tool) ? settings.default.tool : available[0]);
      if (choice && !available.includes(choice.tool)) {
        note.textContent = "Your previous assistant is unavailable. Start a new chat to switch.";
        setup.replaceChildren();
        return;
      }
      currentPage();
      toolbar();
      ready = true;
      $(".chat-foot").textContent = state.data.offline ? "Run wade ui online to chat."
        : !choice ? "Install Claude Code or Codex to chat here. You can still draft a task."
        : "Sends this conversation, scoped work, attached file excerpts and your AI account limits to your assistant. WADE creates tasks after you review and confirm.";
      if (!pending) note.textContent = "";
    } catch {
      if (ticket !== loading) return;
      setup.replaceChildren();
      note.textContent = "Could not load your assistants. Reopen the panel to try again.";
      return;
    } finally {
      if (ticket === loading) {
        loading = null;
        controls();
      }
    }
    if (dialog.open && !task.value) entry.focus();
  }

  async function submit() {
    if (pending) {
      const id = pending;
      try { await request("chat", {action: "stop", id}); }
      catch { if (pending === id) note.textContent = "Could not stop the reply."; }
      return;
    }
    const question = entry.value.trim();
    if (!question || !choice || entry.disabled || changed()) return;
    pending = crypto.randomUUID().replaceAll("-", "");
    const marks = state.data?.marks || {};
    const context = page.name === "Work"
      ? {name: page.name, project: page.project, work: page.work, checkout: page.checkout} : page;
    const mark = at.kind === "all" ? state.data.registered : markOf(at);
    const input = {id: pending, action: "send", choice, ...scoped(at), mark, question, page: context, history: history.slice(-8),
      draft: task.value};
    setup.querySelector("details")?.removeAttribute("open");
    entry.value = "";
    const sent = message(question, {user: true});
    function restore() {
      if (!entry.value) {
        sent.remove();
        entry.value = question;
      } else {
        sent.append(action("text-button", () => hint(question), "Restore question"));
      }
    }
    note.className = "thinking";
    note.textContent = "Checking your work…";
    controls();
    scroll.scrollTop = scroll.scrollHeight;
    try {
      const reply = await request("chat", input);
      if (reply.busy) {
        restore();
        const stop = action("text-button", async () => {
          stop.disabled = true;
          try {
            await request("chat", {action: "stop", id: reply.busy});
            note.textContent = "Stop requested. Send your question when ready.";
          } catch {
            note.textContent = "Could not stop the other reply. Check WADE and try again.";
          }
        }, "Stop that reply");
        note.replaceChildren(muted("WADE is still answering another message."), stop);
        return;
      }
      history.push({question, answer: reply.answer});
      const result = message(reply.answer, {tool: input.choice.tool});
      for (const ref of reply.references) {
        if (state.data && cardFor(ref.work)) result.append(action("chat-ref", () => visit("work/" + ref.work),
          icon("today"), span("", ref.project + " · " + ref.subject), icon("right")));
      }
      if (reply.draft) task.set(reply.draft, false, marks[reply.draft.project] || null);
      note.textContent = "";
      if (reply.draft) $("#chat-draft").scrollIntoView({block: "end"});
      else result.scrollIntoView({block: "start"});
    } catch (error) {
      restore();
      note.textContent = error.cause === "workflow" ? error.message : "No answer received. Check WADE and try again.";
    } finally {
      pending = null;
      note.className = "";
      controls();
      if (dialog.open) entry.focus();
    }
  }

  function open() {
    if (!state.data || dialog.open) return;
    dialog.showModal();
    if (ready && (history.length || task.value || entry.value || pending)) {
      task.refresh();
      currentPage();
      toolbar();
      controls();
      // Its answers so far come from another choice. Only the developer can drop them.
      if (!fixed && !pending && under !== viewKey()) {
        note.replaceChildren(muted("This chat is about " + viewName(at) + ". WADE now shows " + viewName() + "."),
          action("text-button", () => change(() => aim(scope()), true), "Ask about " + viewName()));
      } else if (!pending) changed();
    } else loadTools();
  }

  const logo = el("img");
  logo.src = "/wade.png";
  logo.alt = "";
  welcome.append(logo, el("h3", "", "Got some dirty work?"),
    muted("Ask about your work, find an AI tool with room left or capture a task while it’s fresh."),
    fromChanges,
    ...[["today", "What should I pick up next?"], ["pr", "What’s waiting for my review?"],
      ["usage", "Which AI tool should I use next?"], ["task", "Draft a bug report", "Draft a bug report. I noticed "]]
      .map(([name, text, prompt]) => action("chat-starter", () => hint(prompt || text),
        icon(name), span("", text), icon("arrow"))));
  $("#chat-title").prepend(icon("wade"));
  $("#chat-close").append(icon("close"));
  $("#chat-close").onclick = () => dialog.close();
  add.prepend(icon("task"));
  add.onclick = () => {
    task.set({project: page?.project || only(at) || null, title: "", body: "", labels: []}, true);
    scroll.scrollTop = scroll.scrollHeight;
    $("#chat-draft input").focus();
  };
  fresh.onclick = reset;
  send.onclick = submit;
  entry.oninput = controls;
  entry.onkeydown = event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (!pending) submit();
    }
  };
  for (const button of document.querySelectorAll("[data-chat]")) {
    button.disabled = true; // A job can be visible before the page has loaded its projects.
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
  addEventListener("beforeunload", e => {
    if (entry.value.trim() || pending || task.value && !task.busy) e.preventDefault();
  });
  // Closing the drawer preserves a reply. Leaving the tab loses its only reader.
  addEventListener("pagehide", () => {
    if (pending) request("chat", {action: "stop", id: pending}, {keepalive: true}).catch(() => {});
  });
  controls();
  // An alert offers its own question. Text that someone already typed stays.
  return text => {
    if (!entry.value.trim()) entry.value = text;
    open();
    controls();
  };
}
