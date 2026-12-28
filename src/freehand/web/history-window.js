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
    if (node.matches(".you:not([data-asked])") && node !== edge?.question) removed++;
    if (node.dataset.n !== undefined) target.userMessages.delete(`turn:${node.dataset.n}`);
    node.remove();
  }
  target.sent.splice(0, removed);
  page.observe?.();
}

// A later fetch may prepend older events. Only the run crossing this seam needs stitching; the
// neighbouring questions, queued follow-ups and any still-unloaded gap are hard boundaries.
function foldPagedTurn(right, prepend = false) {
  const boundary = ".you, .history-edge";
  if (!right || right.matches(boundary)) return;
  let first = right;
  while (first.previousElementSibling && !first.previousElementSibling.matches(boundary)) {
    first = first.previousElementSibling;
  }
  const start = first.previousElementSibling;
  const question = start?.question || start;
  const nodes = [], left = [], tail = [];
  let side = left;
  for (let n = first; n && !n.matches(boundary); n = n.nextElementSibling) {
    if (n === right) side = tail;
    nodes.push(n);
    if (n.matches(".turn")) side.push(...n.lastChild.children);
    else side.push(n);
  }
  const boxes = nodes.filter(n => n.matches(".turn"));
  // Reuse the mounted disclosure (including its open state) rather than its off-screen counterpart.
  const box = boxes.find(n => n.matches(".live")) || (prepend ? boxes.at(-1) : boxes[0]);
  const live = !!box?.matches(".live");
  if (tail.length && box?.matches(".live, .part")) {
    // Both live work and a segment before a follow-up are folded again at turn_end. Give the older
    // prefix earlier sequence numbers so that final fold cannot reorder the commands at the seam.
    tail.sort((a, b) => seqOf(a) - seqOf(b));
    let seq = seqOf(tail[0]) - left.length;
    for (const node of left) node.dataset.seq = seq++;
  }
  const ordered = left.concat(tail);
  if (!boxes.length && !ordered.some(n => n.matches(WORK))) return;
  for (const other of boxes) if (other !== box) other.remove();
  const answer = ordered.findLast(n => n.matches(".say:not(.think)"));
  const ended = answer?.ended;
  foldRun(nodes.filter(n => n.isConnected), (ended - Number(question?.dataset.at)) / 1000, live, { box, ordered });
  if (!live && answer?.parentNode === log && !answer.matches(".final") && question?.dataset.n !== undefined) {
    answerFoot(answer, Number(question.dataset.n), ended);
  }
}
