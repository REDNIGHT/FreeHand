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
    for (let node = boundary.nextElementSibling; node && !node.matches(".you:not(.queued)");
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

function updateExternalHistory(data) {
  const page = log.timelinePage, last = view.asked;
  const rewind = data.total < page?.total || data.total <= last?.n;
  if (!nearBottom() && page && Number.isInteger(last?.n) && !rewind) {
    const reading = readingPosition();
    if (mergeExternalPage(page, data, last, reading)) {
      advanceHistory(page, data.total);
      view.unseenContent = true;
      finishReading(reading);
      return;
    }
  }
  // A rewind/replacement invalidates the old cursors. Never put old DOM back into the new generation.
  drawHistory(data.history, atWork(data.state), data);
}
