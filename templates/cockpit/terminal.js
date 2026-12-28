import {div, el, icon, span} from "./dom.js";

const attached = new Map();

// Show one local Crossby terminal. The address is private and never leaves this tab's memory.
export function embed(address, title, closed) {
  const url = new URL(address);
  if (url.protocol !== "http:" || url.hostname !== "127.0.0.1" || url.origin === location.origin) return null;
  const frame = el("iframe");
  frame.title = title;
  frame.referrerPolicy = "no-referrer";
  frame.setAttribute("sandbox", "allow-scripts allow-same-origin");
  frame.src = url.href;
  // A panel drops its frame when it closes. Let go of those before watching another.
  for (const [old, detach] of attached) if (!old.isConnected) detach();
  const listener = event => {
    if (event.source === frame.contentWindow && event.origin === url.origin &&
        event.data === "crossby-terminal-closed") {
      detach();
      closed();
    }
  };
  const detach = () => {
    window.removeEventListener("message", listener);
    attached.delete(frame);
  };
  attached.set(frame, detach);
  window.addEventListener("message", listener);
  const hint = div("terminal-input", icon("terminal"), el("strong", "", "Live terminal"),
    span("terminal-prompt", "Click inside to answer tool prompts."),
    span("terminal-focus", "Keyboard focused here"));
  return div("terminal-pane", hint, frame);
}
