// The level is an instruction for this conversation’s AI, never a restriction on user controls.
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
  let state, seq = 0, saving = false, last = "";
  const current = () => state?.session === view.session ? state : null;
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
    toggle.hidden = !s || chip.hidden;
    if (!s) return;
    const { level } = s;
    const name = tr(`AI in this conversation: ${label(level)} · Click: ${step(level)}`,
      `本对话 AI：${label(level)} · 点击${step(level)}`);
    toggle.replaceChildren(icon(level));
    toggle.dataset.level = level;
    toggle.disabled = saving;
    toggle.setAttribute("aria-label", name);
    toggle.title = name + "\n" + tr("Only instructs the AI. You can still switch manually.",
      "仅提示 AI 遵守锁定范围，你仍可手动切换。");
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
    state = { ...s, level: next(s.level) };
    render();
    try {
      state = await api(route, { session: s.session, action: "set", level: state.level, version: s.version });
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
  }
  function decorate(row, path, occupancy) {
    row.dataset.pinPath = path;
    row.occupancy = occupancy?.[path] || { users: [] };
    row.querySelector(".what").append(el("div", "checkout-users"));
    updateRow(row);
  }
  async function settings(body) {
    const box = el("select");
    box.id = "checkout-auto";
    const name = tr("Default lock for new conversations", "新对话默认锁定级别");
    box.setAttribute("aria-label", name);
    box.disabled = true;
    body.append(card(name, tr("Instruct the AI not to switch, even if asked in chat. You can still switch manually. "
      + "Child conversations do not inherit locks.",
      "仅提示本对话 AI 不得切换，即使你在聊天中要求也不行。你仍可手动切换，子对话不继承。"), box));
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
