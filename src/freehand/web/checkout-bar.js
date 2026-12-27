// Panels owns the checkout data, trust checks and mutations. The bar only renders and routes user choices.
window.freehandCheckoutBar = ({ tr, button, summary, placeKey, forMenu, reconcileMenu,
  switchWorktree, get, post, refresh }) => {
  const checkoutBar = el("fieldset");
  checkoutBar.id = "checkout-bar";
  const treeChip = button("chip worktree", ""), branchChip = button("chip branch", "");
  treeChip.setAttribute("aria-haspopup", "dialog");
  branchChip.setAttribute("aria-haspopup", "dialog");
  checkoutBar.append(treeChip, branchChip);
  $("composer-tools").prepend(checkoutBar);
  function refLabel(name, bookmark = false) {
    const label = el("span", `picker-ref raw ${bookmark ? "ref-bookmark" : "ref-branch"}`);
    const type = bookmark ? tr("Bookmark", "书签") : tr("Branch", "分支");
    label.title = `${type}: ${name}`;
    label.append(icon(bookmark ? "bookmark" : "gitbranch"), el("span", "ref-name", name));
    return label;
  }
  function chip(b, glyph, label, title, bookmark) {
    b.replaceChildren(el("span", "checkout-label raw", label));
    if (glyph) {
      const mark = el("span", "checkout-icon");
      mark.append(typeof glyph === "string" ? icon(glyph) : glyph);
      b.prepend(mark);
    }
    if (bookmark) {
      const active = refLabel(bookmark, true);
      title += ` · ${active.title}`;
      b.append(active);
    }
    b.append(icon("down"));
    b.title = title;
    b.setAttribute("aria-label", title);
  }
  function selectedRef(s) {
    const branch = s.branch;
    const hg = s.vcs === "hg";
    const label = s.error ? tr("Hg unavailable", "Hg 不可用")
      : branch || (hg ? tr("Hg Share", "Hg 共享目录") : tr("Detached HEAD", "游离 HEAD"));
    return { label, bookmark: hg && !s.error && s.bookmark };
  }
  let shown, checkTimer;
  async function checkBranch() {
    const target = shown;
    if (!target || target.checking || target.key !== placeKey() || document.hidden) return;
    clearTimeout(checkTimer);
    target.checking = true;
    const { key } = target;
    const cwd = view.state?.cwd;
    let data;
    try {
      data = await get("checkout-picker", { picker: "current", ...(view.session ? { cwd } : {}) });
    } catch { return; } // An unavailable repository is not evidence of a different branch.
    finally { target.checking = false; }
    if (target !== shown || key !== placeKey() || (view.session && data.cwd !== cwd)) return;
    if (typeof data.branch !== "string") return;
    if (data.branch_error || shown.branch !== (data.assigned_branch ?? shown.branch)) {
      return refresh({ pr: false, overview: () => key === placeKey() });
    }
    target.actual = data.branch;
    showMismatch();
  }
  function warningIcon() {
    const warning = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    warning.setAttribute("viewBox", "0 0 20 20");
    warning.setAttribute("aria-hidden", "true");
    warning.classList.add("branch-warning");
    warning.innerHTML = '<path d="M8.5 2.8a1.7 1.7 0 0 1 3 0l7.6 13.1a1.7 1.7 0 0 1-1.5 2.6H2.4'
      + 'a1.7 1.7 0 0 1-1.5-2.6Z" fill="#facc15" stroke="#b78006" stroke-width=".8"/>'
      + '<path d="M10 7v5m0 3v.1" stroke="#382800" stroke-width="2" stroke-linecap="round"/>';
    return warning;
  }
  function showMismatch() {
    const { branch, title, actual: actualBranch } = shown;
    const mark = branchChip.querySelector(".checkout-icon");
    if (actualBranch !== branch) {
      const actual = actualBranch || tr("Detached HEAD", "游离 HEAD");
      mark.replaceChildren(warningIcon());
      const expected = branch || tr("Detached HEAD", "游离 HEAD");
      branchChip.title = tr(`Branch mismatch. Conversation: ${expected}\nCurrent: ${actual}`,
        `分支不一致。对话指定：${expected}\n实际分支：${actual}`);
    } else {
      if (!mark.querySelector(".branch-warning")) return;
      mark.replaceChildren(icon("gitbranch"));
      branchChip.title = title;
    }
    branchChip.setAttribute("aria-label", branchChip.title);
  }
  function scheduleCheck() {
    clearTimeout(checkTimer);
    if (shown) checkTimer = setTimeout(checkBranch, 150);
  }
  addEventListener("focus", scheduleCheck);
  $("input").addEventListener("focus", scheduleCheck);
  branchChip.addEventListener("pointerenter", scheduleCheck);
  branchChip.addEventListener("focus", scheduleCheck);
  branchChip.addEventListener("click", () => clearTimeout(checkTimer));
  function drawBranch(s = summary(), previous) {
    clearTimeout(checkTimer);
    shown = null;
    treeChip.hidden = branchChip.hidden = !s?.repo || !view.session;
    if (!branchChip.hidden) {
      const assigned = s.assigned_branch ?? s.branch;
      const { label, bookmark } = selectedRef({ ...s, branch: assigned });
      chip(treeChip, "folder", baseName(s.root), s.root);
      chip(branchChip, "gitbranch", label, s.error || `${tr("Branch", "分支")}: ${label}`,
        assigned === s.branch && bookmark);
      if (s.branch_error) {
        chip(branchChip, warningIcon(), tr("Invalid branch settings", "分支配置无效"), s.branch_error);
      } else if (!s.error && typeof s.branch === "string") {
        // A preview supplies the expected branch only. Relabeling preserves the live check, even in flight.
        const key = placeKey();
        shown = previous?.key === key && previous.branch === assigned ? previous
          : { key, branch: assigned, actual: s.preview ? null : s.branch };
        shown.title = branchChip.title;
        if (shown.actual !== null) showMismatch();
      }
    }
    mergeTarget.render(s);
  }
  function treePath(path) {
    const text = el("bdi", "tree-path", path);
    text.title = path;
    text.dir = "ltr";
    return text;
  }
  function listKeys(pop, search, list) {
    pop.addEventListener("keydown", (event) => {
      if (composing(event) || event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.target !== search && !list.contains(event.target)) return;
      const items = [...list.querySelectorAll("button:enabled")], at = items.indexOf(document.activeElement);
      if (event.key === "Enter" && event.target === search) {
        event.preventDefault();
        items[0]?.click();
      } else if (["ArrowDown", "ArrowUp"].includes(event.key)
          || (at >= 0 && ["Home", "End"].includes(event.key))) {
        event.preventDefault();
        const next = event.key === "Home" ? 0 : event.key === "End" ? items.length - 1
          : (at + (event.key === "ArrowDown" ? 1 : items.length - 1)
             + (at < 0 && event.key === "ArrowUp" ? 1 : 0)) % items.length;
        items[next]?.focus();
      }
    });
  }
  function picker(anchor, current, choices,
                  { before = [], after = [], hg = false, footer, reload, trees = anchor === treeChip } = {}) {
    const kind = trees ? "worktree" : "branch";
    view.menuFrom = anchor;
    anchor.setAttribute("aria-expanded", "true");
    const pop = el("div", `pop checkout-menu ${trees ? "worktrees" : "branches"}-menu`);
    pop.setAttribute("role", "dialog");
    if (footer) pop.classList.add("targets-menu");
    const refs = hg ? tr("Branches and bookmarks", "分支和书签") : tr("Branches", "分支");
    pop.setAttribute("aria-label", footer ? current : trees ? tr("Choose a worktree", "选择工作树") : refs);
    const actions = (rows, cls) => {
      const box = el("div", cls);
      for (const row of rows) {
        if (row === "-") { box.append(el("hr")); continue; }
        if (typeof row === "string") { box.append(el("div", "sub", row)); continue; }
        const [label, action] = row;
        const b = button("", "", label);
        b.addEventListener("click", () => { closeMenus(); action(); });
        box.append(b);
      }
      return box;
    };
    const search = el("input");
    search.type = "search";
    search.placeholder = trees ? tr("Search worktrees", "搜索工作树")
      : hg ? tr("Search branches or bookmarks", "搜索分支或书签") : tr("Search branches", "搜索分支");
    if (current.querySelector?.(".branch-comparison")) {
      search.placeholder = hg ? tr("Search other branches and bookmarks", "搜索其他分支或书签")
        : tr("Search other branches", "搜索其他分支");
    }
    search.setAttribute("aria-label", search.placeholder);
    search.setAttribute("aria-controls", `${kind}-list`);
    search.autocomplete = "off";
    const list = el("div", `checkout-list ${kind}-list`);
    list.id = `${kind}-list`;
    list.setAttribute("role", "menu");
    list.setAttribute("aria-label", trees ? tr("Worktrees", "工作树") : refs);
    let loading = false;
    const draw = () => {
      const q = search.value.trim().toLowerCase();
      list.replaceChildren();
      for (const item of choices) {
        if (!item.match.toLowerCase().includes(q)) continue;
        const b = button(item.cls || "", "", item.label);
        b.title = item.title;
        if (item.selected) b.append(icon("check"));
        if (item.description) b.setAttribute("aria-label", item.description);
        b.tabIndex = -1;
        b.setAttribute("role", "menuitem");
        b.addEventListener("click", () => { closeMenus(); item.run(); });
        list.append(b);
      }
      const empty = trees
        ? (q ? tr("No worktrees match", "没有匹配的工作树") : tr("No other worktrees", "没有其他工作树"))
        : hg ? (q ? tr("No branches or bookmarks match", "没有匹配的分支或书签")
          : tr("No other branches or bookmarks", "没有其他分支或书签"))
        : (q ? tr("No branches match", "没有匹配的分支") : tr("No other branches", "没有其他分支"));
      if (!loading && !list.childElementCount) list.append(el("p", "empty", empty));
    };
    listKeys(pop, search, list);
    const top = actions(before, `${kind}-before`);
    const heading = el("div", "sub checkout-current");
    heading.append(current);
    if (reload) heading.append(reload);
    top.prepend(heading);
    pop.append(top, search, list);
    if (footer) pop.append(footer);
    if (after.length) pop.append(actions(after, `${kind}-after`));
    draw();
    document.body.append(pop);
    const box = anchor.getBoundingClientRect();
    const belowRoom = innerHeight - box.bottom - 16, aboveRoom = box.top - 16;
    // A mainline menu opens empty. Reserve room for both the list and the async merge actions.
    const below = belowRoom >= aboveRoom || (!footer && belowRoom >= pop.offsetHeight);
    const fit = () => {
      const chrome = pop.offsetHeight - list.offsetHeight;
      list.style.maxHeight = `${Math.max(0, Math.min(320, (below ? belowRoom : aboveRoom) - chrome))}px`;
    };
    fit();
    const place = () => {
      const left = Math.min(Math.max(box.right - pop.offsetWidth, 8), innerWidth - pop.offsetWidth - 8);
      pop.style.left = `${left}px`;
      pop.style.top = `${below ? box.bottom + 6 : Math.max(box.top - pop.offsetHeight - 6, 8)}px`;
      growFrom(pop, box, left, below);
    };
    // Filtering keeps the popup attached to the chip, on the same side as the unfiltered list.
    search.addEventListener("input", () => { draw(); place(); });
    place();
    search.focus({ preventScroll: true });
    watchMenu(pop, anchor);
    // Keep search text, focus and placement when the mainline list or its footer arrives later.
    return (rows, pending = false) => {
      const focused = list.contains(document.activeElement) ? document.activeElement.title : null;
      choices = rows;
      loading = pending;
      pop.setAttribute("aria-busy", String(pending));
      draw();
      fit();
      place();
      if (focused !== null) {
        ([...list.children].find(b => b.title === focused) || search).focus({ preventScroll: true });
      }
    };
  }

  function branchComparison(s, select) {
    const key = placeKey();
    const box = el("div", "branch-comparison");
    const heading = el("strong");
    heading.append(warningIcon(), tr("Branch mismatch", "分支不一致"));
    box.append(heading);
    const row = (label, name, action, text, hint, run) => {
      const line = el("div", "branch-pair");
      line.append(el("span", "", label), refLabel(name || tr("Detached HEAD", "游离 HEAD")));
      if (name) {
        const b = button(action, hint, text);
        b.setAttribute("aria-label", `${text}: ${name}`);
        b.addEventListener("click", () => {
          closeMenus();
          if (key === placeKey()) run();
        });
        line.append(b);
      }
      box.append(line);
    };
    row(tr("Conversation", "对话分支"), s.assigned_branch, "switch-back", tr("Switch back", "切回"),
      tr("Switch the working directory to this branch", "将工作目录切回对话指定的分支"),
      () => select(s.assigned_branch));
    row(tr("Checked out", "实际分支"), s.branch, "adopt-branch", tr("Adopt", "采用"),
      tr("Change only this conversation’s branch, not the files", "仅更新对话指定分支，不改动文件"),
      guard(async () => {
        await post("git", { action: "use-current-branch", expected_cwd: s.cwd,
          assigned_branch: s.assigned_branch, branch: s.branch });
        if (key === placeKey()) await refresh({ pr: false });
      }));
    return box;
  }

  function refRefresh(label, run) {
    const reload = button('icon ref-refresh', label, icon('refresh'));
    reload.setAttribute('aria-label', label);
    reload.stamp = data => {
      reload.title = label + (data?.refreshed ? '\n' + tr('Last refresh: ', '上次刷新：')
        + new Date(data.refreshed * 1000).toLocaleString() : '');
    };
    reload.onclick = guard(async () => {
      reload.closest('.checkout-menu').querySelector('input[type=search]').focus({ preventScroll: true });
      reload.disabled = true;
      try { await run(); } finally { reload.disabled = false; }
    });
    return reload;
  }
  function branchMenu(initial, switchBranch) {
    const key = placeKey(), hg = initial.vcs === 'hg';
    const reload = refRefresh(tr('Refresh branches', '刷新分支'), async () => {
      const data = await get('checkout-picker', { picker: 'branches', cwd: initial.cwd, refresh: '1' });
      if (key !== placeKey() || !reload.isConnected) return;
      if (data.error || data.cwd !== initial.cwd || data.root !== initial.root) {
        throw new Error(data.error || tr('Reopen the menu.', '请重新打开菜单。'));
      }
      reconcileMenu(data);
      redraw(rows(data));
    });
    const heading = el('div', 'ref-heading');
    function rows(s) {
      reload.stamp(s);
      heading.replaceChildren();
      const select = guard((name, kind) => key === placeKey() && switchBranch(s, name, kind));
      const bookmarks = hg ? s.refs.bookmarks.map(b => b.bookmark) : [];
      const taken = new Set(bookmarks);
      let branches = hg ? s.refs.branches.filter(b => !b.closed && b.node !== s.node && !taken.has(b.branch))
        .map(b => b.branch) : s.branches.filter(name => name !== s.branch);
      if (s.assigned_branch != null && s.assigned_branch !== s.branch) {
        heading.append(branchComparison(s, select));
        branches = branches.filter(name => name !== s.assigned_branch && name !== s.branch);
      } else {
        const { label: branch, bookmark: active } = selectedRef(s);
        const changes = !hg && s.changes ? ` · ${s.changes} ${tr('changed', '个改动')}` : '';
        heading.append(refLabel(branch + changes));
        if (active) heading.append(refLabel(active, true));
        heading.append(icon('check'));
      }
      const choice = (name, bookmark) => {
        const label = refLabel(name, bookmark);
        return { title: name, match: name, label, description: label.title,
          run: () => select(name, bookmark ? 'bookmark' : 'branch') };
      };
      return [...bookmarks.filter(b => b !== s.bookmark).map(b => choice(b, true)),
        ...branches.map(b => choice(b, false))];
    }
    const redraw = picker(branchChip, heading, rows(initial), { hg, reload });
  }

  treeChip.addEventListener("click", guard(async () => {
    const key = placeKey(), s = await forMenu(treeChip, "trees");
    if (!s?.repo) return;
    const snapshots = window.freehandWorktrees;
    const heading = document.createDocumentFragment();
    let badge = snapshots.count(s, s.root);
    heading.append(treePath(s.root), badge);
    const { reload } = snapshots.controls(heading, s);
    const entries = data => {
      const rows = window.freehandCheckoutActivity.sorted(data.worktrees, data);
      return rows.flatMap(({ tree: w }) => {
        if (w.path === data.root || w.bare || w.prunable || w.error || !w.identity
            || (w.unregistered && !w.selectable && !w.needsTrust)) return [];
        const label = el("span", "menu-label");
        label.append(treePath(w.path), snapshots.count(data, w.path));
        const match = [w.path, short(w.path), w.branch, w.bookmark].join(" ");
        return [{ label, title: w.path, match, cls: "other-tree",
          run: guard(() => key === placeKey() && switchWorktree(w, data.cwd)) }];
      });
    };
    const update = picker(treeChip, heading, entries(s));
    const menu = reload.closest(".worktrees-menu");
    menu.classList.toggle("no-snapshot", !s.worktrees.length);
    const updateEmpty = () => {
      const empty = menu.querySelector(".empty");
      if (empty && menu.classList.contains("no-snapshot")) empty.textContent = snapshots.empty(s);
    };
    menu.querySelector("input").addEventListener("input", updateEmpty);
    updateEmpty();
    snapshots.watch(menu, s, data => {
      if (key !== placeKey()) return;
      menu.classList.toggle("no-snapshot", !data.worktrees.length);
      const next = snapshots.count(data, data.root);
      badge.replaceWith(next);
      badge = next;
      reload.title = snapshots.title(data);
      update(entries(data));
      updateEmpty();
    });
  }));
  new MutationObserver(() => drawBranch(summary(), shown))
    .observe(document.documentElement, { attributeFilter: ["lang"] });
  const mergeTarget = window.freehandMergeTarget({ tr, button, bar: checkoutBar, chip, picker, refLabel,
    placeKey, reconcileMenu, get, post, refresh, refRefresh });
  return { branchChip, drawBranch, branchMenu, mergeTarget, picker, listKeys, refLabel, checkBranch };
};
