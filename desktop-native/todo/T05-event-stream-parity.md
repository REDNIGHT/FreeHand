# T05 SSE 事件与语义补齐

- 状态：已完成
- 优先级：P0
- 参考源码：`app.js` 的 `showEvent`（约 2309–2630，全部 `case` 分支）、`src/freehand/extensions/history.py`
- 目标模块：`crates/logic/src/transcript.rs`、`state.rs`、`model.rs`

## 现状

Rust 已处理 user/assistant/text/reasoning/thought/tool_*/shell/turn_end/retry/hello/external/title/flags/stored_images/stop 等主干事件；以下事件在 `showEvent` 中存在但 Rust 未处理或仅落入未知分支：

`deleted`、`waterfall`、`waterfall_changed`、`waterfall_queue`、`shared`、`turn_resume`、`compaction_start`、`context_edit`、`changes`、`interrupt`、`transport_fallback`；`questions`/`answer` 状态也缺失。

## 待完成

- [x] 逐条补齐上述事件的 `Transcript`/`AppState` 处理（含 `state` 字段更新、错误提示与 `problem` 语义）。
- [x] `questions` 列表与回答状态：收到问题事件时保存问题，`answer` 后更新/清除，支持重新打开已回答问题。
- [x] `context_edit` / `compaction_start` / `compaction` 在 transcript 中的展示条目（块/分隔/摘要）。
- [x] `changes` / `waterfall*` 事件驱动 `WorkbenchState` 局部更新。
- [x] `deleted` 清空当前会话；`shared` / `transport_fallback` 更新状态与提示。
- [x] 对每个新增事件各加一条 transcript/state 测试，断言与 `showEvent` 行为一致。

## 验收

`app.js` `showEvent` 的每个 `case` 在 Rust 中都有一一对应处理或明确注释；`cargo test --locked` 通过。

## 完成记录

- transcript.rs/state.rs 补齐全部事件分支与 questions/deleted/shared 等状态。
