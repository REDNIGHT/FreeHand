// Bot mode of the open conversation: a switch and four small modules. Nothing here sends a message or calls a model;
// duties, memories and skills reach the message box only when the person adds them to the draft, and the routine task
// row only opens the conversation's own Scheduled tasks tab for reading.
"use strict";
(() => {
  const tr = (en, zh) => document.documentElement.lang === "zh-CN" ? (zh || en) : en;
  const request = (sid, body) => api(`/api/sessions/${sid}/bot`, body);
  let active = null;
  const folded = new Map();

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
    let editingDuty = false, dutyDraft = "";
    let editingMemory = null, memoryDraft = "", newMemory = "";
    // The four modules keep what the person unfolded in this tab, per conversation, so a redraw or reopening does not
    // collapse them.
    const seen = folded.get(sid) || {};
    folded.set(sid, seen);
    const isOpen = (key) => seen[key] ?? key === "duty";
    const remember = (key, open) => { seen[key] = open; };
    let current = { sid, body, seq };
    active = current;
    const mine = () => active === current && live();

    async function act(payload) {
      const token = ++seq;
      try {
        const next = await request(sid, payload);
        if (token !== seq || !mine()) return false;
        data = next;
        error.textContent = "";
        draw();
        return true;
      } catch (e) {
        if (token === seq && mine()) {
          error.textContent = e.message;
          if (data) draw(); else body.replaceChildren(error, el("p", "bot-hint", e.message));
        }
        return false;
      }
    }

    function module(key, title, hint = "") {
      const box = el("details", "bot-module");
      box.dataset.module = key;
      box.open = isOpen(key);
      // Programmatic `details.open =` still queues a toggle event; the event is the one source of truth.
      box.addEventListener("toggle", () => remember(key, box.open));
      const summary = el("summary", "");
      const meta = el("span", "bot-module-meta", hint);
      summary.append(el("span", "bot-module-name", title), meta, icon("chev"));
      box.append(summary);
      return [box, meta];
    }

    const added = () => toast(tr("Added to the draft. Nothing was sent.", "已加入草稿，尚未发送。"));

    function addDraftText(text) {
      if (!text) return;
      putInInput(text);
      keepDraft();
      input.focus();
      added();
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
      added();
    }

    function dutyModule() {
      const [box] = module("duty", tr("Duties", "工作职责"),
        data.duty || editingDuty ? "" : tr("Not set", "未设置"));
      if (editingDuty) {
        const area = el("textarea", "bot-input");
        area.rows = 4;
        area.maxLength = 4000;
        area.value = dutyDraft;
        area.placeholder = tr("What this conversation is responsible for.",
          "这条对话长期负责什么，例如：负责审查本项目的代码改动，找出可能的回归。");
        area.setAttribute("aria-label", tr("Duties", "工作职责"));
        area.addEventListener("input", () => { dutyDraft = area.value; });
        const save = button(tr("Save", "保存"), async () => {
          editingDuty = false; dutyDraft = "";
          if (!await act({ action: "duty", text: area.value.trim() })) { editingDuty = true; dutyDraft = area.value; }
          if (mine()) draw();
        }, "ink");
        const cancel = button(tr("Cancel", "取消"), () => { editingDuty = false; dutyDraft = ""; draw(); });
        const actions = el("div", "bot-actions");
        actions.append(cancel, save);
        box.append(area, actions);
      } else {
        box.append(el("p", data.duty ? "bot-duty-text" : "bot-hint",
          data.duty || tr("No duties written yet.", "尚未填写工作职责。")));
        const actions = el("div", "bot-actions");
        const edit = button(tr("Edit", "编辑"), () => { editingDuty = true; dutyDraft = data.duty; draw(); });
        const use = button(tr("Add to draft", "加入草稿"), () => addDraftText(data.duty));
        use.disabled = !data.duty;
        use.title = tr("Put this in the message box; it is not sent", "只把这段文字放进输入框，不会发送");
        actions.append(use, edit);
        box.append(actions);
      }
      return box;
    }

    function memoryItem(m) {
      const item = el("div", "bot-memory");
      item.dataset.id = m.id;
      if (editingMemory === m.id) {
        const area = el("textarea", "bot-input");
        area.rows = 3;
        area.maxLength = 4000;
        area.value = memoryDraft;
        area.setAttribute("aria-label", tr("Memory", "记忆"));
        area.addEventListener("input", () => { memoryDraft = area.value; });
        const actions = el("div", "bot-actions");
        actions.append(
          button(tr("Cancel", "取消"), () => { editingMemory = null; memoryDraft = ""; draw(); }),
          button(tr("Save", "保存"), async () => {
            const text = area.value.trim();
            editingMemory = null; memoryDraft = "";
            if (!await act({ action: "memory-edit", id: m.id, text })) {
              editingMemory = m.id; memoryDraft = area.value;
            }
            if (mine()) draw();
          }, "ink"));
        item.append(area, actions);
      } else {
        item.append(el("p", "bot-memory-text", m.text));
        const actions = el("div", "bot-actions");
        actions.append(
          (() => {
            const use = button(tr("Add to draft", "加入草稿"), () => addDraftText(m.text));
            use.title = tr("Put this in the message box; it is not sent", "只把这条放进输入框，不会发送");
            return use;
          })(),
          button(tr("Edit", "编辑"), () => { editingMemory = m.id; memoryDraft = m.text; draw(); }),
          button(tr("Delete", "删除"), () => act({ action: "memory-delete", id: m.id }), "danger"));
        item.append(actions);
      }
      return item;
    }

    function memoryModule() {
      const count = data.memories.length;
      const [box] = module("memory", tr("Memories", "记忆管理"),
        tr(`${count} ${count === 1 ? "memory" : "memories"}`, `${count} 条`));
      const list = el("div", "bot-memories");
      for (const m of data.memories) list.append(memoryItem(m));
      if (!count) list.append(el("p", "bot-hint", tr("Nothing remembered yet.", "还没有记忆条目。")));
      const add = el("div", "bot-add");
      const field = el("input", "bot-input");
      field.type = "text";
      field.maxLength = 4000;
      field.value = newMemory;
      field.placeholder = tr("Add a memory…", "添加一条记忆…");
      field.setAttribute("aria-label", tr("Add a memory", "添加记忆"));
      field.addEventListener("input", () => { newMemory = field.value; });
      const submit = async () => {
        const text = field.value.trim();
        if (!text) return;
        newMemory = "";
        await act({ action: "memory-add", text });
      };
      field.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); submit(); }
      });
      // Enter and blur can both land before the redraw: keep one add in flight per value.
      let adding = false;
      const addButton = button(tr("Add", "添加"), async () => {
        if (adding) return;
        adding = true;
        try { await submit(); } finally { adding = false; }
      });
      add.append(field, addButton);
      box.append(list, add);
      return box;
    }

    function skillModule() {
      const pinned = new Set(data.skills);
      const [box] = module("skill", tr("Skills", "技能管理"),
        tr(`${pinned.size} ${pinned.size === 1 ? "skill" : "skills"}`, `${pinned.size} 项`));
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
      if (!data) { body.replaceChildren(error); return; }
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
      nodes.push(el("p", "bot-entry", tr(
        "These stay with this conversation and are never sent to the model by themselves. Use Add to draft to put "
        + "one in the message box, then edit or send it yourself.",
        "这些内容只保存在本条对话里，不会自动发给模型。点「加入草稿」只会把它放进输入框，是否发送由你决定。")),
      dutyModule(), memoryModule(), skillModule(), scheduleModule());
      body.replaceChildren(...nodes);
    }

    body.replaceChildren(error);
    body.append(el("p", "bot-hint", tr("Loading…", "加载中…")));
    try {
      const token = ++seq;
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
