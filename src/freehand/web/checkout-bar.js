// Panels owns the checkout data, trust checks and mutations. The bar only renders and routes user choices.
window.freehandCheckoutBar = ({ tr, button, summary, placeKey, forMenu, reconcileMenu,
  switchWorktree, get, post, refresh }) => {
  const checkoutBar = el("fieldset");
  const worktreeFooter = el("div", "worktree-footer");
  checkoutBar.id = "checkout-bar";
  const treeChip = button("chip worktree", ""), branchChip = button("chip branch", "");
  treeChip.setAttribute("aria-haspopup", "dialog");
  branchChip.setAttribute("aria-haspopup", "dialog");
  checkoutBar.append(treeChip, branchChip);
  $("composer-tools").prepend(checkoutBar);
  function refLabel(name, bookmark = false) {
    const label = el("span", `picker-ref raw ${bookmark ? "ref-bookmark" : "ref-branch"}`);
    const type = bookmark ? tr("Bookmark") : tr("Branch");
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
  function autoMark(chip, kind, label) {
    const star = icon('star');
    star.classList.add(`ai-${kind}-mark`);
    chip.lastChild.before(star);
    chip.title += `\n${label}`;
    chip.setAttribute('aria-label', chip.title);
  }
  function selectedRef(s) {
    const branch = s.branch;
    const hg = s.vcs === "hg";
    const label = s.error ? tr("Hg unavailable")
      : branch || (hg ? tr("Hg Share") : tr("Detached HEAD"));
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
      const actual = actualBranch || tr("Detached HEAD");
      mark.replaceChildren(warningIcon());
      const expected = branch || tr("Detached HEAD");
      branchChip.title = tr("Branch mismatch. Conversation: $1\nCurrent: $2", expected, actual);
    } else {
      if ($("notice").textContent.startsWith("Branch mismatch: expected ")) notice("");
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
      chip(treeChip, "worktree", baseName(s.root), s.root);
      chip(branchChip, "gitbranch", label, s.error || `${tr("Branch")}: ${label}`,
        assigned === s.branch && bookmark);
      if (s.branch_error) {
        chip(branchChip, warningIcon(), tr("Invalid branch settings"), s.branch_error);
      } else if (!s.error && typeof s.branch === "string") {
        // A preview supplies the expected branch only. Relabeling preserves the live check, even in flight.
        const key = placeKey();
        shown = previous?.key === key && previous.branch === assigned ? previous
          : { key, branch: assigned, actual: s.preview ? null : s.branch };
        if (s.aiCommit) autoMark(branchChip, 'commit', tr('AI auto-commit'));
        if (s.aiWorktree) autoMark(treeChip, 'worktree', tr('AI development in a separate worktree'));
        shown.title = branchChip.title;
        if (shown.actual !== null) showMismatch();
      }
    }
    mergeTarget.render(s);
    if (worktreeFooter.isConnected) worktreeOption(s);
  }
  function treePath(path) {
    const text = el("bdi", "tree-path", path);
    text.prepend(icon("worktree"));
    text.title = path;
    text.dir = "ltr";
    return text;
  }
  function shortcuts(value, folder = false, title = tr('Copy')) {
    const tools = el('span', 'checkout-tools');
    const copyButton = button('icon', folder ? tr('Copy path') : title, icon('copy'));
    copyButton.onclick = () => copy(value, folder ? 'path copied' : 'copied', copyButton);
    if (folder) {
      const open = button('icon', tr('Open working folder'), icon('folderOpen'));
      open.onclick = guard(() => post('open-folder', { worktree: value }));
      tools.append(open);
    }
    tools.append(copyButton);
    // Keep the search caret in place when clicking an action with the mouse.
    tools.onmousedown = event => event.preventDefault();
    return tools;
  }
  function listKeys(pop, search, list) {
    const selectable = 'button:enabled:not(.checkout-tools button)';
    pop.addEventListener("keydown", (event) => {
      if (composing(event) || event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.target !== search && !list.contains(event.target)) return;
      const key = event.key;
      if (key === "Enter" && event.target === search) {
        event.preventDefault();
        // Identical Hg names can belong to different Shares. Enter must not pick an arbitrary owner.
        const text = search.value.trim().toLowerCase();
        const exact = [...list.querySelectorAll(".hg-target")].filter(row =>
          row.querySelector(".ref-name").textContent.toLowerCase() === text);
        if (exact.length > 1) exact[0].parentNode.focus();
        else (exact[0]?.parentNode || list.querySelector(selectable))?.click();
        return;
      }
      if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(key)) return;
      const items = [...list.querySelectorAll(selectable)];
      const row = event.target.closest('.checkout-option');
      const at = items.indexOf(row?.firstElementChild || event.target);
      // Home and End belong to the text field until a result has focus.
      if (at < 0 && (key === "Home" || key === "End")) return;
      event.preventDefault();
      let next;
      if (key === "Home") next = items[0];
      if (key === "End") next = items.at(-1);
      if (key === "ArrowDown") next = items[at + 1] || items[0];
      if (key === "ArrowUp") next = items[at - 1] || items.at(-1);
      next?.focus();
    });
  }
  function picker(anchor, current, choices,
                  { before = [], after = [], hg = false, footer, reload, title, trees = anchor === treeChip } = {}) {
    const kind = trees ? "worktree" : "branch";
    view.menuFrom = anchor;
    anchor.setAttribute("aria-expanded", "true");
    const pop = el("div", `pop checkout-menu ${trees ? "worktrees" : "branches"}-menu`);
    pop.setAttribute("role", "dialog");
    if (footer && !trees && anchor !== branchChip) pop.classList.add("targets-menu");
    const refs = hg ? tr("Branches and bookmarks") : tr("Branches");
    pop.setAttribute("aria-label", title || (trees ? tr("Choose a worktree") : refs));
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
    search.placeholder = trees ? tr("Search worktrees")
      : hg ? tr("Search branches or bookmarks") : tr("Search branches");
    if (current.querySelector?.(".branch-comparison")) {
      search.placeholder = hg ? tr("Search other branches and bookmarks")
        : tr("Search other branches");
    }
    search.setAttribute("aria-label", search.placeholder);
    search.setAttribute("aria-controls", `${kind}-list`);
    search.autocomplete = "off";
    const list = el("div", `checkout-list ${kind}-list`);
    list.id = `${kind}-list`;
    list.setAttribute("role", "menu");
    list.setAttribute("aria-label", trees ? tr("Worktrees") : refs);
    let loading = false;
    const draw = () => {
      const q = search.value.trim().toLowerCase();
      list.replaceChildren();
      let group;
      for (const item of choices) {
        if (!item.match.toLowerCase().includes(q)) continue;
        if (item.group && item.group !== group) list.append(el("div", "sub", item.group));
        group = item.group;
        const b = button(item.cls || "", "", item.label);
        b.title = item.title;
        if (item.disabled) b.disabled = true;
        if (item.selected) b.append(icon("check"));
        if (item.description) b.setAttribute("aria-label", item.description);
        b.tabIndex = -1;
        b.setAttribute("role", "menuitem");
        b.addEventListener("click", () => {
          closeMenus();
          item.run();
        });
        if (item.copyValue) {
          const row = el('div', 'checkout-option');
          row.append(b, shortcuts(item.copyValue, trees));
          list.append(row);
        } else list.append(b);
      }
      const empty = trees
        ? (q ? tr("No worktrees match") : tr("No other worktrees"))
        : hg ? (q ? tr("No branches or bookmarks match")
          : tr("No other branches or bookmarks"))
        : (q ? tr("No branches match") : tr("No other branches"));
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
      const active = document.activeElement;
      const focused = list.contains(active) ? (active.closest('.checkout-option')?.firstElementChild || active).title
        : null;
      choices = rows;
      loading = pending;
      pop.setAttribute("aria-busy", String(pending));
      draw();
      fit();
      place();
      if (focused !== null) {
        const match = [...list.querySelectorAll('[role=menuitem]')].find(b => b.title === focused);
        (match || search).focus({ preventScroll: true });
      }
    };
  }

  function branchComparison(s, select) {
    const key = placeKey();
    const box = el("div", "branch-comparison");
    const heading = el("strong");
    heading.append(warningIcon(), tr("Branch mismatch"));
    box.append(heading);
    const row = (label, name, action, text, hint, run) => {
      const line = el("div", "branch-pair");
      const ref = refLabel(name || tr("Detached HEAD"));
      line.append(el("span", "", label), ref);
      if (name) {
        ref.append(shortcuts(name));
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
    row(tr("Conversation"), s.assigned_branch, "switch-back", tr("Switch back"),
      tr("Switch the working directory to this branch"),
      () => select(s.assigned_branch));
    row(tr("Checked out"), s.branch, "adopt-branch", tr("Adopt"),
      tr("Change only this conversation’s branch, not the files"),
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
      reload.title = label + (data?.refreshed ? '\n' + tr('Last refresh: ')
        + new Date(data.refreshed * 1000).toLocaleString() : '');
    };
    reload.onclick = guard(async () => {
      reload.closest('.checkout-menu').querySelector('input[type=search]').focus({ preventScroll: true });
      reload.disabled = true;
      try { await run(); } finally { reload.disabled = false; }
    });
    return reload;
  }
  function autoOption(footer, s, kind, field, name, hint) {
    const key = placeKey();
    const needsCommit = field === 'aiWorktree' && !s?.aiCommit;
    const disabled = needsCommit || !s?.branch || s.preview || s.branch_error || s.assigned_branch !== s.branch;
    if (needsCommit) hint = tr('Enable AI auto-commit in the branch menu first.');
    footer.replaceChildren(aiCheckoutOption(kind, name, hint, Boolean(s?.[field]), disabled, async enabled => {
      if (!footer.isConnected || key !== placeKey()) throw new Error(tr('Reopen the menu.'));
      const saved = await post(`ai-${kind}`, { [field]: enabled, expected_cwd: s.cwd,
        root: s.root, branch: s.branch, bookmark: s.bookmark });
      if (key !== placeKey()) return;
      s[field] = saved[field];
      if (s === summary()) drawBranch(s);
      await refresh({ composerOnly: true });
    }));
  }
  function worktreeOption(s) {
    autoOption(worktreeFooter, s, 'worktree', 'aiWorktree', tr('AI development in a separate worktree'),
      tr('Ask AI to work in a temporary checkout, merge back into this checkout and clean up after verification.'));
  }
  function branchMenu(initial, switchBranch) {
    const key = placeKey(), hg = initial.vcs === 'hg';
    const reload = refRefresh(tr('Refresh branches'), async () => {
      const data = await get('checkout-picker', { picker: 'branches', cwd: initial.cwd, refresh: '1' });
      if (key !== placeKey() || !reload.isConnected) return;
      if (data.error || data.cwd !== initial.cwd || data.root !== initial.root) {
        throw new Error(data.error || tr('Reopen the menu.'));
      }
      reconcileMenu(data);
      redraw(rows(data));
    });
    const heading = el('div', 'ref-heading'), footer = el('div', 'branch-footer');
    function rows(s) {
      autoOption(footer, s, 'commit', 'aiCommit', tr('AI auto-commit'),
        tr('AI commits only the changes from this task before delivery, without pushing.'));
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
        const changes = !hg && s.changes ? ` · ${s.changes} ${tr('changed')}` : '';
        heading.append(refLabel(branch + changes));
        if (active) heading.append(refLabel(active, true));
        if (!s.error && s.branch) heading.append(shortcuts(s.branch, false, `${tr('Copy')} · ${s.branch}`));
        if (active) heading.append(shortcuts(active, false, `${tr('Copy')} · ${active}`));
      }
      const choice = (name, bookmark) => {
        const label = refLabel(name, bookmark);
        return { title: name, match: name, label, copyValue: name, description: label.title,
          run: () => select(name, bookmark ? 'bookmark' : 'branch') };
      };
      return [...bookmarks.filter(b => b !== s.bookmark).map(b => choice(b, true)),
        ...branches.map(b => choice(b, false))];
    }
    const redraw = picker(branchChip, heading, rows(initial), { hg, reload, footer });
  }

  treeChip.addEventListener("click", guard(async () => {
    const key = placeKey(), s = await forMenu(treeChip, "trees");
    if (!s?.repo) return;
    const snapshots = window.freehandWorktrees;
    const heading = document.createDocumentFragment();
    let badge = snapshots.count(s, s.root);
    heading.append(treePath(s.root), shortcuts(s.root, true), badge);
    const { reload } = snapshots.controls(heading, s);
    const entries = data => {
      const rows = window.freehandCheckoutActivity.sorted(data.worktrees, data);
      return rows.flatMap(({ tree: w }) => {
        if (w.path === data.root || w.bare || w.prunable || !w.identity
            || (w.unregistered && !w.selectable && !w.needsTrust)) return [];
        const label = el("span", "menu-label");
        label.append(treePath(w.path), snapshots.count(data, w.path));
        const match = [w.path, short(w.path), w.branch, w.bookmark].join(" ");
        return [{ label, title: w.path, match, copyValue: w.path, cls: "other-tree",
          run: guard(() => key === placeKey() && switchWorktree(w, data.cwd)) }];
      });
    };
    // The saved list may be stale. Authorize only the live checkout shown in the composer.
    worktreeOption(summary());
    const update = picker(treeChip, heading, entries(s), { footer: worktreeFooter });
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
    placeKey, reconcileMenu, get, post, refresh, refRefresh, shortcuts });
  return { branchChip, drawBranch, branchMenu, mergeTarget, picker, listKeys, refLabel, checkBranch };
};
