// One read for the composer, its menus and the visible tab. Never use a refresh to run a version operation.
(() => {
  const cwd = () => view.session ? view.state?.cwd : view.cwd;
  const key = () => JSON.stringify([view.session, cwd(), view.state?.project, view.session ? sessionLoad : null]);
  const visible = () => freehandWorkbench.checkout();
  const sameRepo = (a, b) => a.repository === b.repository && a.root === b.root && a.vcs === b.vcs;
  let serial = 0, flight, timer, deadline, urgent, pressed, deferred;

  // Don't remove the target between pointerdown and click. A lost release must not strand a dirty view.
  addEventListener("pointerdown", (e) => {
    pressed = !!e.target.closest?.('.pop, .workbench[data-section="git"]');
  }, true);
  function release() {
    pressed = false;
    if (deferred) setTimeout(() => { if (!pressed) deferred?.(); }, 0);
  }
  for (const name of ["pointerup", "pointercancel"]) addEventListener(name, release, true);
  addEventListener("blur", release);
  addEventListener("pointermove", e => { if (pressed && !e.buttons) release(); });

  function schedule(debounce = false) {
    if (urgent) return;
    clearTimeout(timer);
    if (!debounce) {
      urgent = true;
      timer = setTimeout(() => refresh({ force: true }), 40);
      return;
    }
    const now = performance.now();
    deadline ||= now + 2600;
    timer = setTimeout(() => {
      // Continuous Bash activity must not keep superseding a slow status read.
      if (flight?.target === key()) flight.dirty = true;
      else refresh({ force: true });
    }, Math.min(650, deadline - now));
  }

  function refresh({ pr = true, force = false, retry = true } = {}) {
    const target = key(), panel = visible(), tab = panel?.tab || "";
    const menu = Boolean(document.querySelector(".branches-menu"));
    if (!force && flight?.target === target && flight.panel === panel && flight.tab === tab
        && flight.menu === menu) return flight.pending;
    clearTimeout(timer);
    deadline = urgent = 0;
    const id = ++serial;
    deferred = null;
    if (!cwd()) return Promise.resolve();
    const current = () => serial === id && target === key();
    const showing = () => panel && visible() === panel && panel.tab === tab;
    const params = { checkout: "1", cwd: cwd(), tab, picker: menu ? "1" : "0", pr: pr ? "1" : "0" };
    const valid = s => current() && s.cwd === cwd() && (!s.repo || (s.root && s.repository));
    const pending = freehandPanels.read(params).then(async (s) => {
      if (!valid(s)) return;
      const old = freehandPanels.summary();
      if (old?.cwd === s.cwd && !sameRepo(old, s)) {
        // A directory can be replaced in place. Confirm once within this request's lifetime.
        const checked = await freehandPanels.read(params);
        if (!valid(checked) || (!sameRepo(checked, old) && !sameRepo(checked, s))) return;
        s = checked;
      }
      const apply = () => {
        deferred = null;
        if (!current()) return;
        freehandPanels.accept(s);
        if (showing()) panel.apply(s);
        if (s.error) return;
        dispatchEvent(new Event("freehand-checkout-refreshed"));
      };
      if (pressed) deferred = apply;
      else apply();
    }).catch((err) => {
      if (!current()) return;
      if (showing()) panel.error(err);
      // One bounded retry for a checkout in transition; keep a usable last view on transient failures.
      if (retry) setTimeout(() => { if (current()) refresh({ pr, retry: false }); }, 800);
    }).finally(() => {
      if (flight?.id !== id) return;
      if (flight.dirty && current()) schedule();
      flight = null;
    });
    flight = { id, target, panel, tab, menu, pending };
    return pending;
  }

  function invalidate(debounce = false) {
    schedule(debounce);
    if (view.drawer === "changes" && !view.drawerCommit) refreshChangedSoon();
  }
  function live(ev) {
    if (ev.type === "checkout") invalidate(ev.debounce);
    if (ev.type === "tool_end" && ev.name === "bash") schedule(true);
    if (["turn_end", "idle", "worktree", "shell", "external"].includes(ev.type)) schedule();
  }
  addEventListener("freehand-checkout-invalidated", () => invalidate());
  addEventListener("focus", () => invalidate());
  window.freehandCheckoutRefresh = { refresh, schedule, live };
})();
