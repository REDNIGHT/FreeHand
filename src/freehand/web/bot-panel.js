// Text edits stay in this conversation's settings. They never change the message draft.
"use strict";
(() => {
  const tr = (en, zh) => document.documentElement.lang === "zh-CN" ? (zh || en) : en;
  const request = (sid, body) => api(`/api/sessions/${sid}/bot`, body);
  let active = null;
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
        draw();
      } catch (e) {
        if (token === seq && mine()) error.textContent = e.message;
      }
    }

    function editor(key, label, placeholder, rows) {
      const id = `${sid}:${key}`;
      const box = el("div", "bot-editor");
      box.dataset.module = key;
      const title = el("label", "bot-module-name", label);
      title.htmlFor = `bot-${key}`;
      const area = el("textarea", "bot-input");
      area.id = title.htmlFor;
      area.rows = rows;
      area.placeholder = placeholder;
      area.setAttribute("aria-label", label);
      const draft = pending.get(id);
      const skills = key === "skills";
      area.value = draft?.text ?? (skills ? data.skills.map(name => `/${name}`).join("\n") : data[key]);
      const warning = draft?.error || el("span", "bot-error");
      warning.setAttribute("role", "alert");
      box.append(title, area, warning);
      if (skills) skillMenu(box, area);
      area.addEventListener("input", () => {
        const edit = pending.get(id) || { sid, key, error: warning };
        clearTimeout(edit.timer);
        edit.text = area.value;
        pending.set(id, edit);
        // A slash prefix is a search, not a failed save. Blur still validates unfinished lines.
        if (skills && !box.querySelector(".menu").hidden) return;
        edit.timer = setTimeout(() => save(id), 350);
      });
      area.addEventListener("blur", () => save(id));
      return box;
    }

    function skillMenu(box, area) {
      const menu = el("div", "menu bot-suggestions");
      menu.id = "bot-skill-options";
      menu.setAttribute("role", "listbox");
      area.setAttribute("aria-controls", menu.id);
      area.setAttribute("aria-autocomplete", "list");
      area.spellcheck = false;
      box.append(menu);
      let selected = 0;
      const close = () => {
        menu.hidden = true;
        area.removeAttribute("aria-activedescendant");
      };
      close();
      function highlight(index) {
        const n = menu.children.length;
        selected = (index + n) % n;
        for (const item of menu.children) {
          const on = item === menu.children[selected];
          item.classList.toggle("on", on);
          item.setAttribute("aria-selected", String(on));
        }
        const item = menu.children[selected];
        area.setAttribute("aria-activedescendant", item.id);
        item.scrollIntoView({ block: "nearest" });
      }
      function suggest() {
        close();
        if (area.selectionStart !== area.selectionEnd) return;
        const caret = area.selectionStart, text = area.value;
        const start = text.slice(0, caret).lastIndexOf("\n") + 1;
        const next = text.indexOf("\n", caret);
        const end = next < 0 ? text.length : next;
        const word = text.slice(start, caret).trimStart().toLowerCase();
        if (!/^\/[\w-]*$/.test(word)) return;
        if (caret === end && data.offered.some(s => `/${s.name}` === word)) return;
        const used = new Set(text.toLowerCase().split("\n").map(line => line.trim()));
        menu.replaceChildren();
        for (const { name, description } of data.offered) {
          const value = `/${name}`;
          if (!value.startsWith(word) || used.has(value)) continue;
          const item = el("button", "");
          item.type = "button";
          item.tabIndex = -1;
          item.id = `bot-option-${name}`;
          item.setAttribute("role", "option");
          item.append(el("span", "k", value), el("span", "d", description));
          item.addEventListener("mousedown", e => e.preventDefault());
          item.addEventListener("click", () => {
            area.setRangeText(`${value}\n`, start, next < 0 ? end : end + 1, "end");
            area.dispatchEvent(new Event("input", { bubbles: true }));
          });
          menu.append(item);
        }
        if (!menu.childElementCount) return;
        menu.hidden = false;
        highlight(0);
      }
      area.addEventListener("input", suggest);
      area.addEventListener("click", suggest);
      area.addEventListener("blur", close);
      area.addEventListener("keydown", event => {
        if (menu.hidden || composing(event)) return;
        const key = event.key;
        if (key === "ArrowDown" || key === "ArrowUp") highlight(selected + (key === "ArrowDown" ? 1 : -1));
        else if (key === "Tab" || (key === "Enter" && !event.shiftKey)) menu.children[selected].click();
        else if (key === "Escape") close();
        else {
          if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(key)) close();
          return;
        }
        event.preventDefault();
      });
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
          "Bot mode is off for this conversation. Turn it on to keep duties, memories, skills and a "
          + "routine task shortcut here.",
          "当前对话未开启 Bot 模式。开启后在这里管理本条对话的工作职责、记忆、技能和例行任务入口。")));
        body.replaceChildren(...nodes);
        return;
      }
      nodes.push(
        editor("duty", tr("Duties", "工作职责"), tr("Responsibilities", "这条对话负责什么？"), 4),
        editor("memory", tr("Memory", "记忆"), tr("Notes and preferences", "记录偏好和注意事项"), 6),
        editor("skills", tr("Skills", "技能"), tr("Type / to select a skill, one per line", "输入 / 选择技能，每行一个"), 4),
        scheduleModule());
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
