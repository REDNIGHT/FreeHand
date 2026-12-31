# T16 任务面板统计与 CRUD

- 状态：已完成
- 优先级：P4
- 参考源码：`src/freehand/web/task-panel.js`（436 行）
- 目标模块：`crates/logic/src/workbench.rs`、`state.rs`、`api.rs`

## 现状

`workbench.rs` 有 `TaskStatus`、`TaskItem::parse_list`；缺 `completionStats`、任务详情树、脏检查/离开确认、全部 CRUD 动作。

## 待完成

- [x] `completionStats`：完成任务数、重复项、归档有效数等统计规则。
- [x] 任务详情字段（时间/状态/描述/子项）解析与编辑草稿脏检查（`dirty`、`confirmLeave`）。
- [x] 任务 CRUD 请求封装（`/api/sessions/{id}/task-panel` 的 action 与字段，以 `task-panel.js:171` 为准）。
- [x] 任务与 waterfall/task-changed 事件联动（供 T17 使用）。
- [x] 测试：统计边界、脏检查、CRUD 请求体。

## 验收

`cargo test --locked` 通过；`TaskItem` 增加字段后旧测试保持通过。

## 完成记录

- 新增 tasks.rs（任务面板统计、过滤排序、编辑器 patch/脏检查、保存回填）。
