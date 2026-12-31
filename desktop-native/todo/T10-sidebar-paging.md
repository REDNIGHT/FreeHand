# T10 侧边栏分页与增量刷新

- 状态：已完成
- 优先级：P2
- 参考源码：`app.js` 的 `loadSidebarPage` / `loadMoreSidebar` / `sidebarPeriod` / 搜索框与归档过滤（约 4650–4750）
- 目标模块：`crates/logic/src/sidebar.rs`、`api.rs`、`state.rs`

## 现状

`SidebarModel` 有 seen/unread/query/filter 与分组排序；`Service::sidebar` 支持 `SidebarQuery` 参数；但 `AppState` 不维护分页状态（pages/offset/total/matches），也不会增量刷新或判断 unchanged。

## 待完成

- [x] 侧边栏分页状态：`kind`（projects/conversations）、`q`、`path`、`pages`、`offset`、`rows`、`matches`、`total`、`request` 去重。
- [x] `loadMore` 追加与 `refresh` 替换、unchanged 判定（避免无意义重绘信号）。
- [x] 分组周期（Pinned / Today / Earlier 等 `sidebarPeriod`）与时间展示规则。
- [x] 搜索/归档切换与 overview/SSE 行更新的合并。
- [x] 测试：两页加载、刷新 unchanged、切换 kind、搜索过滤与 archived。

## 验收

`cargo test --locked` 通过；请求参数与返回结构有断言。

## 完成记录

- sidebar.rs 增加 SidebarPage 分页/去重/刷新状态。
