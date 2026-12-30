# T01 会话写操作封装

- 状态：已完成
- 优先级：P1
- 参考源码：`src/freehand/web/app.js`（rewind/undo/branch/title/flag/answer/delete/shell 等调用点）、`src/freehand/server.py`（会话 POST 路由与 `expected_cwd` 校验）
- 目标模块：`crates/logic/src/state.rs`、`crates/logic/src/api.rs`

## 现状

`Service::session_action` 是通用 POST 入口，`AppState` 只封装了 message/interrupt/unqueue/config/flag/task 少量动作；`workbench::rewind_payload` 已有但未接入状态层。

## 待完成

- [x] 封装会话动作：`rewind`、`undo`、`revert-files`、`put-back`、`branch`、`title`、`delete`、`answer`、`shell`、`task-panel`、`bot`、`trim`、`resume`、`find-tools`、`rewind-preview`。
- [x] 带 `expected_cwd` 的动作在本地先做一致性校验（不一致返回 409 语义错误，不发送请求）。
- [x] `title` / `flag` / `delete` 成功后同步 overview 行与选中状态（删除当前会话后清空选中与 transcript）。
- [x] `answer` 成功后同步 `questions` 状态（与 T05 联动）。
- [x] 为每个动作补 scripted server 测试，核对请求体字段名与真实前端一致。

## 验收

`cargo test --locked` 通过；新增动作至少各有一条请求体断言；删除当前会话后 `AppState` 不残留旧 transcript。

## 完成记录

- state.rs 会话动作已接入并带测试（rewind/undo/revert/put-back/branch/delete/answer/shell/resume/find-tools 等）。
