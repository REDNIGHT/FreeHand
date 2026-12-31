# T07 会话打开恢复与重连

- 状态：已完成
- 优先级：P0
- 参考源码：`src/freehand/web/session-open.js`（69 行）、`app.js` 的 `watchServer` / `reloadCurrentSession` / `loadOverview`
- 目标模块：`crates/logic/src/state.rs`、`api.rs`

## 现状

`AppState::open_session` 只做一次 `GET /sessions/{id}?page=recent`；没有 `restoring=1`、打开请求取消/竞态保护、服务器重连后的 `/api/ping` 恢复流程。

## 待完成

- [x] `open_session` 支持 `restore` 参数（带 `&restore=1`）用于断线恢复。
- [x] 打开请求的请求代次/取消语义（`markOpening`/`cancelSessionOpen`），旧请求返回时不覆盖新选择。
- [x] `unloaded` 项目处理：返回明确状态供上层切换项目视图并触发 `projects/load` 重载。
- [x] 重连流程：SSE 关闭后 `GET /api/ping` 探测，成功则 `reloadCurrentSession`，失败按 3 秒退避并给提示（与 `watchServer` 一致）。
- [x] 测试：慢请求竞态、restore 查询参数、ping 成功/失败路径。

## 验收

`cargo test --locked` 通过；请求 URL 与状态变化有断言。

## 完成记录

- state.rs open_session_inner/restore/cancel_open/unloaded/ping_and_recover。
