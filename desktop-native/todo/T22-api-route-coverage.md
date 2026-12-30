# T22 Service 路由覆盖补齐

- 状态：已完成
- 优先级：P0
- 参考源码：`src/freehand/server.py` 的全部 `GET`/`POST` 路由
- 目标模块：`crates/logic/src/api.rs`

## 现状

已有的 Service 方法覆盖 state/overview/sidebar/search/commands/models/settings/session/history/timeline/tool-output/session_action/create_session/trust/send/interrupt/unqueue/config/flag/workbench_get/post/save_workbench_state/waterfall/tree/events。以下路由还没有专属方法或完全缺失：

- `GET /api/ping`
- `GET /api/sessions/{id}/images/{name}`、`/queued-images/{name}`（二进制）、`/reply-image-path`
- `GET /api/sessions/{id}/file`、`file-info`、`file-preview`、`pdf`、`flow`、`context`、`export`
- `GET /api/sessions/{id}/models`、`/api/sessions/{id}/changes?commit=`
- `GET /api/mcp/tools`
- `POST /api/model-icons`、`/api/shutdown`、`/api/warm-snapshot`
- `POST /api/login`、`/api/provider`、`/api/logout`
- `POST /api/settings`（全局 key/value 与删除）、`/api/settings/open`
- `POST /api/projects`（list/load/rename）、`/api/additional-directories`、`/api/net-skills`
- `POST /api/scheduler/{action}`、`/api/waterfall/flows/{action}`（已有一元封装但需按动作列出）
- `POST /api/workbench/{name}` 的 `limits`/`connections`/`connection`/`restore`/`bootstrap.js` 等
- `POST /api/sessions/{id}/tree-delete-preview` 及 `reading-position` 等会话动作的显式方法

## 待完成

- [x] 按 `server.py` 路由逐条补齐 Service 方法（二进制响应单独处理，如 `Vec<u8>` + content-type）。
- [x] 统一错误语义：401/403 视为 stale（页面过期）、网络错误视为 gone，保留服务端 `error` 文本。
- [x] 为每条新增路由写 scripted server 请求断言测试。
- [x] 在 `api.rs` 顶部维护与 `server.py` 的对照表注释，避免再次遗漏。

## 验收

`cargo test --locked` 通过；`server.py` 中的路由都能在 `api.rs` 找到对应方法或明确说明由通用 `session_action` 覆盖。

## 完成记录

- api.rs 增加 server.py 路由对照表、缺失路由方法与 scripted 请求断言测试、stale/gone 判定。
