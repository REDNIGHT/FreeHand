// A wake belongs to one existing conversation. Never retarget a pending edit after a session switch.
"use strict";
(() => {
  const tr = (en, zh) => document.documentElement.lang.startsWith("zh") ? zh : en;
  const request = (action, data = {}) => api(`/api/scheduler/${action}`, data);
  const status = (s) => ({
    queued: tr("Waiting for an idle conversation", "等待对话空闲"), start: tr("Starting", "启动中"),
    running: tr("Running", "运行中"), success: tr("Completed", "已完成"), failed: tr("Failed", "失败"),
    authorize: tr("Review and save to enable", "请重新确认并启用"),
    timeout: tr("Timed out", "超时"), unknown: tr("Outcome unknown", "结果不明"),
    interrupted: tr("Interrupted", "已中断"), budget: tr("Daily budget reached", "达到每日预算"),
    skip: tr("Skipped", "已跳过"), busy: tr("Busy · skipped", "对话忙碌，已跳过"),
    stopped: tr("Stopped", "已停止"), wake: tr("Next wake scheduled", "已安排下次唤醒"),
    pause: tr("Needs input", "等待用户决定"), complete: tr("Goal reached", "目标已完成"),
    invalid: tr("Missing or invalid decision", "未给出有效唤醒决定"),
  })[s] || "—";
  function planStatus(plan, active) {
    if (plan.state === "unconfirmed") return status("authorize");
    if (plan.state === "paused") return tr("Paused", "已暂停");
    if (active) return status(active);
    if (!plan.due) return tr("Completed", "已完成");
    return tr("Waiting", "等待唤醒");
  }
  const date = (stamp) => stamp ? new Date(stamp * 1000).toLocaleString(document.documentElement.lang) : "—";
  const heading = (value) => el("strong", "", value);
  const hint = (value) => el("div", "wake-hint", value);
  const button = (label, fn, style = "") => {
    const node = el("button", `btn ${style}`, label);
    node.type = "button";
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
  // This is part of the visible, editable wake message, not a harness instruction or a new model tool.
  function agreement() {
    return tr("At the end, give one scheduling decision with a short reason. Example:",
      "请在最终回复末尾给出一个调度决定，附简短原因。格式示例：")
      + '\n<schedule>{"action":"wake","after_minutes":30,"reason":"' + tr("Check again", "稍后复查")
      + '"}</schedule>\n' + tr("wake: after_minutes ≥ 1 or at (ISO with timezone), up to 366 days.",
        "wake：after_minutes 至少 1 分钟，或用 at 指定带时区的 ISO 时间，最远 366 天。")
      + tr(" Otherwise use complete (done), pause (ask me)", "也可用 complete（结束）、pause（等我决定）")
      + tr(" with only action and reason.", "，这些决定只包含 action 和 reason。");
  }

  let markers = {};
  function mark(name, sid) {
    if (!markers[sid]) return;
    const clock = el("button", "wake-marker", "◷");
    clock.title = tr("Next wake: ", "下次唤醒：") + date(markers[sid]);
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
        const title = tr("Scheduled tasks", "定时任务");
        const ok = ["success", "complete", "wake"].includes(item.status);
        if (document.hidden || !document.hasFocus()) ended(item.sid, title, status(item.status), ok);
        else toast(`${title} · ${status(item.status)}`, [tr("Open", "打开"), () => guard(openSession)(item.sid)],
          ok ? "done" : null);
      }
    } catch { /* Retry with the next heartbeat. */ }
  }

  async function open(body, sid) {
    body.classList.add("wake-panel");
    if (!sid) {
      body.replaceChildren(heading(tr("No conversation yet", "尚未开始对话")),
        hint(tr("Start a conversation to schedule a wake.", "开始对话后，可以为当前对话设置自动唤醒计划。")));
      return;
    }
    const active = () => body.isConnected && view.session === sid && view.drawer === "workbench";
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
        const locked = view.state?.input_locked;
        const snapshot = JSON.stringify([locked, state]);
        if (!editing && previous === snapshot && action === "get" && !error.textContent) return;
        previous = snapshot;
        editing = false;
        error.textContent = state.error;
        plan = state.plan;
        body.replaceChildren(error);
        if (locked) body.append(hint(tr("Input locked. Unlock to re-enable scheduled tasks manually.",
          "当前对话已禁止输入，定时任务已禁用。解除后可手动重新启用。")));
        if (plan) show(locked);
        else if (!locked) body.append(heading(tr("No wake scheduled", "当前对话暂无任务")),
          hint(tr("Schedule a message to continue this conversation.", "定时发送消息，继续当前对话。")),
          row(button(tr("Create schedule", "创建定时任务"), edit, "ink")));
        if (action !== "get") notices();
      } catch (e) {
        if (active() && token === seq) {
          error.textContent = e.message;
          if (!body.contains(error)) body.replaceChildren(error);
        }
      } finally {
        pending--;
        if (active() && !pending) scheduleRefresh();
      }
    }
    function show(locked) {
      const s = plan.spec, latest = plan.runs[0], running = latest && !latest.finished;
      const unconfirmed = plan.state === "unconfirmed";
      const label = planStatus(plan, running && latest.status);
      const card = el("section", "wake-card");
      card.append(heading(label));
      if (plan.due) card.append(hint(tr("Next wake", "下次唤醒")),
        el("div", "wake-date", date(plan.due)));
      if (plan.reason) card.append(el("div", "raw", tr("AI decision: ", "AI 判断：") + plan.reason));
      card.append(hint(tr("Wake message", "唤醒消息")), el("div", "raw", s.prompt));
      if (unconfirmed) card.append(hint(tr("Edit and save before this plan can use the conversation’s permissions.",
        "此计划尚未授权使用普通对话权限，不会执行。请编辑并重新保存。")));
      body.append(card);
      body.append(hint([s.skip ? tr("Skip if busy", "忙碌时跳过") : tr("Wait if busy", "忙碌时等待"),
        s.auto ? tr("AI scheduling", "AI 自主续行") : tr("One wake", "唤醒一次"),
        `${tr("Calls today", "今日调用")} ${plan.used}/${plan.budget}`].join(" · ")));
      const actions = row();
      if (!locked && !running && !unconfirmed) {
        actions.append(button(tr("Wake now", "立即唤醒"), () => load("run"), "ink"));
      }
      if (plan.due || (running && plan.state !== "paused")) {
        actions.append(button(tr("Pause", "暂停"), () => load("pause")));
      }
      if (!locked && !running) actions.append(button(tr("Edit", "编辑"), edit),
        button(tr("Delete", "删除"), () => {
          if (confirm(tr("Delete this plan and history? The conversation stays.",
            "删除计划和执行记录？当前对话保留。"))) {
            return load("delete");
          }
        }, "danger"));
      body.append(actions);
      if (running) body.append(hint(tr("Pausing doesn't interrupt a turn already underway.", "暂停不会打断已开始的模型执行。")));
      if (latest) {
        const history = el("section", "wake-section");
        history.append(heading(tr("Recent activity", "最近记录")));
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
      const prompt = field("prompt", tr("Wake message", "唤醒消息"), "textarea", s.prompt || "");
      prompt.rows = 3;
      prompt.placeholder = tr("Continue the previous work…", "继续之前的工作…");
      prompt.required = true;
      const kind = field("kind", tr("Trigger", "触发方式"), "select");
      kind.add(new Option(tr("After a delay", "一段时间后"), "delay"));
      kind.add(new Option(tr("At a time", "指定时间"), "once"));
      kind.value = s.kind || "delay";
      kind.required = true;
      const interval = field("interval", tr("Minutes", "延迟 · 分钟"), "number", s.kind === "delay" ? s.interval / 60 : 30);
      interval.min = 1;
      const when = new Date((s.at || 0) * 1000);
      const at = field("at", tr("Local time", "当地时间") + ` · ${Intl.DateTimeFormat().resolvedOptions().timeZone}`,
        "datetime-local", s.at ? new Date(+when - when.getTimezoneOffset() * 60000).toISOString().slice(0, 16) : "");
      const skip = field("skip", tr("Skip if the conversation is busy", "对话忙碌时跳过本次触发"), "checkbox", s.skip ?? true);
      const behavior = hint("");
      form.append(behavior);
      const auto = field("auto", tr("Let AI schedule the next wake", "允许 AI 自主决定下次唤醒"), "checkbox", s.auto ?? true);
      const protocol = field("agreement", tr("Added to your wake message", "追加至唤醒消息的续行约定"), "textarea",
        s.agreement || agreement());
      protocol.rows = 5;
      const details = el("details", "wake-protocol");
      details.append(el("summary", "", tr("Review scheduling instructions", "查看或编辑续行约定")), protocol.parentElement);
      form.append(details);
      form.append(hint(tr("The local service must be running. Tasks use this conversation’s permissions and folder.",
        "本地服务运行时，按当前对话权限自动发送消息，直接在原工作目录中执行。")));
      const save = el("button", "btn ink", tr("Save and enable", "保存并启用"));
      save.type = "submit";
      form.append(row(button(tr("Cancel", "取消"), () => load()), save));
      function visibility() {
        for (const [f, show] of [[interval, kind.value === "delay"], [at, kind.value === "once"],
          [protocol, auto.checked]]) {
          f.parentElement.hidden = f.disabled = !show;
          f.required = show;
        }
        details.hidden = !auto.checked;
        behavior.textContent = !skip.checked ? tr("Wait for up to 10 minutes.", "等待空闲，最多 10 分钟。")
          : kind.value === "once" ? tr("Skip once, then pause.", "跳过后暂停，不补发。")
          : tr("Check again after one interval.", "跳过后等待下一个间隔。");
      }
      kind.onchange = skip.onchange = auto.onchange = visibility;
      visibility();
      form.onsubmit = async (e) => {
        e.preventDefault();
        if (save.disabled || !active()) return;
        const instant = new Date(at.value);
        if (kind.value === "once" && instant.getHours() !== Number(at.value.slice(11, 13))) {
          error.textContent = tr("Invalid local time", "当地时间不存在，请重新选择"); return;
        }
        save.disabled = true;
        await load("save", { kind: kind.value, prompt: prompt.value, auto: auto.checked, skip: skip.checked,
          interval: 60 * interval.valueAsNumber, at: +instant / 1000,
          agreement: auto.checked ? protocol.value : "", confirm: "conversation" });
        save.disabled = false;
      };
      error.textContent = "";
      body.replaceChildren(heading(tr("Schedule this conversation", "当前对话的定时任务")), error, form);
      prompt.focus();
    }
    body.addEventListener("input-mode", () => {
      if (editing) {
        const locked = view.state?.input_locked;
        body.querySelector(".wake-form button[type=submit]").disabled = locked;
        error.textContent = locked ? tr("Input locked. Scheduling is disabled.", "禁止输入时无法启用定时任务。") : "";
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
