/* The rail is outside the transcript: folding work and streaming output must not move its hit targets. */
function conversationTimeline(log, { beforeJump, navigate, summaries, rememberReading, readerMoved }) {
  const make = (tag, cls, text = "") => {
    const node = document.createElement(tag);
    node.className = cls;
    node.textContent = text;
    return node;
  };
  const rail = make("nav", "timeline");
  rail.setAttribute("aria-label", "Conversation turns");
  const scroller = make("div", "timeline-marks"), marks = make("div", "timeline-dots");
  const bookmarks = timelineBookmarks(log, { hide, summaries, glide, interrupt: interruptTimeline,
    currentTurn: () => active, turn: n => turns[n] });
  scroller.append(marks, bookmarks.column);
  const history = make("button", "timeline-history");
  history.type = "button";
  history.hidden = true;
  history.append(icon("history"));
  history.setAttribute("aria-label", "Conversation history");
  history.setAttribute("aria-expanded", "false");
  rail.append(history, scroller);
  const preview = make("aside", "timeline-preview");
  preview.id = "timeline-preview";
  history.setAttribute("aria-controls", preview.id);
  preview.setAttribute("aria-label", "Conversation preview");
  rail.hidden = preview.hidden = true;
  log.after(rail, preview);
  let turns = {}, total = 0, active = -1, anchor = null, frame = 0, closeTimer = 0, dirty = true;
  let mounted = [], generation = null, previewTimer, navigation = 0;
  const RECENT = 16, GROUP_SIZE = 16;
  const date = (turn, options) => turn.at
    ? new Date(turn.at).toLocaleString(freehandI18n.dateLocale(), options) : "";
  const message = (key, ...args) => window.freehandI18n.tr(key, ...args);
  const description = (start, end, group = false) => !group
    ? message("Turn $1: $2", start + 1, turns[start]?.text || "")
    : message("Turns $1–$2: $3", start + 1, end + 1, turns[start]?.text || "");
  const time = (turn) => date(turn, { hour: "numeric", minute: "2-digit" });
  const engaged = () => rail.matches(":hover") || preview.matches(":hover")
    || rail.contains(document.activeElement) || preview.contains(document.activeElement);

  function hide() {
    clearTimeout(closeTimer);
    clearTimeout(previewTimer);
    if (anchor) anchor.setAttribute("aria-expanded", "false");
    if (anchor === history) history.removeAttribute("aria-describedby");
    preview.hidden = true;
    anchor = null;
  }
  function leave() {
    clearTimeout(closeTimer);
    closeTimer = setTimeout(() => { if (!engaged()) { hide(); schedule(); } }, 160);
  }
  function placePreview() {
    if (!anchor || preview.hidden) return;
    const bounds = log.getBoundingClientRect(), mark = anchor.getBoundingClientRect();
    preview.style.maxHeight = `${Math.max(0, bounds.height - 16)}px`;
    const width = anchor === history ? 240 : 340;
    preview.style.width = `${Math.min(width, Math.max(0, bounds.width - 48))}px`;
    preview.style.left = `${bounds.left + 36}px`;
    const height = preview.getBoundingClientRect().height;
    preview.style.top = `${Math.max(bounds.top + 8, Math.min(mark.top - height / 2,
      bounds.bottom - height - 8))}px`;
  }
  function showHistory() {
    hide();
    anchor = history;
    history.setAttribute("aria-expanded", "true");
    const earlier = firstVisibleTurn(total);
    const number = n => n.toLocaleString("en-US");
    const stats = make("div", "timeline-stats");
    stats.id = "timeline-stats";
    history.setAttribute("aria-describedby", stats.id);
    stats.append(make("div", "timeline-title", "Conversation history"));
    for (const [label, value] of [
      ["Total turns", number(total)], ["Recent turns", number(total - earlier)],
      ["Earlier turns", number(earlier)], ["Visible range", `${number(earlier + 1)}–${number(total)}`],
    ]) {
      stats.append(make("span", "", label), make("span", "timeline-value", value));
    }
    preview.replaceChildren(stats);
    preview.hidden = false;
    placePreview();
  }
  history.addEventListener("mouseenter", showHistory);
  history.addEventListener("focus", showHistory);
  history.addEventListener("click", () => { if (anchor !== history) showHistory(); });
  function highlight(node) {
    const page = log.timelinePage;
    const card = node.querySelector(":scope.has-attachments > .text") || node;
    card.classList.add("timeline-landing");
    // Don't keep the glide alive during the highlight: paging and reading must resume at arrival.
    const clear = () => {
      clearTimeout(timer);
      card.classList.remove("timeline-landing");
      page.clearLanding = null;
    };
    const timer = setTimeout(clear, 1200);
    page.clearLanding = clear;
  }
  // Native smooth scrolling reports the same scroll events as a wheel. Drive the motion here so each
  // frame can commit its own baseline and any movement beyond it belongs to the reader.
  function glide(node, destination, arrive) {
    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const page = log.timelinePage;
    const start = log.scrollTop;
    const distance = Math.abs(destination() - start);
    const duration = reduced ? 0 : Math.min(420, 160 + distance / 8);
    const anchoring = log.style.overflowAnchor;
    log.style.overflowAnchor = "none";
    const began = performance.now();
    let frame;
    const stop = () => {
      log.style.overflowAnchor = anchoring;
      cancelAnimationFrame(frame);
      page.glide = null;
    };
    const move = (now) => {
      if (page !== log.timelinePage || !node.isConnected || readerMoved()) { stop(); return; }
      const progress = duration && distance > 1 ? Math.max(0, Math.min(1, (now - began) / duration)) : 1;
      // Images can change the destination while moving. The final frame always uses the current layout.
      const end = destination();
      log.scrollTop = end + (start - end) * (1 - progress) ** 3;
      if (progress < 1) {
        rememberReading(null);
        frame = requestAnimationFrame(move);
      } else {
        stop();
        arrive();
        page.observe?.();
      }
    };
    page.glide = stop;
    rememberReading(null);
    move(began);
  }

  function stopTimelineMotion() {
    log.timelinePage?.glide?.();
    log.timelinePage?.clearLanding?.();
  }
  function interruptTimeline() {
    if (log.timelinePage?.jump || log.timelinePage?.restoring) log.timelinePage.cancel?.();
    stopTimelineMotion();
  }
  log.addEventListener("pointerdown", interruptTimeline, { passive: true });

  async function jump(index) {
    const mine = ++navigation;
    hide();
    stopTimelineMotion();
    log.timelinePage?.cancel?.();
    beforeJump();
    const local = turns[index]?.node;
    const node = local || await navigate(index, () => navigation === mine);
    if (mine !== navigation || !node?.isConnected) return;
    node.tabIndex = -1;
    node.focus({ preventScroll: true });
    const destination = () => index === firstVisibleTurn(log.timelinePage.total) ? 0
      : log.scrollTop + node.getBoundingClientRect().top - log.getBoundingClientRect().top - 16;
    glide(node, destination, () => {
      rememberReading({ element: node, top: node.getBoundingClientRect().top });
      highlight(node);
    });
  }
  function show(button, start, end, group) {
    hide();
    anchor = button;
    button.setAttribute("aria-expanded", "true");
    const first = turns[start] || {}, last = turns[end] || {};
    const count = end - start + 1;
    let missing = false;
    for (let i = start; i <= end; i++) if (!turns[i]) { missing = true; break; }
    if (missing) {
      const saved = turns;
      previewTimer = setTimeout(async () => {
        const result = await summaries(start, count);
        if (anchor !== button || turns !== saved || result?.turns.length !== count) return;
        for (const item of result.turns) {
          turns[item.n] ||= { text: item.text || "Attached image", at: item.at * 1000 };
        }
        show(button, start, end, group);
      }, 70);
    }
    preview.replaceChildren(make("div", "timeline-title", first.text || "…"));
    const meta = make("div", "timeline-meta");
    if (!group) {
      meta.append(make("span", "", message("$1 of $2", start + 1, total)), make("span", "", date(first)));
    } else {
      const day = date(first, { month: "short", day: "numeric" });
      const lastDay = date(last, { month: "short", day: "numeric" });
      const range = first.at && last.at ? `${day}, ${time(first)} – `
        + `${day === lastDay ? "" : lastDay + ", "}${time(last)} · ` : "";
      meta.textContent = range + message("$1 turns · $2–$3 of $4", count, start + 1, end + 1, total);
    }
    preview.append(meta);
    if (group && !missing) {
      const list = make("div", "timeline-list");
      for (let i = start; i <= end; i++) {
        const row = make("button", "timeline-row");
        row.type = "button";
        row.append(make("span", "timeline-time", time(turns[i]) || `${i + 1}`),
          make("span", "timeline-excerpt", turns[i].text));
        row.setAttribute("aria-label", description(i, i));
        row.addEventListener("click", () => jump(i));
        const entry = make("div", "timeline-entry");
        entry.append(row, bookmarks.button(i));
        list.append(entry);
      }
      preview.append(list);
    }
    preview.hidden = false;
    placePreview();
  }
  function marker(start, end, group = false) {
    const button = make("button", "timeline-mark" + (group ? " group" : ""));
    button.type = "button";
    button.dataset.start = start;
    button.dataset.end = end;
    button.setAttribute("aria-label", description(start, end, group));
    button.setAttribute("aria-controls", preview.id);
    button.setAttribute("aria-expanded", "false");
    button.addEventListener("mouseenter", () => show(button, start, end, group));
    button.addEventListener("focus", () => show(button, start, end, group));
    button.addEventListener("click", () => jump(start));
    bookmarks.add(button, start, end, group ? () => show(button, start, end, true) : null);
    return button;
  }
  function draw() {
    const first = firstVisibleTurn(total), dots = Math.max(first, total - RECENT);
    history.hidden = first === 0;
    if (anchor === history && !history.hidden) showHistory();
    else hide();
    marks.replaceChildren();
    bookmarks.reset();
    // An incomplete last group stays a bar even if it contains just one older question.
    for (let n = first; n < dots; n += GROUP_SIZE) {
      marks.append(marker(n, Math.min(n + GROUP_SIZE, dots) - 1, true));
    }
    for (let n = dots; n < total; n++) marks.append(marker(n, n));
  }
  function update() {
    frame = 0;
    if (dirty) {
      dirty = false;
      const nodes = [...log.querySelectorAll(":scope > .you:not(.queued, [data-asked], .pending-first)")];
      const page = log.timelinePage;
      // A sliced reply may only have its pinned question mounted. Keep journal IDs for navigation.
      const count = Math.max(page?.total || 0, Number(nodes[nodes.length - 1]?.dataset.n ?? nodes.length - 1) + 1);
      const changed = generation !== page || total !== count;
      if (generation !== page) hide();
      if (changed) turns = {};
      generation = page;
      total = count;
      for (const turn of mounted) turn.node = null;
      mounted = nodes.map((node, i) => {
        const n = Number(node.dataset.n ?? i);
        const turn = { node, n, text: node.querySelector(".text")?.textContent.trim().replace(/\s+/g, " ")
          .slice(0, 150) || "Attached image", at: node.journalAt || Number(node.dataset.at) || 0,
          live: node.liveEcho && !node.journalAt };
        turns[n] = turn;
        return turn;
      });
      if (changed) draw();
    }
    rail.hidden = !total;
    if (!total) return;
    const bounds = log.getBoundingClientRect();
    rail.style.top = `${log.offsetTop + 8}px`;
    rail.style.height = `${Math.max(0, bounds.height - 16)}px`;
    // Binary search avoids measuring every message on each scroll or streamed chunk.
    let low = 0, high = mounted.length;
    while (low < high) {
      const mid = (low + high) >>> 1;
      if (mounted[mid].node.getBoundingClientRect().top <= bounds.top + 64) low = mid + 1;
      else high = mid;
    }
    const bottom = log.scrollHeight - log.clientHeight - log.scrollTop < 2;
    active = bottom || !mounted.length ? total - 1 : mounted[Math.max(0, low - 1)].n;
    const running = Boolean(log.querySelector(".turn.live, .working"));
    for (const button of marks.children) {
      button.classList.toggle("running", Number(button.dataset.end) === total - 1 && running);
      const current = active >= Number(button.dataset.start) && active <= Number(button.dataset.end);
      if (current) button.setAttribute("aria-current", "step"); else button.removeAttribute("aria-current");
      button.tabIndex = current ? 0 : -1;
      if (current && !engaged()) {
        const top = button.offsetTop;
        if (top < scroller.scrollTop || top + button.offsetHeight > scroller.scrollTop + scroller.clientHeight) {
          scroller.scrollTop = top - scroller.clientHeight / 2;
        }
      }
    }
    placePreview();
  }
  function schedule() { if (!frame) frame = requestAnimationFrame(update); }
  rail.addEventListener("keydown", (event) => {
    const buttons = [...marks.children], index = buttons.indexOf(document.activeElement);
    let next;
    if (event.key === "ArrowDown") next = Math.min(buttons.length - 1, index + 1);
    if (event.key === "ArrowUp") next = Math.max(history.hidden ? 0 : -1, index - 1);
    if (event.key === "Home") next = 0;
    if (event.key === "End") next = buttons.length - 1;
    if (next !== undefined) {
      event.preventDefault();
      event.stopPropagation();
      (next === -1 ? history : buttons[next])?.focus();
    }
    if (event.key === "ArrowRight" && !preview.hidden) {
      event.preventDefault(); preview.querySelector("button")?.focus();
    }
  });
  for (const node of [rail, preview]) {
    node.addEventListener("mouseenter", () => clearTimeout(closeTimer));
    node.addEventListener("mouseleave", leave);
    node.addEventListener("focusout", leave);
  }
  // Escape dismisses a preview rather than reaching the application's stop-working shortcut.
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || event.isComposing || event.keyCode === 229 || preview.hidden) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (preview.contains(document.activeElement)) anchor?.focus({ preventScroll: true });
    hide();
  }, true);
  document.addEventListener("pointerdown", (event) => {
    if (!rail.contains(event.target) && !preview.contains(event.target)) hide();
  });
  scroller.addEventListener("scroll", placePreview, { passive: true });
  log.addEventListener("scroll", schedule, { passive: true });
  window.addEventListener("freehand-language", () => {
    rail.setAttribute("aria-label", freehandI18n.translate("Conversation turns"));
    preview.setAttribute("aria-label", freehandI18n.translate("Conversation preview"));
    for (const button of marks.children) {
      const start = Number(button.dataset.start), end = Number(button.dataset.end);
      const group = button.classList.contains("group");
      button.setAttribute("aria-label", description(start, end, group));
      if (button === anchor) show(button, start, end, group);
    }
  });
  window.addEventListener("resize", schedule);
  new ResizeObserver(schedule).observe(log);
  new MutationObserver((changes) => {
    if (changes.some((change) => change.target === log)) dirty = true;
    schedule();
  }).observe(log, { childList: true, subtree: true, characterData: true });
  log.addEventListener("load", schedule, true);
  log.addEventListener("toggle", schedule, true);
  schedule();
  return { stopTimelineMotion, interruptTimeline };
}
