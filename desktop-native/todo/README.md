# Freehand Rust 逻辑层复刻 TODO

后续推进逻辑层复刻时，从本目录挑任务继续工作。每个文件是一个独立任务，完成后勾选清单、把「状态」改为已完成并提交。

## 扫描结论（2026-12-30）

- 已用 `rust-anything analyze .` 扫描仓库：它只把 Python 包识别为迁移单元（132 个源文件 / 9 个单元，全部是 `src/freehand/` 后端），且报告 `0 UI files`，看不到 `src/freehand/web/*.js`。按既定三层约定，**Python 后端继续复用、不重写**，所以这些单元不进入本 todo。
- 逻辑层是否完整，改以 `src/freehand/web/*.js`（约 6 万行，含 locale）对照 `desktop-native/crates/logic/src/` 逐文件核查得出。
- 当前逻辑层已覆盖 P0–P5 的主干：HTTP/SSE 客户端、事件折叠、64 轮历史窗口与翻页、发消息/排队/取消排队、drafts/偏好同步、侧边栏排序与未读、会话树折叠、模型选择、工作台数据模型、基础 Markdown 解析；45 个测试 + 真实守护进程集成测试通过。
- **结论：T01–T23 已全部完成并提交。** 逻辑层覆盖 `web/*.js` 的非 DOM 逻辑；显示层（GPUI）与 Python 后端不在本批范围。

## 任务索引

| 编号 | 优先级 | 主题 | 主要参考 |
| --- | --- | --- | --- |
| [T01](T01-session-actions.md) | P1 | 会话写操作封装（rewind/undo/branch/delete/answer 等） | `app.js`, `server.py` |
| [T02](T02-slash-shell-trim.md) | P1 | Slash 命令、`!`/`!!` shell、裁剪流程、command-chips 解析 | `app.js`, `command-chips.js`, `trim.js` |
| [T03](T03-text-quotes-references.md) | P1 | 文本引用、quotes 语法与发送 references 载荷 | `text-quotes.js`, `app.js` |
| [T04](T04-drafts-attachments-storage.md) | P1 | 草稿持久化结构、图片预算/读取、`state.js` 回执同步 | `app.js`, `state.js` |
| [T05](T05-event-stream-parity.md) | P0 | SSE 事件类型与语义补齐（含问题/回答、context_edit） | `app.js::showEvent` |
| [T06](T06-history-update-external.md) | P0 | 历史增量更新、external/缺口与分页边界 | `history-update.js`, `history-window.js` |
| [T07](T07-session-open-reconnect.md) | P0 | 会话打开恢复（restore/cancel）与服务器重连 | `session-open.js`, `app.js` |
| [T08](T08-timeline-reading.md) | P2 | 时间线、时间线书签与阅读位置计算 | `timeline.js`, `timeline-bookmarks.js`, `reading-bookmark.js` |
| [T09](T09-session-info-models-connections.md) | P3 | 会话设置编辑、模型/连接选择与 provider 登录 | `session-info.js`, `app.js` |
| [T10](T10-sidebar-paging.md) | P2 | 侧边栏分页/搜索状态机与增量刷新 | `app.js` |
| [T11](T11-tree-actions.md) | P2 | 会话树动作：新建/删除/拖拽重排/空节点 | `conversation-tree.js` |
| [T12](T12-workbench-git-changes.md) | P4 | 工作台 Git/Hg 面板与 changes 动作 | `panels.js`, `workbench.js` |
| [T13](T13-workbench-usage-connections.md) | P4 | 用量/限额/模型环、connections 与快照恢复 | `workbench.js`, `app.js` |
| [T14](T14-checkout-worktree-vcs.md) | P4 | checkout/worktree 选择、分支与 worktree 计划 | `checkout-*.js`, `worktree-*.js`, `hg-draft.js`, `branch-prefix.js` |
| [T15](T15-merge-target.md) | P4 | 合并目标与合并动作规则 | `merge-target.js` |
| [T16](T16-task-panel.md) | P4 | 任务面板统计、脏检查与 CRUD | `task-panel.js` |
| [T17](T17-waterfall.md) | P4 | Waterfall 流加载/监听/排序/增删/任务面板 | `waterfall.js` |
| [T18](T18-terminal.md) | P4 | 终端屏幕模型、按键输入与终端 API | `terminal.js` |
| [T19](T19-scheduler-bot.md) | P4 | 调度器状态/动作与 bot 面板设置 | `scheduler.js`, `bot-panel.js` |
| [T20](T20-project-panel-rules.md) | P2 | 项目面板/项目规则/项目初始化与 MCP 设置 | `project-panel.js`, `project-rules.js`, `project-init.js`, `app.js` |
| [T21](T21-markdown-extended.md) | P5 | Markdown 扩展：TeX 数学、高亮、diff、链接/文件图标 | `md.js` |
| [T22](T22-api-route-coverage.md) | P0 | Service 路由覆盖补齐（文件/图片/导出/设置登录等） | `server.py`, `api.rs` |
| [T23](T23-app-helpers.md) | P5 | 纯工具函数（路径、格式化、令牌预览、错误语义） | `app.js` |

## 不在逻辑层 todo 范围内

- `locale-*.js`、`i18n.js` 的界面文案与翻译（显示层/后续单独处理）。
- 纯 DOM/CSS/动效模块：`pen.js`、`welcome-motion.js`、`splash.js`、`animation-preview.js`、`file-icons.js` 的图标绘制等。
- Python 后端 `src/freehand/`（继续复用 `freehand web`，不重写）。
- GPUI 显示层（`desktop-native/crates/app`），等逻辑层补齐后再做。

## 约定

- 每个任务开始前先读对应参考源码和 `desktop-native/crates/logic/src/` 现状，避免重复实现。
- 行为以 `src/freehand/web/*.js` 与 `src/freehand/server.py` 为准；新增/修改行为要配测试。
- 完成后在任务文件勾选条目、更新「状态」，并 `git commit`（自动提交，无需等待指令）。
