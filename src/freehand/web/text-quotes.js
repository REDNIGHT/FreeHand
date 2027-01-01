"use strict";

// Short labels are for display only. Draft storage, recall and delivery use the same complete message.
const quoteMarkup = /<q>([^<]*)<\/q>/g;
const referenceMarkup = /<conversation_references>(\[[^<]*\])<\/conversation_references>/g;
const quoteLabels = new Map();

function conversationRefs(text) {
  const refs = [];
  for (const match of text.matchAll(referenceMarkup)) {
    let items;
    try { items = JSON.parse(match[1]); } catch { continue; }
    if (!items.length || !items.every(r => typeof r?.id === "string" && /^[\w-]+$/.test(r.id)
        && typeof r.title === "string")) continue;
    refs.push({start: match.index, end: match.index + match[0].length, items});
  }
  return refs;
}

function replaceRefs(text, render) {
  let result = "", offset = 0;
  for (const ref of conversationRefs(text)) {
    result += text.slice(offset, ref.start) + ref.items.map(render).join(" ");
    offset = ref.end;
  }
  return result + text.slice(offset);
}

// The service resolves titles against the current project. Positions count Unicode characters, not UTF-16 units.
function referencePayload(message, refs) {
  if (!refs.length) return {text: message};
  const references = [], offsets = [];
  let text = "", start = 0, characters = 0;
  for (const ref of refs) {
    const part = message.slice(start, ref.start);
    text += part;
    characters += Array.from(part).length;
    for (const item of ref.items) {
      references.push(item.id);
      offsets.push(characters);
    }
    start = ref.end;
  }
  return {text: text + message.slice(start), references, reference_offsets: offsets};
}

const savedReplyImage = path => pathKey(path).match(/\/image-blobs\/(reply-\d+)-([a-f0-9]{64})$/);

const quoteLabel = (raw, query = "") => {
  const region = !query && raw.match(/^(.+)\n\d+ × \d+ px\n(?:框选区域|Region) \(/);
  const frame = !query && raw.match(/\n@ \d+:\d\d\.\d{3} · (?:第|Frame )(\d+)\/\d+/);
  if (region || frame) {
    const name = baseName(raw.split("\n", 1)[0]).replace(/^(reply-\d+-[a-f0-9]{6})[a-f0-9]{58}$/, "$1…")
      .replaceAll("❞", "”").replaceAll("❝", "“");
    const parts = [name];
    if (frame) parts.push(freehandI18n.tr("Frame $1", frame[1]));
    if (region) parts.push(freehandI18n.tr("Selected region"));
    return `❝${region ? "▣" : "▶"} ${parts.join(" · ")}❞`;
  }
  const limit = 10;
  const text = raw.trim().replace(/\s+/g, " ").replaceAll("❞", "”").replaceAll("❝", "“");
  const saved = !query && savedReplyImage(text);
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
  const quoted = text.replace(quoteMarkup, (_, raw) => quoteLabel(quoteSource(raw), query));
  return replaceRefs(quoted, ref => ref.title || ref.id);
}
// A title derived from the first message may end on the first line, inside a quote.
function titlePreview(session) {
  const title = session?.title || "";
  return session?.quoted_title ? quotePreview(title.replace(/<q>[^<]*$/, "$&</q>")) : title;
}
function rememberQuote(raw, conversation) {
  // Keep same-named conversations distinct without putting their IDs into the editable label.
  const preview = (conversation ? "💬 " : "") + quoteLabel(raw).slice(1);
  const value = conversation ? conversationTag(conversation, raw) : quoteValue(raw);
  let prefix = "❝\u2063";
  while (quoteLabels.has(prefix + preview) && quoteLabels.get(prefix + preview).value !== value) prefix += "\u2063";
  const label = prefix + preview;
  quoteLabels.set(label, {raw, value, conversation});
  return label;
}
function conversationTag(id, title) {
  const data = JSON.stringify([{id, title}]).replaceAll("<", "\\u003c").replaceAll(">", "\\u003e");
  return `<conversation_references>${data}</conversation_references>`;
}
function compactQuotes(text) {
  const quoted = text.replace(quoteMarkup, (_, escaped) => rememberQuote(quoteSource(escaped)));
  return replaceRefs(quoted, ref => rememberQuote(ref.title || ref.id, ref.id));
}
function draftQuotes(text) {
  if (!quoteLabels.size) return [];
  const result = [];
  for (const match of text.matchAll(/❝\u2063+[^❝❞\n]*❞/g)) {
    const quote = quoteLabels.get(match[0]);
    if (quote) result.push({start: match.index, end: match.index + match[0].length, ...quote, kind: "quote-chip"});
  }
  return result;
}
function draftText() {
  const text = input.value;
  let result = "", offset = 0;
  for (const token of draftQuotes(text)) {
    result += text.slice(offset, token.start) + token.value;
    offset = token.end;
  }
  return result + text.slice(offset);
}

function quoteImagePath(img) {
  if (img.replyQuery) return api(at(`reply-image-path?${img.replyQuery}`)).then(data => data.path);
  let { picture, path } = img.dataset || img;
  if (picture) return joinPath(view.state.images_dir, picture);
  if (!path) return null;
  path = path.replace(/^file:\/\//, "");
  if (path.startsWith("/") || windowsPath(path)) return path;
  if (path.startsWith("~/")) return joinPath(view.overview.home, path.slice(2));
  return joinPath(view.state.workdir, path);
}

function previewQuoteImage(card, raw) {
  if (!view.session) return;
  const [path, next] = raw.split("\n", 2);
  if (!path.startsWith("/") && !windowsPath(path)) return;
  if (!isImagePath(path) && !savedReplyImage(path)) return;
  const region = raw.match(/\n(\d+) × (\d+) px\n[^\n]+: x=(\d+), y=(\d+), width=(\d+), height=(\d+)(?:\n|$)/);
  if (next !== undefined && !region && !next.startsWith("@ ")) return;
  const preview = el("div", "quote-picture"), img = el("img");
  img.alt = baseName(path);
  img.onerror = () => { preview.textContent = freehandI18n.tr("Could not load this image."); };
  preview.append(img);
  card.prepend(preview);
  if (region) {
    // The preview may be a thumbnail. Scale the selection from the original image dimensions.
    const [w, h, x, y, width, height] = region.slice(1).map(Number);
    if (width && height && x + width <= w && y + height <= h) {
      const frame = el("div", "picture-region");
      Object.assign(frame.style, { left: `${x / w * 100}%`, top: `${y / h * 100}%`,
        width: `${width / w * 100}%`, height: `${height / h * 100}%` });
      preview.append(frame);
    }
  }
  if (isSVG(path)) lazySVG(img, view.session, path);
  else inlinePicture(img, at(`file?path=${encodeURIComponent(path)}`));
}

function insertSelection({ sel, range, images }, paths) {
  const root = range.commonAncestorContainer;
  const element = root.nodeType === Node.TEXT_NODE ? root.parentElement : root;
  const body = element.closest(".you")?.querySelector(":scope > .text");
  const chips = body && [...body.querySelectorAll(".quote-chip, [data-conversation]")]
    .filter(node => range.intersectsNode(node));
  const parts = [], rest = range.cloneRange();
  const takeBefore = node => {
    const part = rest.cloneRange();
    part.setEndBefore(node);
    rest.setStartAfter(node);
    return part;
  };
  if (chips?.length) {
    // Keep the caption editable, without the timestamp or browser-added line breaks around chips.
    if (!body.contains(rest.startContainer)) rest.setStart(body, 0);
    if (!body.contains(rest.endContainer)) rest.setEnd(body, body.childNodes.length);
    for (const path of paths) parts.push(rememberQuote(path));
    let text = "";
    for (const chip of chips) {
      const id = chip.dataset.conversation;
      text += takeBefore(chip).toString() + rememberQuote(id ? chip.textContent : chip.dataset.quote, id);
    }
    parts.push(text + rest.toString());
  } else if (images.length) {
    // Selection keeps visible line breaks and omits hidden controls around images.
    const addText = part => {
      sel.removeAllRanges();
      sel.addRange(part);
      const text = sel.toString();
      if (text.trim()) parts.push(rememberQuote(text));
    };
    for (const [i, img] of images.entries()) {
      addText(takeBefore(img));
      parts.push(rememberQuote(paths[i]));
    }
    addText(rest);
  } else parts.push(rememberQuote(sel.toString()));
  sel.removeAllRanges();
  insertQuote(parts.join(" "), !chips?.length);
}

function insertQuote(label, pad = true) {
  const at = input.selectionEnd;
  const prefix = /(?:^|\s)\/[\w-]+$/.test(input.value.slice(0, at)) ? " " : "";
  input.focus({ preventScroll: true });
  replaceInputRange(at, at, prefix + label + (pad ? " " : ""));
  revealLastLine();
}

const quoteMenuItem = action => ["Add quote", action, "add-quote", "Space"];

function initTextQuotes() {
  const picture = "img.md-img[data-path], img[data-picture]";
  let held = false, drag;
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
  });
  document.addEventListener("keyup", e => { if (e.key === " ") held = false; }, true);
  const quoteReplies = guard(async picked => {
    const load = sessionLoad, draft = input.value;
    const paths = await Promise.all(picked.images.map(quoteImagePath));
    // A late lookup must not insert a quote into a different selection, draft or conversation.
    if (load !== sessionLoad || input.value !== draft || input.disabled || dialog.open
        || picked.sel.isCollapsed || picked.sel.getRangeAt(0) !== picked.range) return;
    insertSelection(picked, paths);
  }, true);
  const addSelection = picked => {
    if (picked.images.some(img => img.replyQuery)) void quoteReplies(picked);
    else insertSelection(picked, picked.images.map(quoteImagePath));
  };
  log.addEventListener("contextmenu", event => {
    if (event.defaultPrevented || event.target.closest("input, textarea, [contenteditable]")) return;
    const picked = selection();
    const rows = picked ? [
      ["Copy", () => document.execCommand("copy"), "", `${MOD}C`],
      quoteMenuItem(() => {
        if (selection()?.range === picked.range) addSelection(picked);
      }),
    ] : [];
    // A file inside a selection gets both sets of actions in one menu.
    if (handleFileClick(event, rows)) return;
    if (!picked) return;
    event.preventDefault();
    popMenu(log, rows, "quote-menu", event);
  });
  document.addEventListener("keydown", e => {
    if (e.key !== " " || e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || composing(e)) return;
    if (held && e.repeat) { e.preventDefault(); return; }
    if (e.target.closest?.("#picture")) return;
    if (e.repeat || takesKeys(document.activeElement) || document.querySelector(".pop")) return;
    const picked = selection();
    if (!picked) return;
    e.preventDefault();
    held = true;
    addSelection(picked);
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

// Keep the selection in original image pixels, independent of the viewer's zoom and pan.
function pictureRegion(box, stage, img) {
  const frame = el("div", "picture-region");
  const { naturalWidth: w, naturalHeight: h } = img;
  let start, rect;
  const point = e => {
    const r = img.getBoundingClientRect();
    return {
      x: Math.round(w * Math.max(0, Math.min(1, (e.clientX - r.left) / r.width))),
      y: Math.round(h * Math.max(0, Math.min(1, (e.clientY - r.top) / r.height))),
    };
  };
  const paint = () => {
    if (!rect) return;
    const r = img.getBoundingClientRect(), s = stage.getBoundingClientRect();
    frame.style.left = `${r.left - s.left + rect.x * r.width / w}px`;
    frame.style.top = `${r.top - s.top + rect.y * r.height / h}px`;
    frame.style.width = `${rect.width * r.width / w}px`;
    frame.style.height = `${rect.height * r.height / h}px`;
    if (!frame.isConnected) stage.append(frame);
  };
  const clear = () => { start = rect = null; frame.remove(); };
  img.addEventListener("pointerdown", e => {
    if (e.button !== 1 && !(e.button === 0 && e.altKey)) return;
    e.preventDefault();
    e.stopPropagation(); // The stage would otherwise pan a zoomed image during Alt-drag.
    box.focus({ preventScroll: true });
    clear();
    start = point(e);
    img.setPointerCapture(e.pointerId);
  });
  const update = e => {
    if (!start || !img.hasPointerCapture(e.pointerId)) return;
    const { x, y } = point(e);
    const width = Math.abs(x - start.x), height = Math.abs(y - start.y);
    if (width && height) {
      rect = { x: Math.min(x, start.x), y: Math.min(y, start.y), width, height };
      paint();
    } else { rect = null; frame.remove(); }
  };
  img.addEventListener("pointermove", update);
  img.addEventListener("pointerup", e => { update(e); start = null; });
  img.addEventListener("lostpointercapture", () => { if (start) clear(); });
  const quote = path => {
    if (!rect) return path;
    const { x, y, width, height } = rect;
    const title = document.documentElement.lang === "zh-CN"
      ? "框选区域 (像素，左上角为原点)" : "Region (px, top-left origin)";
    return `${path}\n${w} × ${h} px\n${title}: x=${x}, y=${y}, width=${width}, height=${height}`;
  };
  return { paint, clear, quote };
}
