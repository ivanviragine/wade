// What WADE observed and where it came from.
import {request} from "./api.js";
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

// The last working day never changes today. Read it once with each reading of the work.
const earlier = new WeakMap();
export function pastDays() {
  const now = state.data;
  if (!earlier.has(now)) earlier.set(now, request("standup").then(({days}) => days));
  return earlier.get(now);
}

// "PR #7" says more than its address does. The address stays on the link.
function source(url) {
  const [, kind, id] = url.match(/\/(pull|commit|issues)\/(\w+)[^/]*$/) || [];
  const a = link(kind === "commit" ? "commit " + id.slice(0, 7) : kind ? (kind === "pull" ? "PR #" : "#") + id : url, url);
  a.title = url;
  return a;
}

export const dayName = day => new Date(day + "T12:00:00")
  .toLocaleDateString([], {weekday: "long", month: "long", day: "numeric"});
const bullets = lines => lines.map(line => "• " + line.text).join("\n");

// What a standup asks for: the last working day first, then today.
export const update = (days, today) => [...days.map(({day, observed}) => dayName(day) + "\n" + bullets(observed)),
  today.length && (days.length ? "Today\n" : "") + bullets(today)].filter(Boolean).join("\n\n");

export function standup() {
  const today = state.data.standup.observed;
  const panel = el("section", "panel panel-body");
  const part = (name, lines) => el("section", "section", el("h3", "", name), ...lines.map(line => div("entry",
    el("p", "", line.text), div("refs", ...line.evidence.map(source)))));
  const draw = (days, note) => {
    const text = update(days, today);
    panel.replaceChildren(div("between", subhead("standup", "Your update"), text ? copyButton(text, "Copy update") : ""),
      ...days.map(({day, observed}) => part(dayName(day), observed)),
      today.length ? part("Today", today) : note || days.length ? "" : muted("Nothing to report in the last week."),
      note ? muted(note) : "");
  };
  draw([], "Reading the last working day…");
  pastDays().then(days => draw(days), () => draw([], "Could not read the last working day. Refresh to try again."));
  return div("layout", panel, coverage());
}
