// Project tools stay together so the conversation has room even when a side panel is open.
// Only the explicit merge action can hand a failure to the conversation.
(() => {
  const T = window.FreehandTerminal;
  const { tr } = window.freehandI18n;
  let summary = null, summaryFor = "", summaryReq = 0, scripts = [], scriptsFor = "";
  let scriptsRevision = 0, overviewDirty = false, loadingScripts;

  // ---- where the controls act: the open conversation, else the project chosen on the new-session page ----------
  const place = () => (view.session ? { session: view.session }
    : view.cwd ? { folder: view.cwd } : null);
  const placeKey = () => view.session ? `s:${view.session}:${view.state?.cwd || ""}`
    : view.projectView ? `p:${view.cwd}` : view.cwd ? `f:${view.cwd}` : "";
  const get = (name, data = {}, signal) => {
    const where = place();
    if (!where) return Promise.reject(new Error(tr("Choose a project first.")));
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
    panelToggle.title = `${panelOpen ? tr("Hide the side panel")
      : view.projectView?.nodeId ? tr("Show the side panel")
      : view.projectView ? tr("Show project settings")
      : tr("Show the side panel: changes, files, Git, preview")} (${MOD}${ALT}B)`;
    panelToggle.setAttribute("aria-label", panelToggle.title);
    panelToggle.setAttribute("aria-pressed", String(panelOpen));
    const terminalLabel = document.querySelector(".workspace-overview .overview-terminal .menu-label");
    if (terminalLabel) terminalLabel.textContent = tr(dock.hidden ? "Terminal" : "Hide terminal");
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
    row.querySelector(".overview-hint").textContent = count
      ? tr(count === 1 ? "$1 file" : "$1 files", count) : "";
    const label = view.changes?.label;
    row.title = label ? tr("What the files changed since “$1”",
      label.length > 60 ? label.slice(0, 59) + "…" : label)
      : tr("What the files changed since your last message");
  }
  addEventListener("freehand-changes", drawChangeCount);
  // The editor chosen in Settings, by name and, for VS Code, by its own blue mark.
  const EDITORS = { code: "VS Code", cursor: "Cursor", windsurf: "Windsurf", zed: "Zed" };
  function editorLabel() {
    const name = EDITORS[recall("freehand.editor", "code")];
    return name ? tr("Open in $1", name) : tr("Open in editor");
  }
  function editorRow() {
    const id = recall("freehand.editor", "code");
    let glyph = "code";
    if (id === "code" && typeof FILE_ICONS !== "undefined") {
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      svg.setAttribute("class", "i file-type fi-vscode");
      svg.setAttribute("viewBox", "0 0 16 16");
      svg.setAttribute("aria-hidden", "true");
      svg.innerHTML = FILE_ICONS.symbols.vscode;
      glyph = svg;
    }
    return overviewRow(editorLabel(),
      () => guard(() => window.freehandWorkbench.editor("."))(), glyph, "", "overview-editor");
  }
  // Everything is in this one list, short as it is; the web preview is a tab of the side panel.
  workspaceButton.addEventListener("click", async () => {
    // Local tab reads don't know the current push target, changes or PR. Resolve actions only when requested.
    if (overviewDirty || scriptsFor !== placeKey()) {
      closeMenus();
      const id = ++menuReq, focus = document.activeElement;
      const overview = () => id === menuReq && focus === document.activeElement && !view.menuFrom;
      if (!await refresh({ overview }) || !overview()) return;
    }
    const project = view.session ? view.state?.project : view.cwd;
    const quick = summary?.quick;
    popMenu(workspaceButton, [
      overviewRow("Files", () => openPanel("files"), "file"),
      ...(view.session ? [overviewRow("Changes", () => openPanel("changes"), "pencil", "",
        "overview-changes")] : []),
      overviewRow(tr(dock.hidden ? "Terminal" : "Hide terminal"),
        () => terminal.toggle(), "terminal", `${MOD}J`, "overview-terminal"),
      ...(view.session ? ["-", editorRow()] : []),
      ...(summary?.repo && view.session ? ["-",
        ...(quick?.action ? [overviewRow(tr(quick.label),
          () => guard(runGit)(quick.action), "git", "", "git-action")] : []),
        summary.vcs === "hg" ? overviewRow(tr("Hg actions…"), () => openPanel("git"), "more")
          : overviewRow(tr("Git actions…"), showGitMenu, "more")] : []),
      ...(project ? ["-", overviewRow(tr("Project scripts…"), showScriptsMenu, "terminal")] : []),
    ], "workspace-overview");
    drawChangeCount();
    const quickButton = document.querySelector(".workspace-overview .git-action");
    if (quickButton) quickButton.title = describe(quick.action);
  });
  function showScriptsMenu() {
    popMenu(workspaceButton, [
      ...scripts.map((s) => [s.name, () => guard(runScript)(s)]),
      ...(scripts.length ? ["-"] : []),
      [tr(scripts.length ? "Edit scripts…" : "Add script…"),
        () => guard(editScripts)()],
    ], "workspace-scripts");
  }
  const ALT = /Mac/.test(navigator.platform) ? "⌥" : "Alt+";
  function describe(action) {
    const s = summary || {};
    const to = action === "pull" ? s.upstream : s.push_to;
    return {
      commit: tr(s.changes === 1 ? "Commit $1 changed file on $2"
          : "Commit all $1 changed files on $2", s.changes, s.branch),
      "commit-push": tr("Commit all changes and push to $1", to),
      "commit-push-pr": tr("Commit, push to $1 and open a pull request into $2", to,
        s.default),
      push: tr(s.ahead === 1 ? "Push $1 commit to $2"
          : "Push $1 commits to $2", s.ahead, to),
      "push-pr": tr("Push and open a pull request into $1", s.default),
      pr: tr("Open a pull request into $1", s.default),
      pull: tr(s.behind === 1 ? "Pull $1 commit from $2"
          : "Pull $1 commits from $2", s.behind, to),
      "view-pr": s.pr?.url || "",
    }[action] || "";
  }

  function checkout() {
    if (view.drawer === "workbench" && !$("drawer").hidden) {
      return $("drawer-body").querySelector('.workbench[data-section="git"]')?.checkout;
    }
  }
  let refreshTimer;
  async function refresh({ pr = true, overview, initial = false, composerOnly = false } = {}) {
    if (!overview) clearTimeout(refreshTimer);
    if (view.projectView) return;
    const key = placeKey(), id = overview ? summaryReq : ++summaryReq, revision = scriptsRevision;
    if (!key) { summary = null; scripts = []; drawAll(); return; }
    const panel = !overview && !composerOnly && checkout(), tab = panel?.tab, cwd = view.state?.cwd;
    const localView = tab === "Branches";
    const current = () => id === summaryReq && key === placeKey() && (!overview || overview());
    const showing = () => panel && panel === checkout() && tab === panel.tab;
    const params = { pr: pr ? "1" : "0", ...(tab ? { tab, cwd } : {}) };
    let result;
    try {
      if (tab === "Worktrees") {
        const data = await get("worktree-snapshot", { cwd });
        if (!current() || !showing()) return;
        if (data.repo === false) return panel.noRepository();
        if (data.cwd !== cwd) return;
        panel.snapshot(data);
        // A saved list must never supply the live branch for sending or merging.
        if (!summary || summaryFor !== key) void refresh({ pr: false, overview: current });
        else void checkBranch();
        return data;
      }
      if (view.session && !tab && !overview) {
        return mergeTarget.update(null, data => {
          if (!current()) return false;
          summary = data;
          summaryFor = key;
          overviewDirty = true;
          drawAll();
          dispatchEvent(new Event('freehand-checkout-refreshed'));
          return true;
        });
      }
      if (overview && scriptsFor !== key && loadingScripts?.key !== key) {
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
      const [s] = await Promise.all([draft || get("git-summary", params), overview ? loadingScripts?.request : null]);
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
      if (result.error) panel.failed(result.error);
      else if (result.repo) panel.update(result, mergeTarget.panelButton);
      else panel.noRepository();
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
        if (summary.preview && data.repo) summary = data;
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
    const label = data?.vcs === "hg" ? "Hg" : "Git";
    if (tab && tab.title !== label) setPanelIcon(tab, "git", label);
  }

  // ---- the Git action ----------------------------------------------------------------------------------------------
  async function commitMessage() {
    // a start the person edits: the conversation's title, or the files it touches (no model writes it)
    const names = (summary?.changed || []).map((p) => p.split("/").pop());
    const title = view.state?.title || (names.length ? `Update ${names.slice(0, 3).join(", ")}`
      + (summary.changes > 3 ? ` and ${summary.changes - 3} more` : "") : "");
    return askText(tr("Commit message"), describe(summary?.quick?.action) || "", title,
      { action: tr("Continue") });
  }
  // A confirmation can outlive a worktree switch in another tab.
  const postGit = (s, data) => post("git", { expected_cwd: s.cwd, ...data });
  async function runGit(action) {
    const s = summary;
    if (!s?.repo) return;
    const here = placeKey(), to = action === "pull" ? s.upstream : s.push_to;
    const destination = { expect: s.push_to, endpoint: s.push_endpoint };
    const submit = data => {
      if (placeKey() !== here) throw new Error(tr("Checkout changed. Refresh first."));
      return postGit(s, { expected_root: s.root, expected_branch: s.branch, expected_node: s.node, ...data });
    };
    const address = s.push_address ? `\n${s.push_address}` : "";
    const sure = (title, detail, act) => confirmDialog(title, detail, act);
    let result = null;
    if (action === "commit") {
      const message = await commitMessage(); if (!message) return;
      result = await submit({ action: "commit-all", message });
      toast(tr("Committed"));
    } else if (action === "commit-push") {
      const message = await commitMessage(); if (!message) return;
      if (!await sure(tr("Commit and push?"), tr("All changes are committed on $1 and pushed to $2.",
        s.branch, to) + address, tr("Commit & push"))) return;
      result = await submit({ action: "commit-push", message, confirm: true, ...destination });
      toast(tr("Committed and pushed"));
    } else if (action === "commit-push-pr" || action === "push-pr" || action === "pr") {
      const message = action === "commit-push-pr" ? await commitMessage() : "";
      if (action === "commit-push-pr" && !message) return;
      const how = s.gh ? tr("with the GitHub CLI (gh)")
        : tr("on the repository's web page, where you write it");
      if (!await sure(tr("Open a pull request?"),
        tr("$1 is pushed to $2 and a pull request into $3 is opened $4.",
          s.branch, to, s.default, how) + address, tr("Continue"))) return;
      result = await submit({ action: "create-pr", message, confirm: true, ...destination });
      if (result.url) openUrl(result.url);
      toast(result.created ? tr("Pull request opened") : tr("Opened the pull request page"));
    } else if (action === "push") {
      if (!await sure(tr("Push?"), tr(s.ahead === 1 ? "$1 commit on $2 goes to $3."
          : "$1 commits on $2 go to $3.", s.ahead,
        s.branch, to) + address, tr("Push"))) return;
      result = await submit({ action: "push-auto", confirm: true, ...destination });
      toast(tr("Pushed"));
    } else if (action === "pull") {
      const source = s.pull_source;
      const detail = tr("Fast-forward $1 to $2.", s.branch, to);
      if (!await sure(tr("Pull?"), detail + (source?.address ? `\n${source.address}` : ""), tr("Pull"))) return;
      result = await submit({ action: "pull", confirm: true, pull_source: source });
      toast(tr("Pulled"));
    } else if (action === "view-pr") {
      openUrl(s.pr?.url);
    } else if (action === "merge-back") {
      const main = s.main;
      if (!await sure(tr("Merge into the main folder?"),
        tr("The commits of $1 are merged into the branch checked out in $2. A merge that conflicts is "
            + "undone.", s.branch, short(main)) + `\n${s.main_checkout.branch}`, tr("Merge"))) return;
      result = await submit({ action: "merge-back", confirm: true, main_checkout: s.main_checkout });
      toast(tr("Merged into $1", result.into));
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
      ...can(s.changes, [tr("Commit all changes…"), () => guard(runGit)("commit")]),
      ...can(s.remote && (s.ahead || !s.upstream), [tr("Push"), () => guard(runGit)("push")]),
      ...can(s.remote && s.behind, [tr("Pull"), () => guard(runGit)("pull")]),
      ...(s.pr?.url ? [[tr("View pull request"), () => openUrl(s.pr.url)]]
        : s.remote && s.branch && s.branch !== s.default ? [[tr("Create pull request…"),
          () => guard(runGit)("pr")]] : []),
      ...can(s.worktree, [tr(`Merge into the main folder…`), () => guard(runGit)("merge-back")]),
      "-",
      [tr("Open the Git panel"), () => openPanel("git")],
    ]);
  }

  // ---- project scripts ----------------------------------------------------------------------------------------------
  async function editScripts(source = scripts) {
    const key = placeKey();
    let items = source.map((s) => ({ ...s }));
    const saved = await openDialog((box, done) => {
      const list = el("div", "script-list");
      const draw = () => {
        list.replaceChildren(...items.map((item, i) => {
          const row = el("div", "script-row");
          const name = el("input"); name.value = item.name; name.placeholder = tr("Name (Dev server)");
          const command = el("input"); command.value = item.command; command.placeholder = "npm run dev";
          command.spellcheck = false; name.spellcheck = false;
          name.addEventListener("input", () => { item.name = name.value; });
          command.addEventListener("input", () => { item.command = command.value; });
          const remove = button("icon", tr("Remove"), icon("close"));
          remove.addEventListener("click", () => { items.splice(i, 1); draw(); });
          row.append(name, command, remove);
          return row;
        }));
      };
      const add = el("button", "btn", tr("Add a script"));
      add.type = "button";
      add.addEventListener("click", () => { items.push({ name: "", command: "" }); draw();
        list.lastElementChild?.querySelector("input")?.focus(); });
      const row = el("div", "row");
      const cancel = el("button", "quiet", tr("Cancel")); cancel.type = "button";
      cancel.addEventListener("click", () => done(null));
      const save = el("button", "primary", tr("Save")); save.type = "button";
      save.addEventListener("click", () => done(items.filter((i) => i.name.trim() || i.command.trim())));
      row.append(cancel, save);
      box.append(el("h2", "", tr("Project scripts")), el("p", "", tr("Commands you run often in this "
        + "project. Run starts one in a terminal of the conversation's folder; nothing is sent to the model. They are "
        + "kept in your Freehand settings, not in the repository.")), list, add, row);
      if (!items.length) items.push({ name: "", command: "" });
      draw();
    }, "wide scripts");
    if (!saved || key !== placeKey()) return;
    const result = await post("scripts", { items: saved });
    if (key !== placeKey()) return;
    scripts = result.items;
    scriptsRevision++;
    scriptsFor = placeKey();
    drawHeader();
    toast(tr("Scripts saved"));
    return scripts;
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
  async function trustShare(tree) {
    if (!tree.needsTrust) return true;
    const note = tr("This lets Freehand load this folder’s AGENTS.md and skills. Only trust code you know.");
    if (!await confirmDialog(tr("Trust this Hg Share?"), `${tree.path}\n\n${note}`,
      tr("Trust folder"))) return false;
    await api("/api/trust", { cwd: tree.path, trusted: true });
    return true;
  }
  async function switchWorktree(tree, from) {
    const sid = view.session;
    if (atWork(view.state)) {
      toast(tr("Wait for this turn to finish before switching worktrees."));
      return;
    }
    if (tree.needsTrust && (!await trustShare(tree) || view.session !== sid)) return;
    const title = tr("Switch worktree?");
    const detail = tr("Continue this conversation in $1? Files stay in place. Undo applies only to the selected "
      + "worktree. Close this conversation’s terminals first.", tree.path);
    if (!await confirmDialog(title, detail, tr("Switch worktree")) || view.session !== sid) return;
    try {
      const { state } = await post("switch-worktree", { from, path: tree.path, snapshot_identity: tree.identity });
      if (view.session === sid && view.state?.cwd === from) setState(state);
    } catch (err) { soon(); throw err; }
  }
  function gitOptions(source, create) {
    return window.freehandWorktreeForm({ tr, button, source, create });
  }
  function shareOptions(source, create) {
    return window.freehandWorktreeForm({ tr, button, source, create, hg: true });
  }
  async function switchBranch(s, branch, candidate) {
    if (!branch?.trim() || summaryFor !== placeKey() || s.cwd !== view.state?.cwd) return;
    try {
      await postGit(s, { action: "switch", branch: branch.trim(), candidate });
      dispatchEvent(new Event("freehand-checkout-invalidated"));
    } catch (err) { soon(); throw err; }
  }
  branchChip.addEventListener("click", guard(async () => {
    const s = await forMenu(branchChip, "branches");
    if (s?.repo && summaryFor === placeKey()) branchMenu(s, switchBranch);
  }));
  const draftSummary = window.freehandCheckoutDraft({ tr, button, get, bar: draftBar, trustShare });

  // ---- the side panel's tabs ----------------------------------------------------------------------------------------
  const tabIcons = {
    project: "folder", projectTrees: "worktree", projectBranches: "gitbranch", projectRemotes: "cloud",
    projectCommits: "chart", changes: "changes", files: "folderOpen", git: "git", preview: "globe",
    sessionInfo: "treeChat", taskPanel: "tasks", scheduler: "waiting", bot: "treeBot",
    flow: "workflow", flowInfo: "treeFlow",
  };
  const conversationTabs = () => [
    ["changes", "Changes"], ["files", "Files"], ["git", "Git"], ["preview", "Preview"],
    ...(view.session ? [["sessionInfo", "Conversation"]] : []),
    ...(!view.state?.workflow_stage ? [["taskPanel", "Task panel"]] : []),
    ["scheduler", "Scheduled tasks"], ["bot", "Bot"],
    ...(view.state?.workflow_stage ? [["flow", "Flow"]] : []),
  ];
  // in the panel's header, in its title's place: the tab says what the panel shows
  const tabs = el("nav", "drawer-tabs");
  tabs.setAttribute("aria-label", tr("Side panel"));
  $("drawer-title").before(tabs);
  // a file opened from the list (or a link) goes back to the list, as a folder does in Finder
  const back = button("icon drawer-back", "Files", icon("back"));
  back.hidden = true;
  back.addEventListener("click", () => openPanel("files"));
  tabs.before(back);
  function openPanel(key, options) {
    if (view.projectView) return window.freehandProject.open(key);
    if (!conversationTabs().some(([tab]) => tab === key) || (key === "changes" && !view.session)) key = "files";
    return window.freehandTaskPanel.leave(() => {
      keep("freehand.panelTab", key);
      if (key === "changes") return guard(showChanges)();
      return window.freehandWorkbench.open(key, options);
    });
  }
  function drawTabs(kind) {
    const focused = tabs.contains(document.activeElement) ? document.activeElement.dataset.panel : null;
    // a document open from the list is not the list: the panel goes back to it instead
    const flow = kind === "flowInfo";
    const active = flow ? freehandWorkflow.selectedTab() : kind === "workbench" ? window.freehandWorkbench?.selected()
      : kind === "files" ? null : kind;
    const available = flow ? [["flowInfo", "Flow info"], ["taskPanel", "Task panel"]]
      : view.projectView ? window.freehandProject.tabs() : conversationTabs();
    tabs.hidden = !available.some(([key]) => key === active);
    back.hidden = kind !== "files";
    $("drawer").classList.toggle("tabbed", !tabs.hidden);
    if (active === "tasks") $("inbox").setAttribute("aria-current", "page");
    else $("inbox").removeAttribute("aria-current");
    tabs.replaceChildren(...available.map(([key, en]) => {
      const title = key === "git" && summary?.vcs === "hg" ? "Hg" : tr(en);
      const b = panelButton(tabIcons[key], title, key === active ? "on" : "");
      b.dataset.panel = key;
      b.setAttribute("aria-current", String(key === active));
      b.addEventListener("click", () => flow ? freehandWorkflow.showTab(key) : openPanel(key));
      return b;
    }));
    if (focused && !tabs.hidden) tabs.querySelector(`[data-panel="${focused}"]`)?.focus({ preventScroll: true });
    drawHeader();
  }
  function togglePanel() {
    if (!$("drawer").hidden) { window.freehandTaskPanel.leave(closeDrawer); return; }
    if (view.projectView) return window.freehandProject.open();
    // what was looked at last, while it still has something to show: a preview only where a site was opened, and
    // changes only in a conversation; else what this conversation changed, if anything, or its files
    const sid = view.session, saved = recall("freehand.panelTab", null);
    const shows = { sessionInfo: Boolean(sid), taskPanel: !view.state?.workflow_stage, scheduler: true, bot: true,
      changes: Boolean(sid), files: true,
      flow: Boolean(view.state?.workflow_stage),
      git: Boolean(summary?.repo),
      preview: Boolean(sid && recall("freehand.previewURLs", {})[sid]) };
    openPanel(saved && shows[saved] ? saved : sid && view.changes?.files?.length ? "changes" : "files");
  }
  panelToggle.addEventListener("click", togglePanel);

  // ---- the terminal drawer ------------------------------------------------------------------------------------------
  const dock = el("section", "termdock");
  dock.id = "termdock";
  dock.hidden = true;
  dock.setAttribute("aria-label", tr("Terminal"));
  const grip = el("div", "term-grip");
  const bar = el("div", "term-bar"), termTabs = el("div", "term-tabs");
  const add = button("icon", tr("New terminal"), icon("plus"));
  const interrupt = button("quiet", tr("Send Ctrl-C"), "^C");
  const clear = button("quiet", tr("Clear the screen"), tr("Clear"));
  const hide = button("icon", tr("Hide the terminal"), icon("down"));
  bar.append(termTabs, add, el("span", "grow"), interrupt, clear, hide);
  const screenNode = el("div", "terminal-screen");
  const keys = el("textarea", "term-input");
  keys.setAttribute("aria-label", tr("Terminal input"));
  keys.autocapitalize = "off"; keys.spellcheck = false; keys.setAttribute("autocorrect", "off");
  const status = el("div", "term-status");
  // a long folder is cut at the end of the line: the whole of it is a pointer away
  status.addEventListener("mouseenter", () => {
    status.title = status.scrollWidth > status.clientWidth ? status.textContent : "";
  });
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
    const name = (t, i) => t.name || `${tr("Terminal")} ${i + 1}`;
    function drawTermTabs() {
      termTabs.replaceChildren(...list.map((t, i) => {
        const tab = el("span", `term-tab${t.id === current?.id ? " on" : ""}`);
        const pick = button("", "", name(t, i));
        pick.addEventListener("click", () => choose(t));
        const close = button("icon", tr("Close this terminal"), icon("close"));
        close.addEventListener("click", () => guard(closeTerminal)(t));
        tab.append(pick, close);
        return tab;
      }));
      // with more terminals than the bar is wide, the one in use is never left out of sight
      termTabs.querySelector(".on")?.scrollIntoView({ block: "nearest", inline: "nearest" });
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
          : `${tr("Exited")} (${found.exit}) · ${short(found.cwd)}`;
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
        status.textContent = tr("A terminal belongs to a conversation. Send a first message, or create one.");
        return;
      }
      if (owner !== sid) { owner = sid; current = null; }
      const found = await get("terminals", { session: sid });
      if (!live(version, sid)) return;
      list = found.items;
      if (!list.length) { await start(null, null, sid); return; }
      if (!current || !list.some((t) => t.id === current.id)) choose(list[0]); else drawTermTabs();
    }
    async function start(command, label, sid = view.session) {
      if (!sid) { return show(); }
      const version = revision;
      if (sid === view.session && dock.hidden) { dock.hidden = false; layout(); }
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
      if (view.projectView) return;
      dock.hidden = false;
      layout();
      if (loading?.version === revision) return loading.promise;
      const version = revision;
      status.textContent = tr("Loading…");
      const promise = load(version).catch((err) => {
        if (version !== revision || dock.hidden) return;
        const retry = button("quiet", "", tr("Try again"));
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
      lastKey = key; scriptsFor = ""; scripts = []; loadingScripts = null;
      summary = view.session ? view.state?.checkoutPreview || null : null;
      summaryFor = summary ? key : "";
      overviewDirty = !!view.session;
      drawAll();
      // Reopening the visible version tab already reads the new directory and the composer together.
      if (!checkout()) {
        if (view.session) soon();
        else void refresh({ initial: true });
      }
      terminal.sessionChanged();
    } else if (busy !== wasBusy) {
      // Refresh the flow's temporary commit mark without reloading a visible worktree snapshot.
      const worktrees = checkout()?.tab === "Worktrees";
      if (view.state?.workflow_stage === "running" && (busy || worktrees)) void refresh({ composerOnly: true });
      else if (!busy && worktrees) void checkBranch();
      else if (!busy) soon();
    }
    wasBusy = busy;
    drawHeader();
  });
  addEventListener("freehand-language", () => {
    drawAll();
    tabs.setAttribute("aria-label", tr("Side panel"));
    if (view.drawer) drawTabs(view.drawer);
    const menu = document.querySelector(".workspace-overview");
    if (!menu) return;
    drawChangeCount();
    const editor = menu.querySelector(".overview-editor .menu-label");
    if (editor) editor.textContent = editorLabel();
    const action = menu.querySelector(".git-action");
    if (action && summary?.quick) {
      const { label, action: key } = summary.quick;
      action.querySelector(".menu-label").textContent = tr(label);
      action.title = describe(key);
    }
  });
  addEventListener("freehand-checkout-invalidated", () => soon());
  window.freehandPanels = { switchWorktree, shareOptions, gitOptions, drawTabs, openPanel, togglePanel,
    workflowCheckout: (...args) => checkout()?.workflowCheckout(...args),
    terminal, refresh, editScripts, get, button,
    checkBranch, gitTab: () => checkout()?.tab, scheduleRefresh: soon, summary: () => summary };
  drawAll();
})();
