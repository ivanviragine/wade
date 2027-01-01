// Warnings about AI account limits. They stay above every page until dismissed or reset.
import {request} from "./api.js";
import {$, action, div, el, icon, span} from "./dom.js";
import {toolIcon} from "./icons.js";

const banner = $("#alerts");
const dismissed = new Set(); // Each holds one warning. A later one about the same limit shows again.
const id = alert => alert.key + " " + alert.at;
let drawn = "[]";

// Alerts arrive with every poll. Keep the buttons in place while nothing changes.
export function showAlerts(alerts, ask) {
  const open = alerts.filter(alert => !dismissed.has(id(alert)));
  const content = JSON.stringify(open);
  if (content === drawn) return;
  drawn = content;
  banner.hidden = !open.length;
  banner.replaceChildren(...open.map(alert => {
    const {key, tool, title, body} = alert;
    const close = action("close", async () => {
      dismissed.add(id(alert));
      showAlerts(alerts, ask);
      // The page forgets on reload. WADE keeps it quiet until the limit resets.
      try { await request("alerts", {action: "dismiss", key}); } catch { /* It can return after a reload. */ }
    }, icon("close"));
    close.setAttribute("aria-label", "Dismiss until it resets · " + title);
    return div("alert", span("badge", toolIcon(tool)), div("", el("strong", "", title), el("p", "", body)),
      action("secondary", () => ask(title + ". Which AI tool should I use for my next tasks?"), "Ask WADE"), close);
  }));
}
