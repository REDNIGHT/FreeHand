"use strict";

// External snapshots are rolling pages, not scroll coordinates. A disjoint window owns its own
// cursor and input history. While reading there, only replace the recent page beyond the gap.
function replaceRecentPage(page, data) {
  const range = page.range;
  const first = data.asked || data.history[0];
  if (!range || !data.before || !Number.isInteger(first?.n) || first.n < range.until
      || page.jump || page.glide || range.gap.pending
      || range.gap.getBoundingClientRect().top < log.getBoundingClientRect().bottom) return false;
  const { gap } = range;
  while (gap.nextElementSibling) gap.nextElementSibling.remove();
  const live = historyEdge(data.before);
  if (data.asked) {
    live.question = userNode(data.asked);
    if (!log.querySelector(`.you[data-n="${first.n}"]`)) log.append(live.question);
  }
  range.live = live;
  range.until = first.n;
  resetSentHistory(data);
  replayTail(data.history, atWork(data.state));
  if (data.asked && !atWork(data.state)) foldPagedTurn(gap.nextElementSibling);
  return true;
}

// With contiguous history (including prefetched pages), keep everything through the last known
// question. Only its answer can still be in progress. This also leaves pending paging/jumps valid.
function replaceLastAnswer(page, data, index, reading) {
  const question = log.querySelector(`.you[data-n="${view.asked.n}"]`);
  if (!question) return false;
  let boundary = question;
  if (data.asked) {
    // The page starts inside the answer. Its pinned question is not a second sent message.
    if (page.before?.question !== question || page.before.pending || page.jump) return false;
    boundary = page.before;
    boundary.cursor = data.before;
  } else if (index < 0 || question.nextElementSibling?.matches(".history-edge")) return false;

  const raw = reading?.element?.dataset.raw;
  let occurrence = 0;
  while (boundary.nextElementSibling) {
    const node = boundary.nextElementSibling;
    if (node.matches(".you.queued")) view.sent.pop();
    if (raw && node.dataset.raw === raw && reading.element.isConnected) occurrence++;
    node.remove();
  }
  view.clock = Number(question.dataset.at) || 0;
  replayTail(data.history.slice(index + 1), atWork(data.state));
  // Repeated paragraphs and even entire repeated replies are possible. Match within this turn only.
  if (occurrence && !reading.element.isConnected) {
    for (let node = boundary.nextElementSibling; node && !node.matches(".you[data-n]");
      node = node.nextElementSibling) {
      if (node.dataset.raw === raw && --occurrence === 0) { reading.element = node; break; }
    }
  }
  return true;
}

function mergeExternalPage(page, data, last, reading) {
  const index = data.history.findIndex(event => event.type === "user" && event.n === last.n && !event.queued);
  const shared = data.asked || data.history[index];
  const same = shared?.n === last.n && shared.text === last.text && (!shared.at || !last.at || shared.at === last.at);
  const first = data.asked || data.history[0];
  if (!same && !(first?.n > last.n)) return false;
  if (replaceRecentPage(page, data)) return true;
  if (same) return replaceLastAnswer(page, data, index, reading);
  // A whole page may arrive between notifications. Append only if no turns or reply slices are missing.
  if (data.asked || first.n !== last.n + 1) return false;
  replayTail(data.history, atWork(data.state));
  return true;
}

// Only compare the overlapping recent pages. Older pages and any selected text stay in the DOM.
function appendExternal(page, data) {
  const previous = page.replayed, history = data.history, busy = atWork(data.state);
  if (!previous?.length || !history.length) return false;
  let from, start;
  if (data.asked) {
    // Keep the original paging boundary and the mounted prefix. An external append only moves
    // the start of the server's rolling snapshot, not the start of the reader's history.
    const last = view.asked;
    if (data.asked.n !== last?.n || data.asked.text !== last.text || data.asked.at !== last.at) return false;
    from = page.positions?.indexOf(data.positions?.[0]) ?? -1;
    start = 0;
  } else {
    if (page.range) return false;
    const first = Math.max(previous[0].n, history[0].n);
    if (!Number.isInteger(first)) return false;
    const question = ev => ev.type === "user" && !ev.queued && ev.n === first;
    from = previous.findIndex(question);
    start = history.findIndex(question);
  }
  if (from < 0 || start < 0) return false;
  const end = start + previous.length - from;
  if (history.length < end) return false;
  for (let i = start; i < end - (view.tool ? 1 : 0); i++) {
    if (JSON.stringify(previous[from + i - start]) !== JSON.stringify(history[i])) return false;
  }
  if (view.tool) {
    const result = history[end - 1];
    if (result.type !== "tool" || result.name !== previous.at(-1).name) return false;
    let args = view.tool.args;
    if (result.detail) {
      // A completed Bash step carries only the preview from history.page_event, not its full running args.
      const title = String(args.description || "").trim();
      args = title ? { description: [...title].slice(0, 120).join("") }
        : { command: [...String(args.command || "")].slice(0, 160).join("") };
    }
    if (JSON.stringify(result.args) !== JSON.stringify(args)) return false;
    if (!result.done && busy && history.length === end) return true;
    if (result.at) view.clock = result.at * 1000;
    const open = view.tool.box.open;
    if (!completeTool(view.tool, result)) view.tool.box.open ||= open;
    view.tool = null;
    view.workDescription = toolDescription(result.args) || view.workDescription;
  }
  replayEvents(history.slice(end), busy);
  if (busy) { ensureLive(); foldLive(); }
  return true;
}

function updateExternalHistory(data) {
  const page = log.timelinePage, last = view.asked;
  const rewind = data.total < page?.total || data.total <= last?.n;
  if (page && Number.isInteger(last?.n) && !rewind) {
    const reading = readingPosition();
    if (appendExternal(page, data) || (!nearBottom() && mergeExternalPage(page, data, last, reading))) {
      page.replayed = data.history.slice();
      page.positions = data.positions;
      advanceHistory(page, data.total);
      if (!nearBottom()) view.unseenContent = true;
      finishReading(reading);
      if (!$("findbar").hidden) findMatches(true, false);
      return;
    }
  }
  // A rewind/replacement invalidates the old cursors. Never put old DOM back into the new generation.
  drawHistory(data.history, atWork(data.state), data, false);
}
