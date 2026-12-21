// The branch lock is an instruction for this conversation’s AI, never a restriction on user controls.
(() => {
  const tr = (en, zh) => document.documentElement.lang === "zh-CN" ? zh : en;
  const route = "/api/checkout-lock";
  const chip = document.querySelector("#checkout-bar .branch");
  const tree = document.querySelector("#checkout-bar .worktree");
  const label = () => tr("Branch locked", "分支已锁定");
  const toggle = el("button", "icon");
  toggle.id = "checkout-lock";
  toggle.type = "button";
  toggle.hidden = true;
  tree.before(toggle);
  let state, seq = 0, saving = false, last = "";
  const current = () => state?.session === view.session ? state : null;
  const icon = (locked) => {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(svg.namespaceURI, "path");
    path.setAttribute("d", locked ? "M4 11h16v10H4ZM7 11V7a5 5 0 0 1 10 0v4M12 15v2"
      : "M3 11h12v10H3ZM10 11V7a5 5 0 0 1 10 0v1M9 15v2");
    svg.append(path);
    return svg;
  };
  function render() {
    const s = current();
    toggle.hidden = !s || chip.hidden;
    const locked = !!s?.locked;
    const wrap = chip.querySelector(".checkout-icon");
    if (wrap) {
      wrap.querySelector(".checkout-badge")?.remove();
      if (locked) {
        const badge = icon(true);
        badge.classList.add("checkout-badge");
        wrap.append(badge);
      }
      chip.title = chip.dataset.title + (locked ? `\n${label()}` : "");
      chip.setAttribute("aria-label", chip.title);
    }
    if (!s) return;
    const name = locked ? tr("Unlock branch for AI", "解除 AI 分支锁定") : tr("Lock branch for AI", "锁定 AI 分支");
    toggle.replaceChildren(icon(locked));
    toggle.disabled = saving;
    toggle.setAttribute("aria-pressed", String(locked));
    toggle.setAttribute("aria-label", name);
    toggle.title = name + "\n" + tr("Only instructs the AI. You can still switch branches manually.",
      "仅提示 AI 不得切换分支，你仍可手动切换。");
    for (const row of document.querySelectorAll("[data-pin-path]")) updateRow(row);
  }
  async function refresh() {
    if (saving) return;
    const request = ++seq, sid = view.session;
    if (!current()) { state = null; render(); }
    if (!sid || !view.state) return;
    try {
      const result = await api(`${route}?session=${encodeURIComponent(sid)}`);
      if (request !== seq || sid !== view.session) return;
      state = result;
      render();
    } catch (err) {
      if (request !== seq || sid !== view.session) return;
      toggle.disabled = true;
      toggle.title = err.message;
    }
  }
  const channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("freehand-checkout-lock") : null;
  toggle.addEventListener("click", guard(async event => {
    const s = current();
    if (!event.isTrusted || saving || !s) return;
    ++seq;
    saving = true;
    state = { ...s, locked: !s.locked };
    render();
    try {
      state = await api(route, { session: s.session, locked: state.locked, version: s.version });
      channel?.postMessage(s.session);
    } catch (err) {
      state = s;
      saving = false;
      if (s.session === view.session) await refresh();
      throw err;
    } finally {
      saving = false;
      render();
      if (s.session !== view.session) refresh();
    }
  }));
  function updateRow(row) {
    const s = current();
    const info = row.querySelector(".checkout-users");
    const tags = el("div", "checkout-tags");
    info.replaceChildren();
    if (row.occupancy.users.length) info.append(el("div", "checkout-label", tr("In use:", "占用：")), tags);
    for (const u of row.occupancy.users) {
      const locked = u.id === s?.session ? s.locked : u.locked;
      const name = locked ? `${label()} · ${u.title}` : u.title;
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
  }
  function decorate(row, path, occupancy) {
    row.dataset.pinPath = path;
    row.occupancy = occupancy?.[path] || { users: [] };
    row.querySelector(".what").append(el("div", "checkout-users"));
    updateRow(row);
  }
  async function settings(body) {
    const box = el("button", "switch");
    box.type = "button";
    box.id = "checkout-auto";
    const name = tr("Lock the branch for AI in new conversations", "新对话默认锁定 AI 分支");
    box.setAttribute("role", "switch");
    box.setAttribute("aria-label", name);
    box.disabled = true;
    const item = card(name, tr("Only the AI is asked not to switch branches. You can still switch manually.",
      "仅提示 AI 不得切换分支，你仍可手动切换。"), box);
    body.append(item);
    const result = await api(route);
    const hint = el("span", "", tr(" Tasks start locked until you set a preference.", " 未设置时，独立任务默认锁定。"));
    if (result.task !== result.locked) item.querySelector(".what").append(hint);
    box.setAttribute("aria-checked", String(result.locked));
    box.disabled = false;
    box.addEventListener("click", guard(async event => {
      if (!event.isTrusted) return;
      box.disabled = true;
      try {
        const { locked } = await api(route, { locked: box.getAttribute("aria-checked") !== "true" });
        box.setAttribute("aria-checked", String(locked));
        hint.remove();
      } finally { box.disabled = false; }
    }));
  }
  addEventListener("freehand-state", () => {
    if (last !== view.session || (view.session && !current())) refresh();
    last = view.session;
  });
  addEventListener("focus", refresh);
  addEventListener("freehand-checkout-refreshed", refresh);
  channel?.addEventListener("message", e => { if (e.data === view.session) refresh(); });
  const observer = new MutationObserver(render);
  observer.observe(document.documentElement, { attributeFilter: ["lang"] });
  window.freehandCheckoutLock = { refresh, render, settings, decorate };
  refresh();
})();
