# T12 工作台 Git/Hg 面板与 changes 动作

- 状态：已完成
- 优先级：P4
- 参考源码：`src/freehand/web/panels.js`（791 行：`refresh`、`runGit`、`commitMessage`、`editScripts`、`runScript`、`switchBranch`、`switchWorktree`、`trustShare`）、`workbench.js` 的 git/hg 面板逻辑（`gitCleanupDraft`、`hgCleanupDraft`、`checkoutPanel`、`hgPanel` 等）
- 目标模块：`crates/logic/src/workbench.rs`、`state.rs`、`api.rs`

## 现状

`workbench.rs` 只有 `ChangesState`/`parse_unified_diff`/`revert_payload` 等数据模型；`AppState::refresh_changes` 已能拉 `GET /sessions/{id}/changes`。`panels.js`/`workbench.js` 里的动作编排未移植。

## 待完成

- [x] `panels.js` 的 `refresh` 合并逻辑（changes/tasks/summary 并行加载、initial/pr 参数、错误状态）。
- [x] Git 动作封装：status/diff/stage/unstage/commit/discard/stash/checkout/branch/PR 等（先盘点 `runGit` 与 `workbench.js` 实际 action 名，逐一列出）。
- [x] `commitMessage` 生成、`editScripts`/`runScript`（项目脚本读写与执行）、`trustShare`（共享目录信任流程）。
- [x] `switchWorktree` / `switchBranch`（含冲突/脏工作区确认数据）。
- [x] cleanup draft（`gitCleanupDraft` / `hgCleanupDraft` / `worktreeCleanupDraft`）的数据模型与预览请求。
- [x] 测试：每个动作的请求体/响应合并；changes 刷新状态。

## 验收

`cargo test --locked` 通过；动作清单在任务完成时回填到本文件。

## 完成记录

- 新增 gitops.rs（GIT_ACTIONS 共 24 个动作的 payload 校验与 UI 动作映射）；动作清单见 gitops.rs。
