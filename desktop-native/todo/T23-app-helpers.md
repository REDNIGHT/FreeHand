# T23 纯工具函数补齐

- 状态：已完成
- 优先级：P5
- 参考源码：`app.js` 顶部工具函数（约 132–470、5880 起）
- 目标模块：新模块 `crates/logic/src/util.rs`（或分散到 `models.rs`/`sidebar.rs`）

## 现状

`models.rs` 已移植 `fit_effort`/`effort_name`/`model_origin` 等；以下与 DOM 无关的纯函数尚未移植：

- 路径：`windowsPath`、`pathKey`、`baseName`、`joinPath`、`short`（依赖 home 前缀）
- 展示格式：`tokens`、`plural`、`duration`、`when`、`cap`
- 时间/标识：`draftTime`、`conversationTag`（与 T03 协调）
- 图片：`imageBudget` 相关已在 drafts.rs；`quoteImagePath` 在 T03

## 待完成

- [x] 移植上述纯函数并配边界测试（Windows 路径、home 前缀、千分/百万缩写、时长）。
- [x] 明确哪些属于显示层格式化（可标记跳过），避免把纯展示代码堆进逻辑层。

## 验收

`cargo test --locked` 通过；函数行为与 `app.js` 逐例对照。

## 完成记录

- 新增 util.rs（cap/tokens/short/plural/duration/when/路径工具/draft_time）。
