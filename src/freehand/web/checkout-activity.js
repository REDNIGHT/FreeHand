// Only the visible checkout panel needs these dates. Sorting must not change Git's primary checkout at index zero.
window.freehandCheckoutActivity = (() => {
  const { tr } = window.freehandI18n;
  const units = [[31536000, "year"], [2592000, "month"], [86400, "day"], [3600, "hour"], [60, "minute"]];
  const formats = new Map();
  function formatters() {
    const lang = document.documentElement.lang;
    if (!formats.has(lang)) formats.set(lang, {
      relative: new Intl.RelativeTimeFormat(lang, { style: "short" }),
      full: new Intl.DateTimeFormat(lang, { dateStyle: "medium", timeStyle: "medium" }),
    });
    return formats.get(lang);
  }
  function valid(stamp) {
    return Number.isFinite(stamp) && Math.abs(stamp) <= 8640000000000;
  }
  function time(stamp, title) {
    const date = new Date(stamp * 1000);
    const node = el("time", "checkout-time");
    node.dateTime = date.toISOString();
    node.dataset.stamp = stamp;
    node.title = title;
    show(node);
    return node;
  }
  function show(node) {
    const delta = Number(node.dataset.stamp) - Date.now() / 1000;
    const unit = units.find(([seconds]) => Math.abs(delta) >= seconds);
    const text = unit ? formatters().relative.format(Math.trunc(delta / unit[0]), unit[1]) : tr("Just now");
    if (node.textContent !== text) node.textContent = text;
  }
  function entry(cls) {
    const line = el("div", `vcs-entry ${cls}`);
    line.onpointerdown = e => {
      if (e.pointerType === "touch" && !e.target.closest("button")) {
        line.querySelector("button:enabled")?.focus({ preventScroll: true });
      }
    };
    return line;
  }
  function copyButton(value, title = tr("Copy"), cls = "ref-copy") {
    const button = el("button", `icon ${cls}`);
    button.type = "button";
    button.title = title;
    button.setAttribute("aria-label", title);
    button.append(icon("copy"));
    button.disabled = !value;
    // A mouse click should not pin the hover tools or take focus from the search field.
    button.onmousedown = event => event.preventDefault();
    button.onclick = () => copy(value, "copied", button);
    return button;
  }
  function ref(name, stamp, bookmark = false, current = false) {
    const label = el("code", "file-name raw", name);
    label.title = name;
    const line = entry("checkout-ref"), title = el("div", "vcs-title");
    if (current) {
      const selected = el("span", "ref-current");
      selected.title = tr("Current");
      selected.append(icon("check"));
      line.setAttribute("aria-current", "true");
      line.append(selected);
    }
    title.append(icon(bookmark ? "bookmark" : "gitbranch"), label);
    line.append(title);
    if (valid(stamp)) {
      const source = bookmark ? tr("Bookmark target commit") : tr("Branch tip commit");
      const date = time(stamp, `${source}: ${formatters().full.format(stamp * 1000)}`);
      date.classList.add("vcs-caption");
      line.append(date);
    }
    const tools = el("div", "vcs-tools");
    tools.append(copyButton(name));
    line.append(tools);
    return line;
  }
  function treeTime(card, date) {
    if (!date) return;
    const name = card.querySelector(".what b");
    const line = el("div", "checkout-title");
    name.replaceWith(line);
    line.append(name, date);
  }
  function sorted(rows, data) {
    const items = rows.map(tree => {
      const path = tree.path ?? tree.worktree;
      const stamp = tree.committed;
      const date = valid(stamp) ? time(stamp,
        `${tr("Checked-out commit")}: ${formatters().full.format(stamp * 1000)}`) : null;
      const current = path === (data.projectView ? data.main : data.root);
      return { tree, date, stamp: date ? stamp : -Infinity, current };
    });
    return items.sort((a, b) => b.current - a.current || (a.stamp === b.stamp ? 0 : b.stamp - a.stamp));
  }
  function conversations(row, path, occupancy, count = false) {
    const users = occupancy?.[path]?.users;
    if (!users?.length) return;
    const info = el("div", "checkout-users"), tags = el("div", "checkout-tags");
    const label = count ? tr("In use ($1):", users.length) : tr("In use:");
    info.append(el("div", "checkout-label", label), tags);
    for (const user of users) {
      const jump = el("a", "raw", user.title);
      jump.href = `#${encodeURIComponent(user.id)}`;
      jump.title = `${user.title}\n${user.id}`;
      jump.addEventListener("click", guard(event => {
        event.preventDefault();
        return openSession(user.id);
      }));
      tags.append(jump);
    }
    row.querySelector(".what").append(info);
  }
  const refresh = body => body.querySelectorAll(".checkout-time").forEach(show);
  return { entry, ref, copyButton, treeTime, sorted, conversations, refresh };
})();
