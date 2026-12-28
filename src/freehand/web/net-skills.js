// Project choices only affect automatic discovery, not explicit slash commands.
"use strict";
(() => {
  const tr = (en, zh) => document.documentElement.lang === "zh-CN" ? zh : en;
  const request = (action, data = {}) => api("/api/net-skills", { action, ...data });
  const button = (text, click, style = "") => {
    const b = el("button", `btn ${style}`, text);
    b.type = "button";
    b.onclick = guard(click);
    return b;
  };
  const check = checked => Object.assign(el("input"), { type: "checkbox", checked });
  const choice = (input, name, desc) => {
    const label = el("label", "net-choice"), text = el("span");
    text.append(el("b", "", name));
    if (desc) text.append(el("small", "", desc));
    label.append(input, text);
    return label;
  };

  function editor(title, fields, submit, save) {
    return openDialog((box, done) => {
      const error = el("p", "net-error"), actions = el("div", "net-actions");
      const confirm = button(submit, async () => {
        confirm.disabled = true;
        error.textContent = "";
        confirm.textContent = tr("Saving…", "保存中…");
        try { done(await save()); }
        catch (e) { error.textContent = e.message; }
        finally { confirm.disabled = false; confirm.textContent = submit; }
      }, "ink");
      actions.append(button(tr("Cancel", "取消"), () => done(null)), confirm);
      box.append(el("h2", "", title), ...fields, error, actions);
    }, "net-editor");
  }

  function edit(lib = {}) {
    const url = el("input"), name = el("input"), description = el("textarea");
    url.type = "url";
    url.placeholder = "https://github.com/affaan-m/ECC";
    url.value = lib.url || "";
    url.readOnly = !!lib.id;
    name.value = lib.name || "";
    url.oninput = () => { name.placeholder = url.value.split("/")[4]?.replace(/\.git$/, "") || ""; };
    url.oninput();
    description.rows = 3;
    description.value = lib.description || "";
    const fields = [[tr("Public GitHub URL", "公开 GitHub 网址"), url], [tr("Name", "名称"), name],
      [tr("Library description", "技能库描述"), description]].map(([label, field]) => {
      const line = el("label", "net-field", label);
      line.append(field);
      return line;
    });
    if (!lib.id) fields.push(el("p", "", tr(
      "Only add trusted libraries. All skills are selected by default.",
      "请只添加信任的技能库。添加后默认全选，可在设置中取消勾选。")));
    return editor(lib.id ? tr("Edit library", "编辑技能库") : tr("Add library", "添加网络技能库"), fields,
      lib.id ? tr("Save", "保存") : tr("Add", "添加"), () => request(lib.id ? "edit" : "add", {
        id: lib.id, url: url.value, name: name.value, description: description.value }));
  }

  async function select(lib, folder) {
    const { skills } = await request("skills", { folder, id: lib.id });
    const search = el("input"), all = check(false), total = el("small"), list = el("div", "net-list");
    search.type = "search";
    search.placeholder = tr("Search names or descriptions", "搜索技能名称或描述");
    const bar = choice(all, tr("Select all", "全选"));
    bar.append(total);
    const rows = skills.map(s => {
      const input = check(s.enabled), label = choice(input, s.name, s.description);
      input.onchange = () => { s.enabled = input.checked; count(); };
      return { s, input, label };
    });
    const visible = () => rows.filter(r => !r.label.hidden);
    function count() {
      const shown = visible(), picked = shown.filter(r => r.s.enabled).length;
      all.disabled = !shown.length;
      all.checked = !!picked && picked === shown.length;
      all.indeterminate = !!picked && picked < shown.length;
      total.textContent = `${tr("Selected", "已选")} ${skills.filter(s => s.enabled).length} / ${skills.length}`;
    }
    all.onchange = () => {
      for (const r of visible()) r.s.enabled = r.input.checked = all.checked;
      count();
    };
    list.append(...rows.map(r => r.label));
    search.oninput = () => {
      const q = search.value.trim().toLowerCase();
      for (const { s, label } of rows) label.hidden = !`${s.name} ${s.description}`.toLowerCase().includes(q);
      bar.querySelector("b").textContent = q ? tr("Select matches", "全选搜索结果") : tr("Select all", "全选");
      list.scrollTop = 0;
      count();
    };
    count();
    const title = folder ? tr("Skills for AI", "AI 自动选择范围") : tr("Global skills", "全局技能范围");
    const hint = el("p", "", folder
      ? tr("Only globally enabled skills are listed. Unchecking here does not affect //.",
        "这里只列出全局已启用的技能。取消勾选只影响本项目的 AI 自动选择，不影响 // 手动调用。")
      : tr("Unchecked skills are removed from // and all projects, including existing ones.",
        "取消勾选后，不能再用 // 调用该技能，所有项目的 AI 也不再自动选择它。"));
    return editor(`${title} · ${lib.name}`, [hint, search, bar, list],
      tr("Save", "保存"),
      () => request("select", { folder, id: lib.id,
        disabled_skills: skills.filter(s => !s.enabled).map(s => s.name) }));
  }

  function settings(pane) {
    const root = el("div", "net-settings");
    pane.append(root);
    async function change(operation) {
      const result = await operation();
      if (!result) return;
      draw(result);
      document.querySelector(".project-panel.net-panel")?.refresh();
      pending = null;
      commands = null;
      drawCommandMarks();
    }
    function draw({ libraries }) {
      const header = el("div", "net-actions");
      header.append(button(tr("+ Add library", "+ 添加技能库"), () => change(edit), "ink net-add"));
      root.replaceChildren(header);
      if (!libraries.length) root.append(el("div", "card empty", tr("No libraries yet.", "尚未添加技能库。")));
      for (const lib of libraries) {
        const card = el("div", "card net-library"), what = el("div", "what"), actions = el("div", "net-actions");
        what.append(el("b", "", lib.name), el("span", "mono", lib.url));
        if (lib.description) what.append(el("span", "", lib.description));
        const count = `${lib.enabled} / ${lib.total}`;
        what.append(el("span", "", tr(`${count} skills enabled`, `全局已启用 ${count} 个技能`)));
        const update = button(tr("Update", "更新"), async () => {
          update.disabled = true;
          update.textContent = tr("Updating…", "更新中…");
          try { await change(() => request("update", { id: lib.id })); }
          finally { update.disabled = false; update.textContent = tr("Update", "更新"); }
        });
        actions.append(button(tr("Choose skills", "勾选技能"), () => change(() => select(lib)), "net-manage"),
          button(tr("Edit", "编辑"), () => change(() => edit(lib))), update,
          button(tr("Remove", "移除"), async () => {
            if (await confirmDialog(lib.name, tr("Remove this library and its cache?", "移除这个技能库及其本地缓存？"),
              tr("Remove", "移除"), { danger: true })) await change(() => request("remove", { id: lib.id }));
          }));
        card.append(what, actions);
        root.append(card);
      }
    }
    request("list").then(draw).catch(e => { root.textContent = e.message; });
  }

  function panel(body, folder) {
    body.classList.add("net-panel");
    const manage = button(tr("Manage libraries", "管理技能库"), () => openSettings("netSkills"));
    const hint = el("p", "lede", tr(
      "Choose skills for AI in this project. All globally enabled skills remain available with //.",
      "从全局已启用的技能中选择本项目 AI 可用的技能。项目勾选不影响 // 手动调用。"));
    async function change(save) {
      body.inert = true;
      try {
        const result = await save();
        if (result) draw(result);
      } finally { body.inert = false; }
    }
    function draw({ libraries }) {
      body.replaceChildren(hint);
      if (!libraries.length) body.append(el("p", "lede", tr("No libraries yet.", "尚未添加技能库。")));
      for (const lib of libraries) {
        const row = el("div", "net-source"), input = check(lib.selected);
        const label = choice(input, lib.name, lib.description);
        input.onchange = guard(async () => {
          try { await change(() => request("toggle", { folder, id: lib.id, enabled: input.checked })); }
          catch (e) { input.checked = !input.checked; throw e; }
        });
        const actions = el("div", "net-actions");
        const count = `${lib.enabled} / ${lib.total}`;
        const choose = button(tr("Choose skills", "勾选技能"), () => change(() => select(lib, folder)), "net-manage");
        choose.disabled = !lib.total;
        actions.append(el("small", "", lib.total ? tr(`${count} selected`, `已选 ${count} 个技能`)
          : tr("No skills enabled in Settings", "请先在设置中启用技能")), choose);
        row.append(label, actions);
        body.append(row);
      }
      body.append(manage);
    }
    body.refresh = () => request("list", { folder }).then(draw).catch(e => { body.textContent = e.message; });
    return body.refresh();
  }
  let commands = null, pending = null;
  function load() {
    if (!pending) {
      const current = request("commands").then(data => {
        if (pending === current) commands = data.commands;
      }).catch(e => {
        if (pending === current) { pending = null; toast(e.message); }
      });
      pending = current;
    }
    return pending;
  }
  window.freehandNetSkills = { settings, panel, load, get commands() { return commands; } };
})();
