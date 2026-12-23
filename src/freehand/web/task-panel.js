"use strict";
(() => {
  const tr = (en, zh) => document.documentElement.lang.startsWith("zh") ? zh : en;
  const statuses = () => ({todo: tr("To do", "待开始"), in_progress: tr("In progress", "进行中"),
    pending_confirmation: tr("Needs input", "待确认"), blocked: tr("Blocked", "已阻塞"),
    pending_review: tr("In review", "待验收"), completed: tr("Completed", "已完成"),
    paused: tr("Paused", "已暂停"), cancelled: tr("Cancelled", "已取消")});
  const row = (...nodes) => {
    const r = el("div", "tp-row");
    r.append(...nodes);
    return r;
  };
  const button = (label, fn, cls = "", glyph = "") => {
    const b = el("button", `btn ${cls}`, label);
    b.type = "button";
    if (glyph) b.prepend(icon(glyph));
    b.onclick = guard(async () => {
      b.dataset.pending = "";
      b.disabled = true;
      try { await fn(); } finally { delete b.dataset.pending; b.disabled = false; busy(); }
    });
    return b;
  };
  const field = (label, value, options = null, type = "text") => {
    const node = el(options ? "select" : type === "textarea" ? type : "input");
    if (options) {
      for (const [k, text] of Object.entries(options)) node.add(new Option(text, k));
    } else if (type !== "textarea") node.type = type;
    node.setAttribute("aria-label", label);
    node.value = value ?? "";
    return node;
  };
  function busy() {
    for (const b of document.querySelectorAll(".tp-send")) {
      b.disabled = atWork(view.state) || b.hasAttribute("data-pending") || b.hasAttribute("data-empty");
    }
  }
  addEventListener("freehand-state", busy);

  const snapshot = form => JSON.stringify([...form.querySelectorAll("input,select,textarea")]
    .map(n => [n.getAttribute("aria-label"), n.value]));
  const isDirty = form => form.tpInitial !== undefined && snapshot(form) !== form.tpInitial;

  function editor(task, save, onCancel = null) {
    const form = el("form", "tp-edit"), inputs = {};
    const add = (name, label, options, type) => {
      const line = el("label", "", label);
      const node = field(label, task[name], options, type);
      inputs[name] = node;
      line.append(node);
      form.append(line);
      return node;
    };
    add("title", tr("Title", "任务名称")).required = true;
    add("description", tr("Description", "任务描述"), null, "textarea");
    add("status", tr("Status", "状态"), statuses());
    Object.assign(add("progress", tr("Progress %", "进度 %"), null, "number"), {min: 0, max: 100});
    const unknown = tr("Not rated", "未评估");
    add("priority", tr("Priority", "优先级"), {"": unknown, P0: "P0", P1: "P1", P2: "P2", P3: "P3"});
    const scale = {"": unknown, 1: "1", 2: "2", 3: "3", 4: "4", 5: "5"};
    add("value", tr("Value", "任务价值"), scale);
    add("difficulty", tr("Difficulty", "开发难度"), scale);
    add("summary", tr("Status note", "状态说明"));
    add("user_note", tr("Your note", "用户备注"), null, "textarea");
    const submit = el("button", "btn ink", tr("Save", "保存"));
    form.onsubmit = guard(async e => {
      e.preventDefault();
      const patch = {};
      for (const [key, node] of Object.entries(inputs)) {
        const v = node.value.trim();
        patch[key] = ["value", "difficulty", "progress"].includes(key) ? (v ? Number(v) : null)
          : key === "priority" ? v || null : v;
      }
      form.inert = true;
      try { await save(patch); } finally { form.inert = false; }
    });
    form.cancel = () => { onCancel?.(); form.remove(); };
    form.append(row(button(tr("Cancel", "取消"), () => form.cancel()), submit));
    form.tpInitial = snapshot(form);
    return form;
  }

  const percent = t => t.progress == null ? "—" : t.progress + "%";
  const score = n => n ? `${n}/5` : "—";
  const ratings = t => `${tr("Value", "价值")} ${score(t.value)}　${tr("Difficulty", "难度")} ${score(t.difficulty)}`;
  const stamp = value => Date.parse(value) || 0;
  const fullTime = value => stamp(value) ? new Date(value).toLocaleString() : "—";
  const modified = t => t.updated_at || t.created_at;
  function drawTime(node, t, field) {
    const value = field === "completed" ? t.completed_at || modified(t)
      : field === "created" ? t.created_at : modified(t);
    const d = new Date(value), pad = n => String(n).padStart(2, "0");
    node.textContent = stamp(value)
      ? `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}` : "—";
    node.title = `${tr("Created", "创建时间")}: ${fullTime(t.created_at)}\n`
      + `${tr("Updated", "修改时间")}: ${fullTime(t.updated_at)}`;
    if (t.completed_at) node.title += `\n${tr("Completed", "完成时间")}: ${fullTime(t.completed_at)}`;
  }
  function details(t) {
    const dl = el("dl", "tp-details");
    const fields = {description: tr("Description", "任务描述"), expected_benefit: tr("Benefit", "预期收益"),
      acceptance: tr("Acceptance", "验收标准"), plan: tr("Plan", "实施方案"), completed: tr("Done", "已完成内容"),
      remaining: tr("Remaining", "剩余工作"), next_step: tr("Next", "下一步"), dependencies: tr("Depends on", "依赖任务"),
      blocker: tr("Blocker", "阻塞原因"), references: tr("References", "关联资料"), user_note: tr("Your note", "用户备注"),
      created_at: tr("Created", "创建时间"), updated_at: tr("Updated", "修改时间"), completed_at: tr("Completed", "完成时间")};
    for (const [key, label] of Object.entries(fields)) {
      const value = t[key];
      if (!value?.length && !["created_at", "updated_at"].includes(key)) continue;
      const text = key.endsWith("_at") ? fullTime(value) : value;
      dl.append(el("dt", "", label), el("dd", "", Array.isArray(text) ? text.join("\n") : text));
    }
    return dl;
  }

  // Only the last panel survives a tab change. Never keep a DOM tree or a per-session history.
  let cache;
  const taskBody = () => document.querySelector('[data-section="taskPanel"]');
  function dirty(body) {
    return [...(body?.querySelectorAll("form.tp-edit") || [])].some(isDirty);
  }
  async function confirmLeave(body) {
    if (!dirty(body)) return true;
    return confirmDialog(tr("Discard unsaved edits?", "放弃未保存的编辑？"),
      tr("Unsaved task edits will be lost.", "尚未保存的任务编辑将丢失。"),
      tr("Discard", "放弃"), {danger: true});
  }
  async function leave(action) {
    const body = taskBody();
    if (dirty(body)) {
      if (!await confirmLeave(body) || !body.isConnected) return;
      body.querySelectorAll("form.tp-edit").forEach(form => form.remove());
    }
    return action();
  }

  addEventListener("freehand-state", () => {
    const body = taskBody(), cwd = view.state?.cwd;
    if (cache && (cache.sid !== view.session || cache.cwd !== cwd)) cache = null;
    if (!body || !view.session || !cwd || body.dataset.cwd === cwd) return;
    body.replaceChildren();
    guard(open)(body, view.session);
  });

  async function open(body, sid) {
    if (!sid) {
      body.replaceChildren(panelEmpty("folder", tr("Task panel", "任务面板"),
        tr("Start a conversation to use tasks.", "先开始一个对话，再使用任务面板。")));
      return;
    }
    const cwd = view.state.cwd;
    body.inert = false;
    body.dataset.cwd = cwd;
    const instance = body.taskView = Symbol();
    const live = () => body.isConnected && body.taskView === instance &&
      sid === view.session && cwd === view.state?.cwd;
    let directories = [], data, filter = "", sort = "priority", query = "";
    const request = (action, extra = {}) => api(`/api/sessions/${sid}/task-panel`,
      {action, cwd, directories, ...extra});
    const binding = await request("binding");
    if (!live()) return;
    if (binding.cwd !== cwd) throw new Error(tr("Reopen this conversation.", "工作树已变化，请重新打开对话。"));
    directories = binding.directories;
    if (cache?.sid === sid && cache.cwd === cwd) data = cache.data;
    else cache = null;
    const cards = new Map();
    const refs = {};
    function syncSummary() {
      const pending = data.tasks.filter(t => t.status === "completed" && !data.duplicates.includes(t.id)).length;
      const archived = data.validArchived ?? data.count;
      const valid = archived + data.tasks.filter(t => t.status !== "cancelled"
        && !data.duplicates.includes(t.id)).length;
      const done = archived + pending;
      const ratio = valid ? Math.round(done * 100 / valid) : 0;
      refs.rateLabel.textContent = `${tr("Completion rate", "完成率")} ${valid ? `${done} / ${valid}` : "—"}`;
      refs.rateLine.value = ratio;
      refs.rateText.textContent = valid ? `${ratio}%` : "—";
      refs.archiveSummary.textContent = `${tr("Completed archive", "已完成归档")} (${data.count})`;
      refs.hint.hidden = !pending;
      refs.hint.textContent = tr(`${pending} completed. Refresh to archive.`, `有 ${pending} 项已完成，刷新列表后归档。`);
      refs.empty.hidden = !!refs.list.querySelector(".tp-card");
      busy();
    }
    function issueRow(issue) {
      return el("p", "tp-hint tp-issue", `${tr("Needs attention", "需处理")} · ${issue.file}：${issue.reason}`);
    }
    function matches(t) {
      return t.status !== "completed" && (!filter || t.status === filter) &&
        [t.id, t.title, t.description, t.summary, t.user_note].join(" ").toLowerCase().includes(query.toLowerCase());
    }
    function compare(a, b) {
      if (sort === "value") return (b.value || 0) - (a.value || 0) || (a.difficulty || 6) - (b.difficulty || 6);
      if (sort === "created") return stamp(b.created_at) - stamp(a.created_at);
      if (sort === "time") return stamp(modified(b)) - stamp(modified(a));
      return (a.priority || "Z").localeCompare(b.priority || "Z")
        || stamp(a.created_at) - stamp(b.created_at);
    }
    async function save(action, extra, source) {
      const current = data;
      const next = await request(action, extra);
      if (!live() || current !== data) return;
      const t = next.task, prior = cards.get(t.id);
      const index = data.tasks.findIndex(row => row.id === t.id);
      if (index < 0) data.tasks.push(t);
      else data.tasks[index] = t;
      data.versions[t.id] = next.version;
      data.filenames[t.id] = next.filename;
      if (action === "reopen") {
        data.count = next.count;
        data.validArchived = Math.max(0, data.validArchived - 1);
      }
      const expanded = prior?.querySelector("details")?.open;
      source?.remove();
      prior?.remove();
      cards.delete(t.id);
      if (matches(t)) {
        const node = card(t, next.version);
        cards.set(t.id, node);
        if (expanded) node.querySelector("details").open = true;
        const after = [...refs.list.children].find(n => compare(t, n.task) < 0);
        refs.list.insertBefore(node, after || null);
      }
      syncSummary();
      toast(t.status === "completed" ? tr("Refresh to archive.", "已标记完成，刷新列表后归档。")
        : tr("Task saved", "任务已保存"));
    }
    function card(t, version, archiveName = null) {
      const node = el("article", "tp-card");
      node.dataset.status = t.status;
      node.dataset.task = t.id;
      node.task = t;
      const more = el("details"), heading = el("summary"), progress = el("progress");
      progress.max = 100;
      progress.value = t.progress ?? 0;
      const title = el("strong", "", t.title);
      title.title = t.title;
      const time = el("time", "tp-time");
      drawTime(time, t, archiveName ? "completed" : sort);
      heading.append(title, time, icon("chev"));
      more.append(heading, details(t));
      const status = el("span", "tp-state", statuses()[t.status]);
      node.append(more, row(status, progress, el("span", "tp-number", percent(t))));
      if (t.summary) node.append(el("p", "tp-summary", t.summary));
      const actions = row(el("span", "tp-score", `${t.priority || "—"}　${ratings(t)}`));
      const target = {id: t.id, version, filename: archiveName || data.filenames[t.id]};
      const edit = item => save("edit", {...target, item});
      if (archiveName) {
        actions.append(button(tr("Reopen", "重新打开"), () => save("reopen", target, node)));
      } else {
        actions.append(button(tr("Edit", "编辑"), () => {
          if (!node.querySelector("form")) node.append(editor(t, edit, () => {
            if (!matches(t)) { node.remove(); syncSummary(); }
          }));
        }));
        if (t.status === "cancelled") {
          actions.append(button(tr("Restore", "恢复"), () => edit({status: "todo"})));
        } else {
          const label = {todo: tr("Run", "执行"), blocked: tr("Handle blocker", "处理阻塞"),
            pending_confirmation: tr("Handle", "处理"), pending_review: tr("Continue development", "继续开发")
          }[t.status] || tr("Continue", "继续");
          actions.append(button(label, () => send(t, version, label), "tp-send tp-run", "play"));
          if (t.status === "pending_review") {
            actions.append(button(tr("Accept", "验收"), async () => {
              if (await confirmDialog(tr("Accept task", "验收任务"), `${t.title}\n`
                + tr("Mark completed without sending a message?", "标记为已完成，不发送消息？"),
                tr("Confirm accept", "确认验收")) && live() && node.isConnected) await edit({status: "completed"});
            }, "tp-accept", "check"));
          }
        }
      }
      node.append(actions);
      return node;
    }
    async function send(task, version, action) {
      const current = data, folders = directories;
      const child = field("", "", null, "checkbox");
      if (task) {
        const text = tr("Run in a new child conversation", "创建子对话执行此任务");
        child.setAttribute("aria-label", text);
        const label = el("label", "tp-child");
        label.append(child, text);
        const extra = el("div", "tp-confirm");
        extra.append(el("p", "", `${tr("Checkout", "当前工作树")} · ${baseName(cwd)}`),
          el("p", "", `${statuses()[task.status]} · ${percent(task)}　${ratings(task)}`), label,
          el("p", "", tr("Uses this conversation by default.", "默认在当前对话中执行。")));
        if (!await confirmDialog(action, task.title, tr("Confirm run", "确认执行"), {extra})) return;
        if (child.checked && !await confirmLeave(body)) return;
      }
      if (!live() || current !== data || folders !== directories) return;
      const sent = task ? await request("execute", {id: task.id, version, child: child.checked,
        filename: data.filenames[task.id]}) : await request("discover");
      if (!live() || folders !== directories) return;
      if (sent.session !== sid) await openSession(sent.session);
      const skipped = sent.missing?.length ? `${tr("Skipped", "已跳过")} ${sent.missing.join("; ")} · ` : "";
      toast(skipped + tr("Refresh manually after the reply.", "已发送，回复结束后请手动刷新任务列表。"));
    }
    function archiveView() {
      const box = el("details", "tp-archive"), list = el("div", "tp-list");
      refs.archiveSummary = el("summary", "", `${statuses().completed} (${data.count})`);
      box.append(refs.archiveSummary, list);
      let load = 0;
      box.ontoggle = guard(async () => {
        const ticket = ++load;
        list.replaceChildren();
        if (!box.open || !data.count) return;
        const found = await request("completed");
        if (ticket !== load || !box.open || !box.isConnected || !live()) return;
        data.count = found.count;
        data.validArchived = found.tasks.length;
        syncSummary();
        const rows = found.tasks.map(t => card(t, found.versions[t.id], found.filenames[t.id]));
        const issues = (found.issues || []).map(issueRow);
        list.replaceChildren(...issues, ...rows);
        if (!rows.length && !issues.length) {
          list.append(el("p", "tp-hint", tr("No archived tasks can be loaded", "暂无可加载的归档任务")));
        }
      });
      return box;
    }
    function show() {
      if (!data || !refs.list) return;
      query = refs.search?.value ?? query;
      filter = refs.state?.value ?? filter;
      sort = refs.order?.value ?? sort;
      // Reuse whole cards so the editor's callbacks still address the visible card after sorting or filtering.
      const rows = data.tasks.filter(t => matches(t) || cards.get(t.id)?.querySelector("form"));
      refs.list.replaceChildren(...rows.sort(compare).map(t => {
        if (!cards.has(t.id)) cards.set(t.id, card(t, data.versions[t.id]));
        else drawTime(cards.get(t.id).querySelector(".tp-time"), t, sort);
        return cards.get(t.id);
      }));
      syncSummary();
    }
    function tasks() {
      refs.rateLine = el("progress");
      refs.rateLine.max = 100;
      refs.rateLabel = el("strong");
      refs.rateText = el("span");
      body.append(row(refs.rateLabel, refs.rateLine, refs.rateText));
      refs.search = field(tr("Search tasks", "搜索任务"), query, null, "search");
      refs.search.placeholder = refs.search.getAttribute("aria-label");
      refs.state = field(tr("Status", "状态"), filter, {"": tr("All active", "活动区状态"),
        ...Object.fromEntries(Object.entries(statuses()).filter(([k]) => k !== "completed"))});
      refs.order = field(tr("Sort", "排序"), sort, {priority: tr("Priority", "优先级"),
        created: tr("Created", "创建时间"), time: tr("Recent", "最近更新"), value: tr("Value / ease", "高价值低难度")});
      refs.list = el("div", "tp-list");
      refs.hint = el("p", "tp-hint");
      refs.empty = el("p", "tp-hint", tr("No matching active tasks", "暂无符合条件的活动任务"));
      refs.search.oninput = refs.state.onchange = refs.order.onchange = show;
      body.append(row(refs.search, refs.state, refs.order), refs.hint, ...data.issues.map(issueRow),
        refs.list, refs.empty, archiveView());
      show();
    }
    function draw() {
      if (!live()) return;
      cards.clear();
      const location = el("span", "tp-location", ".tasks/");
      location.title = `${tr("Checkout", "当前工作树")} · ${baseName(cwd)}\n${cwd}/.tasks/`;
      const storage = row(el("span", "", tr("Task data", "任务数据")), location,
        button(tr("Open", "打开"), () => request("open")));
      const folder = field(tr("Sources", "资料目录"), directories.join(";"));
      folder.placeholder = tr("Relative paths separated by ;", "相对路径，分号分隔");
      const discover = button(tr("Organize with AI", "AI 整理任务"), () => send(), "tp-send ink");
      const sync = () => {
        folder.value = directories.join(";");
        folder.title = directories.join("\n") || folder.placeholder;
        discover.toggleAttribute("data-empty", !directories.length);
        discover.title = directories.length ? tr("Only add new tasks", "仅发现新增任务，不改已有任务")
          : tr("Choose a source folder first", "请先选择资料目录");
        busy();
      };
      const bind = async (directory, picked) => {
        if (!live() || folder.disabled) return;
        folder.disabled = true;
        try {
          const next = await request("bind", {directory, picked});
          if (live()) {
            directories = next.directories;
            delete binding.previous;
            body.querySelector(".tp-previous")?.remove();
          }
        } finally {
          folder.disabled = false;
          sync();
        }
      };
      const choose = button(tr("Choose", "选择"), async () => {
        const typed = folder.value.trim();
        if (desktop?.pickFolder) {
          const picked = await desktop.pickFolder();
          if (picked) await bind(typed, picked);
        } else if (typed !== directories.join(";")) await bind(typed);
        else {
          const picked = await askText(tr("Add source folder", "追加资料目录"), folder.placeholder, "",
            {action: tr("Add", "追加")});
          if (picked?.trim()) await bind(`${typed};${picked}`);
        }
      });
      folder.onkeydown = guard(async e => {
        if (e.key === "Enter" && !e.isComposing) await bind(folder.value);
      });
      const top = el("div", "tp-folders");
      top.append(storage, row(el("span", "", tr("Sources", "资料目录")), folder, choose));
      body.replaceChildren(top, row(discover, button(tr("Refresh", "刷新"), refresh, "tp-refresh", "refresh")));
      sync();
      if (binding.previous) {
        top.after(el("p", "tp-issue tp-previous", tr(
          `Old folder ${binding.previous} is a source only. Existing tasks were not moved to .tasks/.`,
          `原目录 ${binding.previous} 现仅作资料目录，原任务未迁移到 .tasks/。`)));
      }
      if (data?.message) body.append(el("p", "tp-hint tp-message", data.message));
      if (data) tasks();
      body.append(el("p", "tp-hint", data?.time ? `${tr("Last refresh", "上次刷新")} · ${data.time}`
        : tr("Refresh to load tasks. No automatic updates.", "点击刷新列表加载任务，不会自动刷新。")));
      busy();
    }
    async function refresh() {
      if (!await confirmLeave(body) || !live()) return;
      body.inert = true;
      try {
        const next = await request("refresh");
        if (!live()) return;
        data = {...next, time: new Date().toLocaleTimeString()};
        cache = {sid, cwd, data};
        draw();
      } finally {
        if (live()) body.inert = false;
      }
    }
    draw();
  }
  window.freehandTaskPanel = {open, leave};
})();
