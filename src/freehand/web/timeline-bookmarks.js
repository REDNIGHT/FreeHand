/* A manual bookmark belongs to a turn, not to the automatic position saved when leaving the session. */
function timelineBookmarks(log, { hide, summaries, glide, interrupt, currentTurn, turn }) {
  const column = el("div", "timeline-bookmarks");
  let key, saved;
  const label = (en, zh) => document.documentElement.lang === "zh-CN" ? zh : en;

  function reset() {
    column.replaceChildren();
    key = view.session && `freehand.turnBookmarks.${view.session}`;
    saved = key ? recall(key, {}) : {};
  }
  function refresh(button) {
    const start = +button.dataset.start, end = +button.dataset.end;
    const marked = Object.keys(saved).filter(n => n >= start && n <= end);
    const group = button.classList.contains("group");
    const action = group ? label("Show turns", "查看分组") : marked.length
      ? label("Jump to bookmark · Right-click to delete", "跳转到书签 · 右键删除")
      : label("Add bookmark", "添加书签");
    const excerpt = marked.map(n => saved[n].excerpt).filter(Boolean).join("\n");
    button.classList.toggle("saved", !!marked.length);
    button.title = excerpt ? `${action}\n${excerpt}` : action;
    button.setAttribute("aria-label", `${action} · ${start + 1}`);
  }
  function change(n, value) {
    if (value) saved[n] = value; else delete saved[n];
    keep(key, saved);
    for (const button of document.querySelectorAll(".timeline-bookmark")) {
      if (+button.dataset.start <= n && n <= +button.dataset.end) refresh(button);
    }
  }
  function button(n, end = n, group) {
    const b = el("button", "timeline-bookmark" + (group ? " group" : ""));
    b.type = "button";
    b.dataset.start = n;
    b.dataset.end = end;
    b.append(icon("bookmark"));
    refresh(b);
    if (group) {
      b.onclick = group;
      return b;
    }
    b.oncontextmenu = event => {
      if (!saved[n]) return;
      event.preventDefault();
      change(n, null);
    };
    b.onclick = async () => {
      if (!key || !log.timelinePage) return;
      if (saved[n]) {
        hide();
        interrupt();
        window.readingBookmark.go(saved[n], glide);
        return;
      }
      const current = currentTurn() === n;
      const position = current && window.readingBookmark.capture(log.timelinePage, true);
      if (position?.turn === n) return change(n, position);
      // An unloaded dot still needs its question timestamp so a rewind cannot redirect a bookmark.
      let item = turn(n);
      if (!item) {
        const result = await summaries(n, 1);
        const summary = result?.turns[0];
        if (!b.isConnected || saved[n] || !summary) return;
        item = { at: summary.at * 1000, text: summary.text };
      }
      const top = current && item.node ? item.node.getBoundingClientRect().top - log.getBoundingClientRect().top : 16;
      change(n, { turn: n, at: Math.round(item.at || 0), block: 0, offset: -1, top, excerpt: item.text });
    };
    return b;
  }
  function add(dot, start, end, group) {
    const book = button(start, end, group);
    dot.addEventListener("mouseenter", () => book.classList.add("near"));
    dot.addEventListener("mouseleave", () => book.classList.remove("near"));
    if (!group) book.onmouseenter = hide;
    column.append(book);
  }
  return { column, reset, add, button };
}
