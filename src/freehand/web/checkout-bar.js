// Panels owns the checkout data, trust checks and mutations. The bar only renders and routes user choices.
window.freehandCheckoutBar = ({ tr, button, summary, placeKey, get, openPanel,
  switchWorktree, chooseWorktree, shareOptions, trustShare }) => {
  const checkoutBar = el("div");
  checkoutBar.id = "checkout-bar";
  const treeChip = button("chip worktree", ""), branchChip = button("chip branch", "");
  treeChip.setAttribute("aria-haspopup", "menu");
  branchChip.setAttribute("aria-haspopup", "dialog");
  checkoutBar.append(treeChip, branchChip);
  $("composer").after(checkoutBar);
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
  treeChip.addEventListener("click", guard(async () => {
    const s = summary(), key = placeKey();
    if (!s?.repo) return;
    if (s.error) return toast(s.error);
    const hg = s.vcs === "hg";
    const entries = [], rows = [tr("Worktrees", "工作树")];
    const select = (option) => {
      if (key !== placeKey()) return;
      view.nextWorktree = option;
      drawBranch();
    };
    const add = (tree, current, run) => {
      const text = el("span", "menu-label", `${current ? "✓ " : ""}${short(tree.path)}`);
      text.title = tree.path;
      entries.push([text, guard(async () => { if (key === placeKey()) await run(); }),
        current ? "current-tree" : "other-tree"]);
    };
    if (view.session) {
      const reason = window.freehandCheckoutLock?.reason("move");
      if (reason) rows.push(reason);
      const trees = hg ? (await get("git")).worktrees : s.worktrees || [];
      if (placeKey() !== key) return;
      add({ path: s.root }, true, () => {});
      for (const w of trees) {
        if (w.path === s.root || w.error || (w.unregistered && !w.selectable && !w.needsTrust)) continue;
        add(w, false, () => switchWorktree(w, s.cwd));
      }
      rows.push(...entries, "-", [tr("Manage worktrees…", "管理工作树…"), () => openPanel("git", { worktrees: true })]);
    } else {
      rows.push([`${view.nextWorktree ? "" : "✓ "}${tr("Local", "本地")} · ${short(s.root)}`, () => select(null)]);
      if (!hg) rows.push([tr("New worktree…", "新建工作树…"), () => guard(chooseWorktree)(s.branch || "HEAD")]);
      if (hg && s.can_create) rows.push([tr("New Hg Share…", "新建 Hg Share…"), guard(async () => {
        const options = await shareOptions(s);
        if (options) select(options);
      })]);
      if (hg) for (const w of s.worktrees) {
        if (w.path === s.root || (w.unregistered && !w.selectable && !w.needsTrust)) continue;
        add(w, view.nextWorktree?.path === w.path, async () => {
          if (await trustShare(w)) select({ vcs: "hg", path: w.path });
        });
      }
      rows.push(...entries);
    }
    const pop = popMenu(treeChip, rows, "worktrees-menu");
    if (!pop) return;
    const current = pop.querySelector(".current-tree");
    if (current) current.disabled = true;
    if (view.session) {
      for (const b of pop.querySelectorAll(".other-tree")) window.freehandCheckoutLock?.restrict(b, "move");
    }
  }));
  new MutationObserver(drawBranch).observe(document.documentElement, { attributeFilter: ["lang"] });
  return { branchChip, drawBranch };
};
