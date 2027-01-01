"use strict";

// A recent-page request can race the previous save when switching away and back quickly.
window.readingBookmark = (() => {
  const pending = new Map();
  const question = '.you[data-n]:not(.queued)';
  const bottom = { bottom: true };
  let timer;

  function tailSize() {
    if (view.text) return view.text.raw.length;
    for (let node = log.lastElementChild; node && !node.matches(question); node = node.previousElementSibling) {
      if (node.matches('.say')) return node.dataset.raw?.length || 0;
    }
    return 0;
  }

  const journalTime = ask => Math.round(ask.journalAt || (ask.liveEcho ? 0 : +ask.dataset.at) || 0);

  function capture(page, explicit = false) {
    if (log.scrollTop !== lastScrollTop) followScroll();
    if (!explicit && nearBottom()) return bottom;
    const { element, range, top, elementTop } = readingPosition(explicit) || {};
    if (!element) return;
    let ask = element, block = 0;
    while (ask && !ask.matches(question)) {
      if (!ask.matches('.history-edge')) block++;
      ask = ask.previousElementSibling;
    }
    if (!ask) return;
    const origin = log.getBoundingClientRect().top;
    let offset = -1;
    if (range) {
      const prefix = document.createRange();
      prefix.selectNodeContents(element);
      prefix.setEnd(range.startContainer, range.startOffset);
      offset = prefix.toString().length;
    }
    // A clipped reply has no stable start yet. Its suffix is addressable from the end instead.
    if (block && page.before?.question === ask) {
      block = -1;
      for (let n = element.nextElementSibling; n && !n.matches(question); n = n.nextElementSibling) block--;
    }
    const value = { turn: +ask.dataset.n, at: journalTime(ask), block, offset,
      top: Math.round((elementTop ?? top) - origin), line: Math.round(top - origin),
      total: page.total, tail: tailSize() };
    if (explicit) {
      const text = range?.startContainer.textContent || element.textContent;
      const start = range?.startOffset > 90 ? range.startOffset - 30 : 0;
      value.excerpt = (start ? '…' : '') + text.slice(start, start + 100).trim().replace(/\s+/g, ' ');
    }
    return value;
  }

  function save() {
    clearTimeout(timer);
    const id = view.session, page = log.timelinePage;
    if (!id || !page?.total || page.restoring || page.jump || page.glide || page.readingError) return;
    const value = capture(page);
    if (!value) return;
    if (JSON.stringify(value) === JSON.stringify(page.bookmark || bottom)) return;
    page.bookmark = value;
    const path = at('reading-position');
    const write = () => fetch(path, { method: 'POST', keepalive: true,
      headers: { ...window.freehandAuthHeaders(), 'Content-Type': 'application/json' }, body: JSON.stringify(value),
    }).then(readResponse);
    const previous = pending.get(id);
    const done = (previous ? previous.done.then(write) : write()).catch(() => {
      if (page.bookmark === value) {
        page.bookmark = null;
        toast('Could not save the reading position.');
      }
    }).finally(() => { if (pending.get(id)?.done === done) pending.delete(id); });
    pending.set(id, { value, done });
  }

  function character(element, offset) {
    if (offset < 0) return;
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const text = walker.currentNode;
      if (offset < text.length) {
        const range = document.createRange();
        range.setStart(text, offset);
        range.setEnd(text, offset + 1);
        if (range.getBoundingClientRect().height) return range;
        return;
      }
      offset -= text.length;
    }
  }

  async function restore(data) {
    const id = view.session, page = log.timelinePage;
    if (data.reading_error) { page.readingError = true; toast(data.reading_error); return; }
    page.bookmark = pending.get(id)?.value || data.reading || bottom;
    return go(page.bookmark);
  }

  function locateBlock(page, ask, index) {
    const blocks = [];
    let node = ask.nextElementSibling;
    if (node && node === page.before) node = node.nextElementSibling;
    while (node && !node.matches(`${question}, .history-edge`)) {
      blocks.push(node);
      node = node.nextElementSibling;
    }
    // Positive positions count from the start, negative ones from the end of a sliced reply.
    const block = blocks.at(index > 0 ? index - 1 : index);
    if (node && node === page.range?.gap && (!block || index < 0)) return { block, edge: node };
    if (page.before?.question === ask && (!block || index > 0)) return { block, edge: page.before };
    return { block };
  }

  async function go(value, glide) {
    const id = view.session, page = log.timelinePage;
    if (value.bottom || !page.total || (!glide && value.total > page.total)) return;
    const first = firstVisibleTurn(page.total), n = Math.max(first, value.turn);
    const current = () => log.timelinePage === page && page.restoring === value && id === view.session;
    page.restoring = value;
    view.stuck = false;
    rememberReading(null);
    try {
      const ask = log.querySelector(`${question}[data-n="${n}"]`) || await jumpToTurn(n, current);
      if (!current() || !ask?.isConnected) return;
      const expired = value.turn < first;
      if (!expired && value.at && journalTime(ask) !== value.at) {
        if (glide) toast('This bookmarked turn has changed.'); else toBottom();
        return;
      }
      if (expired) {
        log.scrollTop = 0;
        rememberReading();
        view.unseenContent = true;
        syncLatest();
        return;
      }
      let element = ask;
      while (value.block && current()) {
        const { block, edge } = locateBlock(page, ask, value.block);
        if (!edge || edge.failed) { element = block || ask; break; }
        // Inserting the jump window can trigger native scroll anchoring before the next page.
        rememberReading(null);
        await loadHistoryEdge(page, edge);
        if (!current() || !ask.isConnected) return;
      }
      const range = character(element, value.offset);
      const origin = log.getBoundingClientRect().top;
      const position = { element, range, top: origin + (range ? value.line : value.top),
        elementTop: origin + value.top };
      if (glide) {
        const destination = () => log.scrollTop + (range || element).getBoundingClientRect().top - position.top;
        glide(element, destination, () => finishReading(position));
        return;
      }
      finishReading(position);
      view.unseenContent ||= page.total > value.total || tailSize() > value.tail;
      syncLatest();
    } catch (error) {
      if (current()) { toBottom(); toast(error.message); }
    } finally {
      if (current()) {
        page.restoring = false;
        if (!page.glide) page.observe?.();
      }
    }
  }

  // Save after scrolling settles as well as on departure, so a desktop shutdown need not await a request.
  document.addEventListener('visibilitychange', () => { if (document.hidden) save(); });
  window.addEventListener('pagehide', save);
  document.getElementById('log').addEventListener('scroll', () => {
    clearTimeout(timer);
    timer = setTimeout(save, 450);
  }, { passive: true });
  return { save, restore, capture, go };
})();
