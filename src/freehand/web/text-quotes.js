"use strict";

// Short labels are for display only. Draft storage, recall and delivery use the same complete message.
const quoteMarkup = /<q>([^<]*)<\/q>/g;
const quoteLabels = new Map();
const quoteLabel = (raw, query = "") => {
  const limit = 10;
  const text = raw.trim().replace(/\s+/g, " ").replaceAll("❞", "”").replaceAll("❝", "“");
  const saved = !query && pathKey(text).match(/\/image-blobs\/(reply-\d+)-([a-f0-9]{64})$/);
  if (saved) return `❝▧ ${saved[1]}-${saved[2].slice(0, 6)}…❞`;
  if (!query && (text.startsWith("/") || windowsPath(text)) && isImagePath(text) && !raw.includes("\n")) {
    return `❝▧ ${baseName(text)}❞`;
  }
  const chars = Array.from(text);
  // Keep a search hit in view, even when it is longer than the usual label or far into the excerpt.
  const hit = query ? text.toLowerCase().indexOf(query) : -1;
  const length = hit < 0 ? 0 : Array.from(query).length;
  const end = hit < 0 ? limit : Math.max(limit, Array.from(text.slice(0, hit)).length + length);
  const start = end - Math.max(limit, length);
  return `❝${start ? "…" : ""}${chars.slice(start, end).join("")}${end < chars.length ? "…" : ""}❞`;
};
function quoteValue(raw) {
  const safe = raw.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
  return `<q>${safe}</q>`;
}
function quoteSource(escaped) {
  return escaped.replaceAll("&lt;", "<").replaceAll("&gt;", ">").replaceAll("&amp;", "&");
}
function quotePreview(text, query) {
  return text.replace(quoteMarkup, (_, raw) => quoteLabel(quoteSource(raw), query));
}
// A title derived from the first message may end on the first line, inside a quote.
function titlePreview(session) {
  const title = session?.title || "";
  return session?.quoted_title ? quotePreview(title.replace(/<q>[^<]*$/, "$&</q>")) : title;
}
function rememberQuote(raw) {
  // Invisible separators distinguish a real chip from typed punctuation, even after undo or when
  // several excerpts have the same first line. Only the in-memory textarea uses them.
  const preview = quoteLabel(raw).slice(1);
  let prefix = "❝\u2063";
  while (quoteLabels.has(prefix + preview) && quoteLabels.get(prefix + preview) !== raw) prefix += "\u2063";
  const label = prefix + preview;
  quoteLabels.set(label, raw);
  return label;
}
function compactQuotes(text) {
  return text.replace(quoteMarkup, (_, escaped) => rememberQuote(quoteSource(escaped)));
}
function draftQuotes(text) {
  if (!quoteLabels.size) return [];
  const result = [];
  for (const match of text.matchAll(/❝\u2063+[^❝❞\n]*❞/g)) {
    const raw = quoteLabels.get(match[0]);
    if (raw) result.push({start: match.index, end: match.index + match[0].length, raw, kind: "quote-chip"});
  }
  return result;
}
function draftText() {
  const text = input.value;
  let result = "", offset = 0;
  for (const token of draftQuotes(text)) {
    result += text.slice(offset, token.start) + quoteValue(token.raw);
    offset = token.end;
  }
  return result + text.slice(offset);
}

function quoteImagePath(img) {
  if (img.dataset.picture) return joinPath(view.state.images_dir, img.dataset.picture);
  const path = img.dataset.path.replace(/^file:\/\//, "");
  if (path.startsWith("/") || windowsPath(path)) return path;
  if (path.startsWith("~/")) return joinPath(view.overview.home, path.slice(2));
  return joinPath(view.state.workdir, path);
}

function selectedQuotes(sel, images, paths) {
  if (!images.length) return rememberQuote(sel.toString());
  const parts = [], rest = sel.getRangeAt(0).cloneRange();
  // Read each stretch through Selection, not textContent: preserve visible line breaks and omit hidden UI.
  const addText = range => {
    sel.removeAllRanges();
    sel.addRange(range);
    const text = sel.toString();
    if (text.trim()) parts.push(rememberQuote(text));
  };
  for (const [i, img] of images.entries()) {
    const before = rest.cloneRange();
    before.setEndBefore(img);
    addText(before);
    parts.push(rememberQuote(paths[i]));
    rest.setStartAfter(img);
  }
  addText(rest);
  return parts.join(" ");
}

function initTextQuotes() {
  const picture = "img.md-img[data-path], img[data-picture]";
  let hint, held = false, drag;
  const hintKey = "freehand.quoteHintSeen";
  let hinted = false;
  try { hinted = sessionStorage.getItem(hintKey) === "1"; } catch { /* private window */ }
  const hide = () => hint?.remove();
  const selection = () => {
    const sel = getSelection();
    if (input.disabled || dialog.open || sel.isCollapsed || log.querySelector(".welcome")) return null;
    if (!log.contains(sel.anchorNode) || !log.contains(sel.focusNode)) return null;
    const range = sel.getRangeAt(0), root = range.commonAncestorContainer;
    const images = Array.from(root.querySelectorAll?.(picture) || [])
      .filter(img => range.intersectsNode(img) && img.naturalWidth);
    return images.length || sel.toString().trim() ? { sel, range, images } : null;
  };
  // Chromium treats a drag within a block image as a click, with no native text selection.
  log.addEventListener("mousedown", e => {
    drag = !e.button && e.target.matches(picture) ? e : null;
  });
  log.addEventListener("mouseup", event => {
    const start = drag;
    drag = null;
    if (event.button) return;
    if (start && event.target.matches(picture) && Math.hypot(start.x - event.x, start.y - event.y) > 4) {
      const first = start.target, last = event.target;
      const backward = first.compareDocumentPosition(last) & Node.DOCUMENT_POSITION_PRECEDING;
      const range = new Range();
      range.setStartBefore(backward ? last : first);
      range.setEndAfter(backward ? first : last);
      getSelection().removeAllRanges();
      getSelection().addRange(range);
    }
    if (hinted) return;
    const picked = selection();
    if (!picked) return;
    hinted = true;
    try { sessionStorage.setItem(hintKey, "1"); } catch { /* this page still remembers */ }
    const rect = picked.range.getBoundingClientRect();
    hint = el("div", "quote-hint", document.documentElement.lang === "zh-CN"
      ? "按空格键添加到输入框" : "Press Space to add to the message");
    hint.setAttribute("role", "status");
    document.body.append(hint);
    const left = (rect.left + rect.right - hint.offsetWidth) / 2;
    hint.style.left = `${Math.max(8, Math.min(left, innerWidth - hint.offsetWidth - 8))}px`;
    hint.style.top = `${Math.max(8, rect.top - hint.offsetHeight - 6)}px`;
    setTimeout(hide, 3000);
  });
  document.addEventListener("selectionchange", () => { if (hint?.isConnected && !selection()) hide(); });
  log.addEventListener("scroll", hide, { passive: true });
  document.addEventListener("keyup", e => { if (e.key === " ") held = false; }, true);
  const insert = (picked, paths) => {
    const label = selectedQuotes(picked.sel, picked.images, paths);
    hide();
    picked.sel.removeAllRanges();
    const at = input.selectionEnd;
    const prefix = /(?:^|\s)\/[\w-]+$/.test(input.value.slice(0, at)) ? " " : "";
    input.focus({ preventScroll: true });
    replaceInputRange(at, at, prefix + label + " ");
    revealLastLine();
  };
  const quoteReplies = guard(async picked => {
    const load = sessionLoad, draft = input.value;
    const paths = await Promise.all(picked.images.map(img => img.replyQuery
      ? api(at(`reply-image-path?${img.replyQuery}`)).then(data => data.path) : quoteImagePath(img)));
    // A late lookup must not insert a quote into a different selection, draft or conversation.
    if (load !== sessionLoad || input.value !== draft || input.disabled || dialog.open
        || picked.sel.isCollapsed || picked.sel.getRangeAt(0) !== picked.range) return;
    insert(picked, paths);
  }, true);
  document.addEventListener("keydown", e => {
    if (e.key !== " " || e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || composing(e)) return;
    if (held && e.repeat) { e.preventDefault(); return; }
    if (e.repeat || takesKeys(document.activeElement) || document.querySelector(".pop")) return;
    const picked = selection();
    if (!picked) return;
    e.preventDefault();
    held = true;
    if (picked.images.some(img => img.replyQuery)) void quoteReplies(picked);
    else insert(picked, picked.images.map(quoteImagePath));
  }, true);

  // Keep native caret movement and replacement, but never leave half a quote in the draft.
  input.addEventListener("selectionchange", () => {
    if (document.activeElement !== input) return;
    let start = input.selectionStart, end = input.selectionEnd;
    for (const token of draftQuotes(input.value)) {
      if (start > token.start && start < token.end) {
        if (start === end) start = end = start === token.start + 1 ? token.end : token.start;
        else start = token.start;
      }
      if (end > token.start && end < token.end) end = token.end;
    }
    if (start !== input.selectionStart || end !== input.selectionEnd) input.setSelectionRange(start, end);
  });
}
