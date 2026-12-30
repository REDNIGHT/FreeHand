# T15 合并目标与合并动作规则

- 状态：已完成
- 优先级：P4
- 参考源码：`src/freehand/web/merge-target.js`（448 行）
- 目标模块：`crates/logic/src/workbench.rs`（或新模块 `merge.rs`）、`state.rs`

## 现状

未移植。`aiMergeOption`、`mergeLabels`、`mainlineChoices`、`mergeActions`、`entriesFor`、`actionFor` 等合并目标判定都在 JS 中。

## 待完成

- [x] 纯函数：`aiMergeOption`、`mainlineIcon`、`mergeLabels`、`mergeSuccessNote`、`hgTargetFolder`、`hgTargetTitle`、`duplicateHgBookmarks`、`hgTargetLabel`、`inclusionTitle`。
- [x] 合并目标菜单与动作选择：`mainlineChoices`、`mergeActions`、`actionFor`、`entriesFor`（按 here/target/composer 分支）。
- [x] 合并读请求（`read(force)` / `update(s, apply)`）对应 API 与状态。
- [x] 测试：Git/Hg 各分支组合、重复书签、AI merge 开关、动作可达性。

## 验收

`cargo test --locked` 通过；动作决策表有单测覆盖。

## 完成记录

- 新增 merge.rs（合并标签/动作/target payload/入口列表）。
