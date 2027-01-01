"use strict";
(() => {
  const { tr } = window.freehandI18n;
  const statuses = () => ({todo: tr("To do"), in_progress: tr("In progress"),
    pending_confirmation: tr("Needs input"), blocked: tr("Blocked"),
    pending_review: tr("In review"), completed: tr("Completed"),
    paused: tr("Paused"), cancelled: tr("Cancelled")});
  const row = (...nodes) => {
    const r = el("div", "tp-row");
    r.append(...nodes);
    return r;
  };
  const button = (glyph, label, fn, cls = "") => {
    const b = panelButton(glyph, label, `btn ${cls}`);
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
    const body = taskBody();
    if (!body) return;
    const manager = body.manager;
    const blocked = body.dataset.flow ? !manager || view.busyIds?.has(manager.id)
      : atWork(view.state) || isSendLocked();
    for (const b of body.querySelectorAll(".tp-send, .tp-arrange")) {
      const unavailable = b.classList.contains("tp-arrange") ? !manager : blocked;
      b.disabled = unavailable || b.hasAttribute("data-pending") || b.hasAttribute("data-empty");
    }
  }

  const snapshot = form => JSON.stringify([...form.querySelectorAll("input,select,textarea")]
    .map(n => n.value));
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
    add("title", tr("Title")).required = true;
    add("description", tr("Description"), null, "textarea");
    add("status", tr("Status"), statuses());
    Object.assign(add("progress", tr("Progress %"), null, "number"), {min: 0, max: 100});
    const unknown = tr("Not rated");
    add("priority", tr("Priority"), {"": unknown, P0: "P0", P1: "P1", P2: "P2", P3: "P3"});
    const scale = {"": unknown, 1: "1", 2: "2", 3: "3", 4: "4", 5: "5"};
    add("value", tr("Value"), scale);
    add("difficulty", tr("Difficulty"), scale);
    add("summary", tr("Status note"));
    add("user_note", tr("Your note"), null, "textarea");
    const submit = panelButton("save", tr("Save"), "btn ink");
    submit.type = "submit";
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
    form.append(row(button("close", tr("Cancel"), () => form.cancel()), submit));
    form.tpInitial = snapshot(form);
    return form;
  }

  function completionStats({ tasks, duplicates, validArchived, count }) {
    // Only expanded archives have been validated. Never count a duplicate as another task.
    const archived = validArchived ?? count;
    const excluded = new Set(duplicates);
    let valid = archived, pending = 0;
    for (const task of tasks) {
      if (task.status === "cancelled" || excluded.has(task.id)) continue;
      valid++;
      if (task.status === "completed") pending++;
    }
    const done = archived + pending;
    return { valid, done, pending, ratio: valid ? Math.round(done * 100 / valid) : 0 };
  }

  const percent = t => t.progress == null ? "—" : t.progress + "%";
  const score = n => n ? `${n}/5` : "—";
  const ratings = t => `${tr("Value")} ${score(t.value)}　${tr("Difficulty")} ${score(t.difficulty)}`;
  const stamp = value => Date.parse(value) || 0;
  const fullTime = value => stamp(value) ? new Date(value).toLocaleString() : "—";
  const modified = t => t.updated_at || t.created_at;
  function drawTime(node, t, field) {
    const value = field === "completed" ? t.completed_at || modified(t)
      : field === "created" ? t.created_at : modified(t);
    const d = new Date(value), pad = n => String(n).padStart(2, "0");
    node.textContent = stamp(value)
      ? `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}` : "—";
    node.title = `${tr("Created")}: ${fullTime(t.created_at)}\n`
      + `${tr("Updated")}: ${fullTime(t.updated_at)}`;
    if (t.completed_at) node.title += `\n${tr("Completed")}: ${fullTime(t.completed_at)}`;
  }
  function details(t) {
    const dl = el("dl", "tp-details");
    const fields = {description: tr("Description"), expected_benefit: tr("Benefit"),
      acceptance: tr("Acceptance"), plan: tr("Plan"), completed: tr("Work completed"),
      remaining: tr("Remaining"), next_step: tr("Next step"), dependencies: tr("Depends on"),
      blocker: tr("Blocker"), references: tr("References"), user_note: tr("Your note"),
      created_at: tr("Created"), updated_at: tr("Updated"), completed_at: tr("Completed")};
    for (const [key, label] of Object.entries(fields)) {
      const value = t[key];
      if (!value?.length && !["created_at", "updated_at"].includes(key)) continue;
      const text = key.endsWith("_at") ? fullTime(value) : value;
      dl.append(el("dt", "", label), el("dd", "raw", Array.isArray(text) ? text.join("\n") : text));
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
    return confirmDialog(tr("Discard unsaved edits?"),
      tr("Unsaved task edits will be lost."),
      tr("Discard"), {danger: true});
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
    if (body?.dataset.flow) return;
    if (!body || !view.session || !cwd || body.dataset.cwd === cwd) return;
    body.replaceChildren();
    guard(open)(body, view.session);
  });

  async function open(body, sid, {project, flow} = {}) {
    if (!sid && !flow) {
      body.replaceChildren(panelEmpty("folder", tr("Task panel"),
        tr("Start a conversation to use tasks.")));
      return;
    }
    const cwd = flow?.worktree ?? view.state.cwd;
    const heading = el("h2", "raw");
    if (flow) {
      body.dataset.flow = flow.id;
      body.updateFlow = lane => {
        body.manager = lane.rows.find(row => row.stage === "pinned");
        heading.textContent = `${tr("Task panel")} · ${lane.title}`;
        busy();
      };
      body.updateFlow(flow);
    }
    body.inert = false;
    body.dataset.cwd = cwd;
    const instance = body.taskView = Symbol();
    const live = () => body.isConnected && body.taskView === instance &&
      (flow ? view.drawer === "flowInfo" : sid === view.session && cwd === view.state?.cwd);
    let directories = [], data, filter = "", sort = "priority", query = "";
    function request(action, extra = {}) {
      const args = {action, cwd, directories, ...extra};
      if (!flow) return api(`/api/sessions/${sid}/task-panel`, args);
      return api("/api/workflow/flows/task-panel", {path: project, flow: flow.id, manager: body.manager?.id, ...args});
    }
    const binding = await request("binding");
    if (!live()) return;
    if (binding.cwd !== cwd) throw new Error(tr("Reopen this conversation."));
    directories = binding.directories;
    if (flow) {
      cache = null;
      data = {...binding.board, time: new Date().toLocaleTimeString()};
      freehandWorkflow.panelTasksChanged(cwd, data.workflow);
    } else if (cache?.sid === sid && cache.cwd === cwd) data = cache.data;
    else cache = null;
    const cards = new Map();
    const refs = {};
    function syncSummary() {
      const { valid, done, pending, ratio } = completionStats(data);
      refs.rateLabel.textContent = `${tr("Completion rate")} ${valid ? `${done} / ${valid}` : "—"}`;
      refs.rateLine.value = ratio;
      refs.rateText.textContent = valid ? `${ratio}%` : "—";
      refs.archiveSummary.textContent = `${tr("Completed archive")} (${data.count})`;
      refs.hint.hidden = !pending;
      refs.hint.textContent = tr("$1 completed. Refresh to archive.", pending);
      refs.empty.hidden = !!refs.list.querySelector(".tp-card");
      busy();
    }
    function issueRow(issue) {
      return el("p", "tp-hint tp-issue", `${tr("Needs attention")} · ${issue.file}：${issue.reason}`);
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
        || stamp(a.created_at) - stamp(b.created_at)
        // Tasks from a single import can be microseconds apart, below Date.parse's resolution.
        || (a.created_at || "").localeCompare(b.created_at || "");
    }
    async function save(action, extra, source) {
      const current = data;
      const next = await request(action, extra);
      // Other tasks may have changed since the last manual refresh of this list.
      freehandWorkflow.panelTasksChanged(cwd);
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
      toast(t.status === "completed" ? tr("Refresh to archive.")
        : tr("Task saved"));
    }
    function card(t, version, archiveName = null) {
      const node = el("article", "tp-card");
      node.dataset.status = t.status;
      node.dataset.task = t.id;
      node.task = t;
      const more = el("details"), heading = el("summary"), progress = el("progress");
      progress.max = 100;
      progress.value = t.progress ?? 0;
      const title = el("strong", "raw", t.title);
      title.title = t.title;
      const time = el("time", "tp-time");
      drawTime(time, t, archiveName ? "completed" : sort);
      heading.append(title, time, icon("chev"));
      more.append(heading, details(t));
      const status = el("span", "tp-state", statuses()[t.status]);
      node.append(more, row(status, progress, el("span", "tp-number", percent(t))));
      if (t.summary) node.append(el("p", "tp-summary raw", t.summary));
      const actions = row(el("span", "tp-score", `${t.priority || "—"}　${ratings(t)}`));
      const target = {id: t.id, version, filename: archiveName || data.filenames[t.id]};
      const edit = item => save("edit", {...target, item});
      if (archiveName) {
        actions.append(button("rewind", tr("Reopen"), () => save("reopen", target, node)));
      } else {
        actions.append(button("pencil", tr("Edit"), () => {
          if (!node.querySelector("form")) node.append(editor(t, edit, () => {
            if (!matches(t)) { node.remove(); syncSummary(); }
          }));
        }));
        if (t.status === "cancelled") {
          actions.append(button("rewind", tr("Restore"), () => edit({status: "todo"})));
        } else {
          if (flow) {
            actions.append(button("workflow", tr("Arrange"), async () => {
              const manager = body.manager;
              const task = await request("arrange", target);
              if (live()) await freehandWorkflow.fillTaskDraft(manager.id, task);
            }, "tp-arrange tp-run"));
          } else {
            const label = {todo: tr("Run"), blocked: tr("Handle blocker"),
              pending_confirmation: tr("Handle"), pending_review: tr("Continue development")
            }[t.status] || tr("Continue");
            actions.append(button("play", label, () => send(t, version, label), "tp-send tp-run"));
          }
          if (t.status === "pending_review") {
            actions.append(button("check", tr("Accept"), async () => {
              if (await confirmDialog(tr("Accept task"), `${t.title}\n`
                + tr("Mark completed without sending a message?"),
                tr("Confirm accept"), {rawText: true}) && live() && node.isConnected) {
                await edit({status: "completed"});
              }
            }, "tp-accept"));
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
        const text = tr("Run in a new child conversation");
        child.setAttribute("aria-label", text);
        const label = el("label", "tp-child");
        label.append(child, text);
        const extra = el("div", "tp-confirm");
        extra.append(el("p", "", `${tr("Checkout")} · ${baseName(cwd)}`),
          el("p", "", `${statuses()[task.status]} · ${percent(task)}　${ratings(task)}`));
        if (!view.treeUI.inFlow()) {
          extra.append(label, el("p", "", tr("Uses this conversation by default.")));
        }
        if (!await confirmDialog(action, task.title, tr("Confirm run"), {extra, rawText: true})) return;
        if (child.checked && !await confirmLeave(body)) return;
      }
      if (!live() || current !== data || folders !== directories) return;
      const sent = task ? await request("execute", {id: task.id, version, child: child.checked,
        filename: data.filenames[task.id]}) : await request("discover");
      if (flow) {
        if (sent.session !== view.session) flow.organizing = sent.session;
        await loadOverview();
      }
      if (!live() || folders !== directories) return;
      if (!flow && sent.session !== sid) await openSession(sent.session);
      const skipped = sent.missing?.length ? `${tr("Skipped")} ${sent.missing.join("; ")} · ` : "";
      toast(skipped + tr("Refresh manually after the reply."));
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
          list.append(el("p", "tp-hint", tr("No archived tasks can be loaded")));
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
      refs.search = field(tr("Search tasks"), query, null, "search");
      refs.search.placeholder = refs.search.getAttribute("aria-label");
      refs.state = field(tr("Status"), filter, {"": tr("All active"),
        ...Object.fromEntries(Object.entries(statuses()).filter(([k]) => k !== "completed"))});
      refs.order = field(tr("Sort"), sort, {priority: tr("Priority"),
        created: tr("Created"), time: tr("Recent"), value: tr("Value / ease")});
      refs.list = el("div", "tp-list");
      refs.hint = el("p", "tp-hint");
      refs.empty = el("p", "tp-hint", tr("No matching active tasks"));
      refs.search.oninput = refs.state.onchange = refs.order.onchange = show;
      body.append(row(refs.search, refs.state, refs.order), refs.hint, ...data.issues.map(issueRow),
        refs.list, refs.empty, archiveView());
      show();
    }
    function draw() {
      if (!live()) return;
      cards.clear();
      const location = el("span", "tp-location", ".tasks/");
      location.title = `${tr("Checkout")} · ${baseName(cwd)}\n${joinPath(cwd, ".tasks/")}`;
      const storage = row(el("span", "", tr("Task data")), location,
        button("folderOpen", tr("Open"), () => request("open")));
      const folderLabel = tr("Task folders");
      const folder = field(folderLabel, directories.join(";"));
      folder.placeholder = tr("Relative paths separated by ;");
      const discover = button("skill", tr("Organize with AI"), () => send(), "tp-send ink");
      const sync = () => {
        folder.value = directories.join(";");
        folder.title = directories.join("\n") || folder.placeholder;
        discover.toggleAttribute("data-empty", !directories.length);
        const detail = directories.length ? tr("Only add new tasks") : tr("Choose a source folder first");
        discover.title = `${tr("Organize with AI")} · ${detail}`;
        busy();
      };
      const bind = async (directory, picked) => {
        if (!live() || folder.disabled) return;
        folder.disabled = true;
        try {
          const next = await request("bind", {directory, picked});
          if (live()) directories = next.directories;
        } finally {
          folder.disabled = false;
          sync();
        }
      };
      const choose = button("folder", tr("Choose"), async () => {
        const typed = folder.value.trim();
        if (desktop?.pickFolder) {
          const picked = await desktop.pickFolder();
          if (picked) await bind(typed, picked);
        } else if (typed !== directories.join(";")) await bind(typed);
        else {
          const picked = await askText(tr("Add source folder"), folder.placeholder, "",
            {action: tr("Add")});
          if (picked?.trim()) await bind(`${typed};${picked}`);
        }
      });
      folder.onkeydown = guard(async e => {
        if (e.key === "Enter" && !e.isComposing) await bind(folder.value);
      });
      const top = el("div", "tp-folders");
      const reload = button("refresh", tr("Refresh"), refresh, "tp-refresh");
      top.append(storage, row(el("span", "", folderLabel), folder, choose, discover, reload));
      body.replaceChildren(top);
      if (flow) body.prepend(heading);
      sync();
      if (data?.message) body.append(el("p", "tp-hint tp-message", data.message));
      if (data) tasks();
      body.append(el("p", "tp-hint", data?.time ? `${tr("Last refresh")} · ${data.time}`
        : tr("Refresh to load tasks. No automatic updates.")));
      busy();
    }
    async function refresh() {
      if (!await confirmLeave(body) || !live()) return;
      body.inert = true;
      try {
        const next = await request("refresh");
        if (!live()) return;
        data = {...next, time: new Date().toLocaleTimeString()};
        if (!flow) cache = {sid, cwd, data};
        draw();
        freehandWorkflow.panelTasksChanged(cwd, next.workflow);
      } finally {
        if (live()) body.inert = false;
      }
    }
    draw();
  }
  window.freehandTaskPanel = {open, leave, syncInput: busy};
})();
