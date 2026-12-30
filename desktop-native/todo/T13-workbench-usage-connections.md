# T13 用量/限额、connections 与快照恢复

- 状态：已完成
- 优先级：P4
- 参考源码：`workbench.js` 的 `usageBuckets`、`planLimits`、`usageChart`、`modelRing`；`app.js` 中 `/api/workbench/limits`、`/api/workbench/connections`、`/api/workbench/connection`、`/api/workbench/restore`、`/api/warm-snapshot`
- 目标模块：`crates/logic/src/workbench.rs`、`models.rs`、`api.rs`、`state.rs`

## 现状

只有 `WorkbenchState` 基础字段与通用 `workbench_get/post`；用量统计、限额进度、模型费用环、连接列表与恢复接口没有模型。

## 待完成

- [x] `usageBuckets` / `usageChart`：按时间桶聚合用量与费用。
- [x] `planLimits` / `limits`：限额剩余百分比、重置时间与 ring 状态。
- [x] `workbench/connections`、`workbench/connection`（activate/保存/删除）模型与 Service 方法。
- [x] `workbench/restore` 快照恢复（`{session:null,id}`）与 `warm-snapshot`。
- [x] 测试：用量分桶边界、限额计算、连接列表解析、恢复请求体。

## 验收

`cargo test --locked` 通过；所有新增接口有 scripted server 断言。

## 完成记录

- 新增 usage.rs（用量分桶、图表布局、限额/连接与安装负载）。
