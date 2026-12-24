// Only the visible checkout panel needs these dates. Sorting must not change Git's primary checkout at index zero.
window.freehandCheckoutActivity = (() => {
  const zh = () => document.documentElement.lang === "zh-CN";
  const tr = (en, cn) => zh() ? cn : en;
  const units = [[31536000, "year"], [2592000, "month"], [86400, "day"], [3600, "hour"], [60, "minute"]];
  const formats = new Map();
  function formatters() {
    const lang = zh() ? "zh-CN" : "en";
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
    const text = unit ? formatters().relative.format(Math.trunc(delta / unit[0]), unit[1]) : tr("Just now", "刚刚");
    if (node.textContent !== text) node.textContent = text;
  }
  function ref(label, stamp, bookmark = false) {
    if (!valid(stamp)) return label;
    const wrap = el("div", "checkout-ref");
    const source = bookmark ? tr("Bookmark target commit", "书签指向的提交") : tr("Branch tip commit", "分支最新提交");
    wrap.append(label, time(stamp, `${source}: ${formatters().full.format(stamp * 1000)}`));
    return wrap;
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
        `${tr("Checked-out commit", "当前版本提交")}: ${formatters().full.format(stamp * 1000)}`) : null;
      const current = path === (data.projectView ? data.main : data.root);
      return { tree, date, stamp: date ? stamp : -Infinity, current };
    });
    return items.sort((a, b) => b.current - a.current || (a.stamp === b.stamp ? 0 : b.stamp - a.stamp));
  }
  function conversations(row, path, occupancy, count = false) {
    const users = occupancy?.[path]?.users;
    if (!users?.length) return;
    const info = el("div", "checkout-users"), tags = el("div", "checkout-tags");
    const label = count ? tr(`In use (${users.length}):`, `占用（${users.length}）：`) : tr("In use:", "占用：");
    info.append(el("div", "checkout-label", label), tags);
    for (const user of users) {
      const jump = el("a", "", user.title);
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
  return { ref, treeTime, sorted, conversations, refresh };
})();
