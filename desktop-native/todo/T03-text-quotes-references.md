# T03 文本引用与 references 载荷

- 状态：已完成
- 优先级：P1
- 参考源码：`src/freehand/web/text-quotes.js`（309 行）、`app.js` 中 `conversationRefs` / `referencePayload` 调用
- 目标模块：新模块 `crates/logic/src/quotes.rs`、`drafts.rs`、`state.rs`

## 现状

发送请求体只支持 `text`、`mode`、`images`；没有 quote 语法解析、引用标签、`references`/`reference_offsets` 载荷。

## 待完成

- [x] 实现 `conversationRefs(text)`、`replaceRefs`、`referencePayload`、`compactQuotes`、`draftQuotes`、`draftText`。
- [x] 实现 `quoteValue` / `quoteSource` / `quotePreview` / `quoteLabel` / `rememberQuote` / `conversationTag` 的纯逻辑部分（HTML 渲染留给显示层）。
- [x] `selectedQuotes` 与 `quoteImagePath` 的输入模型（引用选区/图片路径），不依赖 DOM。
- [x] 发送时携带 `references` 与 `reference_offsets`（与 `app.js` 发送体一致）。
- [x] 单测覆盖：多种 quote 语法、嵌套/转义、纯文本无引用、引用与附件同时存在。

## 验收

`cargo test --locked` 通过；`send_draft`/`send_text` 在存在引用时请求体包含对应字段。

## 完成记录

- 新增 quotes.rs；消息发送展开草稿引用并生成 reference_payload。
