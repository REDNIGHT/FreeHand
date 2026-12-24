"use strict";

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
  for (const match of commandProse(text).matchAll(/(?<!\S)\/([a-z0-9][a-z0-9_-]{0,39})(?=\s|$)/gi)) {
    const name = match[1].toLowerCase(), kind = kinds.get(name);
    if (kind) tokens.push({name, kind, start: match.index, end: match.index + match[0].length});
  }
  return tokens;
}

function draftTokens() {
  if (!input.value.includes("/") || input.value.trimStart().startsWith("!") || isTrimCommand(input.value.trim())) {
    return [];
  }
  const kinds = new Map(view.commands.filter(c => !(c.name === "trim" && c.kind === "builtin"))
    .map(c => [c.name, c.kind]));
  return commandTokens(input.value, kinds).filter(t => t.name !== "wait" || t.kind !== "builtin" || !t.start);
}

function messageParts(entry) {
  const refs = view.treeUI.split(entry.text);
  return {...splitMessageFiles(refs.text), refs: refs.items,
    chips: refs.items.length ? view.treeUI.chips(refs.items) : null};
}

function messageText(cls, text, command) {
  const node = el("span", cls);
  if (!command) { node.textContent = text; return node; }
  // Older journals recorded only the leading command and the names of additional skills.
  const kinds = new Map(Object.entries(command.kinds || {}));
  if (command.name) kinds.set(command.name, command.kind);
  for (const name of command.inline || []) kinds.set(name, "skill");
  let offset = 0;
  for (const token of commandTokens(text, kinds)) {
    if (command.name && token.start && !command.inline?.includes(token.name)) continue;
    const chip = el("span", "conversation-chip command-chip");
    const label = el("span", "reference"), skill = token.kind === "skill";
    label.append(icon(skill ? "skill" : "terminal"), el("span", "", text.slice(token.start, token.end)));
    chip.title = skill ? "Skill" : token.kind === "builtin" ? "Built-in command" : "Command";
    chip.append(label);
    node.append(text.slice(offset, token.start), chip);
    offset = token.end;
  }
  node.append(text.slice(offset));
  return node;
}

// The textarea owns the selection, clipboard, IME and undo stack. Only paint backgrounds over its tokens.
function drawCommandMarks() {
  const marks = $("command-marks"), tokens = draftTokens();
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
    const mark = el("span", "command-chip " + token.kind, name);
    const remove = el("button", "icon");
    remove.type = "button";
    remove.title = `Remove ${name}`;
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
  if (event.key !== "Backspace" || at !== input.selectionEnd || event.metaKey || event.ctrlKey || event.altKey) {
    return false;
  }
  const token = draftTokens().find(t => t.end === at || (t.end + 1 === at && input.value[t.end] === " "));
  if (!token) return false;
  event.preventDefault();
  deleteCommand(token);
  return true;
}
