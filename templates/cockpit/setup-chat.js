// One fresh conversation in the normal resizable Ask WADE sheet. Keep its draft and transcript
// separate from everyday chat. Only the editor reads credentials or requests a settings job.
import {tools} from "./ai.js";
import {toolIcon} from "./icons.js";
import {request} from "./api.js";
import {$, action, copyButton, div, el, icon, muted, span, tag} from "./dom.js";
import {follow} from "./jobs.js";
import {createSettings} from "./settings.js";
import {go} from "./state.js";

const steps = {tracker:"Tracker",statuses:"Statuses",project:"Checks & reviews",models:"AI",recipes:"Recipes",review:"Review"};
const sources = {github:"GitHub Issues",clickup:"ClickUp",markdown:"Markdown"};

export async function setupChat(target, choice) {
  const dialog = $("#chat");
  if (dialog.open) return;
  const by = tools[choice.tool] || choice.tool;
  const history = [];
  let draft, pending, closed = false, edited = false, saved = false;
  const heading = div("setup-head",tag("Setup"),el("strong","",target.name),
    span("muted",toolIcon(choice.tool),[by,choice.model].filter(Boolean).join(" · ")));
  const log = div("setup-messages");
  log.setAttribute("role","log");
  const nav = div("setup-steps");
  nav.setAttribute("role","navigation");
  nav.setAttribute("aria-label","Setup steps");
  const card = div("setup-card settings");
  const next = div("setup-next");
  const scroll = div("setup-scroll",log,nav,card,next);
  const entry = el("textarea");
  entry.setAttribute("aria-label","Message WADE about setup");
  entry.placeholder = "Ask about setup or describe how you work…";
  entry.maxLength = 4000;
  entry.rows = 2;
  const status = div("");
  status.setAttribute("role","status");
  const send = action("primary",() => pending ? stop() : submit(),"Send");
  const compose = div("setup-compose",div("composer",entry,div("between",status,send)),
    el("p","chat-foot","Keep tokens in the private fields. Only a separate confirmation can save a file."));
  function controls() {
    send.textContent = pending ? "Stop" : "Send";
    send.disabled = !pending && (!draft || saved || !entry.value.trim());
  }
  entry.oninput = controls;
  entry.onkeydown = event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (!pending && !send.disabled) submit();
    }
  };
  function stop() {
    if (!pending) return;
    request("chat",{action:"stop",id:pending},{keepalive:true}).catch(() => {});
    pending = null;
    status.textContent = "Stopped. You can keep editing.";
    controls();
  }
  function beforeUnload(e) { if (edited && !saved) e.preventDefault(); }
  const close = $("#chat-close");
  const previous = close.onclick;
  close.onclick = () => {
    if (saved || !edited || window.confirm("Discard this setup draft and close chat?")) dialog.close();
  };
  function cancel(event) {event.preventDefault(); close.click();}
  function shortcut(event) {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
      event.preventDefault(); event.stopImmediatePropagation(); close.click();
    }
  }
  dialog.addEventListener("cancel",cancel);
  document.addEventListener("keydown",shortcut,true);
  window.addEventListener("beforeunload",beforeUnload);
  window.addEventListener("pagehide",stop);
  dialog.addEventListener("close",() => {
    closed = true;
    stop();
    draft?.dispose();
    dialog.removeEventListener("cancel",cancel);
    document.removeEventListener("keydown",shortcut,true);
    window.removeEventListener("beforeunload",beforeUnload);
    window.removeEventListener("pagehide",stop);
    close.onclick = previous;
    heading.remove(); scroll.remove(); compose.remove();
    dialog.classList.remove("setting-up");
  },{once:true});
  dialog.classList.add("setting-up");
  dialog.append(heading,scroll,compose);
  dialog.showModal();
  controls();
  status.textContent = "Reading local settings…";

  const guide = {
    current:"tracker",
    step(key, mapped) {
      this.current = key;
      next.replaceChildren();
      if (key !== "review") {
        const nextKey = {tracker:mapped ? "statuses" : "project",statuses:"project",project:"review",models:"review",recipes:"review"}[key];
        const explain = action("text-button",() => {
          if (pending || entry.value.trim()) return entry.focus();
          entry.value = "What should I choose for " + steps[key].toLowerCase() + ", and why?";
          submit();
        },icon("wade"),"Explain this step");
        next.append(explain,action("primary",() => show(nextKey),
          nextKey === "review" ? "Review draft" : "Next · " + steps[nextKey],icon("arrow")));
      }
      for (const button of nav.children) {
        if (button.value === key) button.setAttribute("aria-current","step");
        else button.removeAttribute("aria-current");
      }
    },
    saved(message, layers, alias, ask) {
      if (closed) return;
      saved = true;
      stop();
      next.remove(); nav.remove(); compose.remove();
      log.querySelectorAll("button").forEach(button => button.remove());
      const result = div("");
      const remember = action("secondary",async () => {
        remember.disabled = true;
        try {
          const response = await ask("save_defaults",{scope:"global",revision:layers.revision,
            values:{...layers.everywhere,assistant:choice}});
          if (response.command) return result.replaceChildren(el("code","command",response.command),copyButton(response.command,"Copy command"));
          const job = await follow(response.job);
          result.textContent = job.message;
          if (job.state === "done") remember.remove();
        } catch (e) {result.textContent = e.message;}
        finally {remember.disabled = false;}
      },"Review global default");
      const current = layers.everywhere.assistant;
      const same = current?.tool === choice.tool && (current.model || null) === choice.model && (current.effort || null) === choice.effort;
      card.replaceChildren(div("panel panel-body form-stack",el("h3","","Repository saved"),muted(message),
        !alias && muted("Open Activity & skill in Settings to add this repository to Today. You choose whether to enable hooks."),
        !same && muted("Use " + [by, choice.model, choice.effort].filter(Boolean).join(" · ") +
          " where a project has no preferred tool? Review ~/.wade/config.yml separately."),
        div("actions",!same && remember,action("primary",() => {dialog.close(); go("settings");},"Open Settings")),result));
      card.scrollIntoView({block:"start"});
    },
  };
  function show(key, suggestion) {
    if (saved || !draft || draft.body.querySelector(".settings-content")?.inert) return;
    draft.show(key,suggestion);
    nav.scrollIntoView({block:"start"});
  }
  for (const [key,title] of Object.entries(steps)) {
    const button = action("text-button",() => show(key),title);
    button.value = key;
    nav.append(button);
  }
  function suggest(reply) {
    if (reply.tracker) return action("secondary",() => show("tracker",{tracker:reply.tracker}),
      "Use " + sources[reply.tracker] + " in draft");
    if (reply.recipe && reply.complexity) return action("secondary",() => show("recipes",reply),
      "Use " + reply.recipe + " for " + reply.complexity.replaceAll("_"," ") + " tasks");
    if (reply.step) return action("secondary",() => show(reply.step),"Open " + steps[reply.step]);
  }
  async function submit(first=false) {
    const question = first ? "Walk me through setting up this repository." : entry.value.trim();
    if (!question || saved || pending || !draft) return;
    if (/\b(?:pk_|gh[pousr]_|github_pat_|sk-)[a-z0-9_-]{5,}|(?:token|api_key)\s*=\s*\S+/i.test(question)) {
      entry.value = "";
      status.textContent = "Use the private ClickUp field or gh auth login.";
      controls();
      return;
    }
    const id = crypto.randomUUID().replaceAll("-","");
    pending = id;
    entry.value = "";
    controls();
    log.querySelectorAll("button").forEach(button => button.remove());
    if (!first) log.append(div("chat-user prose",question));
    status.textContent = by + " is thinking…";
    const reply = div("chat-reply",span("by",toolIcon(choice.tool),"WADE ",span("","· " + by)));
    log.append(reply);
    reply.scrollIntoView({block:"nearest"});
    try {
      const {name, ...identity} = target;
      const answer = await request("chat",{action:"setup",id,choice,...identity,...draft.summary(),question,history});
      if (id !== pending) return;
      if (answer.busy) throw new Error("Another answer is in progress. Try again shortly.");
      history.push({question,answer:answer.answer});
      if (history.length > 8) history.shift();
      reply.append(div("prose",answer.answer));
      const button = suggest(answer);
      if (button) reply.append(button);
      status.textContent = "Editing a draft";
    } catch (e) {
      if (id !== pending) return;
      reply.append(muted(e.message),muted("Continue with the controls below or try again."));
      status.textContent = "Draft available";
    } finally {
      if (id !== pending) reply.remove();
      else {
        pending = null;
        controls();
        if (document.activeElement === entry || first && !edited) reply.scrollIntoView({block:"start"});
      }
    }
  }
  try {
    const editor = createSettings({el,div,span,tag,muted,action,icon,copyButton,request,follow,guide,
      edited(value) {edited = value;}});
    draft = await editor.start(target);
    if (closed) return draft.dispose();
    card.append(draft.body);
    entry.focus();
    await submit(true);
  } catch (e) {
    next.remove(); nav.remove(); compose.remove();
    card.replaceChildren(muted(e.message),action("secondary",() => {dialog.close(); go("settings");},"Open Settings"));
  }
}
