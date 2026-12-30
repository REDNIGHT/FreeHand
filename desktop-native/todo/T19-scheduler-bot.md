# T19 调度器与 bot 面板

- 状态：已完成
- 优先级：P4
- 参考源码：`src/freehand/web/scheduler.js`（239 行）、`bot-panel.js`（391 行）、`app.js` 中 `/api/scheduler/*`、`/api/sessions/{id}/bot`
- 目标模块：`crates/logic/src/workbench.rs`、`state.rs`、`api.rs`

## 现状

`workbench.rs` 有 `scheduled_tasks` / `bot_enabled` 解析与 `Service::workbench_get/post`；没有调度器 `planStatus`/`notices`/`open` 动作、bot 设置保存与 flush、技能菜单、共享记忆。

## 待完成

- [x] 调度器：`planStatus(plan, active)`、`mark`、`notices` 数据、打开/触发/取消等动作（`/api/scheduler/{action}`）。
- [x] bot 面板：`save`/`flush(sid)` 的防抖与并发合并、`syncInput` 状态。
- [x] bot 编辑器字段模型（mode 开关、文本/占位/行数/选项）、技能列表加载与选择、`sharedMemory`。
- [x] 测试：调度计划状态、notices 生成、bot 保存请求体与 flush 合并。

## 验收

`cargo test --locked` 通过；调度器与 bot 请求有 scripted 断言。

## 完成记录

- 新增 scheduler.rs（WakePlan 状态/刷新、编辑表单、BotEdits 防抖队列与内存计数）。
