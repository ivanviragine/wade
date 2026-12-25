// The transcript lives in this tab. Closing the drawer or moving to another page keeps the draft.
import {effortsOf, modelEffort, toolNames, tools} from "./ai.js";
import {request} from "./api.js";
import {taskCard} from "./chat-task.js";
import {$, action, div, el, field, icon, muted, select, span} from "./dom.js";
import {askWade} from "./ask.js";
import {prose} from "./rich.js";
import {cardFor, go, projects, state} from "./state.js";
import {taskPath} from "./tasks.js";

export function initChat(context) {
  const dialog = $("#chat");
  const entry = $("#chat-question");
  const log = $("#chat-log");
  const scroll = $("#chat-scroll");
  const welcome = $("#chat-welcome");
  const send = $("#chat-send");
  const note = $("#chat-status");
  const setup = $("#chat-tools");
  const fresh = $("#chat-new");
  const add = $("#chat-task");
  const history = [];
  let page, choice, repo, pending, settings, fixed, loading, available = [];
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
      user ? span("sr", "You") : span("by", "WADE", via), user ? el("p", "prose", text) : prose(text));
    log.append(node);
    return node;
  }

  function created(job) {
    const result = message(job.message);
    if (job.state === "done") {
      history.push({question: "", answer: job.message});
    }
    result.append(action("text-button", () => visit("task/" + taskPath(job.project, job.task)),
      job.state === "done" ? "Open task" : "Verify task", icon("arrow")));
    scroll.scrollTop = scroll.scrollHeight;
    controls();
  }

  function currentPage() {
    const active = context();
    // Never carry a title from a different repository into an existing scoped thread.
    const outside = active.project && (repo && active.project !== repo
      || !projects().some(item => item.project === active.project));
    page = outside ? {name: active.name} : {...active, project: active.project || null};
    if (page.subject) page.subject = [...page.subject].slice(0, 350).join("");
    const clear = action("close", () => {
      page = {name: "Workspace"};
      $("#chat-context").replaceChildren();
      entry.focus();
    }, icon("close"));
    clear.setAttribute("aria-label", "Remove page context");
    const label = [page.name, page.subject, page.task, page.pr && "PR #" + page.pr].filter(Boolean).join(" · ");
    $("#chat-context").replaceChildren(div("chat-chip", icon("link"), span("", label), clear));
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
    choice = repo = null;
    loadTools();
  }

  // A new scope or assistant starts with no text from the previous conversation.
  function change(update) {
    if ((task.value || history.length) && !window.confirm("Start a new chat and discard the current conversation and draft?")) {
      toolbar();
      return;
    }
    task.set(null);
    history.length = 0;
    log.replaceChildren();
    note.replaceChildren();
    update();
    currentPage();
    toolbar();
    controls();
  }

  function toolbar() {
    const options = [];
    if (choice) {
      const names = toolNames(settings.tools);
      const assistant = select(available.map(id => [id, names[id]]), choice.tool, value => change(() => choose(value)));
      assistant.setAttribute("aria-label", "Chat assistant");
      const scope = select([...(fixed ? [] : [["", "All repositories"]]),
        ...projects().map(item => [item.project, item.project])], repo || "", value => change(() => { repo = value || null; }));
      scope.setAttribute("aria-label", "Chat scope");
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
      options.push(assistant, scope, details);
    }
    if (!$("#job").open && !$("#terminal").open && state.page !== "ask") {
      const terminal = action("text-button", () => {
        dialog.close();
        askWade({repo, choice, question: entry.value});
      }, icon("terminal"), "Terminal");
      terminal.title = "Open the assistant in its own terminal";
      options.push(terminal);
    }
    setup.replaceChildren(...options);
  }

  async function loadTools() {
    const ticket = loading = Symbol();
    ready = false;
    setup.replaceChildren(muted("Reading your assistants…"));
    controls();
    try {
      const info = await request("ask", {action: "read"});
      if (ticket !== loading || !state.data) return;
      settings = info.settings;
      task.version = info.version;
      available = info.chat_tools;
      fixed = info.repo;
      const here = context().project;
      if (repo === undefined || !history.length && !task.value && !entry.value && !pending) {
        repo = fixed || projects().find(item => item.project === here)?.project || null;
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
        : "Sends this conversation, scoped work and your AI account limits to your assistant. Only you can create a task here.";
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
    if (!question || !choice || entry.disabled) return;
    pending = crypto.randomUUID().replaceAll("-", "");
    const input = {id: pending, action: "send", choice, repo, question, page, history: history.slice(-8),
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
      if (reply.draft) task.set(reply.draft);
      note.textContent = "";
      result.scrollIntoView({block: "start"});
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
      currentPage();
      toolbar();
      controls();
    } else loadTools();
  }

  const logo = el("img");
  logo.src = "/wade.png";
  logo.alt = "";
  welcome.append(logo, el("h3", "", "Got some dirty work?"),
    muted("Ask about your work, find an AI tool with room left or capture a task while it’s fresh."),
    ...[["today", "What should I pick up next?"], ["pr", "What’s waiting for my review?"],
      ["usage", "Which AI tool should I use next?"], ["task", "Draft a bug report", "Draft a bug report. I noticed "]]
      .map(([name, text, prompt]) => action("chat-starter", () => hint(prompt || text),
        icon(name), span("", text), icon("arrow"))));
  $("#chat-title").prepend(icon("wade"));
  $("#chat-close").append(icon("close"));
  $("#chat-close").onclick = () => dialog.close();
  add.prepend(icon("task"));
  add.onclick = () => {
    task.set({project: page?.project || repo || null, title: "", body: "", labels: []}, true);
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
