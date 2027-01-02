// Delivery history, tool usage and account limits.
import {tools} from "./ai.js";
import {toolIcon} from "./icons.js";
import {request} from "./api.js";
import {action, copyButton, countOf, div, el, field, group, icon, label, muted, select, span, subhead, tag, when} from "./dom.js";
import {poll} from "./jobs.js";
import {nothingHere} from "./scope.js";
import {inView, repoMark, state} from "./state.js";
import {modelQuota} from "./today.js";

const dollars = n => n == null ? "Unknown" : "$" + n.toFixed(4);

// An actor is a tool with its model and effort, or a panel of several.
const actorIcon = actor => Object.hasOwn(tools, actor.split("/")[0]) && toolIcon(actor.split("/")[0]);
const byActor = (actor, text) => el("p", "muted", actorIcon(actor), text);

function usageEntry(entry) {
  const source = {crossby:"Crossby", local:"Local receipt", missing:"No usage reported"}[entry.source];
  const counters = [
    ["input", entry.input_tokens], ["output", entry.output_tokens], ["cached", entry.cached_tokens],
    ["total tokens", entry.total_tokens], ["premium requests", entry.premium_requests], ["tool steps", entry.tool_steps],
  ].filter(([, n]) => n != null).map(([name, n]) => n.toLocaleString() + " " + name);
  return div("usage-entry",
    div("between", el("strong", "", label(entry.stage)), tag(label(entry.outcome), entry.outcome === "succeeded" ? "teal" : "")),
    el("p", "repo", actorIcon(entry.actor), entry.actor),
    muted([when(entry.started), source, entry.scope].filter(Boolean).join(" · ")),
    entry.scope && muted([...counters, "Cost " + dollars(entry.reported_usd)].join(" · ")));
}

function usageBreakdown(usage) {
  const {entries, invocations, sessions} = usage;
  const panel = group("Crossby usage");
  panel.classList.add("usage-breakdown");
  if (!entries.length) {
    panel.append(muted("No individual tool attempts in this history."));
    return panel;
  }
  const missing = entries.length - invocations - sessions;
  panel.append(muted([countOf(invocations, "invocation"), countOf(sessions, "session snapshot"),
    missing + " without usage"].join(" · ")));
  if (invocations) {
    const metric = (name, counter) => div("token",
      span("", name), el("strong", "", counter.tokens?.toLocaleString() ?? "Unknown"),
      span("", counter.reported + " of " + invocations + " reported"));
    panel.append(div("tokens", metric("Input", usage.input), metric("Output", usage.output),
      metric("Cached", usage.cached), metric("Total tokens", usage.total)));
  }
  if (sessions) panel.append(muted("Session snapshots may overlap. Token sums include only individual invocations."));
  const list = el("details", "", el("summary", "", "View " + countOf(entries.length, "attempt")));
  let offset = 0;
  function more() {
    const batch = entries.slice(offset, offset + 10);
    offset += batch.length;
    list.append(...batch.map(usageEntry));
    if (offset < entries.length) list.append(next);
    else next.remove();
  }
  const next = action("text-button", more, "Show more attempts");
  list.ontoggle = () => { if (list.open && !offset) more(); };
  panel.append(list);
  return panel;
}

const amount = n => n == null ? "Unknown" : dollars(Number(n));

function magooDetails({run, revision, phases, preview, impact, follow_up: later}) {
  const title = "Magoo review " + run + " · revision " + revision;
  const list = el("details", "usage-entry", el("summary", "", title));
  function activity(name, row) {
    const {reported_cost_usd: price, duration_seconds: time} = row.metrics;
    const n = row.uncertain == null ? "?" : row.returned + row.uncertain;
    const timed = time && time.reported + "/" + n + " timed";
    list.append(muted([name, amount(price.amount), price.reported + "/" + n + " priced",
      time?.amount == null ? timed : Number(time.amount).toFixed(1) + "s (" + timed + ")",
      row.unsuccessful + " unsuccessful", row.refused + " refused", (row.uncertain ?? "?") + " uncertain"
    ].filter(Boolean).join(" · ")));
  }
  for (const [name, row] of Object.entries(phases)) activity(label(name), row);
  if (preview) {
    const cost = preview.usd == null ? "" : " · " + amount(preview.usd) + " across " + preview.cost_samples + " priced reviews";
    list.append(muted("Historical median · " + Number(preview.seconds).toFixed(1) + "s across " + preview.samples + " reviews" + cost));
  }
  if (impact) {
    list.append(muted(impact.claims + " claims · " + impact.confirmed_claims + " confirmed · " +
      impact.dropped_claims + " dropped · " + impact.withheld + " findings withheld"));
    for (const [name, counts] of [["Findings", impact.findings], ["Rechecked", impact.rechecked]]) {
      const values = Object.entries(counts).map(([status, count]) => count + " " + status);
      if (values.length) list.append(muted([name, ...values].join(" · ")));
    }
  }
  if (later && (later.returned || later.uncertain !== 0 || later.refused)) {
    activity("Discussion at revision " + later.revision + " (excluded)", later);
  }
  return list.childElementCount === 1 ? muted(title + " · No breakdown available") : list;
}

export async function showReport(project, target, id, ask, empty) {
  try {
    const batch = state.reports;
    if (!batch.has(project)) batch.set(project, request("report", {project, mark: repoMark(project)}).catch(error => {
      batch.delete(project);
      throw error;
    }));
    const report = await batch.get(project);
    if (id) {
      const reviews = report.reviews[id];
      if (!reviews) {
        target.replaceChildren(muted("No visible report for this run."));
      } else {
        target.replaceChildren(...reviews.map(r => {
          const notes = [countOf(r.rounds, "round"), r.focused + " focused", r.blockers + " blocking", r.advisory + " advisory"];
          if (r.revised) notes.push("revised");
          return div("entry", div("between", el("strong","",label(r.stage)), tag(r.result)),
            muted(notes.join(" · ")), ...Object.entries(r.reviewers).map(([actor,state]) => byActor(actor, actor + " · " + state)));
        }));
        for (const review of report.evidence?.[id] || []) {
          const group = el("details", "usage-entry", el("summary", "", "Saved review · " + label(review.stage) +
            (review.head ? " · " + review.head.slice(0, 8) : "")));
          for (const finding of review.findings) group.append(div("entry",
            tag(finding.blocking ? "Blocking" : "Advisory"), el("p", "", finding.description),
            muted(finding.paths.join(" · "))));
          if (review.magoo_run) {
            const command = "magoo report " + review.magoo_run + " --open";
            group.append(muted("Run in " + project), el("code", "", command), copyButton(command, "Copy Magoo command"));
          }
          target.append(group);
        }
      }
    } else {
      const t = report.totals;
      if (empty && !t.samples && !t.attempts && t.reported_usd == null && !report.gaps.length && !report.usage.entries.length &&
          !report.insights?.owner_usage.length && !report.insights?.work.length && !report.insights?.gaps.length &&
          !Object.values(report.receipts || {}).some(rows => rows.length)) return empty();
      const measure = (name, value) => div("metric", el("strong","",value), span("",name));
      target.replaceChildren(muted("Run history · " + when(report.at)),
        div("metrics", measure("Runs",t.samples), measure("Delivered",t.delivered), measure("Reworked",t.reworked),
          measure("Reported cost", dollars(t.reported_usd))),
        muted(countOf(t.attempts, "attempt") + " · " + t.failed_attempts + " unsuccessful · " +
          countOf(t.missing_cost, "missing cost") + " · " + countOf(t.partial_panels, "partial panel total")),
        muted(t.merged_unchanged + " merged unchanged · " + t.changed + " changed · " + countOf(t.missing_outcome, "unknown outcome")));
    }
    if (!id && report.insights) target.append(smartStats(report.insights, project, ask));
    if (!id && report.receipts) {
      for (const [kind, receipts] of Object.entries(report.receipts)) {
        if (!receipts.length) continue;
        const section = el("details", "usage-entry");
        section.append(el("summary", "", kind === "pr" ? "By pull request" : "By task"));
        for (const r of receipts) {
          const name = r.task ? r.task.provider + " · " + r.task.scope + " · " + r.task.task_id
            : r.pr ? r.pr.repository + "#" + r.pr.number : label(r.bucket);
          const row = el("details", "usage-entry");
          row.append(el("summary", "", name + " · " + amount(r.reported_usd) + " reported"),
            muted(r.direct_priced + "/" + r.direct + " direct priced · " + r.panels + " panels · " +
              r.incomplete_panels + " with incomplete or unknown coverage"),
            muted("Direct " + amount(r.direct_usd) + " · Panels " + amount(r.panel_usd) +
              " · Unsuccessful " + amount(r.unsuccessful_usd) + " · Retries " + amount(r.retry_usd)));
          for (const line of r.lines) {
            row.append(muted([label(line.stage), line.actor, label(line.outcome),
              amount(line.reported_usd), line.basis, line.reason,
              line.panel_priced == null ? null : line.panel_priced + "/" + (line.panel_calls ?? "?") + " priced",
              line.session_usd == null ? null : "Session only " + amount(line.session_usd)].filter(Boolean).join(" · ")));
            if (line.magoo) row.append(magooDetails(line.magoo));
          }
          section.append(row);
        }
        target.append(section);
      }
    }
    const usage = id ? report.run_usage[id] : report.usage;
    if (usage) target.append(usageBreakdown(usage));
    for (const gap of report.gaps) target.append(el("p","gap",gap));
  } catch {
    target.replaceChildren(muted("History unavailable. Reopen to try again."));
  }
}

// The level that someone chose for alerts also colors the bars.
let alertLevel = null;

function accountWindow(reading) {
  const {name, window_minutes: minutes, plan, used_percent: percent, used, limit, unlimited} = reading;
  const period = !minutes ? reading.period : minutes % 1440 === 0 ? minutes / 1440 + "d"
    : minutes % 60 === 0 ? minutes / 60 + "h" : minutes + "m";
  const title = [...new Set([name, period, plan].filter(Boolean))].join(" · ");
  const summary = unlimited ? "Unlimited" : percent == null ? null : percent.toFixed(1) + "% used";
  const tone = unlimited || percent == null || percent < (alertLevel || 90) ? "" : percent < 100 ? "amber" : "red";
  const row = div("account-window", div("between", el("strong", "", title), summary && tag(summary, tone)));
  if (!unlimited && percent != null) {
    const bar = el("progress", tone);
    bar.max = 100;
    bar.value = percent;
    bar.setAttribute("aria-label", title + " used");
    row.append(bar);
  }
  if (used != null || limit != null) {
    const unit = {usd: "USD", ai_credits: "AI credits"}[reading.unit] || reading.unit || "";
    const amount = used == null ? "Unknown" : used;
    row.append(muted([limit == null ? amount : amount + " / " + limit, unit].join(" ")));
  } else if (!summary) row.append(muted("Usage unknown"));
  const reset = reading.resets_at ? when(reading.resets_at) : reading.reset_label;
  if (reset) row.append(muted("Resets " + reset));
  return row;
}

function accountReadings({readings}) {
  const rows = div("account-grid");
  const missing = [];
  for (const account of readings) {
    if (account.status === "not_installed") {
      missing.push(account.tool);
      continue;
    }
    const status = {not_signed_in:"Sign in required", partial:"Partial reading", timed_out:"Timed out",
      unavailable:"Quota unavailable", unsupported:"Unsupported", available:"Available"}[account.status];
    const row = group(account.tool, muted([account.plan, status, account.observed_at && when(account.observed_at)]
      .filter(Boolean).join(" · ")), ...account.windows.map(accountWindow));
    if (account.paid_cents != null) row.append(muted("Paid usage · $" + (account.paid_cents / 100).toFixed(2)));
    row.querySelector("h3").prepend(toolIcon(account.tool_id));
    rows.append(row);
  }
  if (missing.length) rows.append(el("details", "", el("summary", "", "Tools not installed"), muted(missing.join(", "))));
  if (!rows.childElementCount) rows.append(muted("No account readings available."));
  return rows;
}

// Reuse one in-flight read across navigation and full dashboard refreshes.
let accountRequest;
let accountTimer;
let liveAccounts = true;

export function syncAccounts() {
  clearTimeout(accountTimer);
  if (state.page === "usage" && !document.hidden && liveAccounts) state.data?.accounts?.schedule();
}
document.addEventListener("visibilitychange", syncAccounts);

const LEVELS = [50, 60, 70, 80, 90, 95];

// WADE watches these limits on every page, and outside the browser, once a level is set.
function alertChoice(changed) {
  const box = div("alert-choice", muted("Reading your alerts…"));
  const note = muted("");
  note.setAttribute("role", "status");
  function draw({percent, desktop}) {
    alertLevel = percent;
    changed();
    const levels = [...new Set([...LEVELS, ...(percent ? [percent] : [])])].sort((a, b) => a - b);
    const picker = select([["", "Off"], ...levels.map(n => [String(n), n + "% used"])], String(percent || ""), async value => {
      picker.disabled = true;
      note.className = "muted";
      note.textContent = "Saving…";
      try {
        const saved = await request("alerts", {action: "set", percent: value ? Number(value) : null});
        draw(saved);
        note.textContent = saved.message;
        poll();
      } catch {
        picker.value = String(alertLevel || "");
        picker.disabled = false;
        note.className = "gap";
        note.textContent = "Could not save this. Try again.";
      }
    });
    box.replaceChildren(icon("wade"), field("Tell me when a limit reaches", picker));
    if (!note.textContent) {
      note.textContent = desktop ? "WADE sends a desktop notification and shows it in this page."
        : "This computer shows no desktop notifications. WADE tells you in this page.";
    }
  }
  request("alerts", {action: "read"}).then(draw, () => { box.replaceChildren(muted("Alert settings unavailable.")); });
  return div("", box, note);
}

function accountPanel() {
  const {data} = state;
  if (data.accounts) return data.accounts.panel;
  const panel = el("section", "panel panel-body accounts");
  const head = subhead("usage", "AI limits");
  if (data.offline) {
    panel.append(head, muted("Connect to check account quotas. Local history remains available offline."),
      data.quota ? modelQuota(data.quota) : "");
    return panel;
  }
  let nextCheck = 0;
  let checked;
  const results = div("");
  let latest;
  // A reading can arrive before or after the saved level.
  const show = () => {
    if (!latest) return;
    const rows = accountReadings(latest);
    const focused = results.contains(document.activeElement);
    if (results.querySelector("details[open]")) rows.querySelector("details")?.setAttribute("open", "");
    results.replaceChildren(rows);
    if (focused) rows.querySelector("summary")?.focus({preventScroll:true});
  };
  const status = muted(liveAccounts ? "" : "Refresh now for a reading.");
  status.setAttribute("role", "status");
  const check = action("secondary", read, icon("refresh"), "Refresh now");
  const toggle = action("text-button", () => {
    liveAccounts = !liveAccounts;
    updateMode();
    syncAccounts();
  });
  const mode = span("tag");
  function updateMode() {
    mode.className = liveAccounts ? "tag teal" : "tag";
    mode.textContent = liveAccounts ? "Auto-refresh · 1 min" : "Paused";
    toggle.textContent = liveAccounts ? "Pause" : "Resume";
  }
  function schedule() {
    if (check.disabled) return;
    const delay = nextCheck - Date.now();
    if (delay > 0) accountTimer = setTimeout(syncAccounts, delay);
    else read();
  }
  async function read() {
    clearTimeout(accountTimer);
    check.disabled = true;
    check.classList.add("busy");
    status.className = "muted";
    status.textContent = "Checking account usage…";
    try {
      accountRequest ??= request("accounts").finally(() => { accountRequest = null; });
      latest = await accountRequest;
      show();
      checked = new Date();
      status.textContent = "Last checked " + checked.toLocaleTimeString();
    } catch {
      status.className = "gap";
      status.textContent = checked ? "Refresh failed. Showing readings from " + when(checked) + "."
        : "Account readings unavailable. Try again.";
    } finally {
      check.disabled = false;
      check.classList.remove("busy");
      nextCheck = Date.now() + 60_000;
      if (panel.isConnected) syncAccounts();
    }
  }
  updateMode();
  panel.append(div("between", div("", head, muted("Your accounts, across every repository.")),
    div("actions", mode, toggle, check)), status, results, alertChoice(show),
  data.quota ? modelQuota(data.quota) : el("details", "", el("summary", "", "Watch one model"),
    muted("Choose the tool and model when you open the cockpit."), el("code", "", "wade ui --quota TOOL/MODEL")));
  data.accounts = {panel, schedule};
  return panel;
}

export function usage(ask) {
  const list = div("stack");
  const names = div("actions");
  const empty = el("section", "panel panel-body", subhead("branch", "No delivery history"), muted("0 attempts"), names);
  for (const source of inView()) {
    const body = div("", muted("Reading delivery history…"));
    list.append(el("section","panel panel-body",subhead("branch",source.project),body));
    if (source.state === "current") showReport(source.project,body,null,ask, () => {
      body.parentElement.remove();
      names.append(div("actions", tag(source.project), ask && !state.data.offline &&
        action("text-button", () => ask("For " + source.project +
          ", which tasks cost the most, why, and what could we do differently next time?"), "Ask WADE about costs")));
      list.append(empty);
    });
    else body.replaceChildren(muted("Repository unavailable."));
  }
  // The accounts above belong to no repository, so they stay.
  if (!list.childElementCount) list.append(nothingHere() || muted("No registered repositories."));
  return div("stack", accountPanel(), el("h2", "group", "Delivery history", span("", inView().length)), list);
}

function costTags(row) {
  const names = {
    provider: "Provider",
    calculated_public: "Calculated · public price",
    calculated_manual: "Calculated · manual fee",
    calculated_api: "Calculated · API equivalent",
    calculated_manual_api: "Calculated · custom API equivalent",
    calculated_history: "Calculated · history",
    calculated_unknown: "Calculated · fee source unknown",
  };
  const entries = Object.entries(row.cost_sources || {});
  const split = entries.filter(([key]) => key !== "provider").length > 1;
  return entries.map(([key, value]) =>
    tag(names[key] + (split && key !== "provider" ? " " + amount(value) : ""), key === "provider" ? "teal" : ""));
}

function pricedLine(row, text, actor = "") {
  return el("p", "muted", actorIcon(actor), text, " ", ...costTags(row));
}

function coverageText(coverage) {
  if (!coverage?.attempts) return "";
  return Object.entries(coverage.percentages).map(([key, n]) => key + " " + n.toFixed(1) + "%").join(" · ");
}

function smartStats(stats, project, ask) {
  const block = div("usage-entry");
  const heading = div("between", el("strong", "", "Smart stats"));
  if (ask && !state.data.offline) {
    heading.append(action("text-button", () => ask("For " + project +
      ", which tasks cost the most, why, and what could we do differently next time?"), "Ask WADE about costs"));
  }
  block.append(heading);
  for (const gap of stats.gaps) if (gap.includes("Crossby") && gap.includes("estimat")) block.append(muted(gap));
  if (stats.coverage?.attempts) {
    block.append(el("strong", "", "Direct coverage · " + coverageText(stats.coverage)));
    const c = stats.coverage.confidence;
    block.append(muted(c.reported + " reported · " + c.modeled + " modeled from tokens or quota · " +
      c.rough + " rough by time, calls or history. Panels are separate."));
  }
  if (stats.coverage?.counts.calculated || stats.owner_usage.some(v => v.estimated)) {
    block.append(muted("API equivalents use standard token prices. Estimates do not indicate charges."));
  }
  if (stats.owner_usage.length) {
    const owners = el("details", "", el("summary", "", "Magoo and Comitia activity in Crossby"));
    owners.open = !stats.work.length;
    owners.append(muted("Separate project history. Calls can overlap with WADE panels. Do not add these totals."));
    for (const v of stats.owner_usage) {
      owners.append(pricedLine(v, [v.app + " · " + v.tool, coverageText(v.coverage), v.priced + "/" + v.calls + " priced", amount(v.reported_usd) + " reported",
        v.estimated && amount(v.estimated_usd) + " estimated (" + v.estimated + " calls)",
        v.unsuccessful + " unsuccessful (" + amount(v.failed_usd) + " reported)",
        ...Object.entries(v.models).map(([model,n]) => n + " " + model)].filter(Boolean).join(" · "), v.tool));
    }
    block.append(owners);
  }
  if (!stats.work.length) {
    block.append(muted("No visible WADE runs yet. For other tools, run crossby stats --all-projects --insights."));
    return block;
  }
  const methods = Object.entries(stats.methods).map(([key, n]) => n + " " + label(key));
  block.append(pricedLine(stats, [amount(stats.reported_usd) + " reported",
    stats.estimated_usd != null && amount(stats.estimated_usd) + " estimated separately",
    ...methods, stats.unknown_direct + " direct unknown", stats.incomplete_panels + " incomplete panels"].filter(Boolean).join(" · ")));
  if (stats.snapshot_at) block.append(muted("Saved Crossby snapshot from " + when(stats.snapshot_at) + ". Local estimates also refresh on read."));
  const total = stats.breakdown;
  block.append(muted(["Implementation " + amount(total.implementation_usd), "Review " + amount(total.review_usd),
    total.retries + " retries (" + amount(total.retry_usd) + ")", total.unsuccessful + " unsuccessful (" +
    amount(total.unsuccessful_usd) + ")", ...Object.keys(total.bases)].join(" · ")));
  const categories = el("details", "", el("summary", "", "Spend by kind of work"));
  categories.append(muted("Categories use the first matching cue in the saved task title. Shared work stays separate."));
  for (const [kind, row] of Object.entries(stats.by_category)) {
    categories.append(pricedLine(row, [label(kind), row.assigned && countOf(row.assigned, "task"),
      amount(row.reported_usd) + " reported", row.estimated_usd != null && amount(row.estimated_usd) + " estimated",
      "Implementation " + amount(row.implementation_usd), "Review " + amount(row.review_usd),
      coverageText(row.coverage), row.unknown_direct + " direct unknown", row.incomplete_panels + " incomplete panels",
      row.reworked + " runs reworked"].filter(Boolean).join(" · ")));
  }
  block.append(categories, muted("Highest reported subtotals first. Retry, failure and alternative costs can overlap."));
  const more = el("details", "", el("summary", "", "Show all remaining tasks"));
  stats.work.forEach((w, i) => {
    const costs = [amount(w.reported_usd) + " reported", w.estimated_usd != null && amount(w.estimated_usd) + " estimated"];
    const item = el("details", "usage-entry",
      el("summary", "", [w.name, w.title, ...costs].filter(Boolean).join(" · "), " ", ...costTags(w)),
      muted([label(w.category), w.complexity && label(w.complexity), ...w.recipes, w.runs + " runs", w.reworked + " reworked",
        coverageText(w.coverage), w.unknown_direct + " direct unknown", w.incomplete_panels + " incomplete panels"].filter(Boolean).join(" · ")),
      muted("Implementation " + amount(w.implementation_usd) + " · Review " + amount(w.review_usd) +
        " · " + w.retries + " retries (" + amount(w.retry_usd) + ") · " + w.unsuccessful +
        " unsuccessful (" + amount(w.unsuccessful_usd) + ")"));
    if (w.unselected_usd != null) item.append(muted("Unselected alternatives " + amount(w.unselected_usd)));
    for (const d of w.drivers) {
      item.append(pricedLine(d, [label(d.stage), d.actor, d.provider, ...d.models, amount(d.reported_usd) + " reported",
        d.basis, d.priced + "/" + d.attempts + " fully priced",
        d.estimated_usd != null && amount(d.estimated_usd) + " estimated"].filter(Boolean).join(" · "), d.actor));
    }
    for (const panel of w.panels) {
      const info = panel.outcomes;
      if (!info) continue;
      item.append(muted([label(info.owner) + " #" + info.run, amount(panel.reported_usd) + " reported",
        panel.partial && "partial", info.new_open + " new open", info.rechecked + " rechecked",
        info.resolved + " resolved", info.still_open + " still open", info.material_changed && "inputs changed",
        info.decisions != null && info.decisions + " decisions",
        info.disagreements != null && info.disagreements + " disagreements",
        info.retries.returned + " provider retries (" + amount(info.retries.amount) + ")",
        info.unsuccessful.returned + " unsuccessful calls (" + amount(info.unsuccessful.amount) + ")"].filter(Boolean).join(" · ")));
    }
    (i < 5 ? block : more).append(item);
  });
  if (stats.work.length > 5) block.append(more);
  if (stats.forecasts.length) {
    const history = el("details", "", el("summary", "", "Forecasts for similar tasks"));
    history.append(muted("Based on title cues and recorded complexity. Compare the same price basis. Median differences do not guarantee savings."));
    for (const f of stats.forecasts) {
      history.append(div("usage-entry",
        el("strong", "", [label(f.category), label(f.complexity), f.recipe, f.basis].join(" · ")),
        muted([f.samples + " deliveries", "median " + amount(f.median_usd), "p90 " + amount(f.p90_usd),
          Math.round(f.median_seconds / 60) + " min median", f.reworked + " reworked",
          f.merged_unchanged + " merged unchanged", f.unknown_outcomes + " unknown outcomes",
          f.median_gap_usd && amount(f.median_gap_usd) + " above a cheaper recipe median"].filter(Boolean).join(" · ")),
        ...f.actors.map(a => byActor(a, a))));
    }
    block.append(history);
  } else block.append(muted("Forecasts need three comparable, fully priced non-draft deliveries."));
  return block;
}
