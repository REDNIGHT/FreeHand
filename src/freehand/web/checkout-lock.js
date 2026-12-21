// The UI only applies this conversation’s pin. Native commands can move the checkout independently.
(() => {
  const tr = (en, zh) => document.documentElement.lang === "zh-CN" ? zh : en;
  const route = "/api/checkout-lock";
  const chip = document.querySelector("#checkout-bar .branch");
  const tree = document.querySelector("#checkout-bar .worktree");
  const levels = ["none", "worktree", "all"];
  const next = level => levels[(levels.indexOf(level) + 1) % levels.length];
  const label = level => ({ none: tr("Unlocked", "不锁定"), worktree: tr("Worktree locked", "锁定工作树"),
    all: tr("Fully locked", "全部锁定") })[level];
  const step = level => ({ none: tr("Lock worktree", "锁定工作树"),
    worktree: tr("Lock worktree and branch", "全部锁定"), all: tr("Unlock", "解除锁定") })[level];
  const toggle = el("button", "icon");
  toggle.id = "checkout-lock";
  toggle.type = "button";
  toggle.hidden = true;
  tree.before(toggle);
  const warning = el("div");
  warning.id = "checkout-drift";
  warning.setAttribute("role", "status");
  warning.hidden = true;
  $("composer").prepend(warning);
  let state, seq = 0, saving = false, last = "", busy = false;
  const key = () => `${view.session}:${view.state?.cwd}`;
  const current = () => state?.session === view.session && state?.cwd === view.state?.cwd ? state : null;
  function location(s) {
    if (!s) return tr("Unavailable", "不可用");
    if (s.tree && !("branch" in s)) return s.root;
    const ref = s.branch || (s.detached ? `HEAD ${s.detached.slice(0, 12)}` : tr("Unavailable", "不可用"));
    const bookmark = s.vcs === "hg" && (s.bookmark || tr("No active bookmark", "无活动书签"));
    return [s.root, ref, bookmark].filter(Boolean).join(" · ");
  }
  const icon = (level) => {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(svg.namespaceURI, "path");
    const shackle = { none: "M10 11V7a5 5 0 0 1 10 0v1", worktree: "M7 11V7a5 5 0 0 1 10 0",
      all: "M7 11V7a5 5 0 0 1 10 0v4" };
    const body = level === "none" ? "M3 11h12v10H3ZM9 15v2" : "M4 11h16v10H4Z";
    const detail = { none: "", worktree: "M12 11v10M7 14h2M7 17h2", all: "M12 15v2" };
    path.setAttribute("d", body + shackle[level] + detail[level]);
    svg.append(path);
    return svg;
  };
  function action(label, run) {
    const b = el("button", "quiet", label);
    b.type = "button";
    b.addEventListener("click", guard(run));
    return b;
  }
  function mark(b, level) {
    const wrap = b.querySelector(".checkout-icon");
    if (!wrap) return;
    wrap.querySelector(".checkout-badge")?.remove();
    const lines = [b.dataset.title];
    if (level && level !== "none") {
      const badge = icon("all");
      badge.classList.add("checkout-badge");
      wrap.append(badge);
      lines.push(label(level));
    }
    b.title = lines.join("\n");
    b.setAttribute("aria-label", b.title);
  }
  function render() {
    const s = current();
    mark(tree, s?.level);
    mark(chip, s?.level === "all" && s.level);
    const detached = s?.level === "worktree" && !!s.actual?.detached;
    warning.hidden = !s?.drift && !detached;
    toggle.hidden = warning.hidden && (chip.hidden || !s?.actual);
    if (!s) return;
    const { level } = s;
    const on = level !== "none";
    const name = tr(`This conversation: ${label(level)} · Click: ${step(level)}`,
      `本对话：${label(level)} · 点击${step(level)}`);
    const here = tr("Current: ", "当前：") + location(s.actual);
    const target = on ? tr("Locked: ", "锁定目标：") + location(s.target) : "";
    const reason = s.pending ? tr("Restored lock needs review", "恢复后请复核原锁")
      : tr("Checkout changed or replaced", "工作位置已偏离或被替换");
    toggle.replaceChildren(icon(level));
    toggle.dataset.level = level;
    toggle.disabled = saving || (s.drift && level === "worktree");
    toggle.setAttribute("aria-label", name);
    const scope = tr("Only applies here. Other conversations and shell commands can change this checkout.",
      "仅限本对话界面，其他对话和命令仍可改变工作位置。");
    toggle.title = [name, scope, s.drift && reason, target, here].filter(Boolean).join("\n");
    if (detached && !s.drift) {
      // The next step (full lock) cannot succeed here. Keep a manual way out without skipping a level.
      warning.replaceChildren(tr("Detached HEAD supports only a worktree lock.", "游离 HEAD 只能锁定工作树。"),
        action(tr("Unlock", "解锁"), e => change(e, "unlock", s)));
    } else if (!warning.hidden) {
      warning.replaceChildren(el("strong", "", reason), el("div", "", here));
      if (target) warning.append(el("div", "", target));
      if (!s.bound) warning.append(el("div", "", tr("Saved folder: ", "保存目录：") + s.saved));
      warning.append(action(tr("Recheck", "重新检查"), () => { freehandPanels.scheduleRefresh(0); return refresh(); }));
      if (on) warning.append(action(tr("Unlock", "解锁"), e => change(e, "unlock", s)));
      if (s.drift && s.canDowngrade) warning.append(action(tr("Keep only worktree lock", "仅保留工作树锁"),
        e => change(e, "set", s, "worktree")));
      if (s.drift && s.bound && (s.actual?.branch || level === "worktree" && s.actual?.detached)) {
        warning.append(action(tr("Lock current location", "锁定当前位置"), e => change(e, "relock", s)));
      }
    }
    for (const row of document.querySelectorAll("[data-pin-path]")) updateRow(row);
    for (const b of document.querySelectorAll("[data-checkout-action]")) restrict(b);
  }
  let review;
  async function refresh() {
    const request = ++seq, place = key();
    if (!current()) { state = null; render(); }
    if (!view.session || !view.state || saving) return;
    try {
      const result = await api(`${route}?session=${encodeURIComponent(view.session)}`);
      if (request !== seq || place !== key()) return;
      state = result;
      render();
      // Another read can supersede the event's request. Compare only after the winning response arrives.
      if (review?.place === place) {
        const s = result.actual, summary = review.checkout || freehandPanels.summary();
        review = null;
        if (s && !s.error && (s.root !== summary?.root || s.branch !== summary.branch
            || (s.bookmark || "") !== (summary.bookmark || ""))) {
          // The lock check already read the actual branch; don't send it around the event loop again.
          await freehandPanels.refresh({ review: false });
        }
      }
    } catch (err) {
      if (request !== seq || place !== key()) return;
      toggle.disabled = true;
      toggle.title = err.message;
    }
  }
  const channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("freehand-checkout-lock") : null;
  async function change(event, name, s, level) {
    if (!event.isTrusted || saving || !s || s !== current()) return;
    ++seq;
    toggle.disabled = saving = true;
    try {
      state = await api(route, { session: s.session, action: name, level, version: s.version });
      channel?.postMessage(s.session);
      dispatchEvent(new Event("freehand-checkout-invalidated"));
    } finally {
      saving = false;
      render();
      await refresh();
    }
  }
  toggle.addEventListener("click", guard(e => {
    const s = current();
    if (s) return change(e, "set", s, next(s.level));
  }));
  function reason(name, extra = {}) {
    const s = current();
    if (!s) return "";
    if (name === "move") return s.target ? tr("This conversation is locked to its worktree.",
      "本对话已锁定工作树，不能切换。") : "";
    if (s.drift) return tr("Review the changed checkout first.", "请先复核已偏离的工作位置。");
    const switching = ["switch", "branch", "branch-create", "bookmark-create", "bookmark-activate",
      "bookmark-deactivate"].includes(name) || (name === "bookmark-rename" && extra.old === s.actual?.bookmark);
    return switching && s.level === "all" ? tr("This conversation's branch is locked.", "本对话已锁定分支。") : "";
  }
  function restrict(b, action = b.dataset.checkoutAction) {
    b.dataset.checkoutAction = action;
    const message = reason(action);
    b.disabled = !!message || !!b.checkoutBusy;
    b.dataset.originalTitle ??= b.title;
    b.title = message || b.dataset.originalTitle;
  }
  function blocked(name, extra) {
    const message = reason(name, extra);
    if (message) toast(message);
    return !!message;
  }
  function updateRow(row) {
    const s = current();
    const info = row.querySelector(".checkout-users");
    const tags = el("div", "checkout-tags");
    info.replaceChildren();
    if (row.occupancy.users.length) info.append(el("div", "checkout-label", tr("In use:", "占用：")), tags);
    for (const u of row.occupancy.users) {
      const level = u.id === s?.session ? s.level : u.level;
      const locked = level !== "none";
      const name = locked ? `${label(level)} · ${u.title}` : u.title;
      const jump = el("a", "", name);
      jump.href = `#${encodeURIComponent(u.id)}`;
      jump.addEventListener("click", guard(event => {
        event.preventDefault();
        return openSession(u.id);
      }));
      jump.title = `${name}\n${u.id}`;
      jump.classList.toggle("held", locked);
      tags.append(jump);
    }
    if (row.move && !row.fixed) {
      row.move.disabled = !!s?.target;
      row.move.title = reason("move");
    }
  }
  function decorate(row, path, occupancy, move) {
    row.dataset.pinPath = path;
    row.occupancy = occupancy?.[path] || { users: [] };
    row.move = move;
    row.fixed = move?.disabled;
    row.querySelector(".what").append(el("div", "checkout-users"));
    updateRow(row);
  }
  async function settings(body) {
    const box = el("select");
    box.id = "checkout-auto";
    const name = tr("Default lock for new conversations", "新对话默认锁定级别");
    box.setAttribute("aria-label", name);
    box.disabled = true;
    body.append(card(name, tr("Only this conversation’s UI is affected. Other conversations and shell commands can "
      + "change the checkout. Child conversations do not inherit locks.",
      "仅限制本对话界面。其他对话和命令仍可改变工作位置；子对话不继承父锁。"), box));
    const result = await api(route);
    const implicit = result.task !== result.level;
    if (implicit) {
      const fallback = new Option(tr("Unlocked (tasks: fully locked)", "不锁定（独立任务全部锁定）"), "");
      fallback.hidden = fallback.disabled = true;
      box.add(fallback);
    }
    for (const level of levels) box.add(new Option(label(level), level));
    let saved = box.value = implicit ? "" : result.level;
    box.disabled = false;
    box.addEventListener("change", guard(async event => {
      if (!event.isTrusted) return;
      box.disabled = true;
      try {
        await api(route, { level: box.value });
        saved = box.value;
        if (!box.options[0].value) box.remove(0);
      } catch (err) { box.value = saved; throw err; }
      finally { box.disabled = false; }
    }));
  }
  addEventListener("freehand-state", () => {
    if (last !== key() || (busy && !view.state?.busy)) refresh();
    last = key(); busy = !!view.state?.busy;
  });
  addEventListener("focus", refresh);
  addEventListener("freehand-checkout-refreshed", event => {
    review = { place: key(), checkout: event.detail };
    refresh();
  });
  channel?.addEventListener("message", e => { if (e.data === view.session) refresh(); });
  const observer = new MutationObserver(render);
  observer.observe(document.documentElement, { attributeFilter: ["lang"] });
  window.freehandCheckoutLock = { refresh, render, reason, restrict, blocked, settings, decorate };
  refresh();
})();
