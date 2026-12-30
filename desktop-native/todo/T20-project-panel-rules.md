# T20 项目面板、项目规则与初始化

- 状态：已完成
- 优先级：P2
- 参考源码：`src/freehand/web/project-panel.js`（188 行）、`project-rules.js`（201 行）、`project-init.js`（130 行）、`app.js` 中 `/api/projects/*`、`/api/additional-directories`、`/api/net-skills`、`/api/mcp`、`/api/settings/open`
- 目标模块：新模块 `crates/logic/src/project.rs`（或 `workbench.rs`）、`state.rs`、`api.rs`

## 现状

`Service` 只有 `sidebar`/`trust`，没有项目加载/重命名/隐藏、项目设置、additional directories、项目规则文件读写、MCP server 配置、net-skills 管理。

## 待完成

- [x] 项目面板：`select`/`open`、项目设置读取/保存、additional folders 增删、sources、分支过滤。
- [x] 项目规则：`load`/`save`/`importFile`/`organize`/`edit` 的校验与文件读写。
- [x] 项目初始化（`project-init.js`：检测项目类型、初始化配置/规则文件）。
- [x] 设置/全局接口：`/api/settings`（key 白名单与 null 删除）、`/api/settings/open`、`/api/mcp`（解析 command_line/pairs_line、保存/移除）、`/api/mcp/tools`、`/api/net-skills`、`/api/projects`（load/rename/list）、`/api/additional-directories`。
- [x] 测试：规则保存/导入、additional directories 增删、MCP 参数解析、设置白名单。

## 验收

`cargo test --locked` 通过；所有新增接口有 scripted server 断言。

## 完成记录

- 新增 project.rs（设置白名单、MCP 解析、项目规则校验、项目初始化表单）。
