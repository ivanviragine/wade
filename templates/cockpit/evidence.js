// What WADE observed and where it came from.
import {copyButton, div, el, link, muted, subhead, tag, when} from "./dom.js";
import {sources, state} from "./state.js";

export function coverage() {
  const rows = el("section","panel panel-body", subhead("sources","Evidence by repository"),
    muted("Refresh checks the sources again. Cached observations keep their original timestamps."));
  if (!sources().length) rows.append(muted("Register a checkout with wade repo add ."));
  for (const s of sources()) {
    rows.append(div("source", div("", el("strong","",s.project + " · " + s.source), muted(when(s.at)),
      ...s.gaps.map(gap => el("p", "gap", gap))),
      tag(s.state === "current" && s.gaps.length ? "incomplete" : s.state,
        s.state === "current" && !s.gaps.length ? "teal" : "amber")));
  }
  return rows;
}

export function standup() {
  const lines = state.data.standup.observed;
  const panel = el("section","panel panel-body",div("between", subhead("standup","Observed work"),
    lines.length > 0 && copyButton(lines.map(l => "• " + l.text).join("\n"), "Copy update")));
  if (!lines.length) panel.append(muted("No observed work for this day."));
  for (const line of lines) panel.append(div("entry", el("p","",line.text),
    div("refs", ...line.evidence.map(ref => link(ref,ref)))));
  return div("layout", panel, coverage());
}
