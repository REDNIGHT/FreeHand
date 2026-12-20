# 本地扩展与官方运行时的边界

开发规则见 [AGENTS.md](../AGENTS.md)，具体功能、代码位置和测试见 [本地功能清单](local-features.md)。
本文说明怎样接入扩展，以及升级时哪些接口和行为需要复核。下文源码路径相对于 `src/freehand/`。

## 分层与接入

依赖方向：界面或 CLI → 应用服务 → 必要的兼容适配器 → 官方运行时。不涉及模型的功能无需经过 Agent。
例如，读取历史只需要日志和索引；定时唤醒才需要通过会话控制器调用 Agent。

1. **业务模块**：先查已有实现，再把新增逻辑放入独立模块。跨模块共享的错误和事件格式下沉到公共模块，
   不让业务模块反向导入注册它的 HTTP 服务器。用显式调用传入所需依赖，避免循环导入。
2. **接口和界面**：`server.py` 负责路由与接入，具体校验和处理交给功能模块。沿用项目访问范围和信任检查。
   前端用独立 JS、CSS，经 `web/index.html` 加载。切换会话或关闭面板时清理监听、观察器和未完成请求。
   桌面集成留在对应桌面模块，后端不依赖 Electron。
3. **Agent 适配**：优先走现有控制器。只有需要接触模型上下文、工具执行、请求追踪等协议时才引入适配器。
   保持交互、无头和调度执行的边界。临时设置限于本轮，在 `finally` 中恢复原对象，异常和取消也要验证。
4. **交付**：为成功与失败路径补测试，并更新登记表。若需要内核例外，遵循项目授权规则，在下表说明理由、
   调用点与移除条件。未经验证的上游近似实现不能代替现有保护。

## 代码归属

- `extensions/history.py`：历史索引、分页、轮次预览和工具输出分段读取。
  桌面 `page=recent` 与控制器共用分段索引；官方 `history=recent` 与 `history=sent` 按整轮分页，
  仅使用该接口时填充独立尾部缓存。两者复用 `export.timeline` 的事件解析及图片偏移规则。
- `extensions/history_store.py`（F003、F004）：分段索引只在请求内持有，替代双会话常驻缓存。
  会话 `log/journal.index` 原子替换，仅含偏移数组、图片及工具配对状态与校验信息，无消息正文。
  核对版本、分段规则、日志文件标识、时间戳和索引校验和；追加时核对既有前缀首尾再增量解析。
  半行、超预算或写入失败时不发布；索引缺失或失效则从日志重建。改变索引语义时须更新格式版本。
  索引可丢弃，不替代原日志，不读写模型上下文或压缩备份。
  `control_events.py` 负责历史与实时消息的公共格式和异常类型。
  保留 `control.history()` 等旧入口，ACP 和旧调用方不需要更换接口。
- `extensions/context.py`：交互入口只在首轮追加对话树提示；基础环境使用命令目录，不扩大项目指令的信任范围。
  续聊不查询检出身份或写入工作区提示。Web、终端与无头执行都使用原生 Git/Hg 命令；不提供回合内切换会话的
  专用 CLI 或通信桥。用户通过工作台切换会话目录；仍兼容旧的多目录快照。F018 的单独任务交接不受影响。
- `git_executable.py`（F011）：`vcs.py` 和 `workbench.py` 在启动 Git 工作树命令前共用选择逻辑。
  macOS 系统 Git 不支持 NUL 列表时，在独立临时仓库验证常用安装位置；按 PATH 缓存，不改进程环境，
  不重试已执行的写操作。升级时核对工作树创建、面板、切换与同仓校验，不以普通文本列表替代严格登记。
- `extensions/reopen_checkout.py`（F011）：会话详情入口调用 `refresh_checkout`。缓存目录与保存值不同时，
  先在工作台锁内复用终端、Git 同仓或 Hg Share 校验。Git 使用兼容旧版的面板列表，不替代文件访问的严格登记校验。
  `Controller.switch_worktree(saved=True)` 沿用空闲、快照和会话锁保护，再调用 `resume_workdir` 复核两份配置、
  内存目录与信任。先给旧快照绑定原目录，再原位切换，不重写绑定、不授权、不检出分支。
- `web/session-open.js`（F012）：重复选择共用详情请求，换目标或清空会话时取消；校验通过后才由 `displaySession`
  交接历史与事件流。请求失败保留原会话，重连不得抢占新选择。树行按下期间延后重绘，避免替换点击目标。
- `web/reopen-checkout.js`（F011）：加载成功后、清空旧视图前记录会话和可见工作树页。重开与实时换目录共用刷新逻辑，
  同项目切回时恢复可见工作树页。会话或目录变化沿用 `freehand-state`，两者都没变也要刷新实际分支和可见列表，
  不轮询。升级时用 Git 和 Hg 实际点击复核输入框下方分支、“当前”标记、草稿和事件流。
- `web/panels.js`、`web/workbench.js`（F019）：沿用 `freehand-state` 的目录变更和忙碌到空闲转换，不监听
  单条工具事件。进入版本分页、手动刷新或完成版本操作时，共用 `git-summary` 的只读查询。
  可选 `tab` 只给当前会话和匹配的 `cwd` 返回对应详情；`picker` 可请求 Hg 引用或已知 Share，不执行收集。
  底栏菜单走独立 `checkout-picker`（F022），由 `checkout_picker.py` 按当前会话目录或已列项目读取，
  不调用页面摘要、PR、活动或占用查询。菜单请求独立判序，只更新底栏，不改面板和顶部操作数据。
  原 `git` 接口不变。工作台持有分页和编辑状态；摘要按请求顺序和会话目录筛选，已关闭的面板不应用旧结果。
  同目录变化也刷新当前分页。其他对话或外部命令的变化在这些时点可见，不另外广播或轮询。
- `commands/`（F018）：每个内置消息命令是一个同名 Markdown 文件，`usercommands.py` 读取说明，显式调用时才展开。
  `description` 用于菜单；`fold: true` 保持原来单段消息的换行语义。`$ARGUMENTS` 替换参数或默认追加参数，
  `$FREEHAND_CLI` 仅在内置模板中替换为当前安装的命令前缀。终端、网页和无头命令共用发现和覆盖规则。
  终端行内补全保留技能与普通命令的区分；个人状态行只在终端显示。切换工作树重新绑定钩子时不重复触发会话启动。
  `commands/worktree_task.py` 经本实例后台服务的普通消息入口投递一次，复用已有 Git、Hg 登记与会话绑定保护。
  不经过 Skill 发现或 Agent 适配。升级时核对包资源、旧命令原文、同名覆盖和桌面版命令前缀。
- `commands/trim.md`（F027）：沿用 F018 发现与同名覆盖。仅命中内置版本时由网页和终端拦截，不展开为主对话消息。
  `commands/trim.py` 本地扫描所有展示历史，优先抽样保留边界和最近任务。指令与序列化输入合计最多 4,608 字节。
  `extensions/trim_model.py` 使用本会话模型配置、临时目录和独立 `SummaryRequest`，只调用一次 `_send_once`，
  不发送主上下文、工具定义、工具输出或图片。模型分析期间释放会话锁，回来后核对历史版本和保留上限。
  新流程直接接收 JSON 建议，不调用 `trim inspect/propose`，旧 CLI 桥仅兼容此前已经展开的命令。
  清单留在内存，用户在对话内确认后，才在会话锁下复核文件、引用和版本，验证成功后清除临时备份。
  升级时核对请求隔离和输入预算、`export` 和分页索引的 `history_trim` 图片偏移、回退轮次重编号、分叉引用和 F026 刷新。
- `tree_delete.py`：树视图单独预览、确认并移除工作树；普通删除不调用清理接口。
  纯文本回复结束后快照仍可能写入。两条删除路径共用 `Controller.lock_for_removal()`，
  依次尝试目录锁、控制器锁，复核空闲状态和最新快照；未完成即返回 409，绝不等待快照回调。
  通过后才尝试工作台锁，覆盖终端检查和最终操作。切换先拿工作台锁，删除的反向取锁必须保持非阻塞。
  清理与切换均通过 `Controller.session_lock()` 获取跨进程会话锁，由控制器处理运行时锁冲突。
  预检后再取跨进程会话锁，覆盖最终复核、移除和对话移入废纸篓；排队的发送和切换须在锁内排除已关闭的控制器。
  `git_worktrees.py` 登记 Git 创建时的目录和管理数据身份；Hg 复用 `hgshares.py` 的登记、检查和退役。
  `checkout_guard.py` 保护托管目录绑定与最终占用检查。Hg 先取得 Share 登记锁，再取绑定锁；
  仅删除在这两层锁上也采用非阻塞模式。创建、切换或恢复不能在最终检查与移除之间发布新绑定。
- `extensions/scheduled_turn.py`：只有独立调度 Worker 在执行本轮时临时覆盖请求策略和调用计量，
  无论成功还是失败都恢复原对象。调度服务通过 `scheduler/conversation.py` 使用会话控制器。
- `extensions/rewind.py`：终端和桌面端共用回退位置判断。`runtime/toolpairs.py` 是仅依赖标准库的
  Responses 配对算法，随容器运行时一起复制；它不读写文件，不依赖应用层。实际拒绝、备份和写盘由
  `runtime/agent.py` 负责，编辑、加载、压缩、回退和发送前的完整性保护不能降级为仅在界面上检查。

Hg、SVG、对话树和调度业务分别保留在已有独立模块，不为统一目录而重复实现。新增应用功能不应让
`runtime/` 反向导入 `extensions/`。不要在全局替换官方类、修改提示词或改变默认工具定义。

## F020 工作位置锁与 F022 输入框底栏

- `checkout_lock.py` 在会话目录单独保存 `checkout-lock.json`，不写配置、Agent 元数据或上下文。
  `FREEHAND_HOME/checkout-defaults.json` 仅保存新对话偏好。工作树根目录、私有管理目录和共享存储均核对
  设备与 inode（可用时附创建时间）。`none` 不持锁，`worktree` 仅保留物理身份和会话绑定，`all` 再比较实际分支、
  Hg 活动书签而不比较提交；路径只能触发拒绝，不能授权。旧有效锁按 `all` 读取，空目标为 `none`。
  锁只作用于本对话。持锁时禁止从本对话界面切走或清理本对话的工作树；全锁还限制本对话的界面分支操作。
  其他对话及 Bash 仍可以改变检出状态。偏离时原对话在 Web 发送、重开及界面操作前复核；不改写旧目标或自动切回。
  恢复前更新版本并复核，失效记录标记待确认。仅分支变化时允许降级，手动解锁也保留版本以拒绝过期操作。
- 沿用官方会话写入和忙碌检查、F011 和 F017 的信任、目录身份和删除确认。移除共享存储级互斥和跨对话锁否决。
  只有列出工作树时读取其他对话的锁级别作标签；损坏的其他对话记录不影响当前会话。Web、终端与无头入口复用
  官方 Agent 和用户前后钩子，不解析命令、不设置批次阻断，不保证 Bash 不会改变或删除工作目录。
- `GET /api/checkout-lock?session=…` 读取当前会话的实际位置、锁目标、级别和版本。手动变更时同源 UI `POST` 提交
  `session/action/version`，`set` 指定 `level`；`relock` 明确接受新位置，保留 `lock`、`unlock` 兼容旧操作。
  不带会话时读写默认 `level`，旧 `auto` 真/假对应 `all`/`none`，不回写旧记录。仅内置 `commands/worktree_task.py`
  在新建独立任务时向 `session.create` 显式传递 `worktree_task`（含 Hg Share），无偏好时默认 `all`（工作树和分支）。
  普通对话默认 `none`，普通子对话不复制锁。锁无模型工具或 CLI 写入口。
- `web/checkout-bar.js` 和同名 CSS 负责表单外双选择器，共用搜索、键盘导航与定位。`web/panels.js` 注入查询、
  信任和切换流程；工作台仅在分支操作按钮上维护锁相关忙碌状态。`web/checkout-lock.js` 的角标仅表示
  本对话级别，允许查看受限列表。手动修改成功发送 `freehand-checkout-invalidated`，收到
  `freehand-checkout-refreshed` 仅只读复核，不反向触发。升级时复查多窗口、仓库替换、中英文键盘和 F021。

## 内核例外：Responses 工具记录完整性（F001、F014）

按已合入的官方提交 `7baf3e5` 核对，内核差异限于 `runtime/agent.py`、`runtime/providers.py` 和
新增的 `runtime/toolpairs.py`。`prompt.md` 无差异。这里记录现有例外，不是对未来内核改动的预先授权。

| 例外 | 必须保留的行为 | 为什么不能只靠界面 |
|---|---|---|
| 双向配对 | `providers.py` 调用 `toolpairs.unmatched`；结果只能匹配此前未消费的同 ID 调用 | 同一轮可以多次请求模型 |
| 编辑与回退 | `agent.py` 在采用编辑和 `rewind_to` 前检查；无效编辑先归档再拒绝 | 工具执行中或离线也能编辑记录 |
| 加载与修复 | `agent.py` 在启动、同步和发送前保护历史；孤立结果先备份、再隔离并提示 | 无头和恢复路径也要可用 |
| 压缩边界 | `agent.py` 写入压缩结果前检查配对，拒绝拆散调用与结果的替换 | 压缩可能在 Agent 内发生 |

只有当替代实现覆盖上述入口，且验证不伪造调用、不静默丢记录、不重复执行工具、不会将服务端 5xx 当作历史损坏时，
才考虑移除旧补丁。用模拟模型覆盖工具执行中编辑、离线编辑、损坏历史重启和回退。保持独立运行时仅依赖标准库，
并按项目规则验证 Python 3.9 导入。

## 同步官方版本的检查顺序

1. 确定实际合入的官方提交。比较官方基线与集成结果，而不是用尚未合入的远程提交推断本地差异。
2. 核对下列差异与例外表。按功能清单比对官方新增能力，特别检查权限、数据兼容、异常恢复和用户操作路径。
3. 在独立工作树处理冲突，保留仍需要的本地实现。按清单运行相关回归，再检查普通会话提示、计量和中断恢复。
4. 记录基线、变更、测试结果及未解决问题，更新受影响的登记项和本表。验证通过后再集成到 `local-dev`。

以下为检查示例。下次同步时将 `upstream` 换成本次实际合入的官方提交。测试使用隔离目录与模拟服务。

```bash
upstream=7baf3e5
git merge-base --is-ancestor "$upstream" HEAD && \
  git diff --stat "$upstream" HEAD -- src/freehand/runtime src/freehand/prompt.md
uv run pyflakes src tests .github/scripts
uv run pytest -q tests/test_extension_boundaries.py tests/test_runtime.py tests/test_providers.py
uv run pytest -q tests/test_workspace_context.py tests/test_scheduler.py tests/test_conversation_tree.py
uv run pytest -q tests/test_history_pages.py tests/test_web_model_worktree.py --require-browser
```
