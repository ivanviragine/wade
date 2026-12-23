import {el} from "./dom.js";

// Show one local Crossby terminal. The address is private and never leaves this tab's memory.
export function embed(address, title, closed) {
  const url = new URL(address);
  if (url.protocol !== "http:" || url.hostname !== "127.0.0.1" || url.origin === location.origin) return null;
  const frame = el("iframe");
  frame.title = title;
  frame.referrerPolicy = "no-referrer";
  frame.setAttribute("sandbox", "allow-scripts allow-same-origin");
  frame.src = url.href;
  const listener = event => {
    if (!frame.isConnected) return window.removeEventListener("message", listener);
    if (event.source === frame.contentWindow && event.origin === url.origin &&
        event.data === "crossby-terminal-closed") {
      window.removeEventListener("message", listener);
      closed();
    }
  };
  window.addEventListener("message", listener);
  return frame;
}
