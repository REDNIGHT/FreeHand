/* A manual bookmark belongs to a turn, not to the automatic position saved when leaving the session. */
function removeRewoundBookmarks(id, first) {
  const key = `freehand.turnBookmarks.${id}`, saved = recall(key, {});
  const removed = Object.keys(saved).filter(n => +n >= first);
  if (!removed.length) return;
  for (const n of removed) delete saved[n];
  keep(key, saved);
}

function timelineBookmarks(log, { hide, summaries, glide, interrupt, currentTurn, turn }) {
  const column = el("div", "timeline-bookmarks");
  let key, saved;
  const label = key => freehandI18n.tr(key);

  function reset() {
    column.replaceChildren();
    key = view.session && `freehand.turnBookmarks.${view.session}`;
    saved = key ? recall(key, {}) : {};
  }
  window.addEventListener("storage", event => {
    if (!key || event.key !== key) return;
    saved = recall(key, {});
    document.querySelectorAll(".timeline-bookmark").forEach(refresh);
  });
  function bookmarkAt(n) {
    const item = turn(n);
    if (item && !item.live && Math.round(item.at) !== saved[n]?.at) return;
    return saved[n];
  }
  function refresh(button) {
    const start = +button.dataset.start, end = +button.dataset.end;
    const marked = Object.keys(saved).filter(n => n >= start && n <= end && bookmarkAt(n));
    const group = button.classList.contains("group");
    const action = group ? label("Show turns") : marked.length
      ? label("Jump to bookmark · Right-click to delete")
      : label("Add bookmark");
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
      if (!bookmarkAt(n)) return;
      event.preventDefault();
      change(n, null);
    };
    b.onclick = async () => {
      if (!key || !log.timelinePage) return;
      const bookmark = bookmarkAt(n), current = currentTurn() === n;
      const position = !bookmark && current && window.readingBookmark.capture(log.timelinePage, true);
      let item = turn(n);
      // Live echoes predate the journal entry. Only the journal time identifies a turn after reopening.
      if (item?.live || (!item && !bookmark)) {
        const result = await summaries(n, 1);
        const summary = result?.turns[0];
        if (!b.isConnected || bookmarkAt(n) !== bookmark || !summary?.at) return;
        item = { node: item?.node, at: summary.at * 1000, text: summary.text };
        if (item.node) item.node.journalAt = item.at;
      }
      if (bookmark) {
        hide();
        interrupt();
        window.readingBookmark.go(bookmark, glide);
        return;
      }
      if (position?.turn === n) return change(n, { ...position, at: Math.round(item.at) });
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
