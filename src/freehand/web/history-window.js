"use strict";

// This is a display boundary, not a renumbering: rewind, attachments and page cursors use journal IDs.
const HISTORY_LIMIT = 64;
const firstVisibleTurn = total => Math.max(0, total - HISTORY_LIMIT);

function recentPage(data, first) {
  if (!first) return data;
  // A cursor can still point inside the oldest retained reply. Keep its pinned question until the
  // actual start of that reply arrives; only then is this the end of backward paging.
  if (data.asked?.n >= first) return data;
  const at = data.history.findIndex(event => event.type === "user" && !event.queued && event.n >= first);
  if (at === 0 && data.history[0].n > first) return data;
  return { ...data, history: at < 0 ? [] : data.history.slice(at), asked: null, before: null };
}

function recentTranscript(history, page) {
  // Full replays (including rewind) need the same boundary as the normal three-turn initial page.
  const last = history.findLast(event => event.type === "user" && !event.queued);
  const total = page.total ?? (last?.n ?? -1) + 1;
  return recentPage({ ...page, history, total }, firstVisibleTurn(total));
}

function advanceHistory(page, total) {
  const first = firstVisibleTurn(total);
  const previous = firstVisibleTurn(page.total);
  page.total = total;
  if (first <= previous) return;

  // If an entire jump window expired, its gap must not keep fetching the expired reply.
  const range = page.range;
  if (range) {
    let node = range.gap.previousElementSibling;
    while (node && !node.matches(".you[data-n]")) node = node.previousElementSibling;
    if (!node || Number(node.dataset.n) < first) {
      page.cancel();
      leaveHistoryWindow();
    } else range.start = Math.max(range.start, first);
  }
  const oldest = log.querySelector(":scope > .you[data-n]");
  if (!oldest || Number(oldest.dataset.n) > first) return;
  const edge = page.before;
  if (edge?.question === oldest && Number(oldest.dataset.n) === first) return;
  const target = page.range || view;
  edge?.controller?.abort();
  page.before = null;
  // Remove complete turns, including queued follow-ups and folded work, without rebuilding the live tail.
  let removed = 0;
  while (log.firstElementChild) {
    const node = log.firstElementChild;
    if (node.matches(".you[data-n]") && Number(node.dataset.n) >= first) break;
    if (node.matches(".you") && node !== edge?.question) removed++;
    if (node.dataset.n !== undefined) target.userMessages.delete(`turn:${node.dataset.n}`);
    node.remove();
  }
  target.sent.splice(0, removed);
  page.observe?.();
}
