// One read for the composer, its menus and the visible tab. Never use a refresh to run a version operation.
(() => {
  const cwd = () => view.session ? view.state?.cwd : view.cwd;
  const key = () => JSON.stringify([view.session, cwd(), view.state?.project, view.session ? sessionLoad : null]);
  const visible = () => view.drawer === "workbench" && !$("drawer").hidden
    ? $("drawer-body").querySelector('.workbench[data-section="git"]')?.checkout : null;
  const picker = () => Boolean(document.querySelector(".branches-menu"));
  let serial = 0, flight, timer, deadline, urgent, pressed, deferred, retry, candidate;
  const identity = (s) => JSON.stringify([s.repository, s.root, s.cwd, s.vcs]);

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

  function cancel() {
    clearTimeout(timer);
    deadline = urgent = 0;
  }
  function schedule(delay = 40) {
    const now = performance.now();
    if (!delay && flight?.target === key() && flight.panel === visible() && flight.tab === (visible()?.tab || "")) {
      return;
    }
    if (!deadline) deadline = now + 2600;
    if (delay < 600) urgent = Math.min(urgent || Infinity, now + delay);
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (!urgent && flight?.target === key()) {
        // Don't keep superseding a slow status read during a continuous stream of commands.
        const due = deadline;
        flight.pending.then(() => { if (deadline === due && !urgent) schedule(0); });
      } else refresh({ force: true });
    }, Math.min(urgent || Infinity, deadline, now + delay) - now);
  }
  function refresh({ pr = true, force = false } = {}) {
    const target = key(), panel = visible(), tab = panel?.tab || "", menu = picker();
    if (!force && flight && flight.target === target && flight.panel === panel && flight.tab === tab
        && flight.menu === menu) return flight.pending;
    cancel();
    const id = ++serial;
    deferred = null;
    if (!cwd()) return Promise.resolve();
    const current = () => serial === id && target === key();
    const showing = () => panel && visible() === panel && panel.tab === tab;
    const params = { checkout: "1", cwd: cwd(), tab, picker: menu ? "1" : "0", pr: pr ? "1" : "0" };
    const pending = freehandPanels.read(params).then((s) => {
      if (!current() || s.cwd !== cwd() || (s.repo && (!s.root || !s.repository))) return;
      const old = freehandPanels.summary();
      if (old && old.cwd === s.cwd && identity(old) !== identity(s)) {
        // A repo can be replaced in place. Confirm the new identity before rebinding the controls.
        if (candidate?.target !== target) {
          candidate = { target, identity: identity(s) };
          schedule();
          return;
        }
        if (candidate.identity !== identity(s)) { candidate = null; return; }
      }
      candidate = null;
      const apply = () => {
        deferred = null;
        if (!current()) return;
        freehandPanels.accept(s);
        if (showing()) panel.apply(s);
        if (s.error) return;
        retry = null;
        dispatchEvent(new Event("freehand-checkout-refreshed"));
      };
      if (pressed) deferred = apply;
      else apply();
    }).catch((err) => {
      if (!current()) return;
      if (showing()) panel.error(err);
      // One bounded retry for a checkout in transition; keep a usable last view on transient failures.
      if (retry !== target) { retry = target; schedule(800); }
    }).finally(() => { if (flight?.id === id) flight = null; });
    flight = { id, target, panel, tab, menu, pending };
    return pending;
  }

  function keepPosition(body) {
    const boxes = [$("drawer-body"), ...body.querySelectorAll(".git-files, .git-patch")];
    const positions = boxes.map(box => [box, box.scrollTop, box.scrollLeft]);
    const active = document.activeElement, row = active.closest(".card, .wb-row");
    const name = item => item?.dataset.path || item?.querySelector(".what span, .file-name")?.textContent;
    const commit = active.matches(".commit-row") && active.textContent.split(/\s/)[0];
    const label = name(row), position = row && [...row.children].indexOf(active);
    return () => {
      if (!active.isConnected) {
        const kept = label && [...body.querySelectorAll(".card, .wb-row")].find(r => name(r) === label);
        const entry = commit && [...body.querySelectorAll(".commit-row")]
          .find(r => r.textContent.split(/\s/)[0] === commit);
        (entry || kept?.children[position] || body.querySelector(".wb-tabs .on"))?.focus({ preventScroll: true });
      }
      for (const [box, top, left] of positions) { box.scrollTop = top; box.scrollLeft = left; }
    };
  }

  // Keep the tab strip and editor alive. Renderers decide which rows actually need updating.
  function mount(body, initial, build) {
    let draw, place, previous;
    const panel = {
      tab: initial,
      select(name) {
        panel.tab = name;
        return refresh({ force: true });
      },
      apply(s, force = false) {
        if (s.error || !s.repo) {
          if (!s.repo) draw = place = previous = null;
          panel.error(new Error(s.error || "Not a repository."));
          return;
        }
        if (identity(s) !== place) {
          draw = build(s, panel);
          place = identity(s);
          previous = null;
        }
        const tab = panel.tab;
        const fields = {
          Changes: [s.files, s.merging, s.new_branch, s.branch],
          Branches: [s.branch, s.branches, s.refs, s.node, s.new_branch, s.merging, s.bookmark],
          Worktrees: [s.worktrees, s.can_create, s.node],
          History: [s.log, s.history, s.stashes],
          Remotes: [s.remotes, s.paths],
        }[tab];
        const signature = JSON.stringify(fields);
        const same = previous?.tab === tab;
        const changed = force || !same || signature !== previous.signature;
        const restore = same && changed && keepPosition(body);
        draw(s, tab, same, changed);
        previous = { tab, signature };
        if (restore) restore();
      },
      error(error) {
        if (!draw) body.replaceChildren(el("p", "wb-error", error.message));
        else if (previous && previous.tab !== panel.tab) {
          panel.tab = previous.tab;
          toast(error.message);
        }
      },
    };
    body.checkout = panel;
    return refresh();
  }

  function invalidate(delay = 40) {
    schedule(delay);
    if (view.drawer === "changes" && !view.drawerCommit) refreshChangedSoon();
  }
  function live(ev) {
    if (ev.type === "checkout") invalidate(ev.debounce ? 650 : 40);
    if (ev.type === "tool_end" && ev.name === "bash") schedule(650);
    if (["turn_end", "idle", "worktree", "shell", "external"].includes(ev.type)) schedule();
  }
  addEventListener("freehand-checkout-invalidated", () => invalidate());
  addEventListener("focus", () => invalidate(100));
  window.freehandCheckoutRefresh = { refresh, schedule, live, mount };
})();
