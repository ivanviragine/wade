// Why CI failed, read from GitHub into the page.
import {request} from "./api.js";
import {action, div, el, icon, link, muted, span, subhead, tag} from "./dom.js";
import {prose} from "./rich.js";
import {everything, repoMark, scoped, state} from "./state.js";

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
