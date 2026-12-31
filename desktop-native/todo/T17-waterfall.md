# T17 Waterfall 流加载与排序

- 状态：已完成
- 优先级：P4
- 参考源码：`src/freehand/web/waterfall.js`（701 行）
- 目标模块：`crates/logic/src/workbench.rs`、`state.rs`、`api.rs`

## 现状

已有 `FlowStage`、`FlowRow`、`group_lanes`、`flow_stop_label`、`Service::waterfall_flows/action`、`AppState::refresh_flows`；缺监听、`applyUpdates`、拖拽排序落点、增删与任务面板。

## 待完成

- [x] `load` / `watch`：初始加载、SSE/轮询更新与 `applyUpdates` 合并；`tasksChanged` 判定。
- [x] 流动作：`change(action, data)`、`add`、`remove`、`switchMenu`、`move(flow,id,stage,anchor,belowAnchor)` 的排序计算与请求体。
- [x] `taskPanel` / `info` / `describe` 数据拼装与 `syncComposer` 输入模式（水台锁定输入）。
- [x] 测试：分组、拖拽 before/after、更新合并、动作请求。

## 验收

`cargo test --locked` 通过；`/api/waterfall/flows` 与 `/api/waterfall/flows/{action}` 有端到端 scripted 测试。

## 完成记录

- 新增 waterfall.rs（lane 合并、NDJSON、move/switch/delete 负载、执行消息编辑器）。
