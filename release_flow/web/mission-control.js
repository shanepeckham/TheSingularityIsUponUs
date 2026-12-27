"use strict";

const $ = (id) => document.getElementById(id);
const screen = $("screen");
const labels = {
  queued: "Queued", scheduled: "Scheduled", running: "Running", ready: "Ready to resume",
  awaiting_spec: "Spec approval", awaiting_candidate: "Candidate approval",
  awaiting_merge: "Manual PR review",
  blocked: "Blocked", failed: "Failed", interrupted: "Interrupted", reconcile: "Reconcile PR",
  published: "PR published", merged: "Merged", rejected: "Rejected",
  cancelled: "Cancelled", superseded: "Superseded",
  passed: "Passed", detected: "Detected", unverified: "Not verified",
};
const history = new Set(["published", "merged", "rejected", "cancelled", "superseded"]);
const active = new Set(["scheduled", "running"]);
const revisions = new WeakMap();
let overview;
let workspace;
let formReady = false;
let selectedArtifact = "";
let refreshId = 0;
let actionPending = false;
const filters = { search: "", status: "all" };

function node(tag, attrs, ...children) {
  const result = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (key.startsWith("on")) result.addEventListener(key.slice(2), value);
    else if (value !== false && value != null) result.setAttribute(key, value === true ? "" : value);
  }
  result.append(...children.flat(Infinity).filter((child) => child != null && child !== false));
  return result;
}

function update(target, data, render) {
  if (!target) return;
  const key = JSON.stringify(data);
  if (revisions.get(target) === key) return;
  const focus = target.contains(document.activeElement) ? document.activeElement.getAttribute("href") : null;
  target.replaceChildren(...[render()].flat().filter((child) => child != null && child !== false));
  revisions.set(target, key);
  if (focus) [...target.querySelectorAll("a[href]")].find((link) => link.getAttribute("href") === focus)?.focus();
}

function badge(status, label = labels[status] || status) {
  return node("span", { class: "badge", "data-state": status }, label);
}

function button(text, action, attrs = {}) {
  return node("button", { type: "button", ...attrs, onclick: action }, text);
}

function link(text, href, attrs = {}) {
  return node("a", { href, ...attrs }, text);
}

function runLink(run, text = run.title, attrs = {}) {
  return link(text, `#run/${encodeURIComponent(run.id)}`, attrs);
}

function heading(kicker, title, description) {
  return node("div", { class: "heading" }, node("div", {},
    node("p", { class: "eyebrow" }, kicker), node("h1", {}, title), node("p", {}, description)));
}

function notice(text, error = false) {
  const element = $("notice");
  element.textContent = text;
  element.classList.toggle("error", error);
  element.hidden = !text;
}

function output(text, wrap = true) {
  return node("pre", { class: wrap ? "wrap" : null, tabindex: "0" }, text);
}

async function request(path, fields) {
  const options = { cache: "no-store" };
  if (fields) {
    if (!overview) throw new Error("Wait for the local controller to connect.");
    options.method = "POST";
    options.body = new URLSearchParams({ ...fields, csrf: overview.csrf });
  }
  const response = await fetch(new URL(`/api${path}`, window.location.origin), options);
  if (!response.headers.get("content-type")?.includes("application/json")) {
    throw new Error(`Local controller returned HTTP ${response.status}.`);
  }
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `Local controller returned HTTP ${response.status}.`);
  return data;
}

function formValues(form) {
  return Object.fromEntries(new FormData(form));
}

async function action(path, fields, control, destination = false) {
  if (actionPending) return;
  actionPending = true;
  control.disabled = true;
  notice("Sending request to the controller.");
  try {
    const result = await request(path, fields);
    notice(result.notice);
    const target = `#run/${encodeURIComponent(result.id)}`;
    if (destination && result.id && location.hash !== target) location.hash = target;
    else await refresh();
  } catch (error) {
    notice(error.message, true);
  } finally {
    actionPending = false;
    control.disabled = false;
    syncControls();
  }
}

function route() {
  const value = location.hash.slice(1);
  if (value.startsWith("run/")) {
    const [, id, artifact] = value.split("/");
    return { screen: "run", id, artifact };
  }
  if (value.startsWith("new/")) return { screen: "new", reuse: value.slice(4) };
  return { screen: ["runs", "inbox", "new", "onboarding"].includes(value) ? value : "overview" };
}

function syncControls() {
  if (!overview) return;
  const lane = $("lane");
  lane.disabled = actionPending;
  lane.textContent = overview.enabled ? "Pause spec runs" : "Allow spec runs";
  lane.title = overview.enabled
    ? "Pausing prevents new steps; work already in flight may finish." : "Allow queued spec runs to start.";
  if ($("start-new")) {
    $("start-new").disabled = actionPending || !formReady || !overview.enabled || overview.busy;
    $("start-hint").textContent = !overview.enabled ? "Spec runs are paused. Queue now or allow spec runs to start."
      : overview.busy ? "The worker is occupied. Queue this run and start it when the worker is free."
      : "Preflight does not run tests, spend agent budget, or attempt GitHub writes.";
  }
}

async function refresh() {
  const id = ++refreshId;
  const current = route();
  try {
    const data = await request("/overview");
    if (id !== refreshId) return;
    overview = { ...data, runs: (data.logical_runs || data.runs).map((run) => ({
      ...run, title: run.logical_title || run.title,
    })) };
    $("repo").textContent = data.repo;
    $("base").textContent = data.base;
    $("inbox-count").textContent = overview.runs.filter((run) => run.attention).length;
    $("connection").textContent = "Live";
    $("connection").title = `Last synced ${new Date().toLocaleTimeString()}`;
    syncControls();
    if (current.screen === "run") {
      try {
        const run = await request(`/runs/${encodeURIComponent(current.id)}`);
        if (id === refreshId) renderWorkspace(run);
      } catch (error) {
        if (id === refreshId) {
          update($("run-header"), error.message, () => heading("Run workspace", "Cannot read run", error.message));
        }
      }
    } else if (current.screen === "onboarding") {
      try {
        const data = await request("/onboarding");
        if (id === refreshId) renderOnboarding(data);
      } catch (error) {
        if (id === refreshId) {
          update($("results"), error.message, () => node("p", { role: "alert" }, error.message));
        }
      }
    } else if (current.screen !== "new") {
      renderOverview(current.screen);
    }
  } catch (error) {
    if (id !== refreshId) return;
    $("connection").textContent = overview ? "Updates disconnected" : "Controller unavailable";
    $("connection").title = error.message;
    if (!overview && $("results")) $("results").textContent = error.message;
  }
}

function renderOnboarding(data) {
  const { findings, backlog, cycles, latest_events: events, stop_reason: stopReason, metrics } = data;
  const findingById = new Map(findings.map((finding) => [finding.id, finding]));
  const words = (value) => value.replaceAll("_", " ");
  const panel = (title, ...children) => node("section", { class: "panel" },
    node("h2", {}, title), ...children);
  const list = (tag, values, empty, render) => values.length
    ? node(tag, {}, values.map(render)) : node("p", {}, empty);
  const rate = metrics.resolution_rate === null ? "Not measured"
    : new Intl.NumberFormat(undefined, { style: "percent", maximumFractionDigits: 1 })
      .format(metrics.resolution_rate);
  update($("results"), data, () => [
    panel("Findings",
      list("ul", findings, "No findings recorded for this target.", (finding) => node("li", {},
        node("strong", {}, finding.id), ` · ${finding.severity} · ${finding.state || "not queued"}`,
        node("p", {}, finding.text), node("p", {}, `Evidence: ${finding.evidence.join(", ")}`)))),
    panel("Ranked backlog", list("ol", backlog, "No ranked backlog recorded.", (id) => node("li", {},
      id, findingById.get(id)?.state ? ` · ${findingById.get(id).state}` : ""))),
    panel("Latest loop",
      node("p", {}, events.length ? `${cycles} cycles attempted · ${stopReason || "No stop recorded"}`
        : "No loop recorded for this target."),
      list("ol", events, "No loop events recorded.", (event) => node("li", {},
        `Cycle ${event.cycle} · ${words(event.stage)}`,
        event.items.length ? ` · ${event.stage === "stop" ? event.items[0] : event.items.join(" · ")}` : ""))),
    panel("Pilot and loop metrics",
      definitions([
        ["Loops", metrics.loops], ["Cycles attempted", metrics.cycles],
        ["Finding resolution rate", `${rate} (${metrics.resolved}/${metrics.reassessed} reassessments)`],
        ["Read-only assessments", metrics.read_only_assessments],
        ["Latest read-only validation contract", metrics.latest_read_only_contract ?? "Not recorded"],
        ["Current findings with evidence", `${metrics.current_cited_findings}/${metrics.current_findings}`],
      ]),
      node("h3", {}, "Stop reasons"),
      list("ul", Object.entries(metrics.stop_reasons), "No stops recorded.",
        ([reason, count]) => node("li", {}, `${words(reason)}: ${count}`))),
  ]);
}

function table(runs, empty) {
  if (!runs.length) return node("p", { class: "muted" }, empty);
  return node("div", { class: "table-wrap" }, node("table", {},
    node("thead", {}, node("tr", {}, ["Run", "Status", "Stage", "Agent", "Premium"].map(
      (key) => node("th", { scope: "col" }, key)))),
    node("tbody", {}, runs.map((run) => node("tr", {},
      node("td", {}, runLink(run), node("br"), node("small", {}, run.path)),
      node("td", {}, badge(run.status)), node("td", {}, run.stage || "—"),
      node("td", {}, run.session_agent || run.agent || "—"),
      node("td", {}, run.budget ? `${run.budget.premium}${run.budget.unknown ? " + unknown" : ""}` : "—"))))));
}

function interventions(runs, inbox) {
  if (!runs.length) return node("p", { class: "muted" }, "Nothing needs your attention.");
  return node("div", { class: "card-list" }, runs.map((run) => {
    const card = node("article", { class: "panel item" },
      badge(run.status), node("h3", {}, runLink(run)), node("p", {}, run.reason),
      run.next_action && node("p", { class: "muted" }, run.next_action));
    if (inbox) card.append(runActions(run, false));
    else card.append(node("div", {}, runLink(run, run.approval ? "Review evidence" : "Open run")));
    return card;
  }));
}

function renderOverview(view) {
  if (!overview) return;
  const runs = overview.runs;
  const attention = runs.filter((run) => run.attention);
  const current = runs.filter((run) => !history.has(run.status));
  const completed = runs.filter((run) => history.has(run.status));
  const results = $("results");
  if (view === "overview") {
    update(results, runs, () => {
      const total = runs.reduce((sum, run) => sum + (run.budget?.premium || 0), 0);
      const unresolved = runs.filter((run) => run.budget?.unknown).length;
      const metrics = [
        ["Running / scheduled", runs.filter((run) => active.has(run.status)).length],
        ["Needs your attention", attention.length],
        ["Published / merged", runs.filter((run) => ["published", "merged"].includes(run.status)).length],
        ["Measured premium requests", new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(total)],
      ];
      return [
        node("div", { class: "cards" }, metrics.map(([label, amount]) =>
          node("section", { class: "panel metric" }, node("p", {}, label), node("strong", {}, amount),
            label.startsWith("Measured") && node("small", {},
              unresolved ? `${unresolved} run(s) also have unknown usage.` : "Across saved runs on this target.")))),
        node("section", { class: "panel" }, node("div", { class: "heading" },
          node("h2", {}, "Needs your attention"), link("Open inbox", "#inbox")),
          interventions(attention.slice(0, 4), false)),
        node("section", { class: "panel" }, node("h2", {}, "Open runs"),
          table(current.slice(0, 8), "No open runs. Start with a prompt or an existing spec.")),
        node("section", { class: "panel" }, node("h2", {}, "Recent history"),
          table(completed.slice(0, 5), "No completed or retired runs yet.")),
      ];
    });
  } else if (view === "inbox") {
    update(results, attention, () => interventions(attention, true));
  } else {
    const filtered = runs.filter((run) => {
      const matches = [run.title, run.path, run.id, run.agent || ""].join(" ").toLowerCase()
        .includes(filters.search.toLowerCase().trim());
      const status = filters.status;
      return matches && (status === "all" || run.status === status || (status === "attention" && run.attention)
        || (status === "history" && history.has(run.status)) || (status === "active" && active.has(run.status)));
    });
    update(results, filtered, () => node("section", { class: "panel" },
      table(filtered, "No runs match these filters.")));
  }
}

const MIB = 1024 * 1024;
const sessionNames = { spec: "Spec", implement: "Implement", review: "Review" };

function modelName(model) {
  if (!model) return "Copilot default";
  const [name, tier] = model.split(":");
  return name === "fusion" && tier ? `Copilot Fusion (${tier})` : model;
}

function formatBytes(size) {
  if (size < 1024) return `${size} bytes`;
  if (size < MIB) return `${(size / 1024).toFixed(1)} KiB`;
  const mib = size / MIB;
  return Number.isInteger(mib) ? `${mib} MiB` : `${mib.toFixed(1)} MiB`;
}

function budgetForm(run, raise = null) {
  const limits = run.budget?.limit;
  const field = (title, name, value, max, min = "0") => node("label", {}, title,
    node("input", { name, type: "number", min, max, value, required: true }));
  const label = raise ? "Raise limit and resume" : run.reconcile ? "Reconcile PR" : "Start / resume";
  const submit = node("button", { class: "primary" }, label);
  return node("form", { class: "form-stack", onsubmit: (event) => {
    event.preventDefault();
    action("/spec/run", { run_id: run.id, ...formValues(event.currentTarget) }, submit);
  } }, node("div", { class: "options" },
    node("label", { title: "Each run opens at most one draft PR. Clear this to prepare and test without publishing." },
      node("input", { name: "quota", type: "checkbox", value: "1", checked: (limits?.quota ?? 1) > 0 }),
      " Publish a draft PR")),
  node("div", { class: "fields" },
    field("Runtime limit (minutes)", "minutes", limits?.minutes ?? 120),
    field("Premium requests", "premium", limits?.premium ?? (run.retry_of ? "" : 100)),
    raise
      ? field("Max file size (MiB)", "file_mib", raise.file_mib, String(raise.max),
        String(run.file_block.limit / MIB + 1))
      : field("Max file size (MiB)", "file_mib", limits?.file_mib ?? 1, "10", "1")),
  node("div", {}, submit));
}

function blockerPanel(run) {
  const stage = run.stages.find((item) => item.state === "blocked") || run.stages.find((item) => item.state === "current");
  const block = run.file_block;
  return node("div", { class: "blocker", role: "group", "aria-label": "Why this run stopped" },
    node("h3", {}, `${labels[run.status] || run.status}${stage ? ` at ${stage.name}` : ""}`),
    block
      ? [node("p", {}, `The file size limit for this run is ${formatBytes(block.limit)}. These changed files cannot be published:`),
        node("div", { class: "table-wrap" }, node("table", {},
          node("thead", {}, node("tr", {}, ["File", "Size", "Problem"].map((title) => node("th", { scope: "col" }, title)))),
          node("tbody", {}, block.files.map((file) => node("tr", {},
            node("td", {}, node("code", {}, file.path)),
            node("td", {}, file.bytes == null ? "—" : formatBytes(file.bytes)),
            node("td", {}, file.type === "file"
              ? (file.bytes > 10 * MIB ? "Over the 10 MiB ceiling" : "Over this run's limit")
              : `${file.type[0].toUpperCase()}${file.type.slice(1)}; only regular files can be published`)))))) ]
      : node("p", { class: "break" }, run.reason || "No reason was recorded."),
    run.review_findings ? [node("h4", {}, "Reviewer findings"), output(run.review_findings)] : null,
    run.next_action ? node("p", { class: "muted" }, node("strong", {}, "Next step: "), run.next_action) : node("span"),
    run.raise_limit ? node("details", { class: "section", open: true },
      node("summary", {}, `Raise the file size limit to ${run.raise_limit.file_mib} MiB and resume`),
      budgetForm(run, run.raise_limit)) : node("span"));
}

function decisionCard(run) {
  if (run.pending_decision) {
    const saved = run.pending_decision;
    const resume = button("Resume saved decision", () => action("/spec/resume-decision", {
      run_id: saved.run_id, identifier: saved.identifier,
    }, resume, true));
    resume.disabled = active.has(run.status) || Boolean(overview?.busy);
    return node("section", { class: "decision-card form-stack", "aria-label": "Saved specification decision" },
      node("h3", {}, `${saved.identifier}: reconcile saved ${saved.action}`),
      node("p", {}, saved.reason), resume);
  }
  const block = run.decision_card;
  if (!block) return node("p", { class: "muted" }, "No open specification decision.");
  const card = node("section", { class: "decision-card form-stack", "aria-label": "Specification decision" },
    node("h3", {}, `${block.identifier} · ${block.stage}: decision required`),
    node("p", { class: "decision-reason" }, block.reason),
    block.requirements.length ? node("p", {}, "Affected requirements: ", block.requirements.join(", ")) : null,
    node("p", { class: "muted" }, `Evidence: ${block.evidence.join(", ") || "Not recorded"}`));
  if (!block.actionable) {
    card.append(node("p", { class: "muted" }, "Decision controls are unavailable while running or for a historical attempt."));
    return card;
  }
  if (block.pending.length) {
    const saved = block.pending[0];
    const control = button("Resume saved decision", () => action("/spec/resume-decision", {
      run_id: run.id, identifier: saved.identifier,
    }, control, true));
    card.append(node("p", {}, `${saved.action}: ${saved.reason}`), control);
    return card;
  }
  const titles = {
    approve: "Approve and continue", repair: "Repair and continue",
    revise: "Change specification", reject: "Reject run",
    retry: "Retry saved work", reconcile: "Reconcile saved evidence",
    apply_proposal: "Approve proposed specification",
    deny_merge: "Reject merge",
  };
  const editor = node("textarea", { name: "spec", rows: "16", "aria-label": "Revised specification" });
  const editSection = node("div", { class: "form-stack", hidden: true },
    node("p", { class: "muted" }, "This creates a linked revision. Original inputs remain immutable; budgets and safety gates are retained."),
    editor, node("div", {}, node("button", { name: "choice", value: "revise" }, "Save revision and continue")));
  const choices = node("div", { class: "actions" });
  for (const option of block.options) {
    if (option === "revise") {
      const change = button(titles[option], async () => {
        editSection.hidden = false;
        if (!editor.value) {
          change.disabled = true;
          try {
            const key = run.artifacts.some((artifact) => artifact.id === "spec") ? "spec" : "input";
            editor.value = block.proposal || (await request(`/runs/${encodeURIComponent(run.id)}/artifacts/${key}`)).text;
            editor.focus();
          } catch (error) {
            notice(error.message, true);
          } finally {
            change.disabled = false;
          }
        } else editor.focus();
      });
      choices.append(change);
    } else {
      choices.append(node("button", {
        name: "choice", value: option,
        class: option === "reject" ? "danger" : option === block.recommended ? "primary" : "",
      }, titles[option] || option));
    }
  }
  const form = node("form", { class: "form-stack", onsubmit: (event) => {
    event.preventDefault();
    const choice = event.submitter.value;
    if (choice === "reject" && !window.confirm("Reject this run? Saved specifications and audit evidence will be retained.")) return;
    if (choice === "revise" && !editor.value.trim()) { editor.focus(); notice("Enter the revised specification.", true); return; }
    action("/spec/blocker", {
      run_id: run.id, blocker: block.identifier, choice, ...formValues(event.currentTarget),
    }, event.submitter, true);
  } },
  node("label", {}, "Decision reason", node("input", {
    name: "reason", required: true, maxlength: "1000", placeholder: "Why you are choosing this option",
  })), choices, editSection);
  if (block.proposal) card.append(node("details", {},
    node("summary", {}, "Inspect the proposed specification"), output(block.proposal)));
  card.append(form);
  return card;
}

function runActions(run, inWorkspace) {
  const items = [];
  const fields = { run_id: run.id };
  if (run.approval && !run.decision_card) {
    const spec = run.approval.stage === "spec";
    const artifact = spec ? "spec" : "diff";
    if (!inWorkspace) {
      items.push(link(spec ? "Review spec" : "Review candidate", `#run/${run.id}/${artifact}`));
    } else {
      items.push(button(spec ? "View generated spec" : "View candidate diff", () => loadArtifact(run.id, artifact)));
    }
    for (const decision of ["approve", "deny"]) {
      const title = `${decision === "approve" ? "Approve" : "Deny"} ${run.approval.stage}`;
      const control = button(title, () => {
        if (decision === "deny" && !window.confirm(`${title}? This run cannot be resumed after denial.`)) return;
        action("/spec/decide", { ...fields, ...run.approval, decision }, control);
      }, { class: decision === "deny" ? "danger" : "" });
      items.push(control);
    }
  }
  if (run.pr_url) items.push(link("Open PR in GitHub", run.pr_url, { rel: "noreferrer" }));
  if (run.replacement) items.push(runLink({ id: run.replacement }, "Open replacement"));
  if (run.repair_review && !run.decision_card) {
    const control = button("Prepare repair run", () => {
      if (window.confirm("Prepare a linked repair using this candidate and its review findings? "
        + "You can set a smaller attempt budget, but repairs share the original chain allowance.")) {
        action("/spec/repair-review", fields, control, true);
      }
    });
    items.push(control);
  }
  if (run.new_run) items.push(link("Prepare a new run", `#new/${run.id}`));
  if (run.resubmit) {
    const label = run.status === "cancelled" ? "Requeue saved request" : "Queue linked replacement";
    const control = button(label, () => action("/spec/resubmit", fields, control, true));
    items.push(control);
  }
  if (run.cancel && inWorkspace) {
    const reject = Boolean(run.review_findings);
    const control = button(reject ? "Reject and cancel run" : "Cancel inactive run", () => {
      const message = reject
        ? "Reject and cancel this run? Its evidence will be retained, but this candidate cannot be repaired after cancellation."
        : "Cancel this run? Saved evidence will be retained.";
      if (window.confirm(message)) action("/spec/cancel", fields, control);
    }, { class: "danger" });
    items.push(control);
  }
  const children = [node("div", { class: "actions" }, items)];
  if (run.resume && (inWorkspace || run.attention)) {
    children.push(node("details", { class: "section" },
      node("summary", {}, run.reconcile ? "Reconcile the existing PR attempt" : "Resume with limits"), budgetForm(run)));
  }
  if (run.resubmit) for (const reservation of run.reservations) {
    const submit = node("button", {}, "Record verified usage");
    children.push(node("details", { class: "section" }, node("summary", {}, "Reconcile verified billing"),
      node("form", { class: "form-stack", onsubmit: (event) => {
        event.preventDefault();
        action("/spec/verify-usage", { ...fields, reservation, ...formValues(event.currentTarget) }, submit);
      } }, node("p", { class: "muted" }, "Enter only billing you verified for this call. Do not enter credentials."),
      node("label", {}, "Verified premium requests", node("input", { name: "usage", type: "number", min: "0", step: "any", required: true })),
      node("label", {}, "Billing evidence reference", node("input", { name: "evidence", maxlength: "500", required: true })),
      node("div", {}, submit))));
  }
  return node("div", { class: "form-stack" }, children);
}

function definitions(values) {
  return node("dl", {}, values.map(([term, value]) => [
    node("dt", {}, term), node("dd", {}, String(value ?? "Not reported")),
  ]));
}

function classify(kind) {
  if (kind.startsWith("subagent.")) return "Subagents";
  if (kind.startsWith("tool.") || kind === "skill.invoked") return "Tools";
  if (kind === "session.error") return "Errors";
  if (kind.endsWith(".message")) return "Messages";
  return "Session";
}

function renderEvents(run) {
  const events = $("events");
  const filter = $("event-filter").value;
  const phase = $("phase-filter");
  const phases = [...new Set(run.events.map((event) => event.phase))];
  if (JSON.stringify(phases) !== phase.dataset.values) {
    const current = phase.value;
    phase.replaceChildren(node("option", { value: "*" }, "All phases"),
      ...phases.map((name) => node("option", { value: name }, name || "Phase not reported")));
    phase.value = phases.includes(current) ? current : "*";
    phase.dataset.values = JSON.stringify(phases);
  }
  const list = run.events.map((event, index) => ({ ...event, key: `${event.time}-${index}` }))
    .filter((event) => (filter === "*" || classify(event.type) === filter) &&
      (phase.value === "*" || event.phase === phase.value));
  update(events, list, () => {
    const opened = new Set([...events.querySelectorAll("details[open]")].map((item) => item.dataset.key));
    if (!list.length) return node("p", { class: "muted" }, "No matching conversation events.");
    return list.map((item) => node("details", { "data-key": item.key, "data-kind": classify(item.type), open: opened.has(item.key) },
      node("summary", {}, item.title, " ", node("small", {}, item.phase || "Phase not reported", " · ", item.time)),
      item.text ? output(item.text) : node("p", { class: "muted" }, "No additional detail reported.")));
  });
  $("events-note").textContent = run.events_truncated
    ? "Showing the latest 300 events from the saved transcript."
    : `${run.events.length} event(s) in the saved transcript.`;
}

async function loadArtifact(id, key, focus = false) {
  const panel = $("artifact-body");
  if (!panel) return;
  selectedArtifact = key;
  for (const control of document.querySelectorAll("[data-artifact-key]")) {
    control.setAttribute("aria-pressed", control.dataset.artifactKey === key);
  }
  for (const control of $("artifact-picker").querySelectorAll("button")) {
    control.setAttribute("aria-pressed", control.dataset.key === key);
  }
  panel.textContent = "Loading saved evidence.";
  if (focus) {
    panel.scrollIntoView({ block: "start" });
    panel.focus({ preventScroll: true });
  }
  try {
    const data = await request(`/runs/${encodeURIComponent(id)}/artifacts/${encodeURIComponent(key)}`);
    if (!panel.isConnected || selectedArtifact !== key) return;
    let text;
    let toggle = null;
    if (typeof data.rendered === "string") {
      const rendered = node("div", { class: "markdown" });
      rendered.innerHTML = data.rendered;
      const source = output(data.text);
      source.hidden = true;
      toggle = button("View source", () => {
        source.hidden = !source.hidden;
        rendered.hidden = !source.hidden;
        toggle.textContent = source.hidden ? "View source" : "View rendered";
        toggle.setAttribute("aria-pressed", String(!source.hidden));
      }, { "aria-pressed": "false" });
      text = [rendered, source];
    } else {
      text = key === "diff" ? node("pre", { class: "diff", tabindex: "0" },
        data.text.split("\n").map((line) => node("span", { class: line.startsWith("@@") ? "hunk"
          : line.startsWith("+") ? "addition" : line.startsWith("-") ? "deletion" : "" }, line)))
        : output(data.text);
    }
    const controls = key === "decisions" ? [button("Download specification and audit", () => {
      const url = URL.createObjectURL(new Blob([data.text], { type: "text/markdown;charset=utf-8" }));
      const download = link("Download", url, { download: `${id}-specification-audit.md` });
      document.body.append(download);
      download.click();
      download.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    })] : [];
    const specBlock = workspace?.id === id ? workspace.decision_card : null;
    const highlight = ["spec", "input", "decisions"].includes(key) && specBlock
      ? node("section", { class: "decision-card form-stack", "aria-label": "Specification blockage" },
        node("p", { class: "decision-reason" }, specBlock.reason),
        node("p", {}, `Options: ${specBlock.options.join(", ")}`),
        button("Open decision controls", () => {
          $("spec-decision-body").scrollIntoView({ block: "start" });
          $("spec-decision-body").querySelector("input, button")?.focus();
        })) : null;
    panel.replaceChildren(node("h3", {}, data.label), ...(highlight ? [highlight] : []),
      ...controls, ...(toggle ? [toggle] : []),
      ...[text].flat(),
      ...(data.truncated ? [node("p", { class: "muted" }, "Preview limited to 256 KiB. The full artifact is in the saved run directory.")] : []));
  } catch (error) {
    if (panel.isConnected && selectedArtifact === key) panel.textContent = error.message;
  }
}

function renderWorkspace(run) {
  workspace = run;
  update($("run-header"), [run.title, run.status, run.path, run.flow], () => [
    link("Back to runs", "#runs"),
    heading("Run workspace", run.title, `${run.path} · ${run.flow}`),
    badge(run.status),
  ]);
  update($("spec-decision-body"), [run.decision_card, run.pending_decision, run.attempts, run.policy, run.artifacts], () => [
    decisionCard(run),
    button("View specification and decision audit", () => loadArtifact(run.id, "decisions", true)),
    node("p", { class: "muted" }, run.policy.auto_repair
      ? "Automatic repair is enabled. Every repair shares the root budget and requires fresh tests and independent review."
      : "Repairs require an explicit decision. Continuation uses the saved limits."),
    node("details", {}, node("summary", {}, `${run.attempts.length} linked attempt(s)`),
      node("ul", {}, run.attempts.map((attempt) => node("li", {}, runLink(attempt, attempt.id))))),
  ]);
  const stopped = ["blocked", "failed", "interrupted", "reconcile"].includes(run.status);
  update($("stage-body"), [run.stages, run.stage_note, run.status, run.reason, run.next_action,
    run.review_findings, run.file_block, run.raise_limit, run.budget.limit, run.artifacts, run.repair], () => [
    node("ol", { class: "stages", "aria-label": "Run stages" }, run.stages.map((stage) => {
      const waiting = stage.state === "current" && run.status.startsWith("awaiting");
      const name = stage.name === "Agent review" ? "Review" : stage.name;
      const artifacts = run.artifacts.filter((artifact) => artifact.stage === name);
      return node("li", { "aria-current": ["current", "blocked"].includes(stage.state) ? "step" : null,
        "data-state": stage.state },
        node("strong", {}, stage.name),
        badge(waiting ? run.status : stage.state, waiting ? "Waiting for decision" :
          stage.state === "current" && !active.has(run.status) ? "Last reported" : stage.label),
        artifacts.length ? node("div", { class: "stage-artifacts", role: "group",
          "aria-label": `${stage.name} artifacts` }, artifacts.map(({ id, label }) =>
          button(label, () => loadArtifact(run.id, id, true), {
            "data-artifact-key": id, "aria-pressed": String(selectedArtifact === id),
          }))) : null);
    })),
    node("p", { class: "muted" }, run.stage_note),
    run.repair && run.repair.root ? definitions([
      ["Repair chain", run.repair.root],
      ["Repair attempts", `${run.repair.attempts} / ${run.repair.max_attempts}`],
      ["Cumulative premium requests", `${run.repair.premium} / ${run.repair.premium_limit}`],
      ["Cumulative runtime", `${(run.repair.runtime / 60).toFixed(1)} / ${(run.repair.runtime_limit / 60).toFixed(1)} minutes`],
    ]) : null,
    run.repair && run.repair.root
      ? link("Open root run", `#run/${run.repair.root}`) : null,
    stopped ? blockerPanel(run) : node("span"),
  ]);
  const actionKey = ["status", "reason", "next_action", "approval", "resume", "reconcile",
    "cancel", "resubmit", "repair_review", "review_findings", "reservations", "replacement", "pr_url", "new_run", "retry_of"];
  update($("action-body"), [...actionKey.map((key) => run[key]), run.budget.limit], () => [
    node("p", { class: "break" }, run.reason || run.step || "No execution recorded."),
    run.next_action ? node("p", { class: "muted" }, run.next_action) : node("span"),
    runActions(run, true),
  ]);
  update($("agents"), [run.session_agent, run.step, run.sessions, run.subagent, run.activity], () => [
    definitions([
      ["Implementing agent", run.agent], ["Last session agent", run.session_agent],
      ...(run.spec_agent ? [["Spec writer", run.spec_agent]] : []),
      ...(run.reviewer ? [["Review agent", run.reviewer]] : []),
      ...run.sessions.map((session) => [`${sessionNames[session.role]} model`,
        `${modelName(session.chosen)} → ${session.confirmed ? `answered by ${session.confirmed}` : "not answered yet"}`]),
      ["Latest subagent event", run.subagent],
    ]),
    node("details", { class: "section" }, node("summary", {}, "Recent controller activity"),
      node("ul", {}, (run.activity.length ? run.activity : ["No activity recorded."]).map((step) => node("li", {}, step)))),
  ]);
  update($("run-budget"), [run.budget, run.base_sha, run.decisions], () => [
    definitions([
      ["Measured premium requests", `${run.budget.premium}${run.budget.limit ? ` / ${run.budget.limit.premium}` : ""}${run.budget.unknown ? " + unknown" : ""}`],
      ["Recorded runtime", `${(run.budget.runtime / 60).toFixed(1)} min${run.budget.limit ? ` / ${run.budget.limit.minutes} min` : ""}`],
      ["Agent calls", run.budget.calls], ["PRs / reservations", `${run.budget.prs}${run.budget.limit ? ` / ${run.budget.limit.quota}` : ""}`],
      ["Test command", run.command], ["Base commit", run.base_sha],
    ]),
    ...(run.decisions.length ? [node("details", { class: "section" }, node("summary", {}, "Decision audit"),
      node("ul", { class: "form-stack" }, run.decisions.map((decision) => node("li", {},
        node("strong", {}, `${decision.identifier}: ${decision.action} — ${decision.outcome}`),
        node("p", {}, decision.reason),
        node("p", { class: "muted" }, `${decision.actor} · ${decision.policy} · ${decision.timestamp}`),
        node("p", {}, `Alternatives: ${decision.alternatives.join(", ") || "Saved policy"}`),
        node("p", {}, `Budget: ${decision.budget.premium_requests} premium requests; ${decision.budget.runtime_seconds.toFixed(1)} seconds`),
        node("p", {}, decision.result || "Outcome pending.")))))] : []),
  ]);
  const picker = $("artifact-picker");
  update(picker, run.artifacts, () => run.artifacts.map(({ id, label }) =>
    button(label, () => loadArtifact(run.id, id), { "data-key": id, "aria-pressed": String(selectedArtifact === id) })));
  if (!selectedArtifact) {
    const deepLink = route().artifact;
    const preferred = deepLink || (run.decision_card ? "decisions"
      : run.approval?.stage === "spec" ? "spec" : run.approval ? "diff" : "decisions");
    if (run.artifacts.some(({ id }) => id === preferred)) loadArtifact(run.id, preferred);
  }
  renderEvents(run);
}

function workspaceShell() {
  const panel = (id, title) => node("section", { class: "panel" }, node("h2", {}, title), node("div", { id }));
  const filters = node("div", { class: "fields" },
    node("label", {}, "Event type", node("select", { id: "event-filter", onchange: () => renderEvents(workspace) },
      ["*", "Messages", "Tools", "Subagents", "Errors", "Session"].map((kind) =>
        node("option", { value: kind }, kind === "*" ? "All events" : kind)))),
    node("label", {}, "Phase", node("select", { id: "phase-filter", onchange: () => renderEvents(workspace) },
      node("option", { value: "*" }, "All phases"))));
  screen.append(node("header", { id: "run-header" }, heading("Run workspace", "Loading run", "Reading saved evidence.")),
    panel("spec-decision-body", "Specification and decisions"),
    panel("stage-body", "Stage timeline"),
    node("div", { class: "workspace-grid" },
      node("div", {},
        node("section", { class: "panel" }, node("h2", {}, "Artifacts and changes"),
          node("div", { id: "artifact-picker", class: "artifact-picker" }),
          node("div", { id: "artifact-body", tabindex: "-1" }, "Select an artifact to inspect it.")),
        node("section", { class: "panel" }, node("h2", {}, "Conversation"), filters,
          node("p", { id: "events-note", class: "muted" }),
          node("div", { id: "events", class: "events" }))),
      node("div", {}, panel("action-body", "Status and actions"),
        panel("agents", "Agents and models"), panel("run-budget", "Budget and execution"))));
}

function createFields(form) {
  const { preset, template, ...fields } = formValues(form);
  fields.mode = preset === "autonomous" ? "autonomous" : "human";
  fields.agent = `${$("plugin").value}::${$("implementer").value}`;
  if (template === "spec") delete fields.approve_spec;
  return fields;
}

function policyText(form) {
  const fields = createFields(form);
  $("policy-summary").textContent = [
    fields.approve_spec ? "Spec approval required." : "No spec approval gate.",
    fields.mode === "human" ? "Candidate publication requires your approval." : "The controller may publish a draft under repository policy.",
    fields.auto_merge ? "Merge requires a separate human decision, passing CI and GitHub rules." : "The controller does not merge this run.",
    fields.auto_repair ? "Bounded repairs continue automatically within the saved cumulative budget."
      : "Repairs wait for your decision.",
  ].join(" ");
}

async function setupCreation(reuse) {
  const form = $("create-form");
  const input = (name) => form.elements.namedItem(name);
  const queue = form.querySelector('button[value="queue"]');
  queue.disabled = true;
  formReady = false;
  const template = () => {
    const prompt = input("template").value === "prompt";
    $("prompt-fields").hidden = !prompt;
    $("existing-fields").hidden = prompt;
    $("author-field").hidden = $("spec-gate").hidden = !prompt;
    input("preset").querySelector('[value="guided"]').disabled = !prompt;
    input("prompt").required = prompt;
    input("spec").required = !prompt;
    for (const key of ["prompt", "slug", "spec", "approve_spec", "spec_agent", "spec_model"]) {
      input(key).disabled = key === "spec" ? prompt : !prompt;
    }
    $("spec-model-field").hidden = !prompt;
    $("review-model-field").hidden = !input("auto_review").checked;
    input("review_model").disabled = !input("auto_review").checked;
    if (!prompt && input("preset").value === "guided") input("preset").value = "supervised";
    policyText(form);
  };
  const configChanged = () => {
    $("preflight").replaceChildren();
    policyText(form);
  };
  form.addEventListener("input", configChanged);
  input("template").addEventListener("change", template);
  input("preset").addEventListener("change", () => {
    input("approve_spec").checked = input("preset").value === "guided";
    input("auto_repair").checked = input("preset").value === "autonomous";
    template();
  });
  input("auto_merge").addEventListener("change", () => {
    if (input("auto_merge").checked) input("auto_review").checked = true;
    template();
  });
  input("auto_review").addEventListener("change", template);
  form.addEventListener("invalid", (event) => {
    const details = event.target.closest("details");
    if (details) details.open = true;
  }, true);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const control = event.submitter || queue;
    action("/spec/enqueue", { ...createFields(form), start: control.value === "start" ? "1" : "0" }, control, true);
  });
  $("check-setup").addEventListener("click", async (event) => {
    const control = event.currentTarget;
    const preflight = $("preflight");
    const fields = createFields(form);
    control.disabled = true;
    preflight.textContent = "Checking local configuration and GitHub policy.";
    try {
      const { checks } = await request("/preflight", fields);
      if (!form.isConnected || JSON.stringify(fields) !== JSON.stringify(createFields(form))) return;
      preflight.replaceChildren(node("ul", { class: "checks" }, checks.map((check) =>
        node("li", {}, badge(check.state), " · ", node("strong", {}, check.name), ` — ${check.detail}`))));
    } catch (error) {
      preflight.textContent = error.message;
    } finally {
      control.disabled = false;
    }
  });
  $("preview-spec").addEventListener("click", async () => {
    const panel = $("spec-preview");
    const path = input("spec").value;
    if (!path) { panel.textContent = "Choose a specification first."; return; }
    panel.textContent = "Loading checked-out spec.";
    try {
      const spec = await request(`/spec-preview?path=${encodeURIComponent(path)}`);
      if (path === input("spec").value) panel.replaceChildren(node("h3", {}, spec.path), output(spec.text));
    } catch (error) { panel.textContent = error.message; }
  });
  input("spec").addEventListener("input", () => $("spec-preview").replaceChildren());
  template();
  try {
    const data = await request("/setup");
    if (!form.isConnected) return;
    const option = (value, label = value) => node("option", { value }, label);
    $("available-specs").replaceChildren(...data.specs.map((path) => option(path)));
    const modelInputs = ["spec_model", "model", "review_model"].map(input);
    const chooseModel = (control, value) => {
      if (value && ![...control.options].some((item) => item.value === value)) {
        control.append(option(value, `${value} (not in the account's model list)`));
      }
      control.value = value || data.default_model;
    };
    for (const control of modelInputs) {
      control.replaceChildren(
        node("optgroup", { label: "Copilot Fusion" }, data.fusion.map(({ value, label }) => option(value, label))),
        node("optgroup", { label: "Named models" }, data.models.map((model) => option(model))));
      chooseModel(control, data.default_model);
    }
    input("command").value = data.command;
    input("allowed").value = data.allowed;
    $("detection").textContent = data.error || data.evidence.join(" ");
    const plugin = $("plugin");
    plugin.replaceChildren(...data.plugins.map(({ root, name }) => option(root, name)));
    if (!data.plugins.length) plugin.replaceChildren(option("", "No installed agent plugin found"));
    const defaultPlugin = data.plugins.find(({ agents }) => agents.includes(data.defaults.agent));
    if (defaultPlugin) plugin.value = defaultPlugin.root;
    const updateAgents = () => {
      const selected = data.plugins.find(({ root }) => root === plugin.value);
      const agents = selected?.agents || [];
      for (const [control, key] of [[$("implementer"), "agent"], [input("spec_agent"), "spec_agent"],
        [input("reviewer"), "reviewer"]]) {
        const preferred = selected?.defaults?.[key];
        control.replaceChildren(...(preferred ? [preferred] : agents).map((agent) => option(agent)));
        if (!preferred && agents.includes(data.defaults[key])) control.value = data.defaults[key];
      }
    };
    plugin.addEventListener("change", updateAgents);
    updateAgents();
    if (reuse) {
      const run = await request(`/runs/${encodeURIComponent(reuse)}`);
      if (!form.isConnected) return;
      input("template").value = run.spec_agent ? "prompt" : "spec";
      input("preset").value = run.mode === "autonomous" ? "autonomous" : "supervised";
      input("auto_repair").checked = run.policy.auto_repair;
      for (const session of run.sessions) {
        chooseModel(input(session.role === "implement" ? "model" : `${session.role}_model`), session.chosen);
      }
      input("auto_review").checked = run.sessions.some(({ role }) => role === "review");
      input("command").value = run.command;
      input("allowed").value = run.allowed;
      if (data.plugins.some(({ root }) => root === run.plugin)) {
        plugin.value = run.plugin;
        updateAgents();
        $("implementer").value = run.agent;
        if (run.spec_agent) input("spec_agent").value = run.spec_agent;
      }
      if (run.spec_agent) {
        const prompt = await request(`/runs/${encodeURIComponent(reuse)}/artifacts/prompt`);
        if (!form.isConnected) return;
        input("prompt").value = prompt.text;
        input("approve_spec").checked = true;
      } else {
        input("spec").value = run.path;
        notice("The new run will use the current spec at this path. Preview it before queueing.");
      }
    }
    template();
    formReady = data.plugins.length > 0;
    queue.disabled = !formReady;
    if (!formReady) notice("Install or configure a Copilot agent plugin before queueing work.", true);
  } catch (error) {
    if (form.isConnected) notice(error.message, true);
  }
  syncControls();
}

function navigate() {
  const current = route();
  const destination = current.screen === "run" ? "runs" : current.screen;
  for (const view of ["overview", "runs", "inbox", "onboarding"]) {
    if (view === destination) $(`nav-${view}`).setAttribute("aria-current", "page");
    else $(`nav-${view}`).removeAttribute("aria-current");
  }
  selectedArtifact = "";
  workspace = undefined;
  screen.replaceChildren();
  if (current.screen === "run") {
    workspaceShell();
  } else if (current.screen === "new") {
    screen.append($("create-template").content.cloneNode(true));
    setupCreation(current.reuse);
  } else {
    const titles = {
      overview: ["Operations", "Mission Control", "Supervise the specification-to-PR lifecycle on this target."],
      runs: ["Run history", "Runs", "Filter open and historical work. Newest runs appear first."],
      inbox: ["Operator decisions", "Inbox", "Review approval gates, blockers, and interrupted work in one place."],
      onboarding: ["Repository evolution", "Onboarding", "Inspect findings, delivery progress, and recorded pilot outcomes for this target."],
    };
    screen.append(heading(...titles[current.screen]));
    if (current.screen === "runs") {
      screen.append(node("div", { class: "fields" },
        node("label", {}, "Search runs", node("input", { type: "search", value: filters.search,
          oninput: (event) => { filters.search = event.target.value; renderOverview("runs"); } })),
        node("label", {}, "Status", node("select", { onchange: (event) => {
          filters.status = event.target.value; renderOverview("runs");
        } }, Object.entries({ all: "All runs", active: "Active", attention: "Needs attention",
          history: "History", ...labels }).filter(([key]) => !["passed", "detected", "unverified"].includes(key))
          .map(([value, name]) => node("option", { value, selected: value === filters.status }, name))))));
    }
    screen.append(node("div", { id: "results", class: "form-stack" }, node("p", {},
      current.screen === "onboarding" ? "Loading onboarding records." : "Loading saved runs.")));
    if (current.screen !== "onboarding") renderOverview(current.screen);
  }
  refresh();
}

$("lane").addEventListener("click", (event) => {
  if (!overview) return;
  action(overview.enabled ? "/spec/pause" : "/spec/enable", {}, event.currentTarget);
});
document.querySelector(".skip").addEventListener("click", (event) => {
  event.preventDefault();
  $("content").focus();
});
window.addEventListener("hashchange", () => {
  navigate();
  $("content").focus();
});
navigate();
setInterval(() => {
  if (document.visibilityState === "visible") refresh();
}, 2500);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") refresh();
});
