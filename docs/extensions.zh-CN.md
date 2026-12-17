# 本地扩展与官方运行时的边界

本地扩展随应用加载，无需额外设置。默认可用不等于替用户执行操作：仍然要求原有的项目授权、
会话绑定和调度许可；不会自动注册系统后台服务、创建任务、移动工作目录或执行合并。

## 代码归属

- `extensions/history.py`：历史索引、分页、轮次预览和工具输出分段读取。
  HTTP 与控制器共用同一个索引。`control_events.py` 负责历史与实时消息的公共格式和异常类型。
  保留 `control.history()` 等旧入口，ACP 和旧调用方不需要更换接口。
- `extensions/context.py`：应用层工作目录变化、工作树命令和对话树提示。交互入口默认提供原有提示，
  续聊不重复注入首轮提示。无头执行不额外注入交互提示，工作目录变化不扩大项目指令的信任范围。
- `extensions/worktree.py`：WebAgent 与单轮工作树命令桥。`worktree_cli.py` 仅保留客户端。
  只有具备项目与工作台的版本库会话才有切换回调。普通 Bash 仍由原 Agent 执行。
- `extensions/scheduled_turn.py`：只有独立调度 Worker 在执行本轮时临时覆盖请求策略和调用计量，
  无论成功还是失败都恢复原对象。调度服务通过 `scheduler/conversation.py` 使用会话控制器。
- `extensions/rewind.py`：终端和桌面端共用回退位置判断。`runtime/toolpairs.py` 是仅依赖标准库的
  Responses 配对算法，随容器运行时一起复制；它不读写文件，不依赖应用层。实际拒绝、备份和写盘由
  `runtime/agent.py` 负责，编辑、加载、压缩、回退和发送前的完整性保护不能降级为仅在界面上检查。

Hg、SVG、对话树和调度业务分别保留在已有独立模块，不为统一目录而重复实现。新增应用功能不应让
`runtime/` 反向导入 `extensions/`。不要在全局替换官方类、修改提示词或改变默认工具定义。

## 同步官方更新后

用实际合入的官方提交替代 `<upstream>`，不要把未合入的远程新提交误计为本地定制：

```bash
git diff --stat <upstream> HEAD -- src/freehand/runtime src/freehand/prompt.md
uv run pyflakes src tests .github/scripts
uv run pytest -q tests/test_extension_boundaries.py tests/test_runtime.py tests/test_providers.py
uv run pytest -q tests/test_workspace_context.py tests/test_scheduler.py tests/test_conversation_tree.py
uv run pytest -q tests/test_history_pages.py tests/test_web_model_worktree.py --require-browser
```

另外按 `AGENTS.md` 验证独立的 Python 3.9 运行时导入。检查官方请求追踪、工作目录和工具记录协议，
尤其是失败路径。确认普通会话的提示、计量及中断恢复没有变化，再集成相关升级。
