# T04 草稿持久化结构、图片预算与回执同步

- 状态：已完成
- 优先级：P1
- 参考源码：`app.js` 的 localStorage 键与发送前图片处理（`readImage`、`imageBudget`、`attachmentReads`）、`state.js`（`importedReturn`、`ackReturns`、`flush`）
- 目标模块：`crates/logic/src/drafts.rs`、`state.rs`、`api.rs`

## 现状

`DraftStore` 使用自有 JSON 结构，未映射 `freehand.drafts` / `freehand.draftImages` / `freehand.draftFiles` / `freehand.seen`；有图片字节上限与预算 clamp，但没有读取/重压管线；`PreferenceSync` 已有基础合并与重试，但缺 `returns` 回执协议。

## 待完成

- [x] 草稿存储与浏览器 localStorage 键结构对齐（含 `draftImages`、`draftFiles`、`seen`），可导入/导出。
- [x] 发送前图片预算处理：超过 `imageBudget()` 的图片重压/降级的状态机接口（解码缩放可由显示层或图像库实现，逻辑层给出计划与结果替换规则）。
- [x] `attachmentReads` 语义：读取中禁止发送、读取失败阻止发送并提示。
- [x] `state.js` 的 `returns` 握手：`importedReturn`、`ackReturns`、`flush(leaving)` 与 `save_workbench_state` 返回值合并。
- [x] 补测试：超预算图片计划、读取失败、returns 重放与 ack。

## 验收

`cargo test --locked` 通过；保存/读取的 JSON 形状与前端 localStorage 兼容。

## 完成记录

- drafts.rs 增加 BrowserDrafts/ResizeStep/AttachmentReads/UiSync；state.rs 接入读取阻塞与草稿回放。
