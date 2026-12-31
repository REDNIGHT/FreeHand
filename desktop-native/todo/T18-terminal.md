# T18 终端屏幕模型与输入

- 状态：已完成
- 优先级：P4
- 参考源码：`src/freehand/web/terminal.js`（383 行）
- 目标模块：新模块 `crates/logic/src/terminal.rs`、`workbench.rs`、`api.rs`

## 现状

`workbench.rs` 只有 `TerminalSummary` 摘要；终端屏幕缓冲区、光标/样式、按键到字节序列的编码未移植。

## 待完成

- [x] 终端屏幕模型：行列网格、滚动缓冲、光标位置/可见性、样式（颜色/粗体等）与 ANSI 转义解析（`styleOf`）。
- [x] 按键输入编码（`keyInput`：方向键、Ctrl 组合、Home/End、Tab 等，含 cursor 状态）。
- [x] 终端会话 API：启动/附着/调整大小/输入/关闭（以 `server.py` 和 `workbench.js` terminal 相关调用为准）。
- [x] 终端输出流合并与 `TerminalSummary` 更新。
- [x] 测试：ANSI 解析、按键序列、尺寸调整、输出追加。

## 验收

`cargo test --locked` 通过；终端模型不依赖 GPUI（渲染留给显示层）。

## 完成记录

- 新增 terminal.rs（Screen 解析/调色板/宽字符/按键编码/终端 API 负载）。
