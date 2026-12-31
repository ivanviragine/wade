// Why CI failed, read from GitHub into the page.
import {request} from "./api.js";
import {action, div, el, icon, link, muted, span, subhead, tag} from "./dom.js";
import {prose} from "./rich.js";
import {everything, go, repoMark, scoped, state, viewMark} from "./state.js";

let pending;
export function openFailure(key, pull) {
  pending?.stop();
  const events = new AbortController();
  const stop = () => {
    events.abort();
    clearTimeout(timer);
    pending = null;
  };
  const timer = setTimeout(stop, 15000);
  for (const type of ["wheel", "touchstart", "pointerdown", "keydown"]) {
    addEventListener(type, stop, {capture:true, passive:true, signal:events.signal});
  }
  const path = "work/" + key;
  pending = {path, view:viewMark(), ...pull.key, stop};
  go(path);
}

function check({name, result, summary, log, url, on_base: outside}, base) {
  return el("details", "failed-check", el("summary", "", span("path", name),
    span("meta", tag(result, "red"), outside && tag("Also fails on " + base, "amber"))),
    summary && prose(summary), log && el("pre", "log", log),
    !log && !summary && muted("GitHub keeps no output for this check."),
    url && link("Open this check", url));
}

// `advised` draws what the WADE check made of exactly these failures.
export function failedChecks(project, {key: {number, repository}, base}, advised) {
  const body = div("", muted("Reading the failed checks…"));
  const mark = repoMark(project);
  const {group} = scoped();
  const registered = everything() ? state.data?.registered : null;
  async function read() {
    try {
      const {checks, advice} = await request("read", {action: "checks", project, number, repository, mark, group, registered});
      const items = checks.map(item => check(item, base));
      if (items.length) items[0].open = true;
      body.replaceChildren(advice && advised ? advised(advice) : "", ...items.length ? items : [muted("No check fails for the latest commit now.")],
        action("text-button", again, icon("refresh"), "Read again"));
      const target = pending;
      if (target && target.number === number && target.repository === repository) requestAnimationFrame(() => {
        if (pending !== target || !body.isConnected || location.hash !== "#/" + target.path || viewMark() !== target.view) return;
        target.stop();
        const summary = items[0]?.querySelector("summary") || body.querySelector("button");
        summary.focus({preventScroll:true});
        summary.scrollIntoView({block:"center"});
      });
      for (const log of body.querySelectorAll(".log")) {
        log.tabIndex = 0;
        // The end says what went wrong.
        const end = () => { log.scrollTop = log.scrollHeight; };
        log.closest("details").addEventListener("toggle", end, {once: true});
        end();
      }
    } catch {
      body.replaceChildren(muted("Could not read the failed checks."), action("text-button", again, "Try again"));
    }
  }
  const again = () => {
    body.replaceChildren(muted("Reading the failed checks…"));
    read();
  };
  read();
  return el("section", "panel panel-body", subhead("fail", "Why CI failed"), body);
}
