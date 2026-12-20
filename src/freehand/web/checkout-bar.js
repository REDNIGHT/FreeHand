// Panels owns the checkout data, trust checks and mutations. The bar only renders and routes user choices.
window.freehandCheckoutBar = ({ tr, button, summary, placeKey, forMenu,
  switchWorktree, chooseWorktree, shareOptions, trustShare }) => {
  const checkoutBar = el("div");
  checkoutBar.id = "checkout-bar";
  const treeChip = button("chip worktree", ""), branchChip = button("chip branch", "");
  treeChip.setAttribute("aria-haspopup", "dialog");
  branchChip.setAttribute("aria-haspopup", "dialog");
  checkoutBar.append(treeChip, branchChip);
  $("composer-tools").prepend(checkoutBar);
  function chip(b, glyph, label, title) {
    const mark = el("span", "checkout-icon");
    mark.append(icon(glyph));
    b.replaceChildren(mark, el("span", "checkout-label", label), icon("down"));
    b.dataset.title = b.title = title;
    b.setAttribute("aria-label", title);
  }
  function drawBranch() {
    const s = summary();
    const next = view.session ? null : view.nextWorktree;
    treeChip.hidden = branchChip.hidden = !s?.repo || (!view.session && !view.cwd);
    if (!branchChip.hidden) {
      const path = next?.path || s.root;
      const pending = next && !next.path;
      const name = pending ? tr("New worktree", "新工作树") : baseName(path) || path;
      const hg = s.vcs === "hg";
      const ref = next?.path ? s.worktrees.find(w => w.path === path) : s;
      const active = [ref?.branch, ref?.bookmark].filter(Boolean).join(" · ");
      const branch = pending ? next.branch || next.base : active;
      const label = s.error ? tr("Hg unavailable", "Hg 不可用")
        : branch || (hg ? tr("Hg Share", "Hg 共享目录") : tr("Detached HEAD", "游离 HEAD"));
      chip(treeChip, "folder", name, pending ? name : path);
      chip(branchChip, "gitbranch", label, s.error || `${tr("Branch", "分支")}: ${label}`);
    }
    window.freehandCheckoutLock?.render();
  }
  function treePath(path) {
    const box = el("span", "tree-path");
    box.title = path;
    // The outer box clips at the left; the path itself must keep its usual slash and drive-letter order.
    const text = el("bdi", "", short(path));
    text.dir = "ltr";
    box.append(text);
    return box;
  }
  function picker(anchor, current, choices, { before = [], after = [] } = {}) {
    const trees = anchor === treeChip, kind = trees ? "worktree" : "branch";
    view.menuFrom = anchor;
    anchor.setAttribute("aria-expanded", "true");
    const pop = el("div", `pop checkout-menu ${trees ? "worktrees" : "branches"}-menu`);
    pop.setAttribute("role", "dialog");
    pop.setAttribute("aria-label", trees ? tr("Choose a worktree", "选择工作树") : tr("Choose a branch", "选择分支"));
    const actions = (rows, cls) => {
      const box = el("div", cls);
      for (const row of rows) {
        if (row === "-") { box.append(el("hr")); continue; }
        if (typeof row === "string") { box.append(el("div", "sub", row)); continue; }
        const [label, action, restricted] = row;
        const b = button("", "", label);
        if (restricted) window.freehandCheckoutLock?.restrict(b, "switch");
        b.addEventListener("click", () => { closeMenus(); action(); });
        box.append(b);
      }
      return box;
    };
    const search = el("input");
    search.type = "search";
    search.placeholder = trees ? tr("Search worktrees", "搜索工作树") : tr("Search branches", "搜索分支");
    search.setAttribute("aria-label", search.placeholder);
    search.setAttribute("aria-controls", `${kind}-list`);
    search.autocomplete = "off";
    const list = el("div", `checkout-list ${kind}-list`);
    list.id = `${kind}-list`;
    list.setAttribute("role", "menu");
    list.setAttribute("aria-label", trees ? tr("Worktrees", "工作树") : tr("Branches", "分支"));
    const draw = () => {
      const q = search.value.trim().toLowerCase();
      list.replaceChildren();
      for (const item of choices) {
        if (!item.match.toLowerCase().includes(q)) continue;
        const b = button(item.cls || "", "", item.label);
        b.title = item.title;
        if (item.restrict) window.freehandCheckoutLock?.restrict(b, item.restrict);
        b.tabIndex = -1;
        b.setAttribute("role", "menuitem");
        b.addEventListener("click", () => { closeMenus(); item.run(); });
        list.append(b);
      }
      const empty = trees
        ? (q ? tr("No worktrees match", "没有匹配的工作树") : tr("No other worktrees", "没有其他工作树"))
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
    const reason = view.session && window.freehandCheckoutLock?.reason(trees ? "move" : "switch");
    if (reason) before.push(reason);
    const top = actions(before, `${kind}-before`);
    const heading = el("div", "sub checkout-current");
    heading.append(el("span", "", tr("Current", "当前")), current);
    top.prepend(heading);
    pop.append(top, search, list);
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

  function branchMenu(current, branches, select, options) {
    const switching = Boolean(view.session);
    const ref = el("span", "checkout-ref", current);
    ref.title = current;
    picker(branchChip, ref, branches.map(name => ({
      title: name, match: name, label: switching ? tr(`Switch to ${name}`, `切换到 ${name}`) : name,
      restrict: switching && "switch", run: () => select(name),
    })), options);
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
      drawBranch();
    };
    const next = switching ? null : view.nextWorktree;
    const current = next && !next.path ? el("span", "", tr("New worktree", "新工作树"))
      : treePath(next?.path || s.root);
    const add = (tree, run, prefix = "") => {
      const label = el("span", "menu-label");
      if (prefix) label.append(el("span", "", prefix));
      label.append(treePath(tree.path));
      const match = [tree.path, short(tree.path), tree.branch, tree.bookmark].join(" ");
      entries.push({ label, title: tree.path, match, cls: "other-tree", restrict: switching && "move",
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
  new MutationObserver(drawBranch).observe(document.documentElement, { attributeFilter: ["lang"] });
  return { branchChip, drawBranch, branchMenu };
};
