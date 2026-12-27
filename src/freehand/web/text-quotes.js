"use strict";

// Only the textarea sees the short labels. Draft storage, recall and delivery use the same complete message.
const quoteMarkup = /<conversation_quote>([^<]*)<\/conversation_quote>/g;
const quoteLabels = new Map();
const quoteLabel = raw => {
  const limit = 20;
  const chars = Array.from(raw.trim().replace(/\s+/g, " ").replaceAll("❞", "”").replaceAll("❝", "“"));
  return `❝${chars.slice(0, limit).join("")}${chars.length > limit ? "…" : ""}❞`;
};
function quoteValue(raw) {
  const safe = raw.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
  return `<conversation_quote>${safe}</conversation_quote>`;
}
function quoteSource(escaped) {
  return escaped.replaceAll("&lt;", "<").replaceAll("&gt;", ">").replaceAll("&amp;", "&");
}
function quotePreview(text) {
  return text.replace(quoteMarkup, (_, raw) => quoteLabel(quoteSource(raw)));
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

function initTextQuotes() {
  let hint, held = false;
  const hintKey = "freehand.quoteHintSeen";
  let hinted = false;
  try { hinted = sessionStorage.getItem(hintKey) === "1"; } catch { /* private window */ }
  const hide = () => hint?.remove();
  const selection = () => {
    const sel = getSelection();
    if (input.disabled || dialog.open || sel.isCollapsed || log.querySelector(".welcome")) return null;
    if (!log.contains(sel.anchorNode) || !log.contains(sel.focusNode) || !sel.toString().trim()) return null;
    return sel;
  };
  log.addEventListener("mouseup", event => {
    if (event.button || hinted) return;
    const sel = selection();
    if (!sel) return;
    hinted = true;
    try { sessionStorage.setItem(hintKey, "1"); } catch { /* this page still remembers */ }
    const rect = sel.getRangeAt(0).getBoundingClientRect();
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
  document.addEventListener("keydown", e => {
    if (e.key !== " " || e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || composing(e)) return;
    if (held && e.repeat) { e.preventDefault(); return; }
    if (e.repeat || takesKeys(document.activeElement) || document.querySelector(".pop")) return;
    const sel = selection();
    if (!sel) return;
    e.preventDefault();
    held = true;
    const label = rememberQuote(sel.toString());
    hide();
    sel.removeAllRanges();
    const at = input.selectionEnd;
    const prefix = /(?:^|\s)\/[\w-]+$/.test(input.value.slice(0, at)) ? " " : "";
    input.focus({ preventScroll: true });
    replaceInputRange(at, at, prefix + label + " ");
    revealLastLine();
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
