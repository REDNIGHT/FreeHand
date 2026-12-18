// User actions carry the exact version they displayed. Neither refresh nor the Agent can change a pin.
(() => {
  const tr = (en, zh) => document.documentElement.lang === "zh-CN" ? zh : en;
  const route = "/api/checkout-lock";
  const chip = document.querySelector("#composer .chip.branch");
  const toggle = el("button", "icon");
  toggle.id = "checkout-lock";
  toggle.type = "button";
  toggle.hidden = true;
  chip.after(toggle);
  const warning = el("div");
  warning.id = "checkout-drift";
  warning.setAttribute("role", "status");
  warning.hidden = true;
  $("composer").prepend(warning);
  let state, seq = 0, saving = false, last = "", busy = false;
  const key = () => `${view.session}:${view.state?.cwd}`;
  const current = () => state?.session === view.session && state?.cwd === view.state?.cwd ? state : null;
  const location = (s) => !s ? tr("Unavailable", "不可用") : [s.root,
    s.branch || (s.detached ? `HEAD ${s.detached.slice(0, 12)}` : tr("Unavailable", "不可用")),
    s.vcs === "hg" && (s.bookmark || tr("No active bookmark", "无活动书签"))].filter(Boolean).join(" · ");
  const icon = (on) => {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(svg.namespaceURI, "path");
    path.setAttribute("d", "M6 10h12a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2Z"
      + "M12 15v2M7 10V7a5 5 0 0 1 10 0" + (on ? "v3" : ""));
    svg.append(path);
    return svg;
  };
  function action(label, run) {
    const b = el("button", "quiet", label);
    b.type = "button";
    b.addEventListener("click", guard(run));
    return b;
  }
  function render() {
    const s = current();
    const on = !!s?.target;
    warning.hidden = !s?.drift && !s?.conflict;
    // The branch loads separately and would move the lock under the pointer. Missing trees still need recovery.
    toggle.hidden = warning.hidden && (chip.hidden || !s?.actual);
    if (!s) return;
    const label = on ? tr("Unlock worktree and branch", "解锁工作树和分支")
      : tr("Lock worktree and branch", "锁定工作树和分支");
    const here = tr("Current: ", "当前：") + location(s.actual);
    const target = on || s.conflict ? tr("Locked: ", "锁定目标：") + location(s.target || s.conflict) : "";
    const reason = s.pending ? tr("Restored lock needs review", "恢复后请复核原锁")
      : tr("Checkout changed or replaced", "工作位置已偏离或被替换");
    toggle.replaceChildren(icon(on));
    toggle.disabled = saving;
    toggle.setAttribute("aria-label", label);
    toggle.setAttribute("aria-pressed", String(on));
    toggle.title = [label, s.drift && reason, target, here, ...s.holders.map(u => u.title)].filter(Boolean).join("\n");
    if (s.drift || s.conflict) {
      warning.replaceChildren(el("strong", "", reason), el("div", "", here), el("div", "", target));
      if (!s.bound) warning.append(el("div", "", tr("Saved folder: ", "保存目录：") + s.saved));
      warning.append(action(tr("Recheck", "重新检查"), () => { freehandPanels.scheduleRefresh(0); return refresh(); }));
      if (on) warning.append(action(tr("Unlock", "解锁"), e => change(e, "unlock", s)));
      else for (const u of s.holders) warning.append(action(u.title, () => openSession(u.id)));
      if (on && s.bound && s.actual?.branch) warning.append(action(tr("Lock current location", "锁定当前位置"),
        e => change(e, "relock", s)));
    }
    for (const row of document.querySelectorAll("[data-pin-path]")) updateRow(row);
  }
  async function refresh() {
    const request = ++seq, place = key();
    if (!current()) { state = null; render(); }
    if (!view.session || !view.state || saving) return;
    try {
      const result = await api(`${route}?session=${encodeURIComponent(view.session)}`);
      if (request !== seq || place !== key()) return;
      state = result;
      render();
    } catch (err) {
      if (request !== seq || place !== key()) return;
      toggle.disabled = true;
      toggle.title = err.message;
    }
  }
  const channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("freehand-checkout-lock") : null;
  async function change(event, name, s) {
    if (!event.isTrusted || saving || !s || s !== current()) return;
    ++seq;
    toggle.disabled = saving = true;
    try {
      state = await api(route, { session: s.session, action: name, version: s.version });
      channel?.postMessage(null);
      dispatchEvent(new Event("freehand-checkout-invalidated"));
      freehandPanels.scheduleRefresh(0);
    } finally {
      saving = false;
      render();
      await refresh();
    }
  }
  toggle.addEventListener("click", guard(e => change(e, current()?.target ? "unlock" : "lock", current())));
  function blocked(name, extra = {}) {
    const s = current();
    if (!s) return false;
    const switching = ["switch", "branch", "branch-create", "bookmark-create", "bookmark-activate",
      "bookmark-deactivate"].includes(name) || (name === "bookmark-rename" && extra.old === s.actual?.bookmark);
    const refuse = name === "move" ? s.target : s.drift || s.conflict || (switching && s.holders.length);
    if (refuse) toast(tr("Checkout locked. Review the lock next to the branch.", "工作位置已锁定，请查看分支旁的锁。"));
    return !!refuse;
  }
  function updateRow(row) {
    const s = current(), path = row.dataset.pinPath;
    const { users, holders } = row.occupancy;
    const locks = s?.actual?.root === path ? s.holders : (s?.related ? s.related[path] || [] : holders);
    const info = row.querySelector(".checkout-users");
    info.replaceChildren();
    const other = users.filter(u => !locks.some(l => l.id === u.id));
    for (const u of [...locks, ...other]) {
      const locked = locks.includes(u);
      const name = `${locked ? tr("Locked", "锁定") : tr("In use", "占用")} · ${u.title}`;
      const jump = el("a", "", name);
      jump.href = `#${encodeURIComponent(u.id)}`;
      jump.addEventListener("click", guard(event => {
        event.preventDefault();
        return openSession(u.id);
      }));
      jump.title = `${name}\n${u.id}`;
      jump.classList.toggle("held", locked);
      info.append(jump);
    }
    if (row.move) row.move.disabled = row.fixed || !!s?.target;
    row.protected = !!locks.length;
  }
  function decorate(row, path, occupancy, move) {
    row.dataset.pinPath = path;
    row.occupancy = occupancy?.[path] || { users: [], holders: [] };
    row.move = move;
    row.fixed = move?.disabled;
    row.querySelector(".what").append(el("div", "checkout-users"));
    updateRow(row);
  }
  async function settings(body) {
    const box = el("input");
    box.type = "checkbox";
    box.id = "checkout-auto";
    const label = tr("Lock new conversations to their worktree and branch", "新对话自动锁定工作树和分支");
    box.setAttribute("aria-label", label);
    box.disabled = true;
    body.append(card(label, tr("External terminals and scripts are not isolated. Child sessions start unlocked.",
      "不限制外部终端或间接脚本，子对话默认不锁定。"), box));
    const result = await api(route);
    box.checked = result.auto;
    box.disabled = false;
    box.addEventListener("change", guard(async event => {
      if (!event.isTrusted) return;
      box.disabled = true;
      try { await api(route, { auto: box.checked }); }
      catch (err) { box.checked = !box.checked; throw err; }
      finally { box.disabled = false; }
    }));
  }
  addEventListener("freehand-state", () => {
    if (last !== key() || (busy && !view.state?.busy)) refresh();
    last = key(); busy = !!view.state?.busy;
  });
  addEventListener("focus", refresh);
  addEventListener("freehand-checkout-refreshed", refresh);
  channel?.addEventListener("message", refresh);
  const observer = new MutationObserver(render);
  observer.observe(document.documentElement, { attributeFilter: ["lang"] });
  observer.observe(chip, { attributeFilter: ["hidden"] });
  window.freehandCheckoutLock = { refresh, blocked, settings, decorate };
  refresh();
})();
