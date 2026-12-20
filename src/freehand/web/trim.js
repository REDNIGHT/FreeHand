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
  const id = view.session;
  if (!id) { trimNote("当前没有可裁剪的对话。"); return; }
  if (view.images.length || view.files.length) { trimNote("请先移除输入框的附件，再单独发送裁剪命令。"); return; }
  const analyze = isTrimCommand(text);
  const plan = trimPreview?.session === id && trimPreview.node.isConnected ? trimPreview.plan : null;
  trimPreview = null;
  if (!analyze && !plan) { trimNote("没有匹配的待确认方案，请重新输入 /trim。"); return; }
  view.sending = true;
  const progress = analyze ? "正在独立分析历史和文件占用…"
    : text === "确认裁剪" ? "正在复核方案并验证裁剪结果…" : "正在取消裁剪…";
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
