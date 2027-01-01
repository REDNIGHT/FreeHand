// Bot, project and flow notes share editing controls, never the message draft.
"use strict";
(() => {
  const { tr } = window.freehandI18n;
  const path = sid => `/api/sessions/${sid}/bot`;
  const pending = new Map();

  // Keep edits, not elements: the drawer may have been replaced by the time a request finishes.
  async function save(edit) {
    if (!edit) return;
    clearTimeout(edit.timer);
    while (edit.saving) await edit.saving;
    if (!edit.dirty) return;  // A failed write waits for the next edit, not an unrelated page event.
    edit.dirty = false;
    const { sid, key, text, url, params } = edit;
    const body = JSON.stringify({ ...params, text });
    edit.saving = fetch(url, {
      method: "POST", headers: { ...window.freehandAuthHeaders(), "Content-Type": "application/json" },
      body, keepalive: new Blob([body]).size < 50000,
    }).then(readResponse).then(() => {
      if (!edit.dirty) pending.delete(`${sid}:${key}`);
      edit.error = "";
    }).catch(e => {
      edit.error = tr("Not saved: ") + e.message;
    }).finally(() => { edit.saving = null; });
    await edit.saving;
    const box = document.querySelector(`[data-module="${key}"].bot-editor`);
    if (box?.dataset.owner === sid) box.querySelector('[role="alert"]').textContent = edit.error;
  }

  function flush(sid) {
    return Promise.all([...pending.values()].filter(edit => !sid || edit.sid === sid).map(save));
  }
  addEventListener("pagehide", () => flush());
  document.addEventListener("visibilitychange", () => { if (document.hidden) flush(); });

  function modeSwitch(label, enabled, showLabel = true) {
    const toggle = el("button", "bot-switch");
    toggle.type = "button";
    toggle.setAttribute("role", "switch");
    toggle.setAttribute("aria-checked", String(enabled));
    toggle.setAttribute("aria-label", label);
    const track = el("span", "bot-switch-track");
    track.append(el("span", "bot-switch-knob"));
    if (showLabel) toggle.append(el("span", "bot-switch-label", label));
    toggle.append(track);
    return toggle;
  }

  function editor(sid, key, value, label, placeholder, rows, options = {}) {
    const { setup, url = path(sid), params = { action: key } } = options;
    const id = `${sid}:${key}`;
    const box = el("div", "bot-editor");
    box.dataset.module = key;
    box.dataset.owner = sid;
    const title = el("label", "bot-module-name", label);
    title.htmlFor = `bot-${key}`;
    const area = el("textarea", "bot-input");
    area.id = title.htmlFor;
    area.rows = rows;
    area.placeholder = placeholder;
    const draft = pending.get(id);
    area.value = draft?.text ?? value;
    const warning = el("span", "bot-error", draft?.error || "");
    warning.setAttribute("role", "alert");
    box.append(title, area, warning);
    const previewing = setup?.(box, title, area, warning);

    area.addEventListener("input", () => {
      if (previewing?.()) return;
      const edit = pending.get(id) || { sid, key, url, params };
      clearTimeout(edit.timer);
      edit.text = area.value;
      edit.dirty = true;
      pending.set(id, edit);
      edit.timer = setTimeout(save, 350, edit);
    });
    area.addEventListener("blur", () => save(pending.get(id)));
    return box;
  }

  const referenceHint = () => tr("Type / for commands and skills, // for network skills");

  function skillMenu(box, area, load = prefix => freehandPanels.get("project-references", { prefix })) {
    const menu = el("div", "menu bot-suggestions");
    menu.id = `${box.dataset.module}-options`;
    menu.setAttribute("role", "listbox");
    area.setAttribute("aria-controls", menu.id);
    area.setAttribute("aria-autocomplete", "list");
    area.spellcheck = false;
    const popup = el("div", "suggestion-popup");
    popup.append(menu);
    box.append(popup);
    let selected = 0, request = 0;
    const lists = {};
    const close = () => {
      ++request;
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
    async function suggest(refreshed = false) {
      close();
      if (area.selectionStart !== area.selectionEnd) return;
      const caret = area.selectionStart, text = area.value;
      const match = commandProse(text.slice(0, caret)).match(/(?:^|\s)(\/(?:\/(?:[\w-]+\/)?)?[\w-]*)$/);
      if (!match || area.readOnly) return;
      const word = match[1].toLowerCase(), start = caret - word.length;
      const prefix = word.startsWith("//") ? "//" : "/";
      const end = caret + text.slice(caret).match(/^[\w-]*/)[0].length;
      if (/^[\p{L}\p{N}/.]/u.test(text.slice(end))) return;
      const id = request;
      let choices;
      try {
        lists[prefix] ??= load(prefix).then(data => data.items);
        choices = await lists[prefix];
      } catch (e) { delete lists[prefix]; toast(e.message); return; }
      if (request !== id || !area.isConnected || area.selectionStart !== caret) return;
      if (!refreshed && caret === end && choices.some(s => prefix + s.name.toLowerCase() === word)) return;
      menu.replaceChildren();
      for (const { name, description, kind } of choices) {
        const value = prefix + name;
        const bySkill = prefix === "//" && name.split("/").at(-1).startsWith(word.slice(2));
        if (!value.toLowerCase().startsWith(word) && !bySkill) continue;
        const item = el("button", "");
        item.type = "button";
        item.tabIndex = -1;
        item.id = `bot-option-${name}`;
        item.setAttribute("role", "option");
        item.append(el("span", "k", value), commandDetail(value, description, kind === "builtin"));
        item.addEventListener("mousedown", e => e.preventDefault());
        item.addEventListener("click", () => {
          area.setRangeText(value + (end === text.length ? " " : ""), start, end, "end");
          area.dispatchEvent(new Event("input", { bubbles: true }));
        });
        menu.append(item);
      }
      commandMenuHeader(menu, prefix, async () => {
        const previous = lists[prefix];
        const data = await load(prefix);
        if (lists[prefix] !== previous || !area.isConnected) return;
        lists[prefix] = Promise.resolve(data.items);
        if (!menu.hidden && document.activeElement === area && menu.previousElementSibling?.dataset.prefix === prefix) {
          await suggest(true);
        }
      });
      menu.hidden = false;
      if (menu.childElementCount) highlight(0);
    }
    area.addEventListener("input", () => suggest());
    area.addEventListener("click", () => suggest());
    area.addEventListener("blur", close);
    area.addEventListener("keydown", event => {
      if (menu.hidden || composing(event)) return;
      const key = event.key;
      if (!menu.childElementCount && key !== "Escape") return;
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

  const date = (stamp) => stamp ? new Date(stamp * 1000).toLocaleString(document.documentElement.lang) : "—";

  function syncInput() {
    const button = document.querySelector(".bot-organize");
    if (button) button.disabled = $("bot-memory").readOnly || (view.state?.workflow_stage && $("input").disabled);
  }

  async function open(body, sid) {
    body.classList.add("bot-panel");
    if (!sid) {
      body.replaceChildren(panelEmpty("skill", tr("No conversation started"),
        tr("Start a conversation first, then turn on Bot mode for it here.")));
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

    function memoryEditor(box, title, area, warning) {
      skillMenu(box, area);
      const header = el("div", "bot-memory-row");
      const organizeLabel = tr("Organize memory with AI");
      const organize = panelButton("skill", organizeLabel, "quiet bot-organize");
      const hint = tr("Ask this conversation to organize memory. The request and reply stay in chat.");
      organize.title = hint;
      header.append(title, organize);
      box.prepend(header);
      const footer = el("div", "bot-memory-row");
      const size = el("span", "bot-hint");
      const cancel = panelButton("close", tr("Cancel"), "quiet bot-cancel");
      const apply = panelButton("check", tr("Apply"), "btn ink bot-apply");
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
        size.textContent = (preview ? `${tr("Preview")} · ${count(original)} → ` : "")
          + `${n} / ${data.memoryPromptMax}` + (over && !preview
            ? tr(" · Over limit. Memory is stored but not sent.") : "");
      }
      organize.onclick = async () => {
        organize.disabled = area.readOnly = true;
        setPanelIcon(organize, "hourglass", tr("Organizing in chat…"));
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
          area.readOnly = false;
          syncInput();
          setPanelIcon(organize, "skill", organizeLabel);
          organize.title = hint;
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
          syncInput();
          update();
        }
      };
      area.addEventListener("input", update);
      update();
      return () => original !== null;
    }

    function scheduleModule() {
      const s = data.schedule;
      const label = !s ? tr("Not set") : s.unavailable ? tr("Temporarily unavailable")
        : window.freehandScheduler.planStatus(s, s.active);
      const row = el("button", "bot-module bot-schedule");
      row.type = "button";
      row.dataset.module = "schedule";
      const line = el("span", "bot-schedule-line");
      line.append(el("span", "bot-module-name", tr("Routine task")),
        el("span", "bot-module-meta", label), icon("chev"));
      row.append(line);
      if (s?.due) {
        row.append(el("span", "bot-schedule-detail",
          `${tr("Next wake")} · ${date(s.due)}`));
      }
      row.title = tr("Open this conversation's Scheduled tasks");
      row.setAttribute("aria-label", `${tr("Routine task")} · ${label}`);
      row.addEventListener("click", () => window.freehandPanels.openPanel("scheduler"));
      return row;
    }

    function draw() {
      error.textContent = "";
      const { enabled } = data;
      const title = data.title || view.state?.title || tr("New conversation");
      const head = el("div", "bot-head");
      const name = el("strong", "bot-name raw", title);
      name.title = title;
      const toggle = modeSwitch(tr("Bot mode"), enabled);
      toggle.addEventListener("click", () => refresh(toggle));
      head.append(name, toggle);
      const nodes = [error, head];
      if (!enabled) {
        nodes.push(el("p", "bot-entry", tr(
          "Bot mode is off. Turn it on to share saved duties, memory and eligible skill references "
          + "with AI each turn.")));
        body.replaceChildren(...nodes);
        return;
      }
      if (data.notice) nodes.push(el("div", "bot-hint", data.notice));
      nodes.push(
        el("div", "bot-hint", tr("Saved duties, memory and eligible skill references are shared with AI each turn.")),
        editor(sid, "duty", data.duty, tr("Duties"), tr("Responsibilities"), 4),
        editor(sid, "memory", data.memory, tr("Memory"), referenceHint(), 6, { setup: memoryEditor }),
        scheduleModule());
      body.replaceChildren(...nodes);
      syncInput();
    }

    body.replaceChildren(el("p", "bot-hint", tr("Loading…")));
    await refresh();
  }

  addEventListener("freehand-state", () => {
    const name = document.querySelector(".bot-panel .bot-name");
    if (!name) return;
    name.textContent = name.title = view.state?.title || name.textContent;
  });

  function sharedMemory(body, folder, data, flow) {
    const { owner, key, url, params, title, hint } = flow ? {
      owner: flow, key: "flow-memory", url: "/api/workflow/flows/memory", params: { path: folder, flow },
      title: tr("Flow memory"), hint: tr("When enabled, AI receives these notes each turn in this flow."),
    } : {
      owner: folder, key: "project-memory", url: "/api/workbench/project-memory", params: { folder },
      title: tr("Project memory"), hint: tr("When enabled, AI receives these notes each turn in this project."),
    };
    const loadReferences = flow ? prefix => api(url, { ...params, action: "references", prefix }) : undefined;
    const section = el("section", `bot-panel ${key}`), head = el("div", "project-heading");
    const toggle = modeSwitch(title, data.enabled, false);
    head.append(el("h3", "", title), toggle);
    const note = el("div", "bot-hint", hint);

    function setup(box, label, area) {
      label.hidden = true;
      skillMenu(box, area, loadReferences);
      const size = el("span", "bot-hint");
      box.append(size);
      const update = () => {
        const n = Array.from(area.value).length, over = n > data.memoryPromptMax;
        size.className = over ? "bot-error" : "bot-hint";
        size.textContent = `${n} / ${data.memoryPromptMax}`
          + (over ? tr(" · Over limit. Memory is stored but not sent.") : "");
      };
      area.addEventListener("input", update);
      update();
    }

    const box = editor(owner, key, data.memory, title, referenceHint(), 6, {
      setup, url, params: { ...params, action: "memory" },
    });
    box.hidden = !data.enabled;
    toggle.onclick = guard(async () => {
      toggle.disabled = true;
      try {
        await flush(owner);
        const result = await api(url, { ...params, action: "set-enabled", enabled: box.hidden });
        toggle.setAttribute("aria-checked", String(result.enabled));
        box.hidden = !result.enabled;
      } finally { toggle.disabled = false; }
    });
    section.append(head, note, box);
    body.append(section);
  }

  window.freehandBotPanel = { open, sharedMemory, modeSwitch, flush, syncInput };
})();
