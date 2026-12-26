// Text edits stay in this conversation's settings. They never change the message draft.
"use strict";
(() => {
  const tr = (en, zh) => document.documentElement.lang === "zh-CN" ? (zh || en) : en;
  const path = sid => `/api/sessions/${sid}/bot`;
  const pending = new Map();

  // Keep edits, not elements: the drawer may have been replaced by the time a request finishes.
  async function save(edit) {
    if (!edit) return;
    clearTimeout(edit.timer);
    while (edit.saving) await edit.saving;
    if (!edit.dirty) return;  // A failed write waits for the next edit, not an unrelated page event.
    edit.dirty = false;
    const { sid, key, text } = edit;
    const body = JSON.stringify({ action: key, text });
    edit.saving = fetch(path(sid), {
      method: "POST", headers: { ...window.freehandAuthHeaders(), "Content-Type": "application/json" },
      body, keepalive: new Blob([body]).size < 50000,
    }).then(readResponse).then(() => {
      if (!edit.dirty) pending.delete(`${sid}:${key}`);
      edit.error = "";
    }).catch(e => {
      edit.error = tr("Not saved: ", "未保存：") + e.message;
    }).finally(() => { edit.saving = null; });
    await edit.saving;
    const warning = document.querySelector(`[data-module="${key}"].bot-editor .bot-error`);
    if (warning && view.session === sid) warning.textContent = edit.error;
  }

  function flush(sid) {
    return Promise.all([...pending.values()].filter(edit => !sid || edit.sid === sid).map(save));
  }
  addEventListener("pagehide", () => flush());
  document.addEventListener("visibilitychange", () => { if (document.hidden) flush(); });

  const date = (stamp) => stamp ? new Date(stamp * 1000).toLocaleString(document.documentElement.lang) : "—";

  async function open(body, sid) {
    body.classList.add("bot-panel");
    if (!sid) {
      body.replaceChildren(panelEmpty("skill", tr("No conversation yet", "尚未开始对话"),
        tr("Start a conversation first, then turn on Bot mode for it here.",
          "先开始一条对话，再在这里为它开启 Bot 模式。")));
      return;
    }
    const live = () => body.isConnected && view.session === sid;
    const error = el("div", "bot-error");
    error.setAttribute("role", "alert");
    let data;

    async function refresh(toggle) {
      if (toggle) toggle.disabled = true;
      try {
        await flush(sid);
        const action = toggle ? { action: "set-enabled", enabled: !data.enabled } : { action: "get" };
        data = await api(path(sid), action);
        if (toggle && view.tree) view.treeUI.botChanged(sid, data.enabled);
        if (live()) draw();
      } catch (e) {
        if (!live()) return;
        if (toggle) {
          toggle.disabled = false;
          error.textContent = e.message;
        } else body.replaceChildren(panelEmpty("skill", "Bot", e.message));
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
      const draft = pending.get(id);
      const skills = key === "skills";
      area.value = draft?.text ?? (skills ? data.skills.map(name => `/${name}`).join("\n") : data[key]);
      const warning = el("span", "bot-error", draft?.error || "");
      warning.setAttribute("role", "alert");
      box.append(title, area, warning);
      const previewing = key === "memory" && memoryEditor(box, title, area, warning);
      const menu = skills && skillMenu(box, area);
      area.addEventListener("input", () => {
        if (previewing && previewing()) return;
        const edit = pending.get(id) || { sid, key };
        clearTimeout(edit.timer);
        edit.text = area.value;
        edit.dirty = true;
        pending.set(id, edit);
        // A slash prefix is a search, not a failed save. Blur still validates unfinished lines.
        if (menu && !menu.hidden) return;
        edit.timer = setTimeout(save, 350, edit);
      });
      area.addEventListener("blur", () => save(pending.get(id)));
      return box;
    }

    function memoryEditor(box, title, area, warning) {
      const header = el("div", "bot-memory-row");
      const organize = el("button", "quiet bot-organize", tr("Organize with AI", "AI 整理"));
      organize.title = tr("Ask this conversation to organize memory. The request and reply stay in chat.",
        "在当前对话中整理记忆，请求和回复会留在聊天记录中。采用后才会保存。");
      header.append(title, organize);
      box.prepend(header);
      const footer = el("div", "bot-memory-row");
      const size = el("span", "bot-hint");
      const cancel = el("button", "quiet bot-cancel", tr("Cancel", "取消"));
      const apply = el("button", "btn ink bot-apply", tr("Apply", "采用"));
      footer.append(size, cancel, apply);
      box.append(footer);
      let original = null;
      const count = text => Array.from(text).length;
      function update() {
        const preview = original !== null;
        const n = count(area.value), over = n > data.memoryPromptMax;
        organize.hidden = preview;
        cancel.hidden = apply.hidden = !preview;
        apply.disabled = over || !area.value.trim();
        size.className = over ? "bot-error" : "bot-hint";
        size.textContent = (preview ? `${tr("Preview", "预览")} · ${count(original)} → ` : "")
          + `${n} / ${data.memoryPromptMax}` + (over && !preview
            ? tr(" · Over limit. Memory is stored but not sent.", " · 已超限，仍可保存，但整段记忆不会发送。") : "");
      }
      organize.onclick = async () => {
        organize.disabled = area.readOnly = true;
        organize.textContent = tr("Organizing in chat…", "对话整理中…");
        try {
          await Promise.all([save(pending.get(`${sid}:memory`)), save(pending.get(`${sid}:duty`))]);
          if (!live() || !box.isConnected || pending.has(`${sid}:memory`) || pending.has(`${sid}:duty`)) return;
          warning.textContent = "";
          const result = await api(path(sid), { action: "organize", original: area.value });
          if (!live() || !box.isConnected) return;
          original = area.value;
          area.value = result.memory;
          update();
        } catch (e) { warning.textContent = e.message; }
        finally {
          organize.disabled = area.readOnly = false;
          organize.textContent = tr("Organize with AI", "AI 整理");
        }
      };
      cancel.onclick = () => {
        area.value = original;
        original = null;
        warning.textContent = "";
        update();
      };
      apply.onclick = async () => {
        apply.disabled = cancel.disabled = area.readOnly = true;
        try {
          await api(path(sid), { action: "apply-memory", original, text: area.value });
          original = null;
          warning.textContent = "";
        } catch (e) { warning.textContent = e.message; }
        finally {
          cancel.disabled = area.readOnly = false;
          update();
        }
      };
      area.addEventListener("input", update);
      update();
      return () => original !== null;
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
        const end = (text + "\n").indexOf("\n", caret);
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
            area.setRangeText(`${value}\n`, start, Math.min(end + 1, text.length), "end");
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
      return menu;
    }

    function scheduleModule() {
      const s = data.schedule;
      const label = !s ? tr("Not set", "未设置") : s.unavailable ? tr("Unavailable", "暂不可用")
        : window.freehandScheduler.planStatus(s, s.active);
      const row = el("button", "bot-module bot-schedule");
      row.type = "button";
      row.dataset.module = "schedule";
      const line = el("span", "bot-schedule-line");
      line.append(el("span", "bot-module-name", tr("Routine task", "例行任务")),
        el("span", "bot-module-meta", label), icon("chev"));
      row.append(line);
      if (s?.due) {
        row.append(el("span", "bot-schedule-detail",
          `${s.trigger === "event" ? tr("Next check", "下次检测") : tr("Next wake", "下次唤醒")} · ${date(s.due)}`));
      }
      row.title = tr("Open this conversation's Scheduled tasks", "打开当前对话的定时任务");
      row.setAttribute("aria-label", `${tr("Routine task", "例行任务")} · ${label}`);
      row.addEventListener("click", () => window.freehandPanels.openPanel("scheduler"));
      return row;
    }

    function draw() {
      error.textContent = "";
      const { enabled } = data;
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
      toggle.addEventListener("click", () => refresh(toggle));
      head.append(name, toggle);
      const nodes = [error, head];
      if (!enabled) {
        nodes.push(el("p", "bot-entry", tr(
          "Bot mode is off. Turn it on to share saved duties, memory and eligible skill references with AI each turn.",
          "当前对话未开启 Bot 模式。开启后，每轮会向 AI 提供已保存的职责、记忆和可用技能索引。")));
        body.replaceChildren(...nodes);
        return;
      }
      nodes.push(
        el("div", "bot-hint", tr("Saved duties, memory and eligible skill references are shared with AI each turn.",
          "每轮会向 AI 提供已保存的职责、记忆和可用技能索引。")),
        editor("duty", tr("Duties", "职责"), tr("Responsibilities", "这条对话负责什么？"), 4),
        editor("memory", tr("Memory", "记忆"), tr("Notes and preferences", "记录偏好和注意事项"), 6),
        editor("skills", tr("Skills", "技能"), tr("Type / to select a skill, one per line", "输入 / 选择技能，每行一个"), 4),
        scheduleModule());
      body.replaceChildren(...nodes);
    }

    body.replaceChildren(el("p", "bot-hint", tr("Loading…", "加载中…")));
    await refresh();
  }

  addEventListener("freehand-state", () => {
    const name = document.querySelector(".bot-panel .bot-name");
    if (!name) return;
    name.textContent = name.title = view.state?.title || name.textContent;
  });

  window.freehandBotPanel = { open };
})();
