# T14 checkout / worktree / 分支 VCS 逻辑

- 状态：已完成
- 优先级：P4
- 参考源码：`checkout-draft.js`（598 行）、`checkout-bar.js`（425 行）、`worktree-form.js`（152 行）、`hg-draft.js`（208 行）、`branch-prefix.js`（29 行）、`reopen-checkout.js`（34 行）、`checkout-activity.js`（77 行）、`worktree-snapshot.js`（137 行）
- 目标模块：`crates/logic/src/workbench.rs`（或新模块 `checkout.rs`）、`state.rs`、`api.rs`

## 现状

`workbench.rs` 只有 `CheckoutChoice::parse_list` 与 `create_session_payload(worktree raw plan)`；前端大量分支/工作树选择、校验、计划生成逻辑未移植。

## 待完成

- [x] `checkout-draft.js` 纯逻辑：`treeName`、`matchingTrees`、`targets`、`branches`、`typedTarget`、`splitName`、`fullName`、`previewDirectory`、`directoryStatus`、`branchStatus`、`checkoutPlan`、`applySnapshot`、`sync`。
- [x] `checkout-bar.js`：分支不匹配检测（`checkBranch`/`showMismatch`）、分支比较（`branchComparison`）、选择器过滤/键盘逻辑。
- [x] `worktree-form.js` 字段校验与 `hg-draft.js` 的 Mercurial 草稿/书签逻辑；`branch-prefix.js` 分支前缀规则；`reopen-checkout.js` 重新打开检查。
- [x] `checkout-activity.js`、`worktree-snapshot.js` 的轮询/快照合并。
- [x] 对应 API：`/api/workbench/checkout-picker`、`checkout-plan` 等（以 `server.py` 实际路由为准）。
- [x] 测试：计划生成、目录/分支校验错误、快照合并。

## 验收

`cargo test --locked` 通过；VCS 计划输出与 `create_session_payload` 可衔接。

## 完成记录

- 新增 checkout.rs（分支/工作树命名、快照排序、checkout_plan）。
