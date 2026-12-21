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
      const usage = data.occupancy?.[path];
      const sources = [
        [tr("Checked-out commit", "当前版本提交"), tree.committed],
        [tr("Uncommitted file", "未提交文件修改"), tree.modified],
        [tr("Conversation", "对话活动"), usage?.conversation],
      ].filter(([, stamp]) => valid(stamp)).sort((a, b) => b[1] - a[1]);
      const stamp = sources[0]?.[1] ?? -Infinity;
      const title = [tr("Last activity", "最近活动"), ...sources.map(([name, value]) =>
        `${name}: ${formatters().full.format(value * 1000)}`)].join("\n");
      const date = valid(stamp) ? time(stamp, title) : null;
      return { tree, date, stamp, current: path === data.root, used: Boolean(usage?.users.length) };
    });
    return items.sort((a, b) => b.current - a.current || b.stamp - a.stamp || b.used - a.used);
  }
  function conversations(row, path, occupancy) {
    const users = occupancy?.[path]?.users;
    if (!users?.length) return;
    const info = el("div", "checkout-users"), tags = el("div", "checkout-tags");
    info.append(el("div", "checkout-label", tr("In use:", "占用：")), tags);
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
