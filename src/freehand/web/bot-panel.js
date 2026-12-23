// Text edits stay in this conversation's settings. Only a skill can be added to the message draft.
"use strict";
(() => {
  const tr = (en, zh) => document.documentElement.lang === "zh-CN" ? (zh || en) : en;
  const request = (sid, body) => api(`/api/sessions/${sid}/bot`, body);
  let active = null;
  const skillsOpen = new Set();
  const pending = new Map();

  // An editor can disappear while its debounce or request is still pending. Keep the last edit with its session.
  async function save(id) {
    const edit = pending.get(id);
    if (!edit) return;
    clearTimeout(edit.timer);
    if (edit.saving) {
      await edit.saving;
      if (pending.get(id) === edit && edit.text !== edit.sent) return save(id);
      return;
    }
    const { sid, key, text } = edit;
    edit.sent = text;
    const body = JSON.stringify({ action: key, text });
    edit.saving = fetch(`/api/sessions/${sid}/bot`, {
      method: "POST", headers: { ...window.freehandAuthHeaders(), "Content-Type": "application/json" },
      body, keepalive: new Blob([body]).size < 50000,
    }).then(readResponse).then(() => {
      if (edit.text === text) pending.delete(id);
      edit.error.textContent = "";
    }).catch((e) => {
      edit.error.textContent = tr("Not saved: ", "未保存：") + e.message;
    }).finally(() => { edit.saving = null; });
    await edit.saving;
  }

  function flush(sid) {
    return Promise.all([...pending.keys()].filter(id => !sid || pending.get(id).sid === sid).map(save));
  }
  addEventListener("pagehide", () => flush());
  document.addEventListener("visibilitychange", () => { if (document.hidden) flush(); });

  const button = (label, fn, cls = "") => {
    const b = el("button", `btn ${cls}`.trim(), label);
    b.type = "button";
    b.addEventListener("click", fn);
    return b;
  };

  const statusText = (s) => {
    if (!s.configured) return tr("Not set", "未设置");
    if (s.paused) return tr("Paused", "已暂停");
    if (s.running) return tr("Running", "运行中");
    if (s.due) return s.trigger === "event" ? tr("Waiting for event", "等待事件触发") : tr("Waiting", "等待唤醒");
    return tr("Completed", "已完成");
  };
  const date = (stamp) => stamp ? new Date(stamp * 1000).toLocaleString(document.documentElement.lang) : "—";

  async function open(body, sid) {
    body.classList.add("bot-panel");
    if (!sid) {
      body.replaceChildren(panelEmpty("skill", tr("No conversation yet", "尚未开始对话"),
        tr("Start a conversation first, then turn on Bot mode for it here.",
          "先开始一条对话，再在这里为它开启 Bot 模式。")));
      return;
    }
    const live = () => body.isConnected && view.session === sid && view.drawer === "workbench";
    const error = el("div", "bot-error");
    error.setAttribute("role", "alert");
    let data = null, seq = 0;
    const current = { sid, body };
    active = current;
    const mine = () => active === current && live();

    async function act(payload) {
      const token = ++seq;
      try {
        await flush(sid);
        const next = await request(sid, payload);
        if (token !== seq || !mine()) return;
        data = next;
        error.textContent = "";
        if (payload.action.startsWith("skill-")) body.querySelector("[data-module=skill]").replaceWith(skillModule());
        else draw();
      } catch (e) {
        if (token === seq && mine()) error.textContent = e.message;
      }
    }

    function editor(key, label, placeholder, rows) {
      const id = `${sid}:${key}`;
      const box = el("label", "bot-editor");
      box.dataset.module = key;
      const area = el("textarea", "bot-input");
      area.rows = rows;
      area.placeholder = placeholder;
      area.setAttribute("aria-label", label);
      const draft = pending.get(id);
      area.value = draft?.text ?? data[key];
      const warning = draft?.error || el("span", "bot-error");
      warning.setAttribute("role", "alert");
      area.addEventListener("input", () => {
        const edit = pending.get(id) || { sid, key, error: warning };
        clearTimeout(edit.timer);
        edit.text = area.value;
        pending.set(id, edit);
        edit.timer = setTimeout(() => save(id), 350);
      });
      area.addEventListener("blur", () => save(id));
      box.append(el("span", "bot-module-name", label), area, warning);
      return box;
    }

    // A slash command belongs where the caret is: it composes with whatever is already typed instead of replacing it.
    function addDraftCommand(snippet) {
      const value = input.value;
      const start = input.selectionStart ?? value.length, end = input.selectionEnd ?? start;
      const before = value.slice(0, start), after = value.slice(end);
      const gap = (c) => Boolean(c) && !/\s/.test(c);
      const piece = (gap(before.at(-1)) ? " " : "") + snippet + (after ? (gap(after[0]) ? " " : "") : " ");
      setInput(before + piece + after, before.length + piece.length);
      grow();
      keepDraft();
      input.focus();
      toast(tr("Added to the draft. Nothing was sent.", "已加入草稿，尚未发送。"));
    }

    function skillModule() {
      const pinned = new Set(data.skills);
      const box = el("details", "bot-module");
      box.dataset.module = "skill";
      box.open = skillsOpen.has(sid);
      box.addEventListener("toggle", () => box.open ? skillsOpen.add(sid) : skillsOpen.delete(sid));
      const summary = el("summary", "");
      const count = tr(`${pinned.size} ${pinned.size === 1 ? "skill" : "skills"}`, `${pinned.size} 项`);
      summary.append(el("span", "bot-module-name", tr("Skills", "技能管理")),
        el("span", "bot-module-meta", count), icon("chev"));
      box.append(summary);
      const list = el("div", "bot-skills");
      if (!data.offered.length) list.append(el("p", "bot-hint", tr("No skills are available here.", "当前没有可用技能。")));
      for (const s of data.offered) {
        const on = pinned.has(s.name);
        const row = el("div", `bot-skill${on ? " pinned" : ""}`);
        row.dataset.skill = s.name;
        const info = el("div", "bot-skill-info");
        const name = el("span", "bot-skill-name", s.name);
        name.title = s.description || s.name;
        info.append(name, el("span", "bot-skill-desc", s.description || ""));
        const actions = el("div", "bot-actions");
        const pin = button(on ? tr("Unpin", "取消固定") : tr("Pin", "固定"),
          () => act({ action: on ? "skill-unpin" : "skill-pin", name: s.name }));
        pin.setAttribute("aria-pressed", String(on));
        const use = button(tr("Add to draft", "加入草稿"), () => addDraftCommand(`/${s.name}`));
        use.title = tr(`Add /${s.name} to the message box at the cursor; it is not sent`,
          `在输入框光标处加入 /${s.name}，不会发送`);
        actions.append(use, pin);
        row.append(info, actions);
        list.append(row);
      }
      box.append(list,
        el("p", "bot-hint", tr("Pinned skills stay with this conversation; the skill itself is unchanged.",
          "固定只影响这条对话的列表，不修改或删除技能本体。")));
      return box;
    }

    function scheduleModule() {
      const s = data.schedule || { configured: false };
      const row = el("button", "bot-module bot-schedule");
      row.type = "button";
      row.dataset.module = "schedule";
      const line = el("span", "bot-schedule-line");
      line.append(el("span", "bot-module-name", tr("Routine task", "例行任务")),
        el("span", "bot-module-meta", statusText(s)), icon("chev"));
      row.append(line);
      if (s.configured && s.due) {
        row.append(el("span", "bot-schedule-detail",
          `${s.trigger === "event" ? tr("Next check", "下次检测") : tr("Next wake", "下次唤醒")} · ${date(s.due)}`));
      }
      row.title = tr("Open this conversation's Scheduled tasks", "打开当前对话的定时任务");
      row.setAttribute("aria-label", `${tr("Routine task", "例行任务")} · ${statusText(s)}`);
      row.addEventListener("click", () => {
        if (!mine()) return;
        const panels = window.freehandPanels;
        if (panels) panels.openPanel("scheduler");
      });
      return row;
    }

    function draw() {
      if (!mine()) return;
      const enabled = Boolean(data.enabled);
      const title = data.title || view.state?.title || tr("New conversation", "新建会话");
      const head = el("div", "bot-head");
      const name = el("strong", "bot-name", title);
      name.title = title;
      const toggle = el("button", "bot-switch");
      toggle.type = "button";
      toggle.setAttribute("role", "switch");
      toggle.setAttribute("aria-checked", String(enabled));
      toggle.setAttribute("aria-label", tr("Bot mode", "Bot 模式"));
      const track = el("span", "bot-switch-track");
      track.append(el("span", "bot-switch-knob"));
      toggle.append(el("span", "bot-switch-label", tr("Bot mode", "Bot 模式")), track);
      toggle.addEventListener("click", () => act({ action: "set-enabled", enabled: !enabled }));
      head.append(name, toggle);
      const nodes = [error, head];
      if (!enabled) {
        nodes.push(el("p", "bot-entry", tr(
          "Bot mode is off for this conversation. Turn it on to keep duties, memories, pinned skills and a "
          + "routine task shortcut here.",
          "当前对话未开启 Bot 模式。开启后在这里管理本条对话的工作职责、记忆、技能和例行任务入口。")));
        body.replaceChildren(...nodes);
        return;
      }
      nodes.push(
        editor("duty", tr("Duties", "工作职责"), tr("Responsibilities", "这条对话负责什么？"), 4),
        editor("memory", tr("Memory", "记忆"), tr("Notes and preferences", "记录偏好和注意事项"), 6),
        skillModule(), scheduleModule());
      body.replaceChildren(...nodes);
    }

    body.replaceChildren(error);
    body.append(el("p", "bot-hint", tr("Loading…", "加载中…")));
    try {
      const token = ++seq;
      await flush(sid);
      const first = await request(sid, { action: "get" });
      if (token !== seq || !mine()) return;
      data = first;
      draw();
    } catch (e) {
      if (mine()) body.replaceChildren(panelEmpty("skill", tr("Bot", "Bot"), e.message));
    }
  }

  // The title shown beside the switch is the conversation's own: keep it in step with a rename in this or another tab.
  addEventListener("freehand-state", () => {
    if (!active || active.sid !== view.session || !active.body.isConnected) return;
    const name = active.body.querySelector(".bot-name");
    if (!name) return;
    const title = view.state?.title || name.textContent;
    name.textContent = title;
    name.title = title;
  });

  window.freehandBotPanel = { open };
})();
