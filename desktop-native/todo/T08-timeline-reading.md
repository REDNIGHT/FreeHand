# T08 时间线、时间线书签与阅读位置

- 状态：已完成
- 优先级：P2
- 参考源码：`src/freehand/web/timeline.js`（348 行）、`timeline-bookmarks.js`（79 行）、`reading-bookmark.js`（175 行）
- 目标模块：`crates/logic/src/history.rs`、新模块 `timeline.rs`（或 `reading.rs`）

## 现状

`ReadingBookmarks` 只保存/读取 anchor+offset 文件；`Service::timeline` 只是裸请求；没有时间线汇总、书签定位与“当前读到哪一轮”的计算。

## 待完成

- [x] 从 transcript/历史生成时间线摘要（用户问题、轮次、工具/折叠点），并支持跳转目标（turn n / 元素锚点）。
- [x] 时间线书签的插入/隐藏/高亮/滚动态（`interrupt`、`currentTurn`）非 DOM 状态与定位规则。
- [x] 阅读位置：`rememberReading` 的“最近可读锚点”选择、恢复滚动位置、与 `page.bookmark` 服务端字段互通。
- [x] 测试：多轮摘要、分页后书签保持、阅读位置保存/恢复。

## 验收

`cargo test --locked` 通过；时间线与阅读位置逻辑不依赖 DOM/GPUI。

## 完成记录

- 新增 timeline.rs（摘要、书签、阅读定位）。
