// Project tools stay together so the conversation has room even when a side panel is open.
// Only the explicit merge action can hand a failure to the conversation.
(() => {
  const T = window.FreehandTerminal;
  const zh = () => document.documentElement.lang === "zh-CN";
  const tr = (en, cn) => (zh() && cn ? cn : en);
  let summary = null, summaryFor = "", summaryReq = 0, scripts = [], scriptsFor = "";
  let scriptsRevision = 0, overviewDirty = false, loadingScripts;

  // ---- where the controls act: the open conversation, else the project chosen on the new-session page ----------
  const place = () => (view.session ? { session: view.session }
    : view.cwd ? { folder: view.cwd } : null);
  const placeKey = () => view.session ? `s:${view.session}:${view.state?.cwd || ""}`
    : view.cwd ? `f:${view.cwd}` : "";
  const get = (name, data = {}, signal) => {
    const where = place();
    if (!where) return Promise.reject(new Error(tr("Choose a project first.", "请先选择项目。")));
    if (where.folder) {
      const project = view.overview?.projects.find(p => p.path === where.folder);
      if (project?.sessions[0]) where.project_session = project.sessions[0].id;
    }
    return api(`/api/workbench/${name}?${new URLSearchParams({ ...where, ...data })}`, undefined, signal);
  };
  const post = (name, data = {}) => api(`/api/workbench/${name}`, { ...place(), ...data });
  const button = (cls, title, ...children) => {
    const b = el("button", cls);
    b.type = "button";
    if (title) { b.title = title; b.setAttribute("aria-label", title); }
    b.append(...children);
    return b;
  };
  const openUrl = (url) => { if (url) window.open(url, "_blank", "noopener"); };

  // ---- header ---------------------------------------------------------------------------------------------------
  const workspaceButton = button("icon workspace-menu", "Workspace overview", icon("overview"));
  workspaceButton.setAttribute("aria-haspopup", "menu");
  workspaceButton.dataset.menu = "workspace";
  const panelToggle = button("icon panel-toggle", "", icon("panel"));
  $("more").after(workspaceButton, panelToggle);

  function drawHeader() {
    const hasPlace = Boolean(place());
    workspaceButton.disabled = !hasPlace;
    const panelOpen = !$("drawer").hidden;
    panelToggle.disabled = false;
    panelToggle.title = `${panelOpen ? tr("Hide the side panel", "隐藏侧边面板")
      : tr("Show the side panel: changes, files, Git, preview", "显示侧边面板：改动、文件、Git、预览")} (${MOD}${ALT}B)`;
    panelToggle.setAttribute("aria-label", panelToggle.title);
    panelToggle.setAttribute("aria-pressed", String(panelOpen));
    const terminalLabel = document.querySelector(".workspace-overview .overview-terminal .menu-label");
    if (terminalLabel) terminalLabel.textContent = tr(dock.hidden ? "Terminal" : "Hide terminal",
      dock.hidden ? "终端" : "隐藏终端");
  }
  const overviewRow = (label, action, glyph, hint = "", cls = "") => {
    const row = el("span", "overview-row");
    row.append(typeof glyph === "string" ? icon(glyph) : glyph, el("span", "menu-label", label),
      el("span", "overview-hint", hint));
    return [row, action, cls];
  };
  function drawChangeCount() {
    const row = document.querySelector(".workspace-overview .overview-changes");
    if (!row) return;
    const count = view.changes?.files.length || 0;
    row.querySelector(".overview-hint").textContent = count ? tr(plural(count, "file"), `${count} 个文件`) : "";
    const label = view.changes?.label;
    row.title = tr(`What the files changed ${since(label)}`,
      label ? `自“${label}”以来的文件改动` : "自上一条消息以来的文件改动");
  }
  addEventListener("freehand-changes", drawChangeCount);
  // The editor chosen in Settings, by name and, for VS Code, by its own blue mark.
  const EDITORS = { code: "VS Code", cursor: "Cursor", windsurf: "Windsurf", zed: "Zed" };
  function editorRow() {
    const id = recall("freehand.editor", "code"), name = EDITORS[id];
    let glyph = "code";
    if (id === "code" && typeof FILE_ICONS !== "undefined") {
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      svg.setAttribute("class", "i file-type fi-vscode");
      svg.setAttribute("viewBox", "0 0 16 16");
      svg.setAttribute("aria-hidden", "true");
      svg.innerHTML = FILE_ICONS.symbols.vscode;
      glyph = svg;
    }
    return overviewRow(name ? tr(`Open in ${name}`, `在 ${name} 中打开`) : tr("Open in editor", "在编辑器中打开"),
      () => guard(() => window.freehandWorkbench.editor("."))(), glyph, "", "overview-editor");
  }
  // Everything is in this one list, short as it is; the web preview is a tab of the side panel.
  workspaceButton.addEventListener("click", async () => {
    // Local tab reads don't know the current push target, changes or PR. Resolve actions only when requested.
    if (overviewDirty) {
      closeMenus();
      const id = ++menuReq, focus = document.activeElement;
      const overview = () => id === menuReq && focus === document.activeElement && !view.menuFrom;
      if (!await refresh({ overview }) || !overview()) return;
    }
    const project = view.session ? view.state?.project : view.cwd;
    const quick = summary?.quick;
    popMenu(workspaceButton, [
      overviewRow(tr("Files", "文件"), () => openPanel("files"), "file"),
      ...(view.session ? [overviewRow(tr("Changes", "改动"), () => openPanel("changes"), "pencil", "",
        "overview-changes")] : []),
      overviewRow(tr(dock.hidden ? "Terminal" : "Hide terminal", dock.hidden ? "终端" : "隐藏终端"),
        () => terminal.toggle(), "terminal", `${MOD}J`, "overview-terminal"),
      ...(view.session ? ["-", editorRow()] : []),
      ...(summary?.repo && view.session ? ["-",
        ...(quick?.action ? [overviewRow(tr(quick.label, QUICK_ZH[quick.label]),
          () => guard(runGit)(quick.action), "git", "", "git-action")] : []),
        summary.vcs === "hg" ? overviewRow(tr("Hg actions…", "Hg 操作…"), () => openPanel("git"), "more")
          : overviewRow(tr("Git actions…", "Git 操作…"), showGitMenu, "more")] : []),
      ...(project ? ["-", overviewRow(tr("Project scripts…", "项目脚本…"), showScriptsMenu, "terminal")] : []),
    ], "workspace-overview");
    drawChangeCount();
    const quickButton = document.querySelector(".workspace-overview .git-action");
    if (quickButton) quickButton.title = describe(quick.action);
  });
  function showScriptsMenu() {
    popMenu(workspaceButton, [
      ...scripts.map((s) => [s.name, () => guard(runScript)(s)]),
      ...(scripts.length ? ["-"] : []),
      [tr(scripts.length ? "Edit scripts…" : "Add script…", scripts.length ? "编辑脚本…" : "添加脚本…"),
        () => guard(editScripts)()],
    ], "workspace-scripts");
  }
  const ALT = /Mac/.test(navigator.platform) ? "⌥" : "Alt+";
  const QUICK_ZH = { "Commit": "提交", "Commit & push": "提交并推送", "Commit, push & PR": "提交、推送并开 PR",
    "Push": "推送", "Push & create PR": "推送并创建 PR", "Pull": "拉取", "View PR": "查看 PR", "Create PR": "创建 PR",
    "Sync": "同步", "Up to date": "已是最新" };
  function describe(action) {
    const s = summary || {};
    const to = s.push_to || s.upstream || (s.remote ? `${s.remote}/${s.branch}` : "");
    return {
      commit: tr(`Commit all ${s.changes} changed files on ${s.branch}`, `提交 ${s.branch} 上全部 ${s.changes} 个改动文件`),
      "commit-push": tr(`Commit all changes and push to ${to}`, `提交全部改动并推送到 ${to}`),
      "commit-push-pr": tr(`Commit, push to ${to} and open a pull request into ${s.default}`,
        `提交、推送到 ${to}，并向 ${s.default} 发起 PR`),
      push: tr(`Push ${s.ahead} commits to ${to}`, `推送 ${s.ahead} 个提交到 ${to}`),
      "push-pr": tr(`Push and open a pull request into ${s.default}`, `推送并向 ${s.default} 发起 PR`),
      pr: tr(`Open a pull request into ${s.default}`, `向 ${s.default} 发起 PR`),
      pull: tr(`Pull ${s.behind} commits from ${to}`, `从 ${to} 拉取 ${s.behind} 个提交`),
      "view-pr": s.pr?.url || "",
    }[action] || "";
  }

  function checkout() {
    if (view.drawer === "workbench" && !$("drawer").hidden) {
      return $("drawer-body").querySelector('.workbench[data-section="git"]')?.checkout;
    }
  }
  let refreshTimer;
  async function refresh({ pr = true, overview, initial = false } = {}) {
    if (!overview) clearTimeout(refreshTimer);
    const key = placeKey(), id = overview ? summaryReq : ++summaryReq, revision = scriptsRevision;
    if (!key) { summary = null; scripts = []; drawAll(); return; }
    const panel = !overview && checkout(), tab = panel?.tab, cwd = view.state?.cwd;
    const localView = tab === "Branches";
    const current = () => id === summaryReq && key === placeKey() && (!overview || overview());
    const showing = () => panel && panel === checkout() && tab === panel.tab;
    const params = { pr: pr ? "1" : "0", ...(tab ? { tab, cwd } : {}) };
    let result;
    try {
      if (tab === "Worktrees") {
        const data = await get("worktree-snapshot", { cwd });
        if (!current() || !showing() || data.cwd !== cwd) return;
        if (!data.repo) return panel.failed(tr("Not a repository.", "不是版本库。"));
        panel.snapshot(data);
        // A saved list must never supply the live branch for sending or merging.
        if (!summary || summaryFor !== key) void refresh({ pr: false, overview: current });
        else void checkBranch();
        return data;
      }
      if (!localView && scriptsFor !== key && loadingScripts?.key !== key) {
        const request = get("scripts").catch(() => null);
        loadingScripts = { key, request };
        request.then(sc => {
          if (loadingScripts?.request !== request) return;
          loadingScripts = null;
          if (sc && key === placeKey() && revision === scriptsRevision) { scripts = sc.items || []; scriptsFor = key; }
        });
      }
      const draft = initial && !view.session ? await draftSummary() : null;
      if (!current()) return;
      const [s] = await Promise.all([draft || get("git-summary", params), localView ? null : loadingScripts?.request]);
      if (!current() || (view.session && s.cwd && s.cwd !== cwd)) return;
      result = s;
    } catch (err) {
      if (current() && showing()) panel.failed(err.message);
      if (current() && overview) toast(err.message);
      return;
    }
    if (localView) {
      if (!showing()) return;
      if (result.repo && !result.error) {
        overviewDirty = true;
        summaryFor = key;
        drawAll(result);
      }
    } else {
      const { files, history, log, stashes, refs, paths, occupancy, trees: entries, ...head } = result;
      if (overviewDirty || summaryFor !== key || branchChip.querySelector(".branch-warning")
          || JSON.stringify(summary) !== JSON.stringify(head)) {
        summary = head; summaryFor = key; overviewDirty = false;
        drawAll();
      }
    }
    if (!overview) mergeTarget.update(result);
    if (showing()) {
      if (result.repo && !result.error) panel.update(result);
      else panel.failed(result.error || tr("Not a repository.", "不是版本库。"));
    }
    if (!overview && !result.error) dispatchEvent(new Event("freehand-checkout-refreshed"));
    return result;
  }
  const soon = (delay = 0) => { clearTimeout(refreshTimer); refreshTimer = setTimeout(() => refresh(), delay); };

  // Menu reads must neither wait for a visible tab nor invalidate an in-flight panel refresh.
  function reconcileMenu(data) {
    if (summaryFor === placeKey() && summary?.root === data.root) {
      if (data.branch === summary.branch) data.changes = summary.changes;
      // The menu can update the chip without updating the cached summary. Do not skip the next reconciliation.
      if (data.branch !== undefined) {
        if (data.branch !== summary.branch || data.bookmark !== summary.bookmark) overviewDirty = true;
        drawBranch(data);
      }
    }
  }
  let menuReq = 0;
  async function forMenu(anchor, picker) {
    const id = ++menuReq;
    if (toggleMenuClosed(anchor)) return;
    closeMenus();
    const focused = document.activeElement, key = placeKey(), cwd = view.state?.cwd;
    const current = () => id === menuReq && key === placeKey() && focused === document.activeElement && !view.menuFrom;
    try {
      const data = picker === "trees" ? await get("worktree-snapshot", { cwd })
        : await get("checkout-picker", { picker, ...(view.session ? { cwd } : {}) });
      if (!current() || (view.session && data.cwd !== cwd)) return;
      if (data.error) return toast(data.error);
      if (picker !== "trees") reconcileMenu(data);
      return data;
    } catch (err) {
      if (current()) toast(err.message);
    }
  }
  function drawAll(data = summary) {
    drawHeader(); drawBranch(data);
    const tab = document.querySelector('.drawer-tabs [data-panel="git"]');
    if (tab) tab.textContent = data?.vcs === "hg" ? "Hg" : "Git";
  }

  // ---- the Git action ----------------------------------------------------------------------------------------------
  async function commitMessage() {
    // a start the person edits: the conversation's title, or the files it touches (no model writes it)
    const names = (summary?.changed || []).map((p) => p.split("/").pop());
    const title = view.state?.title || (names.length ? `Update ${names.slice(0, 3).join(", ")}`
      + (summary.changes > 3 ? ` and ${summary.changes - 3} more` : "") : "");
    return askText(tr("Commit message", "提交说明"), describe(summary?.quick?.action) || "", title,
      { action: tr("Continue", "继续") });
  }
  // A confirmation can outlive a worktree switch in another tab.
  const postGit = (s, data) => post("git", { expected_cwd: s.cwd, ...data });
  async function runGit(action) {
    const s = summary;
    if (!s?.repo) return;
    const to = s.push_to || s.upstream || `${s.remote}/${s.branch}`;
    // The target the person confirms is sent back: the server pushes only if it is still where the branch goes.
    const expect = s.push_to || undefined;
    const sure = (title, detail, act) => confirmDialog(title, detail, act);
    let result = null;
    if (action === "commit") {
      const message = await commitMessage(); if (!message) return;
      result = await postGit(s, { action: "commit-all", message });
      toast(tr("Committed", "已提交"));
    } else if (action === "commit-push") {
      const message = await commitMessage(); if (!message) return;
      if (!await sure(tr("Commit and push?", "提交并推送？"), tr(`All changes are committed on ${s.branch} and `
        + `pushed to ${to}.`, `全部改动将提交到 ${s.branch} 并推送到 ${to}。`), tr("Commit & push", "提交并推送"))) return;
      result = await postGit(s, { action: "commit-push", message, confirm: true, expect });
      toast(tr("Committed and pushed", "已提交并推送"));
    } else if (action === "commit-push-pr" || action === "push-pr" || action === "pr") {
      const message = action === "commit-push-pr" ? await commitMessage() : "";
      if (action === "commit-push-pr" && !message) return;
      const how = s.gh ? tr("with the GitHub CLI (gh)", "使用 GitHub CLI（gh）")
        : tr("on the repository's web page, where you write it", "在仓库网页上，由你填写");
      if (!await sure(tr("Open a pull request?", "发起 PR？"), tr(`${s.branch} is pushed to ${s.remote} and a pull `
        + `request into ${s.default} is opened ${how}.`, `${s.branch} 将推送到 ${s.remote}，并${how}向 ${s.default} `
        + "发起 PR。"), tr("Continue", "继续"))) return;
      result = await postGit(s, { action: "create-pr", message, confirm: true, expect });
      if (result.url) openUrl(result.url);
      toast(result.created ? tr("Pull request opened", "PR 已创建") : tr("Opened the pull request page",
        "已打开 PR 页面"));
    } else if (action === "push") {
      if (!await sure(tr("Push?", "推送？"), tr(`${s.ahead} commits on ${s.branch} go to ${to}.`,
        `${s.branch} 上的 ${s.ahead} 个提交将推送到 ${to}。`), tr("Push", "推送"))) return;
      result = await postGit(s, { action: "push-auto", confirm: true, expect });
      toast(tr("Pushed", "已推送"));
    } else if (action === "pull") {
      if (!await sure(tr("Pull?", "拉取？"), tr(`Fast-forward ${s.branch} to ${to}.`, `将 ${s.branch} 快进到 ${to}。`),
        tr("Pull", "拉取"))) return;
      result = await postGit(s, { action: "pull", confirm: true });
      toast(tr("Pulled", "已拉取"));
    } else if (action === "view-pr") {
      openUrl(s.pr?.url);
    } else if (action === "merge-back") {
      const main = summary.main;
      if (!await sure(tr("Merge into the main folder?", "合并回主目录？"), tr(`The commits of ${s.branch} are merged `
        + `into the branch checked out in ${short(main)}. A merge that conflicts is undone.`, `${s.branch} 的提交将合并到 `
        + `${short(main)} 当前检出的分支。若有冲突，将撤销合并。`), tr("Merge", "合并"))) return;
      result = await postGit(s, { action: "merge-back", confirm: true });
      toast(tr(`Merged into ${result.into}`, `已合并到 ${result.into}`));
    }
    await refresh();
    return result;
  }
  function showGitMenu() {
    const s = summary;
    if (!s?.repo) return;
    const can = (cond, row) => (cond ? [row] : []);
    popMenu(workspaceButton, [
      `${s.branch || "HEAD"}${s.upstream ? ` → ${s.upstream}` : ""}`,
      ...can(s.changes, [tr("Commit all changes…", "提交全部改动…"), () => guard(runGit)("commit")]),
      ...can(s.remote && (s.ahead || !s.upstream), [tr("Push", "推送"), () => guard(runGit)("push")]),
      ...can(s.remote && s.behind, [tr("Pull", "拉取"), () => guard(runGit)("pull")]),
      ...(s.pr?.url ? [[tr("View pull request", "查看 PR"), () => openUrl(s.pr.url)]]
        : s.remote && s.branch && s.branch !== s.default ? [[tr("Create pull request…", "创建 PR…"),
          () => guard(runGit)("pr")]] : []),
      ...can(s.worktree, [tr(`Merge into the main folder…`, "合并回主目录…"), () => guard(runGit)("merge-back")]),
      "-",
      [tr("Open the Git panel", "打开 Git 面板"), () => openPanel("git")],
    ]);
  }

  // ---- project scripts ----------------------------------------------------------------------------------------------
  async function editScripts() {
    let items = scripts.map((s) => ({ ...s }));
    const saved = await openDialog((box, done) => {
      const list = el("div", "script-list");
      const draw = () => {
        list.replaceChildren(...items.map((item, i) => {
          const row = el("div", "script-row");
          const name = el("input"); name.value = item.name; name.placeholder = tr("Name (Dev server)", "名称（开发服务器）");
          const command = el("input"); command.value = item.command; command.placeholder = "npm run dev";
          command.spellcheck = false; name.spellcheck = false;
          name.addEventListener("input", () => { item.name = name.value; });
          command.addEventListener("input", () => { item.command = command.value; });
          const setup = el("label", "setup");
          const box2 = el("input"); box2.type = "checkbox"; box2.checked = item.setup;
          box2.addEventListener("change", () => { item.setup = box2.checked; });
          setup.append(box2, tr("Run in new worktrees", "新工作树中自动运行"));
          const remove = button("icon", tr("Remove", "移除"), icon("close"));
          remove.addEventListener("click", () => { items.splice(i, 1); draw(); });
          row.append(name, command, setup, remove);
          return row;
        }));
      };
      const add = el("button", "btn", tr("Add a script", "添加脚本"));
      add.type = "button";
      add.addEventListener("click", () => { items.push({ name: "", command: "", setup: false }); draw();
        list.lastElementChild?.querySelector("input")?.focus(); });
      const row = el("div", "row");
      const cancel = el("button", "quiet", tr("Cancel", "取消")); cancel.type = "button";
      cancel.addEventListener("click", () => done(null));
      const save = el("button", "primary", tr("Save", "保存")); save.type = "button";
      save.addEventListener("click", () => done(items.filter((i) => i.name.trim() || i.command.trim())));
      row.append(cancel, save);
      box.append(el("h2", "", tr("Project scripts", "项目脚本")), el("p", "", tr("Commands you run often in this "
        + "project. Run starts one in a terminal of the conversation's folder; nothing is sent to the model. They are "
        + "kept in your Freehand settings, not in the repository.", "此项目中常用的命令。点击“运行”会在会话目录的终端中启动，"
        + "不会发送给模型。保存在你的 Freehand 设置中，而不是仓库里。")), list, add, row);
      if (!items.length) items.push({ name: "", command: "", setup: false });
      draw();
    }, "wide scripts");
    if (!saved) return;
    scripts = (await post("scripts", { items: saved })).items;
    scriptsRevision++;
    scriptsFor = placeKey();
    drawHeader();
    toast(tr("Scripts saved", "脚本已保存"));
  }
  async function runScript(item) {
    if (!view.session && !(await ensureSession())) return;
    await terminal.start(item.command, item.name);
  }

  // ---- checkout controls -----------------------------------------------------------------------------------------
  const draftBar = window.freehandCheckoutBar({
    tr, button, summary: () => summaryFor === placeKey() ? summary : null, placeKey, forMenu, reconcileMenu,
    switchWorktree, get, post, refresh,
  });
  const { branchChip, drawBranch, branchMenu, mergeTarget, checkBranch } = draftBar;
  const suggestBranch = () => {
    const words = (input.value || "").toLowerCase().match(/[a-z0-9]+/g) || [];
    const slug = words.slice(0, 5).join("-").slice(0, 40);
    return `freehand/${slug || new Date().toISOString().slice(0, 10)}`;
  };
  async function trustShare(tree) {
    if (!tree.needsTrust) return true;
    const note = tr("This lets Freehand load this folder’s AGENTS.md and skills. Only trust code you know.",
      "信任后可加载此目录的 AGENTS.md 和技能。请只信任你了解的代码。");
    if (!await confirmDialog(tr("Trust this Hg Share?", "信任此 Hg Share？"), `${tree.path}\n\n${note}`,
      tr("Trust folder", "信任目录"))) return false;
    await api("/api/trust", { cwd: tree.path, trusted: true });
    return true;
  }
  async function switchWorktree(tree, from) {
    const sid = view.session;
    if (atWork(view.state)) {
      toast(tr("Wait for this turn to finish before switching worktrees.", "请等待本轮任务结束后再切换工作树。"));
      return;
    }
    if (tree.needsTrust && (!await trustShare(tree) || view.session !== sid)) return;
    const title = tr("Switch worktree?", "切换工作树？");
    const detail = tr(`Continue this conversation in ${tree.path}? Files stay in place. Undo applies only to the `
      + "selected worktree. Close this conversation’s terminals first.",
      `在 ${tree.path} 继续当前会话？文件不会移动，撤销只影响所选工作树。请先关闭当前会话的终端。`);
    if (!await confirmDialog(title, detail, tr("Switch worktree", "切换工作树")) || view.session !== sid) return;
    try {
      const { state } = await post("switch-worktree", { from, path: tree.path, branch: tree.branch,
        snapshot_identity: tree.identity, snapshot_node: tree.node, snapshot_bookmark: tree.bookmark });
      if (view.session === sid && view.state?.cwd === from) setState(state);
    } catch (err) { soon(); throw err; }
  }
  function shareOptions(s, create = null) {
    if (s.rev < 0) {
      toast(tr("Make a first commit before creating a Share.", "请先完成首次提交，再新建工作树。"));
      return;
    }
    return openDialog((box, done) => {
      const form = el("form", "hg-share-form"), base = el("input"), mode = el("select"), name = el("input");
      base.type = name.type = "text";
      base.name = "base"; name.name = "name";
      base.placeholder = `${s.branch} · ${s.rev}:${s.node.slice(0, 12)}`;
      name.value = suggestBranch();
      name.maxLength = 80;
      const field = (label, control) => {
        const wrap = el("label");
        wrap.append(label, control);
        return wrap;
      };
      mode.add(new Option(create ? tr("Independent bookmark (default)", "独立书签（默认）")
        : tr("Independent bookmark", "独立书签"), "bookmark"));
      mode.add(new Option(tr("Working folder only", "仅工作目录"), "folder"));
      mode.add(new Option(tr("New named branch", "新建命名分支"), "branch"));
      const nameLabel = el("span"), nameField = field(nameLabel, name), note = el("p");
      const sync = () => {
        nameField.hidden = name.disabled = mode.value === "folder";
        name.required = !name.disabled;
        nameLabel.textContent = mode.value === "bookmark" ? tr("Bookmark name", "书签名") : tr("Branch name", "分支名");
        note.textContent = mode.value === "branch"
          ? tr("The branch enters history on its first commit.", "命名分支在首次提交后写入历史。")
          : tr("Shared history, separate files and bookmarks.", "共享历史，文件和书签各自独立。");
      };
      if (!create) mode.value = "folder";
      mode.onchange = sync;
      sync();
      const row = el("div", "row"), cancel = button("btn", "", tr("Cancel", "取消"));
      cancel.type = "button";
      cancel.onclick = () => done(null);
      const submit = el("button", "btn ink", create ? tr("Create worktree", "创建工作树")
        : tr("Use for new conversation", "用于新对话"));
      row.append(cancel, submit);
      const error = el("p", "wb-error");
      error.setAttribute("role", "alert");
      form.append(el("h2", "", tr("New Hg Share", "新建 Hg Share")),
        field(tr("Start from a branch, bookmark, revision number or hash", "起点：命名分支、书签、修订号或哈希"), base),
        field(tr("Mode", "创建方式"), mode), nameField, note);
      if (!create) form.append(el("p", "", tr("Created when the conversation starts.", "新对话开始时才会创建工作树。")));
      form.append(error, row);
      form.onsubmit = async (event) => {
        event.preventDefault();
        if (submit.disabled) return;
        const branch = name.disabled ? "" : name.value.trim();
        if (!name.disabled && !branch) { name.focus(); return; }
        const options = { vcs: "hg", base: base.value.trim() || s.node, mode: mode.value, branch };
        if (!create) return done(options);
        submit.disabled = cancel.disabled = true;
        error.textContent = "";
        submit.textContent = tr("Creating…", "创建中…");
        try { await create(options); done(null); }
        catch (err) {
          error.textContent = err.message;
          submit.disabled = cancel.disabled = false;
          submit.textContent = tr("Create worktree", "创建工作树");
        }
      };
      box.append(form);
      setTimeout(() => name.select());
    });
  }
  async function switchBranch(s, branch) {
    if (!branch?.trim() || summaryFor !== placeKey() || s.cwd !== view.state?.cwd) return;
    try {
      await postGit(s, { action: "switch", branch: branch.trim() });
      dispatchEvent(new Event("freehand-checkout-invalidated"));
    } catch (err) { soon(); throw err; }
  }
  branchChip.addEventListener("click", guard(async () => {
    const key = placeKey(), s = await forMenu(branchChip, "branches");
    if (!s?.repo || summaryFor !== placeKey()) return;
    if (s.vcs === "hg") {
      if (s.error) return toast(s.error);
      const bookmarks = s.refs.bookmarks.filter(b => !b.active).map(b => b.bookmark);
      // Mercurial resolves a shared name as a bookmark before a named branch.
      const taken = new Set(s.refs.bookmarks.map(b => b.bookmark));
      const branches = s.refs.branches.filter(b => !b.closed && b.node !== s.node && !taken.has(b.branch))
        .map(b => b.branch);
      branchMenu(s, branches, guard(name => key === placeKey() && switchBranch(s, name)), { bookmarks });
      return;
    }
    const others = (s.branches || []).filter((b) => b !== s.branch);
    branchMenu(s, others, guard(branch => key === placeKey() && switchBranch(s, branch)));
  }));
  // what a new conversation is created with: its worktree, then the person's setup scripts in it
  const draftSummary = window.freehandCheckoutDraft({ tr, button, get, bar: draftBar, suggestBranch,
    shareOptions, trustShare });
  addEventListener("freehand-session-created", (event) => {
    const { worktree, id } = event.detail;
    if (!["new", "isolate", "share"].includes(worktree?.action)) return;
    const key = placeKey();
    const pending = scriptsFor === key ? Promise.resolve({ items: scripts })
      : loadingScripts?.key === key ? loadingScripts.request : get("scripts").catch(() => null);
    setTimeout(() => guard(async () => {
      for (const s of (await pending)?.items || []) {
        if (s.setup && view.session === id) await terminal.start(s.command, s.name);
      }
    })(), 300);
  });

  // ---- the side panel's tabs ----------------------------------------------------------------------------------------
  const TABS = [["changes", "Changes", "改动"], ["files", "Files", "文件"], ["git", "Git", "Git"],
    ["preview", "Preview", "预览"], ["taskPanel", "Task panel", "任务面板"],
    ["scheduler", "Scheduled tasks", "定时任务"], ["bot", "Bot", "Bot"]];
  // in the panel's header, in its title's place: the tab says what the panel shows
  const tabs = el("nav", "drawer-tabs");
  tabs.setAttribute("aria-label", tr("Side panel", "侧边面板"));
  $("drawer-title").before(tabs);
  // a file opened from the list (or a link) goes back to the list, as a folder does in Finder
  const back = button("icon drawer-back", tr("Files", "文件"), icon("back"));
  back.hidden = true;
  back.addEventListener("click", () => openPanel("files"));
  tabs.before(back);
  function openPanel(key, options) {
    if (!TABS.some(([tab]) => tab === key) || (key === "changes" && !view.session)) key = "files";
    keep("freehand.panelTab", key);
    if (key === "changes") return guard(showChanges)();
    return window.freehandWorkbench.open(key, options);
  }
  function drawTabs(kind) {
    const focused = tabs.contains(document.activeElement) ? document.activeElement.dataset.panel : null;
    // a document open from the list is not the list: the panel goes back to it instead
    const active = kind === "workbench" ? window.freehandWorkbench?.selected() : kind === "files" ? null : kind;
    tabs.hidden = !TABS.some(([key]) => key === active);
    back.hidden = kind !== "files";
    $("drawer").classList.toggle("tabbed", !tabs.hidden);
    if (active === "tasks") $("inbox").setAttribute("aria-current", "page");
    else $("inbox").removeAttribute("aria-current");
    tabs.replaceChildren(...TABS.map(([key, en, cn]) => {
      const title = key === "git" && summary?.vcs === "hg" ? "Hg" : tr(en, cn);
      const b = button(key === active ? "on" : "", "", title);
      b.dataset.panel = key;
      b.setAttribute("aria-current", String(key === active));
      b.addEventListener("click", () => openPanel(key));
      return b;
    }));
    if (focused && !tabs.hidden) tabs.querySelector(`[data-panel="${focused}"]`)?.focus({ preventScroll: true });
    drawHeader();
  }
  function togglePanel() {
    if (!$("drawer").hidden) { closeDrawer(); return; }
    // what was looked at last, while it still has something to show: a preview only where a site was opened, and
    // changes only in a conversation; else what this conversation changed, if anything, or its files
    const sid = view.session, saved = recall("freehand.panelTab", null);
    const shows = { taskPanel: true, scheduler: true, bot: true, changes: Boolean(sid), files: true,
      git: Boolean(summary?.repo),
      preview: Boolean(sid && recall("freehand.previewURLs", {})[sid]) };
    openPanel(saved && shows[saved] ? saved : sid && view.changes?.files?.length ? "changes" : "files");
  }
  panelToggle.addEventListener("click", togglePanel);

  // ---- the terminal drawer ------------------------------------------------------------------------------------------
  const dock = el("section", "termdock");
  dock.id = "termdock";
  dock.hidden = true;
  dock.setAttribute("aria-label", tr("Terminal", "终端"));
  const grip = el("div", "term-grip");
  const bar = el("div", "term-bar"), termTabs = el("div", "term-tabs");
  const add = button("icon", tr("New terminal", "新建终端"), icon("plus"));
  const interrupt = button("quiet", tr("Send Ctrl-C", "发送 Ctrl-C"), "^C");
  const clear = button("quiet", tr("Clear the screen", "清屏"), tr("Clear", "清屏"));
  const hide = button("icon", tr("Hide the terminal", "隐藏终端"), icon("down"));
  bar.append(termTabs, add, el("span", "grow"), interrupt, clear, hide);
  const screenNode = el("div", "terminal-screen");
  const keys = el("textarea", "term-input");
  keys.setAttribute("aria-label", tr("Terminal input", "终端输入"));
  keys.autocapitalize = "off"; keys.spellcheck = false; keys.setAttribute("autocorrect", "off");
  const status = el("div", "term-status");
  dock.append(grip, bar, screenNode, keys, status);
  $("dock").after(dock);

  const terminal = (() => {
    let list = [], current = null, cursor = 0, polling = null, timer = 0, owner = "", lastOutput = 0;
    let revision = 0, loading = null, creating = null;
    const starting = new Map();
    const live = (version, sid) => version === revision && sid === view.session && !dock.hidden;
    const screen = new T.Screen(24, 80, (reply) => send(reply));
    const send = (text) => current && owner === view.session
      && post("terminal", { action: "input", session: owner, id: current.id, text })
      .catch((err) => { status.textContent = err.message; });
    const name = (t, i) => t.name || `${tr("Terminal", "终端")} ${i + 1}`;
    function drawTermTabs() {
      termTabs.replaceChildren(...list.map((t, i) => {
        const tab = el("span", `term-tab${t.id === current?.id ? " on" : ""}`);
        const pick = button("", "", name(t, i));
        pick.addEventListener("click", () => choose(t));
        const close = button("icon", tr("Close this terminal", "关闭此终端"), icon("close"));
        close.addEventListener("click", () => guard(closeTerminal)(t));
        tab.append(pick, close);
        return tab;
      }));
    }
    function draw() { T.render(screen, screenNode); }
    function choose(t) {
      current = t; cursor = 0; screen.reset(); draw(); drawTermTabs(); fit(true); poll();
      if (!dock.hidden && !dialog.open) keys.focus();
    }
    async function poll() {
      if (!current || dock.hidden) return;
      const id = current.id, sid = owner, version = revision;
      const request = `${version}:${id}`;
      if (polling === request) return;
      polling = request;
      try {
        const found = (await get("terminals", { session: sid, id, after: cursor })).items[0];
        if (!found || !live(version, sid) || current?.id !== id) return;
        if (found.reset) screen.reset();
        if (found.output) { screen.write(found.output); lastOutput = Date.now(); draw(); }
        cursor = found.cursor;
        status.textContent = found.exit === null || found.exit === undefined ? short(found.cwd)
          : `${tr("Exited", "已退出")} (${found.exit}) · ${short(found.cwd)}`;
      } catch (err) { if (live(version, sid)) status.textContent = err.message; }
      finally { if (polling === request) polling = null; }
    }
    const tick = () => {
      clearTimeout(timer);
      if (dock.hidden) return;
      const version = revision;
      poll().finally(() => {
        if (version === revision && !dock.hidden) {
          timer = setTimeout(tick, Date.now() - lastOutput < 2000 ? 60 : 250);
        }
      });
    };
    let cell = null;
    function fit(force = false) {
      if (dock.hidden) return;
      if (!cell) {
        const probe = el("div", "", "W".repeat(10));        // a line as lines are drawn: its height is theirs
        probe.style.cssText = "position:absolute;visibility:hidden;width:max-content";
        screenNode.append(probe);
        const box = probe.getBoundingClientRect();
        cell = { w: box.width / 10 || 8, h: box.height || 17 };
        probe.remove();
      }
      const style = getComputedStyle(screenNode);
      const width = screenNode.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
      const height = screenNode.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
      const rows = Math.max(4, Math.floor(height / cell.h)), cols = Math.max(20, Math.floor(width / cell.w));
      if (!force && rows === screen.rows && cols === screen.cols) return;
      screen.resize(rows, cols);
      draw();
      if (current && owner === view.session) {
        post("terminal", { action: "resize", session: owner, id: current.id, rows, cols }).catch(() => {});
      }
    }
    new ResizeObserver(() => fit()).observe(screenNode);
    async function load(version) {
      // a terminal belongs to a conversation: opened on the new-session page, it makes one (no model call)
      if (!view.session && view.cwd !== undefined) {
        if (!creating) creating = ensureSession().finally(() => { creating = null; });
        await creating;
      }
      const sid = view.session;
      if (!live(version, sid)) return;
      if (!view.session) {
        list = []; current = null; owner = ""; drawTermTabs(); screen.reset(); draw();
        status.textContent = tr("A terminal belongs to a conversation. Send a first message, or create one.",
          "终端属于某个会话。请先发送一条消息，或新建会话。");
        return;
      }
      if (owner !== sid) { owner = sid; current = null; }
      const found = await get("terminals", { session: sid });
      if (!live(version, sid)) return;
      list = found.items;
      if (!list.length) { await start(null, null, version); return; }
      if (!current || !list.some((t) => t.id === current.id)) choose(list[0]); else drawTermTabs();
    }
    async function start(command, label, version = revision) {
      if (!view.session) { return show(); }
      const sid = view.session;
      if (dock.hidden) { dock.hidden = false; layout(); }
      let pending = command ? null : starting.get(sid);
      if (!pending) {
        pending = post("terminal", { action: "start", session: sid,
          ...(command ? { command, name: label || "" } : {}) });
        if (!command) {
          starting.set(sid, pending);
          const clear = () => { if (starting.get(sid) === pending) starting.delete(sid); };
          pending.then(clear, clear);
        }
      }
      const t = await pending;
      if (!live(version, sid)) return;
      owner = sid;
      list = list.filter((x) => x.id !== t.id).concat(t);
      choose(t);
      tick();
    }
    async function closeTerminal(t) {
      const sid = owner, version = revision;
      await post("terminal", { action: "close", session: sid, id: t.id });
      if (!live(version, sid)) return;
      list = list.filter((x) => x.id !== t.id);
      if (current?.id === t.id) { current = null; if (list.length) choose(list[0]); else { screen.reset(); draw(); } }
      drawTermTabs();
      if (!list.length) hideDock();
    }
    function show() {
      dock.hidden = false;
      layout();
      if (loading?.version === revision) return loading.promise;
      const version = revision;
      status.textContent = tr("Loading…", "加载中…");
      const promise = load(version).catch((err) => {
        if (version !== revision || dock.hidden) return;
        const retry = button("quiet", "", tr("Try again", "重试"));
        retry.addEventListener("click", show);
        status.replaceChildren(document.createTextNode(err.message + " "), retry);
      }).finally(() => { if (loading?.version === version) loading = null; });
      loading = { version, promise };
      tick();
      return promise;
    }
    function hideDock() {
      revision += 1;
      dock.hidden = true; layout(); clearTimeout(timer); input.focus();
    }
    function layout() {
      app.classList.toggle("term", !dock.hidden);
      drawHeader();
      requestAnimationFrame(() => fit(true));
    }
    keys.addEventListener("keydown", (event) => {
      if (event.isComposing) return;
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "c" &&
        window.getSelection()?.toString()) return;
      if (event.metaKey && event.key.toLowerCase() === "v") return;          // the paste event sends it
      if (event.key.length === 1 && !event.ctrlKey && !event.altKey && !event.metaKey) return;   // the input event
      const value = T.keyInput(event, screen);
      if (value) { event.preventDefault(); event.stopPropagation(); send(value); }
    });
    keys.addEventListener("input", (event) => {
      if (event.isComposing) return;
      if (keys.value) { send(keys.value); keys.value = ""; }
    });
    keys.addEventListener("compositionend", () => { if (keys.value) { send(keys.value); keys.value = ""; } });
    keys.addEventListener("paste", (event) => {
      event.preventDefault();
      const text = event.clipboardData.getData("text");
      send(screen.bracketedPaste ? `\x1b[200~${text}\x1b[201~` : text);
    });
    screenNode.addEventListener("mouseup", () => { if (!window.getSelection()?.toString()) keys.focus(); });
    add.addEventListener("click", () => guard(async () => {
      add.disabled = true;
      try { await start(); } finally { add.disabled = false; }
    })());
    interrupt.addEventListener("click", () => { send("\x03"); keys.focus(); });
    clear.addEventListener("click",
      () => { screen.write("\x1b[H\x1b[2J\x1b[3J"); draw(); send("\x0c"); keys.focus(); });
    hide.addEventListener("click", hideDock);
    // the drawer's height, dragged at its top edge and kept
    const height = recall("freehand.termHeight", 260);
    document.documentElement.style.setProperty("--term-height", `${height}px`);
    grip.addEventListener("pointerdown", (event) => {
      event.preventDefault();
      const startY = event.clientY, from = dock.getBoundingClientRect().height;
      const move = (e) => {
        const h = Math.max(120, Math.min(innerHeight - 200, from + startY - e.clientY));
        document.documentElement.style.setProperty("--term-height", `${h}px`);
      };
      const up = (e) => {
        removeEventListener("pointermove", move); removeEventListener("pointerup", up);
        keep("freehand.termHeight", Math.max(120, Math.min(innerHeight - 200, from + startY - e.clientY)));
        fit();
      };
      addEventListener("pointermove", move); addEventListener("pointerup", up);
    });
    return { show, hide: hideDock, toggle: () => (dock.hidden ? show() : hideDock()), start,
      sessionChanged: () => {
        revision += 1;
        list = []; current = null; owner = ""; drawTermTabs(); screen.reset(); draw();
        if (!dock.hidden) show();
      }, screen };
  })();

  // ---- following the page -------------------------------------------------------------------------------------------
  let lastKey = "", wasBusy = false;
  addEventListener("freehand-state", () => {
    const key = placeKey(), busy = Boolean(view.state?.busy);
    if (key !== lastKey) {
      menuReq++;
      lastKey = key; summary = null; overviewDirty = false; scriptsFor = ""; scripts = []; loadingScripts = null;
      drawAll();
      // Reopening the visible version tab already reads the new directory and the composer together.
      if (!checkout()) {
        if (view.session) soon();
        else void refresh({ initial: true });
      }
      terminal.sessionChanged();
    } else if (wasBusy && !busy) soon();
    wasBusy = busy;
    drawHeader();
  });
  addEventListener("freehand-checkout-invalidated", () => soon());
  window.freehandPanels = { switchWorktree, shareOptions, drawTabs, openPanel, togglePanel, terminal, refresh,
    checkBranch, gitTab: () => checkout()?.tab, scheduleRefresh: soon, summary: () => summary };
  drawAll();
})();
