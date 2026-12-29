"use strict";

// A confirmation belongs to the exact preview still in this conversation, never an old tab or a model reply.
let trimPreview = null;

function isTrimCommand(text) {
  return /^\/trim(?:\s|$)/i.test(text) && view.commands.some(c => c.name === "trim" && c.kind === "builtin");
}

function trimNote(text) {
  const node = el("div", "trim-note", text);
  node.setAttribute("role", "status");
  add(node);
  toBottom();
  return node;
}

function showTrimOffer({ text, plan }) {
  const node = trimNote(text);
  if (plan) node.classList.add("trim-offer");
  trimPreview = plan ? { session: view.session, node, plan } : null;
}

async function trimCommand(text) {
  if (view.sending) return;
  const { tr } = freehandI18n;
  const id = view.session;
  if (!id) { trimNote(tr("No conversation to trim.")); return; }
  if (view.images.length || view.files.length) {
    trimNote(tr("Remove attachments before sending /trim.")); return;
  }
  const analyze = isTrimCommand(text);
  const plan = trimPreview?.session === id && trimPreview.node.isConnected ? trimPreview.plan : null;
  trimPreview = null;
  if (!analyze && !plan) { trimNote(tr("No matching preview. Run /trim again.")); return; }
  view.sending = true;
  const progress = analyze ? tr("Analyzing history and file usage…")
    : text === "确认裁剪" ? tr("Checking the plan and verifying the result…") : tr("Cancelling trim…");
  const node = trimNote(`${text}\n${progress}`);
  try {
    const result = await api(at("trim"), analyze ? { text } : { text, plan });
    if (view.session !== id || !node.isConnected) return;
    if (result.plan) {
      node.remove();
      showTrimOffer(result);
    } else node.textContent = `${text}\n${result.text}`;
    toBottom();
  } catch (error) {
    node.textContent = `${text}\n${error.message}`;
  } finally { view.sending = false; }
}
