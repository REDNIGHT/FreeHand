"use strict";

// Static English captions are translated by the same UI catalog as the rest of the menu.
const commandNames = {
  "/new": "New conversation", "/model": "Model", "/effort": "Reasoning", "/diff": "Changes", "/undo": "Undo",
  "/rewind": "Rewind", "/context": "Context", "/rename": "Rename", "/export": "Export", "/copy": "Copy",
  "/pin": "Pin", "/archive": "Archive", "/mcp": "MCP", "/skills": "Skills", "/add-dir": "Add a folder",
  "/remove-dir": "Remove folder", "/login": "Sign in", "/settings": "Settings", "/help": "Help",
  "/acceptance": "Acceptance testing", "/architecture": "Architecture", "/build": "Build and versioning",
  "/cleanup": "Cleanup", "/commit": "Commit", "/debug": "Debugging", "/dispatch": "Task dispatch",
  "/docs": "Documentation", "/handoff": "Handoff", "/impact": "Impact analysis", "/init": "Initialization",
  "/investigate": "Investigation and analysis",
  "/logic-review": "Logic review", "/merge": "Merge", "/optimize": "Performance optimization", "/plan": "Plan",
  "/qa": "Exploratory testing", "/refactor": "Refactoring", "/regression": "Regression check",
  "/release-check": "Release check", "/review": "Code review",
  "/simple-design": "Simple design", "/simplify": "Code simplification", "/skill-create": "Skill creation",
  "/tdd": "Test-driven development", "/test": "Testing", "/test-review": "Test review",
  "/ui-polish": "UI polish", "/verify": "Verification",
  "/wait": "Wait", "/worktree": "Worktree",
};

function commandDetail(key, description, builtin) {
  const detail = el("span", "d");
  const name = builtin && commandNames[key];
  if (name) detail.append(el("strong", "command-name", name), ": ");
  if (!builtin) detail.classList.add("raw");
  detail.append(description);
  return detail;
}

// Keep the refresh action outside the scrollable listbox and its keyboard selection.
function commandMenuHeader(menu, prefix, refresh) {
  menu.parentElement.querySelector(".command-menu-header")?.remove();
  if (!prefix) return;
  const { tr } = window.freehandI18n;
  const bar = el("div", "command-menu-header");
  const label = el("span");
  if (!menu.childElementCount) label.append("No matches");
  else if (prefix === "//") label.append("Network skills");
  else label.append("Commands", " · ", "Skills");
  bar.append(label);
  bar.dataset.prefix = prefix;
  const button = el("button", "icon command-refresh");
  button.type = "button";
  button.title = tr("Refresh");
  button.setAttribute("aria-label", button.title);
  button.append(icon("refresh"));
  bar.onmousedown = event => event.preventDefault();  // Keep the caret and avoid autosaving a memory on blur.
  button.onclick = async () => {
    button.disabled = true;
    try { await refresh(); }
    catch (e) { toast(e.message); }
    finally { button.disabled = false; }
  };
  bar.append(button);
  menu.before(bar);
}

// Match usercommands.prose/TOKEN without moving the caret offsets of the surrounding text.
function commandProse(text) {
  if (!text.includes("`") && !text.includes("~~~")) return text;
  let fence = "", ticks = "";
  return text.split("\n").map(line => {
    if (fence) {
      const marker = line.trim();
      if (marker.startsWith(fence) && !marker.replaceAll(fence[0], "")) fence = "";
      return " ".repeat(line.length);
    }
    const opener = line.match(/^\s*(`{3,}|~{3,})/);
    if (opener) {
      fence = opener[1];
      ticks = "";
      return " ".repeat(line.length);
    }
    return line.split(/(`+)/).map((part, i) => {
      if (i % 2) ticks = ticks === part ? "" : ticks || part;
      else if (ticks) return " ".repeat(part.length);
      return part;
    }).join("");
  }).join("\n");
}

function commandTokens(text, kinds) {
  const tokens = [];
  const pattern = /(?<!\S)\/(\/(?:[\w-]+\/)?[a-z0-9][\w-]*|[a-z0-9][\w-]{0,39})(?=\s|$)/gi;
  for (const match of commandProse(text).matchAll(pattern)) {
    const name = match[1].toLowerCase(), kind = kinds.get(name);
    if (kind) tokens.push({name, kind, start: match.index, end: match.index + match[0].length});
  }
  return tokens;
}

function draftCommands(text) {
  if (!text.includes("/") || text.trimStart().startsWith("!") || /^\s+\//.test(text)) return [];
  const kinds = new Map(view.commands.map(c => [c.name, c.kind]));
  if (text.includes("//")) {
    for (const c of window.freehandNetSkills.commands || []) kinds.set("/" + c.name.toLowerCase(), "skill");
  }
  return commandTokens(text, kinds).filter(t => t.name !== "wait" || t.kind !== "builtin" || !t.start);
}

// Hide quoted slashes and Markdown fences without shifting any offsets in the original message.
function maskQuotes(text, quotes) {
  let masked = "", offset = 0;
  for (const q of quotes) {
    masked += text.slice(offset, q.start) + "x".repeat(q.end - q.start);
    offset = q.end;
  }
  return masked + text.slice(offset);
}

function draftTokens() {
  const quotes = draftQuotes(input.value);
  const commands = draftCommands(maskQuotes(input.value, quotes));
  return [...quotes, ...commands].sort((a, b) => a.start - b.start);
}

function messageText(cls, text, command) {
  const node = el("span", cls);
  const refs = conversationRefs(text);
  if (!command && !refs.length && !text.includes("<q>")) { node.textContent = text; return node; }
  const quotes = Array.from(text.matchAll(quoteMarkup), m => ({
    start: m.index, end: m.index + m[0].length, raw: quoteSource(m[1]),
  })).concat(refs).sort((a, b) => a.start - b.start);
  command ||= {};
  // Older journals recorded only the leading command and the names of additional skills.
  const kinds = new Map(Object.entries(command.kinds || {}));
  if (command.name) kinds.set(command.name, command.kind);
  for (const name of command.inline || []) kinds.set(name, "skill");
  const commands = commandTokens(maskQuotes(text, quotes), kinds)
    .filter(t => !command.name || !t.start || command.inline?.includes(t.name));
  let offset = 0;
  for (const token of [...quotes, ...commands].sort((a, b) => a.start - b.start)) {
    node.append(text.slice(offset, token.start));
    if (token.items) {
      for (const item of token.items) node.append(view.treeUI.chip(item));
    } else if (token.raw !== undefined) {
      const quote = el("span", "quote-chip");
      quote.append(el("span", "raw", quoteLabel(token.raw)));
      quote.dataset.quote = token.raw;
      bindQuote(quote, token.raw);
      node.append(quote);
    } else {
      const chip = el("span", "conversation-chip command-chip");
      const label = el("span", "reference"), skill = token.kind === "skill";
      label.append(icon(skill ? "skill" : "terminal"), el("span", "", text.slice(token.start, token.end)));
      chip.title = skill ? "Skill" : token.kind === "builtin" ? "Built-in command" : "Command";
      chip.append(label);
      node.append(chip);
    }
    offset = token.end;
  }
  node.append(text.slice(offset));
  return node;
}

// Selectable spans keep the drag-to-quote gesture available in sent messages.
function bindQuote(label, raw, conversation, caret) {
  label.tabIndex = 0;
  label.setAttribute("role", "button");
  label.setAttribute("aria-expanded", "false");
  if (caret !== undefined) label.onmousedown = event => event.preventDefault();
  label.onclick = event => {
    const sel = getSelection();
    if (event.detail && !sel.isCollapsed && sel.containsNode(label, true)) return;
    event.preventDefault();
    if (caret !== undefined) {
      input.focus({ preventScroll: true });
      input.setSelectionRange(caret, caret);
    }
    showQuoteDetail(label, raw, conversation, !event.detail);
  };
  label.onkeydown = event => {
    if (event.defaultPrevented || (event.key !== "Enter" && event.key !== " ")) return;
    event.preventDefault();
    label.click();
  };
}

function showQuoteDetail(anchor, raw, conversation, keyboard) {
  if (toggleMenuClosed(anchor)) return;
  closeMenus();
  view.menuFrom = anchor;
  anchor.setAttribute("aria-expanded", "true");
  const card = el("div", "pop draft-quote-detail");
  card.append(el("div", "raw", raw));
  if (conversation) {
    const open = el("button", "quote-open", freehandI18n.tr("Open"));
    open.type = "button";
    open.append(icon("chev"));
    open.onclick = guard(() => { closeMenus(); return openSession(conversation); });
    card.append(open);
  } else previewQuoteImage(card, raw);
  document.body.append(card);
  const box = anchor.getBoundingClientRect();
  const above = box.top >= innerHeight - box.bottom;
  card.style.maxHeight = `${Math.min(360, (above ? box.top : innerHeight - box.bottom) - 16)}px`;
  const left = Math.min(Math.max(8, box.left), innerWidth - card.offsetWidth - 8);
  card.style.left = `${left}px`;
  // Anchor the near edge so an image finishing its load grows away from the label.
  if (above) card.style.bottom = `${innerHeight - box.top + 8}px`;
  else card.style.top = `${box.bottom + 8}px`;
  growFrom(card, box, left, !above);
  watchMenu(card, anchor);
  if (keyboard) card.querySelector("button")?.focus({ preventScroll: true });
}

// The textarea owns the selection, clipboard, IME and undo stack. Only paint backgrounds over its tokens.
function drawCommandMarks() {
  if (/(?<!\S)\/\/[\w-]/.test(input.value) && !window.freehandNetSkills.commands) {
    window.freehandNetSkills.load().then(() => { if (window.freehandNetSkills.commands) drawCommandMarks(); });
  }
  const marks = $("command-marks"), tokens = draftTokens();
  if (marks.contains(view.menuFrom)) closeMenus();
  marks.hidden = !tokens.length;
  marks.replaceChildren();
  if (!tokens.length) return;
  const style = getComputedStyle(input);
  marks.style.font = style.font;
  marks.style.lineHeight = style.lineHeight;
  marks.style.width = `${input.clientWidth}px`;
  let offset = 0;
  for (const token of tokens) {
    const name = input.value.slice(token.start, token.end);
    const mark = el("span", "command-chip " + token.kind);
    if (token.raw) {
      if (token.conversation) mark.dataset.conversation = token.conversation;
      const label = el("span", "", name);
      bindQuote(label, token.raw, token.conversation, token.end);
      mark.append(label);
    } else mark.textContent = name;
    const remove = el("button", "icon");
    remove.type = "button";
    remove.title = token.raw ? freehandI18n.tr("Remove reference") : freehandI18n.tr("Remove $1", name);
    remove.setAttribute("aria-label", remove.title);
    remove.append(icon("close"));
    remove.onmousedown = e => e.preventDefault();
    remove.onclick = () => deleteCommand(token);
    mark.append(remove);
    marks.append(input.value.slice(offset, token.start), mark);
    offset = token.end;
  }
  marks.append(input.value.slice(offset) + "\u200b");
  marks.scrollTop = input.scrollTop;
}

function replaceInputRange(start, end, text) {
  input.focus();
  input.setSelectionRange(start, end);
  if (!document.execCommand(text ? "insertText" : "delete", false, text)) {
    input.setRangeText(text, start, end, "end");
    input.dispatchEvent(new Event("input", {bubbles: true}));
  }
  hidePopup();
}

function deleteCommand(token) {
  replaceInputRange(token.start, token.end + (input.value[token.end] === " " ? 1 : 0), "");
}

function backspaceCommand(event) {
  const at = input.selectionStart;
  if (!["Backspace", "Delete"].includes(event.key) || at !== input.selectionEnd
      || event.metaKey || event.ctrlKey || event.altKey) {
    return false;
  }
  const token = event.key === "Delete" ? draftQuotes(input.value).find(t => t.start === at)
    : draftTokens().find(t => t.end === at || (t.end + 1 === at && input.value[t.end] === " "));
  if (!token) return false;
  event.preventDefault();
  deleteCommand(token);
  return true;
}
