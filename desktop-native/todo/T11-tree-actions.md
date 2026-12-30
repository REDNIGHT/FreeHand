# T11 会话树动作与拖拽重排

- 状态：已完成
- 优先级：P2
- 参考源码：`src/freehand/web/conversation-tree.js`（592 行）、`app.js` 中 `openFolder` / 项目视图
- 目标模块：`crates/logic/src/tree.rs`、`state.rs`、`api.rs`

## 现状

`TreeState` 支持 folded/pending_merge/toggle/reveal 与 `flatten_group`；`Service::tree_node`/`tree_move` 只是裸请求；缺节点新建/删除/拖拽落点/空节点与项目加载状态。

## 待完成

- [x] 树节点动作：新建子会话（child）、新建空节点、重命名、删除（含 `tree-delete-preview` 确认文案数据）、恢复。
- [x] 拖拽落点计算（before/after/inside）、高亮与 `tree/move` 请求体（含 revision 冲突处理）。
- [x] 空节点编辑/标记与 `projectNodes` 排序、展开/折叠持久化（`expandProject`/`toggle`）。
- [x] 项目视图状态：未加载项目（unloaded）展开时调用 `/api/projects/load`，加载后合并节点。
- [x] 测试：折叠隐藏、拖拽重排请求、revision 冲突、删除当前会话后的选择回退。

## 验收

`cargo test --locked` 通过；树状态转换与请求体有单测。

## 完成记录

- tree.rs 增加拖拽落点、节点动作/创建/重命名/删除负载与 DeletePreview。
