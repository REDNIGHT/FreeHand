// Panels owns the checkout data, trust checks and mutations. The bar only renders and routes user choices.
window.freehandCheckoutBar = ({ tr, button, summary, placeKey, forMenu,
  switchWorktree, chooseWorktree, shareOptions, trustShare, get, post, refresh }) => {
  const checkoutBar = el("div");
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
    const mark = el("span", "checkout-icon");
    mark.append(icon(glyph));
    b.replaceChildren(mark, el("span", "checkout-label raw", label));
    if (bookmark) {
      const active = refLabel(bookmark, true);
      title += ` · ${active.title}`;
      b.append(active);
    }
    b.append(icon("down"));
    b.dataset.title = b.title = title;
    b.setAttribute("aria-label", title);
  }
  function selectedRef(s) {
    const next = view.session ? null : view.nextWorktree;
    const pending = next && !next.path;
    const ref = next?.path ? s.worktrees.find(w => w.path === next.path) : s;
    const branch = pending ? next.branch || next.base : ref?.branch;
    const hg = s.vcs === "hg";
    const label = s.error ? tr("Hg unavailable", "Hg 不可用")
      : branch || (hg ? tr("Hg Share", "Hg 共享目录") : tr("Detached HEAD", "游离 HEAD"));
    return { label, bookmark: hg && !s.error && !pending && ref?.bookmark };
  }
  let shown, checkId = 0, checkTimer;
  async function checkBranch() {
    if (!shown || shown.key !== placeKey() || document.hidden) return;
    const id = ++checkId;
    const { key, branch, title } = shown;
    const cwd = view.state?.cwd;
    let data;
    try {
      data = await get("checkout-picker", { picker: "current", ...(view.session ? { cwd } : {}) });
    } catch { return; } // An unavailable repository is not evidence of a different branch.
    if (id !== checkId || key !== placeKey() || (view.session && data.cwd !== cwd)) return;
    const mismatch = data.branch !== branch;
    const mark = branchChip.querySelector(".checkout-icon");
    if (mismatch) {
      const actual = data.branch || tr("Detached HEAD", "游离 HEAD");
      const warning = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      warning.setAttribute("viewBox", "0 0 20 20");
      warning.setAttribute("aria-hidden", "true");
      warning.classList.add("branch-warning");
      warning.innerHTML = '<path d="M8.5 2.8a1.7 1.7 0 0 1 3 0l7.6 13.1a1.7 1.7 0 0 1-1.5 2.6H2.4'
        + 'a1.7 1.7 0 0 1-1.5-2.6Z" fill="#facc15" stroke="#b78006" stroke-width=".8"/>'
        + '<path d="M10 7v5m0 3v.1" stroke="#382800" stroke-width="2" stroke-linecap="round"/>';
      mark.replaceChildren(warning);
      branchChip.dataset.title = tr(`Branch mismatch. Current: ${actual}\nDisplayed: ${title}`,
        `分支不一致。实际：${actual}\n底栏显示：${title}`);
    } else {
      if (!mark.querySelector(".branch-warning")) return;
      mark.replaceChildren(icon("gitbranch"));
      branchChip.dataset.title = title;
    }
    window.freehandCheckoutLock.render();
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
  function drawBranch(s = summary()) {
    clearTimeout(checkTimer);
    ++checkId;
    shown = null;
    const next = view.session ? null : view.nextWorktree;
    treeChip.hidden = branchChip.hidden = !s?.repo || (!view.session && !view.cwd);
    if (!branchChip.hidden) {
      const path = next?.path || s.root;
      const pending = next && !next.path;
      const name = pending ? tr("New worktree", "新工作树") : baseName(path) || path;
      const { label, bookmark } = selectedRef(s);
      chip(treeChip, "folder", name, pending ? name : path);
      chip(branchChip, "gitbranch", label, s.error || `${tr("Branch", "分支")}: ${label}`, bookmark);
      if (!next && !s.error && typeof s.branch === "string") {
        shown = { key: placeKey(), branch: s.branch, title: branchChip.dataset.title };
      }
    }
    mergeTarget.render(s);
    window.freehandCheckoutLock?.render();
  }
  function treePath(path) {
    const text = el("bdi", "tree-path", path);
    text.title = path;
    text.dir = "ltr";
    return text;
  }
  function picker(anchor, current, choices, { before = [], after = [], hg = false, footer } = {}) {
    const trees = anchor === treeChip, kind = trees ? "worktree" : "branch";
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
    search.setAttribute("aria-label", search.placeholder);
    search.setAttribute("aria-controls", `${kind}-list`);
    search.autocomplete = "off";
    const list = el("div", `checkout-list ${kind}-list`);
    list.id = `${kind}-list`;
    list.setAttribute("role", "menu");
    list.setAttribute("aria-label", trees ? tr("Worktrees", "工作树") : refs);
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
      if (!list.childElementCount) list.append(el("p", "empty", empty));
    };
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
    const top = actions(before, `${kind}-before`);
    const heading = el("div", "sub checkout-current");
    heading.append(current);
    top.prepend(heading);
    pop.append(top, search, list);
    if (footer) pop.append(footer);
    if (after.length) pop.append(actions(after, `${kind}-after`));
    draw();
    document.body.append(pop);
    const box = anchor.getBoundingClientRect();
    const belowRoom = innerHeight - box.bottom - 16, aboveRoom = box.top - 16;
    const below = belowRoom >= pop.offsetHeight || belowRoom >= aboveRoom;
    const chrome = pop.offsetHeight - list.offsetHeight;
    list.style.maxHeight = `${Math.max(0, Math.min(320, (below ? belowRoom : aboveRoom) - chrome))}px`;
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
  }

  function branchMenu(s, branches, select, { before, bookmarks = [] } = {}) {
    const hg = s.vcs === "hg";
    const { label: branch, bookmark: active } = selectedRef(s);
    const changes = !hg && view.session && s.changes ? ` · ${s.changes} ${tr("changed", "个改动")}` : "";
    const heading = document.createDocumentFragment();
    heading.append(refLabel(branch + changes));
    if (active) heading.append(refLabel(active, true));
    const choice = (name, bookmark) => {
      const label = refLabel(name, bookmark);
      return { title: name, match: name, label, description: label.title,
        run: () => select(name) };
    };
    const choices = [...bookmarks.map(name => choice(name, true)), ...branches.map(name => choice(name, false))];
    picker(branchChip, heading, choices, { before, hg });
  }

  treeChip.addEventListener("click", guard(async () => {
    const key = placeKey(), s = await forMenu(treeChip, "trees");
    if (!s?.repo) return;
    if (s.error) return toast(s.error);
    const hg = s.vcs === "hg", switching = Boolean(view.session);
    const entries = [], after = [];
    const select = (option) => {
      if (key !== placeKey()) return;
      view.nextWorktree = option;
      drawBranch(s);
    };
    const next = switching ? null : view.nextWorktree;
    const current = next && !next.path ? el("span", "", tr("New worktree", "新工作树"))
      : treePath(next?.path || s.root);
    const add = (tree, run, prefix = "") => {
      const label = el("span", "menu-label");
      if (prefix) label.append(el("span", "", prefix));
      label.append(treePath(tree.path));
      const match = [tree.path, short(tree.path), tree.branch, tree.bookmark].join(" ");
      entries.push({ label, title: tree.path, match, cls: "other-tree",
        run: guard(async () => { if (key === placeKey()) await run(); }) });
    };
    if (switching) {
      for (const w of s.worktrees || []) {
        if (w.path === s.root || w.error || (w.unregistered && !w.selectable && !w.needsTrust)) continue;
        add(w, () => switchWorktree(w, s.cwd));
      }
    } else {
      if (next) add({ ...s, path: s.root }, () => select(null), `${tr("Local", "本地")} ·`);
      if (!hg) after.push([tr("New worktree…", "新建工作树…"), () => guard(chooseWorktree)(s.branch || "HEAD")]);
      if (hg && s.can_create) after.push([tr("New Hg Share…", "新建 Hg Share…"), guard(async () => {
        const options = await shareOptions(s);
        if (options) select(options);
      })]);
      if (hg) for (const w of s.worktrees) {
        if (w.path === s.root || w.path === next?.path || (w.unregistered && !w.selectable && !w.needsTrust)) continue;
        add(w, async () => {
          if (await trustShare(w)) select({ vcs: "hg", path: w.path });
        });
      }
    }
    picker(treeChip, current, entries, { after });
  }));
  new MutationObserver(() => drawBranch()).observe(document.documentElement, { attributeFilter: ["lang"] });
  const mergeTarget = window.freehandMergeTarget({ tr, button, bar: checkoutBar, chip, picker, refLabel,
    placeKey, forMenu, get, post, refresh });
  return { branchChip, drawBranch, branchMenu, mergeTarget };
};
