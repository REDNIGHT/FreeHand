# T02 Slash 命令、shell 与裁剪流程

- 状态：已完成
- 优先级：P1
- 参考源码：`app.js` 的 `send()`（约 6223 起：trim 命令、`!`/`!!` 前缀、`/` 命令、`runShell`、`runCommand`）、`command-chips.js`、`trim.js`
- 目标模块：`crates/logic/src/state.rs`、新模块 `command.rs` / `trim.rs`（或并入 `drafts.rs`）

## 现状

`send_text`/`send_draft` 直接把文本 POST 到 `/message`；`Service::commands` 只是裸请求；没有 slash 命令解析、shell 分流、裁剪流程。

## 待完成

- [x] 解析 `/` 命令与 `!`/`!!` shell 前缀：`!` 走 `POST /sessions/{id}/shell {command, share}`，`!!` 时 `share=false`；空命令给出错误。
- [x] `/` 命令：用 `/api/commands` 结果匹配已知命令并执行；未知命令保持原文发给模型；命令执行后回执与输入框清空规则对齐前端。
- [x] `isTrimCommand` / `trimNote` / 裁剪确认（`确认裁剪`、`取消裁剪`）对应的 `trim` 动作调用与提示状态。
- [x] `command-chips` 的非 DOM 逻辑：`commandProse`、`commandTokens`、`draftCommands`、`maskQuotes`、`messageText`（消息文本与命令元数据分离）、`draftTokens`。
- [x] 覆盖测试：`!`、`!!`、`/unknown`、`/known`、裁剪命令、带引号时拒绝 shell。

## 验收

`cargo test --locked` 通过；发送分流行为与 `app.js` 一致，请求体字段有断言。

## 完成记录

- 新增 command.rs；state.rs 分流 /命令、!!shell、/trim 预览与确认。
