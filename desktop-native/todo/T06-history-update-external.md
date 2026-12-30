# T06 历史增量更新与 external/翻页边界

- 状态：已完成
- 优先级：P0
- 参考源码：`src/freehand/web/history-update.js`（139 行）、`src/freehand/web/history-window.js`（除已移植的 `recentPage` 外）
- 目标模块：`crates/logic/src/history.rs`、`state.rs`

## 现状

已有 `recent_page`、`merge_older`、`trim_to_window`、`needs_older`；`apply_event("external")` 目前直接整段替换 history，不区分“同一页更新/追加尾部/替换最近页/替换最后回答”等情形。

## 待完成

- [x] 移植 `replaceRecentPage`、`replaceLastAnswer`、`mergeExternalPage`、`appendExternal`、`updateExternalHistory` 的选择与合并规则。
- [x] 移植 `advanceHistory`、`foldPagedTurn`、`recentTranscript` 的分页/折叠语义。
- [x] 处理 `range.gap`、live cursor、`page.before` / `page.after` 边界与“翻页失败可重试”状态。
- [x] external 事件只更新变化部分，保留本地 live 尾与流状态；与 `hello` 快照替换区分。
- [x] 测试：替换最近页、替换最后回答、追加尾部、外部大改、gap 前进/后退、重复 cursor。

## 验收

上述 5 个 `history-update.js` 函数在 Rust 中有对应实现与测试；`cargo test --locked` 通过。

## 完成记录

- history.rs 实现 range/gap、replace_recent_page/merge_external_page/update_external_history/fold_paged_turn。
