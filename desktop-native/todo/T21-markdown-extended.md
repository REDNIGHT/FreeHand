# T21 Markdown 扩展解析

- 状态：已完成
- 优先级：P5
- 参考源码：`src/freehand/web/md.js`（1081 行）
- 目标模块：`crates/logic/src/markdown.rs`

## 现状

`markdown.rs` 已覆盖标题、段落、fenced code、列表、引用、表格、分隔线与基础 inline（粗体/斜体/行内码/链接）；缺 `md.js` 的数学公式、高亮、diff、链接/文件识别等扩展。

## 待完成

- [x] 数学公式解析：`tex`/`mathHtml`/`looksLikeMath`/`mathSpans`（行内与块级，嵌套计数规则）。
- [x] 代码高亮规则：`codeRules`/`highlight`/`codeBlock`（按语言的 token 分类与 previewFences 处理）。
- [x] diff 渲染结构：`diffHtml(patch, split)` 的 hunk/行模型（结构供显示层用）。
- [x] 链接与文件：`publicHost`/`brandOf`/`webIcon`/`webLink`、`bareWebLinks`、`fileIcon`/`fileLabel`/`langOf`。
- [x] 对齐 `markdown`/`inline` 的边界行为（未闭合标记、HTML 转义、行内混合）并补测试。

## 验收

`cargo test --locked` 通过；新增解析函数有对应快照/结构单测。

## 完成记录

- 新增 markdown_ext.rs（转义、外链/裸链、语言/文件类型、数学跨度、高亮、diff 模型与 HTML）。
