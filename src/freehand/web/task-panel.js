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
      b.disabled = atWork(view.state) || b.hasAttribute("data-pending");
    }
  }
  addEventListener("freehand-state", busy);

  function editor(task, save) {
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
      submit.disabled = true;
      try { await save(patch); } finally { submit.disabled = false; }
    });
    form.append(row(button(tr("Cancel", "取消"), () => form.remove()), submit));
    return form;
  }

  const percent = t => t.progress == null ? "—" : t.progress + "%";
  const score = n => n ? `${n}/5` : "—";
  const ratings = t => `${tr("Value", "价值")} ${score(t.value)}　${tr("Difficulty", "难度")} ${score(t.difficulty)}`;
  function details(t) {
    const dl = el("dl", "tp-details");
    const fields = {description: tr("Description", "任务描述"), expected_benefit: tr("Benefit", "预期收益"),
      acceptance: tr("Acceptance", "验收标准"), plan: tr("Plan", "实施方案"), completed: tr("Done", "已完成内容"),
      remaining: tr("Remaining", "剩余工作"), next_step: tr("Next", "下一步"), dependencies: tr("Depends on", "依赖任务"),
      blocker: tr("Blocker", "阻塞原因"), references: tr("References", "关联资料"), user_note: tr("Your note", "用户备注"),
      updated_at: tr("Updated", "更新时间")};
    for (const [key, label] of Object.entries(fields)) {
      const value = t[key];
      if (!value?.length) continue;
      const text = key === "updated_at" ? new Date(value).toLocaleString() : value;
      dl.append(el("dt", "", label), el("dd", "", Array.isArray(text) ? text.join("\n") : text));
    }
    if (!dl.childElementCount) dl.append(tr("No details", "暂无详细资料"));
    return dl;
  }

  const cache = new Map();
  addEventListener("freehand-state", () => {
    const body = document.querySelector('[data-section="taskPanel"]');
    if (!body || !view.session || !view.state?.cwd || body.dataset.cwd === view.state.cwd) return;
    cache.delete(view.session);
    body.replaceChildren();
    guard(open)(body, view.session);
  });
  async function open(body, sid) {
    if (!sid) {
      body.replaceChildren(panelEmpty("folder", tr("Task panel", "任务面板"),
        tr("Start a conversation to choose a folder.", "先开始一个对话，再选择任务目录。")));
      return;
    }
    const cwd = view.state.cwd;
    body.dataset.cwd = cwd;
    const live = () => body.isConnected && sid === view.session && cwd === view.state?.cwd;
    let path = "", data, query = "", filter = "", sort = "priority";
    const request = (action, extra) => api(`/api/sessions/${sid}/task-panel`, {action, cwd, path, ...extra});
    const location = await request("binding");
    if (!live()) return;
    if (location.cwd !== cwd) throw new Error(tr("Reopen this conversation.", "工作树已变化，请重新打开对话。"));
    path = location.path;
    const saved = cache.get(sid);
    if (saved?.path === path && saved.cwd === cwd) data = saved.data;
    const save = async (action, extra = {}) => {
      if (!live()) return;
      const current = path;
      const next = await request(action, {revision: data?.revision, ...extra});
      if (current !== path || !live()) return;
      next.time = action === "refresh" ? new Date().toLocaleTimeString() : data?.time;
      data = next;
      cache.set(sid, {cwd, path, data});
      draw();
    };
    const bind = async directory => {
      if (directory == null || !live()) return;
      path = (await request("bind", {directory})).path;
      cache.delete(sid);
      data = null;
      filter = query = "";
      draw();
    };
    const send = async task => {
      const child = field("", "", null, "checkbox");
      const revision = data?.revision, folder = path;
      if (task) {
        const label = el("label", "tp-child");
        const text = tr("Run in a new child conversation", "创建子对话执行此任务");
        child.setAttribute("aria-label", text);
        label.append(child, text);
        const extra = el("div", "tp-confirm");
        extra.append(el("p", "", `${statuses()[task.status]} · ${percent(task)}　${ratings(task)}`), label,
          el("p", "", tr("Uses this conversation by default.", "默认在当前对话中执行。")));
        if (!await confirmDialog(tr("Run task", "执行任务"), `${task.id}  ${task.title}`,
          tr("Confirm run", "确认执行"), {extra})) return;
      }
      if (!live() || folder !== path || data?.revision !== revision) return;
      const sent = await request(task ? "execute" : "discover", {revision, id: task?.id, child: child.checked});
      if (!live()) return;
      if (sent.session !== sid) await openSession(sent.session);
      toast(tr("Refresh manually after the reply.", "已发送，回复结束后请手动刷新任务列表。"));
    };
    function card(t, versions) {
      const node = el("article", "tp-card");
      node.dataset.status = t.status;
      node.dataset.task = t.id;
      const more = el("details"), heading = el("summary"), progress = el("progress");
      progress.max = 100;
      progress.value = t.progress ?? 0;
      heading.append(el("span", "tp-id", t.id), el("strong", "", t.title), icon("chev"));
      more.append(heading, details(t));
      const status = el("span", "tp-state", statuses()[t.status]);
      node.append(more, row(status, progress, el("span", "tp-number", percent(t))));
      if (t.summary) node.append(el("p", "tp-summary", t.summary));
      const actions = row(el("span", "tp-score", `${t.priority || "—"}　${ratings(t)}`));
      if (versions) {
        actions.append(button(tr("Reopen", "重新打开"), () => save("reopen", {id: t.id, version: versions[t.id]})));
      } else {
        actions.append(button(tr("Edit", "编辑"), () => {
          if (node.querySelector("form")) return;
          node.append(editor(t, item => save("edit", {id: t.id, item})));
        }));
        if (t.status !== "completed") {
          const run = t.status === "todo" ? tr("Run", "执行") : tr("Continue", "继续");
          actions.append(button(run, () => send(t), "tp-send tp-run", "play"));
        }
      }
      node.append(actions);
      return node;
    }
    function archive() {
      const box = el("details", "tp-archive"), list = el("div", "tp-list");
      box.append(el("summary", "", `${statuses().completed} (${data.count})`), list);
      let load = 0;
      box.ontoggle = guard(async () => {
        const ticket = ++load;
        list.replaceChildren();
        if (!box.open || !data.count) return;
        const found = await request("completed");
        if (ticket !== load || !box.open || !box.isConnected) return;
        list.replaceChildren(...found.tasks.map(t => card(t, found.versions)));
      });
      return box;
    }
    function tasks() {
      const count = data.count + data.tasks.length;
      const done = data.count + data.tasks.filter(t => t.status === "completed").length;
      const ratio = count ? Math.round(done * 100 / count) : 0;
      const line = el("progress");
      line.max = 100;
      line.value = ratio;
      const label = `${tr("Completed", "已完成")} ${done} / ${count}`;
      body.append(row(el("strong", "", label), line, `${ratio}%`));
      const search = field(tr("Search tasks", "搜索任务"), query, null, "search");
      search.placeholder = search.getAttribute("aria-label");
      const state = field(tr("Status", "状态"), filter, {"": tr("All active", "全部状态"), ...statuses()});
      const order = field(tr("Sort", "排序"), sort, {priority: tr("Priority", "优先级"),
        value: tr("Value / ease", "高价值低难度"), time: tr("Recent", "最近更新")});
      const list = el("div", "tp-list");
      const show = () => {
        query = search.value;
        filter = state.value;
        sort = order.value;
        const rows = data.tasks.filter(t => (!filter || t.status === filter) &&
          [t.id, t.title, t.description, t.summary, t.user_note].join(" ").toLowerCase().includes(query.toLowerCase()));
        rows.sort((a, b) => sort === "value" ? (b.value || 0) - (a.value || 0)
          || (a.difficulty || 6) - (b.difficulty || 6) : sort === "time"
            ? (b.updated_at || "").localeCompare(a.updated_at || "")
            : (a.priority || "Z").localeCompare(b.priority || "Z")
              || (a.created_at || "").localeCompare(b.created_at || ""));
        list.replaceChildren(...rows.map(t => card(t)));
        if (!rows.length) list.append(el("p", "tp-hint", tr("No matching tasks", "暂无符合条件的任务")));
        busy();
      };
      search.oninput = state.onchange = order.onchange = show;
      body.append(row(search, state, order), list, archive());
      show();
    }
    function draw() {
      if (!live()) return;
      const folder = field(tr("Task folder", "任务目录"), path);
      folder.placeholder = tr("Relative to this checkout", "相对当前工作树的路径");
      const choose = button(tr("Choose", "选择"), async () => {
        const typed = folder.value.trim();
        const picked = desktop?.pickFolder ? await desktop.pickFolder()
          : typed && typed !== path ? typed
          : await askText(tr("Choose task folder", "选择任务目录"), folder.placeholder, path, {action: tr("Choose", "选择")});
        if (picked?.trim() && picked !== path) await bind(picked.trim());
      });
      folder.onkeydown = guard(async e => {
        const value = folder.value.trim();
        if (e.key === "Enter" && !e.isComposing && value && value !== path) await bind(value);
      });
      const top = row(folder, choose, button(tr("Open", "打开"), () => request("open")));
      folder.title = `${cwd}/${path}`;
      const checkout = el("p", "tp-hint", `${tr("Checkout", "当前工作树")} · ${baseName(cwd)}`);
      checkout.title = cwd;
      body.replaceChildren(top, checkout);
      const toolbar = row(button(tr("Organize with AI", "AI 整理任务"), () => send(null), "tp-send ink"),
        button(tr("Refresh", "刷新列表"), () => save("refresh"), "tp-refresh", "refresh"));
      if (data) {
        toolbar.append(button(tr("New", "新建"), () => {
          if (!body.querySelector(":scope > form")) {
            toolbar.after(editor({status: "todo", progress: 0}, item => save("new", {item})));
          }
        }, "", "plus"));
      }
      body.append(toolbar);
      if (data?.message) body.append(el("p", "tp-hint", data.message));
      if (data) tasks();
      body.append(el("p", "tp-hint", data?.time ? `${tr("Last refresh", "上次刷新")} · ${data.time}`
        : tr("Refresh to load tasks. No automatic updates.", "点击刷新列表加载任务，不会自动刷新。")));
      busy();
    }
    draw();
  }
  window.freehandTaskPanel = {open};
})();
