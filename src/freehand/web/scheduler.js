// A wake belongs to one existing conversation. Never retarget a pending edit after a session switch.
"use strict";
(() => {
  const { tr } = window.freehandI18n;
  const request = (action, data = {}) => api(`/api/scheduler/${action}`, data);
  const status = (s) => ({
    queued: tr("Waiting for an idle conversation"),
    running: tr("Running"), success: tr("Succeeded"), failed: tr("Failed"),
    interrupted: tr("Interrupted"), unsaved: tr("Result not saved"),
    skip: tr("Skipped"), busy: tr("Busy · skipped"),
    stopped: tr("Stopped"), wake: tr("Next wake scheduled"),
    pause: tr("Needs input"), complete: tr("Goal reached"),
    invalid: tr("Missing or invalid decision"),
  })[s] || "—";
  function planStatus(plan, active) {
    if (plan.state === "paused") return tr("Paused");
    if (active) return status(active);
    if (!plan.due) return tr("Done");
    return tr("Waiting for next wake");
  }
  const date = (stamp) => stamp ? new Date(stamp * 1000).toLocaleString(document.documentElement.lang) : "—";
  const heading = (value) => el("strong", "", value);
  const hint = (value) => el("div", "wake-hint", value);
  const button = (glyph, label, fn, style = "") => {
    const node = panelButton(glyph, label, `btn ${style}`);
    node.onclick = guard(async () => {
      node.disabled = true;
      try { await fn(); } finally { node.disabled = false; }
    });
    return node;
  };
  const row = (...nodes) => {
    const box = el("div", "wake-row");
    box.append(...nodes);
    return box;
  };
  let markers = {};
  function mark(name, sid) {
    if (!markers[sid]) return;
    const clock = el("button", "wake-marker", "◷");
    clock.title = tr("Next wake: ") + date(markers[sid]);
    clock.type = "button";
    clock.setAttribute("aria-label", clock.title);
    clock.onclick = guard(async (e) => {
      e.stopPropagation();
      if (view.session !== sid) await openSession(sid);
      if (view.session === sid) window.freehandPanels.openPanel("scheduler");
    });
    name.prepend(clock);
  }
  async function notices() {
    try {
      const result = await request("notices");
      if (JSON.stringify(markers) !== JSON.stringify(result.markers)) {
        markers = result.markers;
        if (view.overview) drawSessions();
      }
      for (const item of result.notices) {
        const title = tr("Scheduled tasks");
        const ok = ["success", "complete", "wake"].includes(item.status);
        if (document.hidden || !document.hasFocus()) ended(item.sid, title, status(item.status), ok);
        else toast(`${title} · ${status(item.status)}`, [tr("Open"), () => guard(openSession)(item.sid)],
          ok ? "done" : null);
      }
    } catch { /* Retry with the next heartbeat. */ }
  }

  async function open(body, sid) {
    body.classList.add("wake-panel");
    if (!sid) {
      body.replaceChildren(heading(tr("No conversation started")),
        hint(tr("Start a conversation to schedule a wake.")));
      return;
    }
    const active = () => body.isConnected && view.session === sid && view.drawer === "workbench";
    function lockReason() {
      if (view.state?.workflow_stage && !view.state.workflow_pinned) {
        return tr("Only pinned conversations can schedule tasks in a workflow.");
      }
      if (!view.state?.input_locked) return "";
      return editing ? tr("Scheduling is unavailable while sending is disabled.")
        : tr("Sending disabled. Allow sending before re-enabling scheduled tasks.");
    }
    const error = el("div", "wake-error");
    error.setAttribute("role", "alert");
    let plan, editing = false, previous, seq = 0, pending = 0;
    let timer;
    async function load(action = "get", data = {}) {
      const token = ++seq;
      pending++;
      try {
        const state = await request(action, { session: sid, revision: plan?.revision, ...data });
        if (!active() || token !== seq) return;
        const reason = lockReason();
        const snapshot = JSON.stringify([reason, state]);
        if (!editing && previous === snapshot && action === "get" && !error.textContent) return;
        previous = snapshot;
        editing = false;
        error.textContent = state.error;
        plan = state.plan;
        body.replaceChildren(error);
        if (reason) body.append(hint(reason));
        if (plan) show(Boolean(reason));
        else if (!reason) body.append(heading(tr("No wake scheduled")),
          hint(tr("Schedule a message to continue this conversation.")),
          row(button("plus", tr("Create schedule"), edit, "ink")));
        if (action !== "get") notices();
      } catch (e) {
        if (active() && token === seq) {
          error.textContent = e.message;
          if (action === "get" || !body.contains(error)) body.replaceChildren(error);
        }
      } finally {
        pending--;
        if (active() && !pending) scheduleRefresh();
      }
    }
    function show(locked) {
      const s = plan.spec, latest = plan.runs[0], running = latest && !latest.finished;
      const label = planStatus(plan, running && latest.status);
      const card = el("section", "wake-card");
      card.append(heading(label));
      if (plan.state === "paused" && latest?.status === "unsaved") {
        card.append(el("div", "wake-error", tr("Result not saved. Check the conversation before sending again.")));
      }
      if (plan.due) card.append(hint(tr("Next wake")),
        el("div", "wake-date", date(plan.due)));
      if (plan.reason) card.append(el("div", "raw", tr("AI decision: ") + plan.reason));
      card.append(hint(tr("Wake message")), el("div", "raw", s.prompt));
      body.append(card);
      body.append(hint([s.skip ? tr("Skip if busy") : tr("Wait if busy"),
        s.auto ? tr("AI scheduling") : tr("One wake")].join(" · ")));
      const actions = row();
      if (!locked && !running) {
        actions.append(button("play", tr("Wake now"), () => load("run"), "ink"));
      }
      if (plan.due || (running && plan.state !== "paused")) {
        actions.append(button("pause", tr("Pause"), () => load("pause")));
      }
      if (!locked && !running) actions.append(button("pencil", tr("Edit"), edit),
        button("trash", tr("Delete"), () => {
          if (confirm(tr("Delete this plan and history? The conversation stays."))) {
            return load("delete");
          }
        }, "danger"));
      body.append(actions);
      if (running) body.append(hint(tr("Pausing doesn't interrupt a turn already underway.")));
      if (latest) {
        const history = el("section", "wake-section");
        history.append(heading(tr("Recent activity")));
        for (const run of plan.runs) history.append(row(hint(date(run.queued)), el("span", "", status(run.status))));
        body.append(history);
      }
    }
    function edit() {
      seq++;
      editing = true;
      const s = plan?.spec || {}, form = el("form", "wake-form");
      const field = (name, label, type, value) => {
        const box = el("label"), f = el(["textarea", "select"].includes(type) ? type : "input");
        f.name = name;
        if (f.tagName === "INPUT") f.type = type;
        if (type === "checkbox") { f.checked = !!value; box.append(f, label); }
        else { f.value = value ?? ""; box.append(label, f); }
        form.append(box);
        return f;
      };
      const prompt = field("prompt", tr("Wake message"), "textarea", s.prompt || "");
      prompt.rows = 3;
      prompt.placeholder = tr("Continue the previous work…");
      prompt.required = true;
      const kind = field("kind", tr("Trigger"), "select");
      kind.add(new Option(tr("After a delay"), "delay"));
      kind.add(new Option(tr("At a time"), "once"));
      kind.value = s.kind || "delay";
      kind.required = true;
      const interval = field("interval", tr("Minutes"), "number", s.kind === "delay" ? s.interval / 60 : 30);
      interval.min = 1;
      const when = new Date((s.at || 0) * 1000);
      const at = field("at", tr("Local time") + ` · ${Intl.DateTimeFormat().resolvedOptions().timeZone}`,
        "datetime-local", s.at ? new Date(+when - when.getTimezoneOffset() * 60000).toISOString().slice(0, 16) : "");
      const skip = field("skip", tr("Skip if the conversation is busy"), "checkbox", s.skip ?? true);
      const behavior = hint("");
      form.append(behavior);
      const auto = field("auto", tr("Let AI schedule the next wake"), "checkbox", s.auto ?? true);
      form.append(hint(tr(
        "The local service must be running. Tasks use this conversation’s permissions and folder.")));
      const save = panelButton("save", tr("Save and enable"), "btn ink");
      save.type = "submit";
      form.append(row(button("close", tr("Cancel"), () => load()), save));
      function visibility() {
        for (const [f, show] of [[interval, kind.value === "delay"], [at, kind.value === "once"]]) {
          f.parentElement.hidden = f.disabled = !show;
          f.required = show;
        }
        behavior.textContent = !skip.checked ? tr("Wait for up to 10 minutes.")
          : kind.value === "once" ? tr("Skip once, then pause.")
          : tr("Check again after one interval.");
      }
      kind.onchange = skip.onchange = visibility;
      visibility();
      form.onsubmit = async (e) => {
        e.preventDefault();
        if (save.disabled || !active()) return;
        const instant = new Date(at.value);
        if (kind.value === "once" && instant.getHours() !== Number(at.value.slice(11, 13))) {
          error.textContent = tr("Invalid local time"); return;
        }
        save.disabled = true;
        await load("save", { kind: kind.value, prompt: prompt.value, auto: auto.checked, skip: skip.checked,
          interval: 60 * interval.valueAsNumber, at: +instant / 1000,
          language: document.documentElement.lang.startsWith("zh") ? "zh" : "en", confirm: "conversation" });
        save.disabled = false;
      };
      error.textContent = "";
      body.replaceChildren(heading(tr("Schedule this conversation")), error, form);
      prompt.focus();
    }
    body.addEventListener("input-mode", () => {
      if (editing) {
        const reason = lockReason();
        body.querySelector(".wake-form button[type=submit]").disabled = Boolean(reason);
        error.textContent = reason;
      }
      else if (active()) load();
    });
    await load();
    async function refresh() {
      if (!active()) return;
      if (editing || pending || document.hidden) {
        timer = setTimeout(refresh, 3000);
        return;
      }
      await load();
    }
    function scheduleRefresh() {
      const running = plan?.runs.some((run) => !run.finished);
      const soon = plan?.due && plan.due * 1000 < Date.now() + 10000;
      clearTimeout(timer);
      timer = setTimeout(refresh, running || soon ? 1500 : 10000);
    }
  }
  window.freehandScheduler = { open, mark, planStatus };
  setInterval(notices, 10000);
  setTimeout(notices, 1500);
})();
