"use strict";

// Only the leading invocation is an attachment in the composer. On the wire it stays ordinary slash text.
function draftCommand() {
  return view.files.find(file => file.command);
}

function commandText(text = input.value) {
  const prefix = draftCommand()?.prefix;
  return prefix ? prefix + text : text;
}

function removeCommand() {
  const file = draftCommand();
  if (!file) return;
  view.files.splice(view.files.indexOf(file), 1);
  drawThumbs();
  grow();
  input.focus();
}

function commandChip(command, removable = false) {
  const chip = el("span", "conversation-chip command-chip");
  const label = el("span", "reference"), skill = command.kind === "skill";
  const name = `/${command.name}`;
  label.append(icon(skill ? "skill" : "terminal"), el("span", "", name));
  const detail = view.commands.find(c => c.name === command.name && c.kind === command.kind)?.description;
  chip.title = [name, skill ? "Skill" : command.kind === "builtin" ? "Built-in command" : "Command", detail]
    .filter(Boolean).join("\n");
  chip.append(label);
  if (removable) {
    const remove = el("button", "icon");
    remove.type = "button";
    remove.title = `Remove ${name}`;
    remove.setAttribute("aria-label", remove.title);
    remove.append(icon("close"));
    remove.onclick = removeCommand;
    chip.append(remove);
  }
  return chip;
}

// Never infer a sent message's command from today's menu. A template may have changed or disappeared.
function commandParts(text, command) {
  const match = text.match(/^\/(\S+)(?:\s+|$)/);
  if (!command || match?.[1].toLowerCase() !== command.name) return {text};
  return {text: text.slice(match[0].length), prefix: match[0], command};
}

function editableCommand(text, command) {
  const name = text.match(/^\/(\S+)(?:\s+|$)/)?.[1].toLowerCase();
  if (!command && name && !isTrimCommand(text)) command = view.commands.find(c => c.name === name);
  const parts = commandParts(text, command);
  if (!parts.command) return {text};
  const prefix = /\s$/.test(parts.prefix) ? parts.prefix : parts.prefix + " ";
  return {text: parts.text, file: {command: {name, kind: command.kind}, prefix}};
}

function messageParts(entry) {
  const refs = view.treeUI.split(entry.text);
  const parts = commandParts(refs.text, entry.command);
  const commands = parts.command ? [parts.command] : [];
  // Consecutive skill invocations share the row. Mentions in prose stay in their original sentence.
  while (parts.command?.inline?.length) {
    const match = parts.text.match(/^\/(\S+)(?:\s+|$)/);
    const name = match?.[1].toLowerCase();
    if (!parts.command.inline.includes(name)) break;
    commands.push({name, kind: "skill"});
    parts.text = parts.text.slice(match[0].length);
  }
  const chips = commands.length || refs.items.length ? view.treeUI.chips(refs.items) : null;
  if (commands.length) chips.prepend(...commands.map(c => commandChip(c)));
  return {...splitMessageFiles(parts.text), refs: refs.items, chips, commands};
}
