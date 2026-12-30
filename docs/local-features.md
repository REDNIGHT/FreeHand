# 本地定制功能清单

本表登记 `local-dev` 已集成的功能，不把设计提案、外部用户 Skill 或仅存在于其他工作树的原型当作已交付功能。
本次核对基线：官方 `main`（`9ef36e8`，`v0.2.2` Preview 之后 2 个提交），合并前本地 `6388063`。
本轮验收在 `sync/upstream-stability`，不代表 `local-dev` 已合回。上游栏仅描述该官方基线，升级后须复查。
开发规则见 [AGENTS.md](../AGENTS.md)，内核例外和升级流程见 [扩展文档](extensions.zh-CN.md)。

## 功能与来源

编号固定，分支用于追溯来源，不表示该分支当前状态。上游“部分”表示已有基础能力但不能直接替换本地实现。
“应用层”表示无需为该功能改动 Agent 内核；“适配”表示依赖内核接口；“内核”对应已记录的例外。

| 编号 | 本地功能 | 来源分支 | 内核关系 | 上游 |
|---|---|---|---|---|
| F001 | Responses 工具调用与结果双向配对、异常备份恢复 | `fix/tool-pair-integrity` | 内核 | 部分：#623、#562、#685；轮中保存不替代双向配对 |
| F002 | 最近三轮分页、超长轮次分段与跨页操作折叠 | `feature/session-performance`、`fix/paged-turns` | 应用层 | 部分：整轮分页，最多 32 轮 |
| F003 | 增量日志位置索引与磁盘复用 | `feature/session-performance`、`feature/history-index` | 应用层 | 部分：按轮索引、尾部缓存及全日志计数 |
| F004 | 分段索引按请求释放，替代两会话常驻缓存 | `feature/history-index` | 应用层 | 无等价实现 |
| F005 | 工具输出按需分段读取、搜索预览 | `feature/session-performance` | 应用层 | 部分：按页读取输出 |
| F006 | 本地静态 SVG 预览、源码、背景、复制与下载 | `feature/svg-preview` | 应用层 | 部分：图片查看器 |
| F007 | 最近 64 轮时间轴、分组、预览、跳转与历史统计 | `feature/conversation-timeline` | 应用层 | 部分：旧轮预览与图片加载期间逐帧跳转 |
| F008 | 双向自动分页与重试、回复折叠和外部追加时保持阅读位置 | `feature/history-autoload`、`fix-reading-position` | 应用层 | 部分：翻页、离屏回放、#1094、#1095 |
| F009 | Mercurial 仓库识别、状态、历史与版本操作 | `feature/mercurial` | 应用层 | 部分：Git 面板 |
| F010 | Hg Share 登记、独立书签、工作目录管理、分支与书签显示，收集时同步占用对话 | `feature/mercurial` | 应用层 | 部分：Git 工作树 |
| F011 | Git/Hg 界面切换、重开复核及原生 Bash | `feature/session-worktree-switch`、`refactor/reopen-checkout` | 适配 | 部分：新建 Git 工作树 |
| F011 Git | macOS 系统 Git 缺少工作树列表能力时选择兼容版本 | `fix/mac-worktree-git` | 应用层 | 无等价实现 |
| F012 | 对话树空节点、排序、引用、折叠汇总、草稿和任务状态、手动未读 | `feature/conversation-tree`、`fix/tree-status-icons` | 适配 | 部分：分叉、手动未读和活动分类计数 |
| F013 | 定时发送消息，继续已绑定的会话 | `feature/scheduler` | 适配 | 无等价实现 |
| F014 | 终端与桌面共用安全回退边界 | `refactor/extension-boundaries` | 适配 F001 | 部分：按受影响路径预览、纯对话快速回退、#299 无头任务记录 |
| F015 | 侧栏顶部靠右：设置、搜索、活动、新建会话、收起侧栏；项目标题行：对话列表、对话树、瀑布流、＋ | `feature/sidebar-icon-row`、`project-view-switch` | 应用层 | 部分：纵向导航 |
| F016 | 已移除：内置技能与工作树任务 | `refactor/command-handoff` | 应用层 | 交接改用 F018 命令 |
| F017 | 删除遇忙即退；可选清理独立工作树，列出占用对话 | `feature/tree-delete-worktree`、`fix/session-removal-locks` | 应用层 | 部分：跨进程快照与删除互斥 |
| F018 | Markdown 内置命令、任务规划、对话调度与工作树交接 | `feature/builtin-commands`、`plan-cmd` | 应用层 | 部分：内置提示词和个人命令 |
| F019 | Git/Hg 检出与引用提交时间、分页按需刷新 | `refactor/checkout-management`、`branch-speed`、`worktree-speed` | 应用层 | 部分：回合后摘要刷新 |
| F020 | 已移除：AI 分支锁及默认开关 | `checkout-lock` | — | — |
| F021 | 发送按钮提示显示发送、排队、换行和引导快捷键 | `local-dev` | 应用层 | 部分：输入框下方常驻提示 |
| F022 | 底栏独立搜索工作树、分支与书签，按对话记住指定分支 | `checkout-bar`、`compact-composer`、`fix/checkout-picker` | 应用层 | 部分：合并分支按钮 |
| F023 | 对话与输入区共用可调最大宽度，默认 1080 px | `feature/history-autoload` | 应用层 | 无等价设置 |
| F024 | 紧凑输入区：框外附件与发送，模型及推理强度移到下方 | `compact-composer` | 应用层 | 部分：框内按钮栏、按连接浏览模型 |
| F025 | 已发送的用户正文卡片（左右亮边）、时间轴落点高亮 | `feature/user-message-emphasis` | 应用层 | 部分：跳转前淡入；保留本地布局，不采用右对齐气泡 |
| F026 | 对话区与时间轴固定展示最近 64 轮 | `feature/user-message-emphasis` | 应用层 | 无等价限制 |
| F027 | `/trim` 限量独立分析、对话二次确认及整轮清理与回滚 | `feature/trim-bounded-analysis` | 应用层 | 无 |
| F028 | Git/Hg 主线、手动和 AI 自动合并 | `feature/merge-target`、`feature/hg-merge-target`、`feat/ai-merge` | 应用层 | 部分：合并回主工作树 |
| F028 合并命令 | `/merge` 与 AI 自动合并共用执行规则 | `builtin-merge` | 应用层 | 无 |
| F029 | [浏览器按钮耗时与 Git/Hg 主线专项](button-perf.md) | `button-perf`、`mainline-perf` | 仅测试 | 功能 E2E 不统计按钮耗时 |
| F030 | 新对话工作树、分支前缀与名称、主线输入框，子对话配对编号，首发绑定或新建 | `checkout-layout` | 应用层 | 部分：创建独立工作树、#1093、#1114、#1174、#1246 |
| F031 | 新对话为普通项目初始化 Git 或 Hg，可选空提交与初始书签 | `checkout-layout` | 应用层 | 无 |
| F032 | 对话树按钮双下划线，按结束时间和点击次数独立缩短 | `feature/tree-underlines` | 应用层 | 无 |
| F033 | Git/Hg 项目工作树快照、手动分段刷新、占用数和对话名单 | `feature/worktree-snapshot` | 应用层 | 无等价实现 |
| F034 | 任务面板：固定任务数据、多个平级资料目录、对话创建、手动刷新归档及确认后执行 | `任务面板`、`任务面板优化` | 适配 | 无等价实现 |
| F035 | 对话树偶数项目分组显示略亮底色 | `project-divider` | 应用层 | 无等价实现 |
| F036 | 按会话自动保存阅读位置，切换或重开后恢复 | `feature/user-message-emphasis` | 应用层 | 部分：会话内锚点 |
| F037 | 对话级 Bot：职责、记忆内引用命令和技能、手动 AI 整理记忆与例行任务只读入口 | `bot-panel`、`bot` | 适配 | 无等价实现 |
| F038 | `/wait` 等待引用对话空闲后发送 | `local-dev-wait` | 应用层 | 无 |
| F039 | 对话模式菜单：正常、只读、禁止输入 | `FreeHand-Waterfall-01` | 适配 | 无 |
| F040 | 对话树选中项目，空白对话区与项目、工作树、只读分支分页 | `FreeHand-Waterfall-03` | 应用层 | 无等价实现 |
| F041 | 瀑布流项目面板：工作树流、阶段队列、调度执行、归档、流信息与流记忆 | `waterfall-panel` | 适配 | 无等价实现 |
| F042 | 已有会话跨已保存连接切换模型 | `sync/upstream-features` | 应用层 | #1038 |
| F043 | 对话内查找默认只查问答，可包含执行过程 | `sync/upstream-features` | 应用层 | #1037 |
| F044 | 项目额外目录参与 `@` 文件补全 | `sync/upstream-features` | 应用层 | #968、#1092 |
| F045 | 模型栏显示当前及下一轮的推理强度 | `sync/upstream-features` | 应用层 | #994 |
| F046 | 交互提问、异步回答或等待用户回答 | `sync/upstream-features` | 内核 | #971、#983、#1128、#1153、#1156、#1160、#1176、#1218、#1220、#1289 |
| F047 | 可信项目共享快照预热 | `sync/upstream-features` | 应用层 | 部分：#1040、#1098、#1200；不采用超时放行、整轮上限或自动过期 |
| F048 | 按需启用 Astra Persistent 推理 | `sync/upstream-features` | 内核 | #933 |
| F049 | 侧栏分页浏览和筛选项目、项目会话及无项目会话 | `sync/upstream-desktop` | 应用层 | #931、#1080、#1086、#1133、#1134、#1136 |
| F050 | 提示避开输入区，区分请求失败、重试和用户停止 | `sync/upstream-desktop` | 应用层 | #1008、#1019、#1150、#1152、#1285 |
| F051 | 交互终端离开会话时触发 `on_session_end` | `sync/upstream-terminal` | 应用层 | #875 |
| F052 | Print 模式通过 `--fork` 在副本中继续 | `sync/upstream-terminal` | 应用层 | #665 |
| F053 | 默认配置发现共享个人 Skills，设置中只读展示 | `sync/upstream-terminal` | 应用层 | #1015 |
| F054 | 同一轮中途送达的补充消息将此前工作折叠到上方 | `sync/upstream-stability` | 应用层 | #1057 |
| F055 | Print 模式启动失败和用户中断返回结构化结果 | `sync/upstream-stability` | 应用层 | #1059 |
| F056 | 终端模型菜单显示输入、缓存读写和输出参考价格 | `sync/upstream-stability` | 应用层 | #1061 |
| F057 | 远程 MCP 浏览器登录、自动续期与本地退出 | `sync/upstream-stability` | 应用层 | #1058 |
| F058 | 对话、文件、Git 和设置的视觉适配，HTML 导出折叠与代码着色 | `sync/upstream-stability` | 应用层 | 部分：#1060、#1206、#1215、#1223、#1286 |
| F059 | 补全弹窗和快捷键帮助按滚动方向显示边缘渐隐 | `sync/upstream-stability` | 应用层 | #1020 |
| F060 | 对话时间轴手动书签、正文定位、悬停摘要与右键删除 | `feature/tree-underlines` | 应用层 | 无 |
| F061 | 选中图文或预览图片时按空格或右键添加引用，支持中键或 Alt（⌥ Option）+ 左键框选区域 | `long-chat-dev` | 应用层 | 无 |
| F062 | 对话底部上下文进度条、右栏对话信息及独立压缩设置 | `FreeHand-Waterfall-08` | 应用层 | 部分：当前及新会话共用设置 |
| F063 | 网络技能库：设置管理来源和整库激活状态，输入 `//` 手动调用 | `net-skills` | 适配 | 无 |
| F064 | 侧栏按项目加载与卸载对话，保留项目页、对话树和草稿 | `FreeHand-项目unload` | 应用层 | 无 |
| F065 | 项目记忆：按项目共享的自由文本、`/` 命令和技能、`//` 网络技能引用 | `net-skills` | 适配 | 无 |
| F066 | 对话内静态大图缩略图缓存，点开查看原图 | `long-chat-dev` | 应用层 | 无 |
| F067 | 项目右侧提交统计：今日、本周、本月及日、周趋势 | `FreeHand-项目unload` | 应用层 | 无 |
| F068 | 对话分支菜单按检出授权 AI 自动提交 | `local-dev-分支` | 适配 | 无 |

## 实现、数据与升级检查

源码路径相对 `src/freehand/`。`家目录` 指当前实例的 `FREEHAND_HOME`，`会话目录` 是其中的 `sessions/<id>/`。
索引、缓存和界面状态不是模型历史。维护时不要把用户数据、上下文正文或密钥写入登记表。

| 编号 | 实现与官方接入点 | 数据位置及升级时必须检查的行为 |
|---|---|---|
| F001 | `runtime/toolpairs.py`、`runtime/providers.py`、`runtime/agent.py`、`runtime/imagefiles.py` | 配对检查、编辑恢复增量及附件快照 |
| F001 轮中保存 | `runtime/agent.py` | 执行前保存整批调用，每个结果返回后再保存；活动调用与已接受的恢复前缀分开 |
| F002 图片 | `extensions/history.py`、`control.py`、`web/app.js` | 按模型轮号和路径留存实际请求的回复图；与用户附件编号、文件预览和本地 SVG 分开 |
| F002 | `extensions/history.py`、`server.py`、`export.py`、`web/history-window.js` | `log/journal.jsonl`；轮次编号、游标与旧输入召回 |
| F003 | `extensions/history.py`、`extensions/history_store.py` | 会话 `log/journal.index`；检查追加、截短、替换、半行与回退 |
| F004 | `extensions/history.py`、`control.py` | 请求结束不常驻；超预算、损坏或只读时仍可从日志读取 |
| F005 | `extensions/history.py`、`server.py`、`web/app.js` | 会话 `log/outputs/`；折叠不读全文，保留中文分段与缺失提示 |
| F006 | `svg_preview.py`、`server.py`、`web/app.js`、`web/md.js` | 读取原文件；不执行活动内容，不改模型图片格式 |
| F007 | `web/timeline.js`、`extensions/history.py`、`server.py` | 日志和页面状态；首轮可见、分组可达，跳转保留实时尾部 |
| F008 | `web/app.js`、`web/app.css`、`web/timeline.js`、`web/history-update.js` | 页面窗口、游标和可见文字锚点；上滚优先，切换或回退后丢弃旧窗口 |
| F009 | `vcs.py`、`hgflow.py`、`hgremote.py`、`workbench.py`、`snapshots.py` | 仓库及私有快照；回退不得写入 `.hg/` 元数据 |
| F010 | `hgshares.py`、`server.py`、`web/workbench.js` | 家目录 `hg-shares/`、`worktrees/hg/`；核实目录归属与移除保护 |
| F011 | `extensions/context.py`、`control.py`、`session.py` | 界面管理绑定与快照；命令不移动会话 |
| F011 Git | `git_executable.py`、`vcs.py`、`workbench.py` | 仅进程缓存；检测 macOS 系统 Git 和备选 Git 的工作树能力 |
| F011 重开 | `extensions/reopen_checkout.py`、`web/reopen-checkout.js` | 只读复核绑定；同目录变化见 F019，核对锁与旧快照隔离 |
| F012 合并 | `web/merge-target.js`、`web/conversation-tree.js`、`web/state.js` | 仅当前分支待合入主线时显示 F028 双向箭头 |
| F012 切换 | `web/session-open.js`、`web/app.js`（`fix/session-open`） | 按下时延后重绘，合并重复请求，切换成功前保持连接，慢概览不阻塞消息 |
| F012 | `conversation_tree.py`、`extensions/context.py`、`web/conversation-tree.js` | `conversation-tree.json`；项目边界与顺序 |
| F013 | `scheduler/`、`server.py`、`web/scheduler.js` | `scheduler/<会话ID>.json`；计划、最近 15 条记录及待领通知 |
| F014 无头 | `ui.py`、`runtime/agent.py` | 取得会话锁后才登记；回退记录读失败不覆盖、不登记新消息、不请求模型 |
| F014 | `extensions/rewind.py`、`control.py`、`ui.py` | 会话 `messages.json` 与上下文；两端不切断工具配对 |
| F015 | `web/index.html`、`web/app.*`、`web/conversation-tree.*`、`web/workbench.js` | 视图偏好；窄栏无项目时仍可切换、添加项目；搜索、活动计数与按键提示 |
| F016 | 内置 Skill 已移除 | F018 复用投递记录，不恢复自动合并和技能开关 |
| F017 | `tree_delete.py`、`git_worktrees.py`、`checkout_guard.py`、`runtime/osutil.py` | `git-worktrees/`、`hg-shares/` |
| F018 | `commands/`、`usercommands.py`、`cli.py`、`web/command-chips.*` | 家目录 `worktree-tasks/`；命令展开与覆盖、登记、同项目父子关系与投递去重 |
| F019 分支 | `gitflow.py`、`hgflow.py`、`workbench.py`、`web/panels.js`、`web/workbench.js` | 本地只读，独立于公共摘要、底栏菜单和工作树扫描 |
| F019 | `checkout_activity.py`、`web/checkout-activity.js`、`workbench.py`、`web/panels.js`、`web/workbench.js` | 只读，不落盘 |
| F020 | 已移除 | 不再读写旧锁记录或附加模型提示，原有占用标签归 F019 |
| F021 | `web/app.js`、`web/app.css` | 无新增数据；快捷键随发送状态变化，保留停止和其他窗口运行提示 |
| F022 | `conversation_branch.py`、`web/checkout-bar.*`、`web/panels.js` | 会话 `worktree.json` 保存目录与指定分支；复核发送与重开 |
| F023 | `web/app.*`、`web/workbench.js` | `freehand.appearance`；检查预设、自适应、自定义、窄屏及阅读位置 |
| F024 | `web/index.html`、`web/composer.css`、`web/app.*` | 无新增数据；检查自动增高、附件、发送与无仓库模型菜单及连接切换 |
| F025 | `web/user-message.css`、`web/timeline.js`、`web/app.js` | 仅页面状态；明暗主题、附件操作、抵达后高亮及中断清理 |
| F026 | `web/history-window.js`、`web/history-update.js`、`web/app.js` | 仅页面状态；检查翻页止点、外部追加和在途跳转 |
| F027 | `commands/trim.*`、`extensions/trim_model.py`、`web/trim.*` | 展示历史和文件引用；隔离模型请求及确认 |
| F028 | `merge_target.py`、`hg_merge_target.py`、`web/merge-target.js`、F022 | 会话 `worktree.json` 的 `merge` 保存主线与自动合并设置 |
| F029 | 仓库根 `tests/button_perf.py`、`button_probe.js`、`button_mainline.py`、`browser_ui.py` | 临时仓库；核对命中与就绪、连点和 Share 访问 |
| F030 草稿 | `web/app.js`、`web/state.js`、`workbench_state.py` | 首发附件确认前可恢复，保留引用和父会话键；文本按最近编辑保留 40 份 |
| F030 首发连接 | `web/app.js`、`server.py`、`session.py`、`hgshares.py` | 发送时固定连接与模型，复核后再绑定工作目录 |
| F030 | `checkout_draft.py`、`child_checkout.py`、`hg_draft.py`、`web/checkout-draft.*`、`web/hg-draft.js` | F019、F028 |
| F031 | `project_init.py`、`web/project-init.*`、F030 | 项目 `.git` 或 `.hg`；复核信任、目录身份和已有仓库，保留草稿 |
| F032 | `web/conversation-tree.*`、`web/app.js`、`web/workbench.js` | `freehand.treeClicks`、`freehand.appearance`；归零与重选 |
| F033 | `worktree_snapshot.py`、`web/worktree-snapshot.*`、`server.py` | 家目录 `cache/worktrees/<vcs>/`；仅展示，不授权 |
| F034 | `task_panel.py`、`extensions/task_turn.py`、`web/task-panel.*` | 家目录 `task-folders/`；当前工作树任务和归档 |
| F035 | `web/conversation-tree.css` | 仅树视图 `.proj:nth-child(even)`；明暗主题与列表视图 |
| F036 | `reading_bookmark.py`、`server.py`、`web/reading-bookmark.js` | 会话目录 `reading-position.json`；只存数字坐标 |
| F037 | `bot_panel.py`、`web/bot-panel.*`、`scheduler/storage.py`、`web/scheduler.js` | 会话 `bot.json`；开关独立，计划只读 |
| F037 | `extensions/bot_memory.py`、`Controller.send` | 普通对话回合，采用前不写记忆 |
| F028、F037、F041、F065、F068 | `control.py`、`extensions/turn_prompt.py`、`auto_merge.py`、`bot_context.py` | 临时组合，不写入历史 |
| F038 | `commands/wait.py`、`server.py`、`control.py`、`web/app.js`、`web/conversation-tree.js` | 内存等待，复用排队附件和撤回 |
| F039 | `extensions/read_only.py`、`control.py`、`hooks.py`、`web/app.js`、`scheduler/` | 会话 `read_only`、`input_locked` |
| F040 | `web/project-panel.*`、`workbench.py`、`task_panel.py` | 复用项目脚本、资料目录与 F033 快照；不新建会话 |
| F040 AI 项目规则 | `web/project-rules.js`、`project_rules.py` | 多工具规则预览、编辑、创建、导入及 AI 整理草稿 |
| F041 | `waterfall.py`、`waterfall_checkout.py`、`web/waterfall.*` | `flow` 存顺序与暂停状态；`waterfall.json` 存阶段、排队时间、消息、停止原因与是否等待回复 |
| F041 流记忆 | `extensions/flow_memory.py`、`waterfall.py` | `flow-memory/<流 ID>.json` 按流保存，默认关闭 |
| F041 流命令 | `commands/flow.py`、`commands/flow_config.py`、`workbench.py` | 查询项目流；置顶对话建任务、配置、发消息、排队 |
| F042 | `connections.py`、`control.py`、`ui.py`、`web/app.js` | 按会话更新路由，跨格式转换历史，不切换全局连接 |
| F043 | `web/app.js`、`extensions/history.py` | 保留 64 轮窗口、分页和按需工具预览 |
| F044 | `inputs.py`、`session.py`、`server.py`、`ui.py` | 按项目保存 `additional_directories`，不改变工作目录 |
| F045 | `web/app.js`、`web/composer.css` | 待生效设置以会话状态为准，兼容紧凑输入区 |
| F046 | `questions.py`、`runtime/agent.py`、`control.py`、`ui.py` | `request_user_input: false` 全局关闭，轮间生效；自动任务不提问 |
| F046 终端卡片 | `tui.py`、`ui.py` | 数字或鼠标选项、F2 切回草稿、Esc 拒答，支持 `keys.answer` |
| F047 回收 | `snapshot_gc.py`、`snapshots.py`、`cli.py` | 单文件 10 MiB；`gc --snapshots` 预览，显式 `--yes` 仅清理未用数据 |
| F047 | `snapshots.py`、`gitpaths.py`、`server.py`、`ui.py` | 独立索引预热，发送时重查，等正式检查点记录忽略路径；恢复前规划所有路径 |
| F048 缓存 | `runtime/providers.py` | #1203 仅 OpenAI 直连 GPT-6.3 Astra 自动调整固定指令的请求位置；非 Persistent、非压缩请求，保存记录不变 |
| F048 | `runtime/agent.py`、`runtime/providers.py`、`session.py` | 仅支持的直连 Responses 模型和 API Key，默认不开启 |
| F049 项目 | `server.py`、`web/app.js`、`web/project-panel.js` | 别名不改变路径，最近列表默认无项目 3、每项目 6、项目 4 |
| F049 活动 | `session.py`、`workbench.py`、`web/workbench.js` | #1330 先显示已知活动，每批 50 条；跳过未加载项目及无头运行，用量仍计入 |
| F049 搜索 | `session_search.py`、`export.py`、`server.py` | 配置目录的 `search.sqlite3` 保存问答文本供跨会话搜索，与 F003、F043 分离 |
| F049 | `server.py`、`session.py`、`web/app.js`、`web/i18n.js`、`web/conversation-tree.js` | 列表按提问时间稳定显示，跨页活动与待答，树顺序独立 |
| F050 | `web/app.js`、`web/app.css` | 提示跟随对话区；仅对当前失败提供重试，继续已保存步骤，不回退重发 |
| F051 | `hooks.py`、`ui.py` | 跨目录恢复时先在原目录发送结束事件 |
| F052 | `cli.py`、`session.py`、`control.py` | 副本分块复制完整日志行，仍共用原工作目录 |
| F053 | `session.py`、`web/app.js` | 共享目录不进入自定义配置；元数据不完整时只允许手动调用 |
| F054 | `web/app.js`、`web/history-window.js` | 保留工具顺序、分页边界、最终回复和阅读位置 |
| F055 | `cli.py`、`session.py`、`ui.py` | `-p --json` 启动失败带错误码，中断返回 130 |
| F056 | `ui.py`、`session.py` | 菜单仅读取内置价格和本地目录；后台目录刷新默认关闭 |
| F057 | `mcp_oauth.py`、`mcp.py`、`cli.py`、`server.py` | 按配置目录、服务名和 URL 隔离；手动授权头优先，ACP 临时服务不复用个人登录 |
| F057 常驻进程 | `mcp.py`、`session.py` | #1188 默认按 Git 工作树、Hg 工作副本或普通目录隔离，显式 `cwd` 优先 |
| F058 Windows | `desktop/main.js`、`desktop/preload.js`、`server.py` | #1224 托盘、保存草稿后完全退出；不接入自动安装 |
| F058 终端 | `inputs.py`、`tui.py`、`ui.py`、`style.py` | #1288、#1290、#1291 图片粘贴、可点击链接及真彩色 |
| F058 语言 | `web/i18n.js`、`web/locale-*.js`、`scripts/web_locales.py` | 官方通用界面 16 种语言；定制部分保留本地中英文，名称、路径、代码和正文不参与翻译 |
| F058 | `web/app.*`、`web/workbench.*`、`web/panels.css`、`export.py`、`ui.py` | 保留 F023、F024，导出复用原始附件编号 |
| F059 | `web/app.js`、`web/app.css` | 输入补全和帮助列表独立检测溢出；不改变正文、时间轴和两种消息布局 |
| F060 | `web/timeline-bookmarks.*`、F007、F036 | `freehand.turnBookmarks.<id>`；独立于自动进度 |
| F061 | `web/text-quotes.js`、`web/command-chips.*`、`usercommands.py`、`control.py` | 图文按序引用，保留原文、图片路径及原图像素坐标；引用内不展开命令 |
| F061 动图 | `web/animation-preview.js`、`web/app.js` | GIF、动态 WebP 和 APNG 播放与定位；框选不改变播放状态，暂停时引用时间点与帧号 |
| F061 预览 | `web/text-quotes.js`、`web/app.js`、`session_search.py` | 首发、排队和搜索共用引用标签；全文匹配后再截取，保留命中高亮 |
| F062 | `web/session-info.*`、`web/panels.js`、`web/workbench.js`、`control.py` | 右栏开关即时保存，数值回车或失焦仅保存到当前对话；设置页可改全局默认值 |
| F062 滑块 | `web/session-info.*`、`web/app.js`、`server.py` | 模型面板按百分比设阈值；窗口未知时填固定 Token 数，支持新对话预设 |
| F062 窗口 | `web/session-info.*`、`control.py`、`session.py`、`connections.py` | 右栏手填窗口仅用于本对话当前连接和模型，清空恢复自动识别 |
| F062 阈值 | `extensions/compaction_settings.py`、`session.py`、`control.py` | 全局默认 80%，对话只保存 Token 阈值；百分比按当前窗口显示 |
| F063 | `net_skills.py`、`web/net-skills.*`、`usercommands.py` | 每库独立缓存，按需补全；项目与 Bot 记忆只解析显式引用 |
| F064 | `server.py`、`session.py`、`session_search.py`、`waterfall.py` | 按项目过滤摘要和搜索预热，保留排序 |
| F064 侧栏 | `web/app.js`、`web/session-open.js`、`web/conversation-tree.js`、`web/waterfall.js` | 未加载时仅保留项目行，主动打开搜索结果时加载 |
| F065 | `extensions/project_memory.py`、`extensions/turn_prompt.py`、`workbench.py` | `config.json` 按项目保存，默认关闭 |
| F066 | `thumbnails.py`、`server.py`、`web/app.js` | 会话 `.state/thumbnails/`，按图片内容和展示尺寸缓存，最多 64 项 |
| F067 | `commit_stats.py`、`workbench.py`、`web/commit-stats.js`、`web/project-panel.*` | 按需统计本地 Git/Hg 提交，可排除合并，不加载对话 |
| F068 | `extensions/auto_commit.py`、`conversation_branch.py`、`web/checkout-bar.js` | `worktree.json` 保存当前检出授权 |
| F037、F041、F065 编辑 | `web/bot-panel.js`、`extensions/project_memory.py`、`workbench.py` | 共用补全与引用解析，分开存储 |

F066 原图权限与回复快照先于缩略图；缩略图只用于行内显示，不改发送、下载、框选坐标或原图预览。动图和 SVG 保持原流程。

F003 发送、排队转新轮和回退预览均使用增量索引计数。日志仅按 LF 分行，保留消息内的 Unicode 行分隔符。
F007 时间轴模块负责跳转动画、中断与落点高亮；主界面提供分页导航和阅读位置基线。
最近 16 轮各有一个圆点，此前每 16 轮一根竖条（末组可不满），最多 3 根；排队消息不计入轮数。

超过 64 轮后，竖条上方只显示历史图标，悬停、聚焦或点击可查看总轮数、最近及更早轮数和范围；不请求历史。
历史图标为 10px，与首根竖条的留白同圆点间距，点击区域保留 30×24px，样式见 `web/timeline-history.css`。

F026 时间轴、正文、会话内查找共用最近 64 轮边界。首次仍优先加载 3 轮，超长回复按段读取。
会话内查找可跨行内 Markdown；切换后用原查询重查新会话，忽略旧分页和工具搜索结果。
新提问到达后，移除越界的整轮展示；不删除日志，不改变导出、全局回退编号和模型上下文。

F002 超长回复按实际页序拼接操作，保留折叠与工具状态。最终结论独立于操作过程，补页或发送下一轮不应隐藏它。
收起的操作段不因内容不足一屏而连续向前翻页；上滚仍可继续加载。

F008 仅跟随最新时自动到底。时间轴定位或上滚后，流式输出、工具折叠、图片加载和同会话外部追加不挪动阅读内容。
回复结束时优先保留可见文字位置；原节点被折叠移走时改用仍可见的回复定位。
程序补偿同步更新滚动基线，不触发翻页。检查新内容提示、回到底部或点击“返回最新”恢复跟随，以及旧请求隔离。

F008 打开或重连时，分页历史、尚未写入日志的流式正文与事件序号一起恢复。事件缓冲过期时用新分页快照接续。
F012 标题前用菱形、三点气泡、圆角机器人、曲线分别表示空节点、普通对话、已启用 Bot 的对话、流节点。
F012 父子会话支持父节点按钮和方向键展开收起，按草稿、待合入主线、完成未读、失败、运行中顺序并排显示，已读后清除失败标志。
列表的项目行右侧为新建对话（＋）、更多（···）；对话树在＋左侧增加新建空节点（◇）。
F012 单击普通空节点后选中该行，主区留空，自动打开无标题、无分页的空白右栏；关闭后再点节点或主区可重开。
F041 普通面板各流独立居中执行区，置顶、准备和排队超出中线只下推本列；短列不随长列滚动，区名只跟第一列。
选中流优先展开，其余从左往右按宽度展开，所有流均分余量。
F041 左下版本按钮与归档互斥展开；按工作树展示最近 30 条提交、合并连线和提交详情，不与对话绑定。
F041 每条流可将多个准备对话置顶用于管理。仅有置顶对话时在准备区上方显示，按最近置顶排序；可手动聊天，
不参与排队。取消置顶回到准备，归档或删除后恢复不自动置顶。
F041 默认每轮仅为流内对话追加一句身份提示和 `flow --help` 入口，区分普通任务和置顶管理对话。
不附带流名、阶段或其他对话，不写入聊天历史。
F041 `freehand flow list` 按需列出同项目流，并返回当前对话所属流和阶段；`flow show [流 ID]` 默认查本流，
列出任务标题、阶段、状态和执行顺序（队首为 1）。加 `--archived` 包含归档。正文另用 `conversation show/search` 读取。
桌面或网页的置顶对话可在当前回合按用户要求管理本流：`flow create 标题` 只创建准备任务；`flow send 对话ID`
从标准输入给允许输入的空闲任务发送消息；`flow queue 对话ID` 将准备任务追加到队尾。排队不启动空闲流，已启动的流会按顺序执行。
`flow create` 和 `flow config 对话ID` 支持 `--run`（`-` 从标准输入读）、`--connection`（ID 或唯一名称）、
`--model`、`--effort`、`--compact`（百分比、Token 数、`auto` 或 `off`）。创建默认继承置顶对话的连接、模型、推理和压缩配置，
切换连接或模型时使用目标默认值。执行消息默认沿用准备任务模板，不立即发送。
`flow config` 不加选项时查询当前及待生效配置；只管理本流未置顶、未归档任务。修改只影响目标对话，
进行中的回合结束后应用模型和压缩设置，执行消息用于下次执行。
F041 未置顶的准备任务在首条消息前可在输入框下编辑执行消息，与右栏自动同步；发送后只保留右栏入口。
F041 流内对话右栏在 Bot 之后显示「流」分页，展示所属流、阶段、停止原因、排队位置与时间、执行消息。
准备区可只读聊天；空闲或处理中的对话可排队，排队后立即保存。排队和执行期间禁止手动输入，暂停时解除。
点击开始或继续时立即调度，之后每 5 秒检查已启动的流。暂停、刷新和重启时核对本次执行结果，不派发下一条。
移区立即保存阶段；不改变进行中回合的读写模式，新回合发送前按所在阶段核对。
流运行时（含等待队首）禁止在本流结束区发送消息，暂停或流结束时解除；不影响其他流。
流等待队首处理完当前消息时，该对话留在排队区并显示沙漏，悬停提示「等待当前对话处理完成」。
排队和执行中断均显示红色叹号。排队中断不影响前序任务，轮到异常项才停流，不跳项、不改顺序。手动获得正常回复后可继续。
启动或继续前，排队区的全部对话和结束区的可写对话须空闲。继续时优先恢复执行区的原对话：空闲时发送「继续执行未完成的任务」，
正在处理时直接等待当前回合，不重复发送；正在停止时须等停止完成。正常回复后接续队首，异常中断则停流。
调度失败时停流，未发出的任务保留队位；执行区区分手动暂停、中断、执行失败和重启未完成。
执行消息在流分页全程可编辑并自动保存，仅从排队区进入执行区时发送，不影响当前回合。详情按需查询，不读取版本历史。
每次调度前核对流、对话与实际工作树和分支。不一致时任务留在原位并停流，禁用的分支按钮仍保留黄色警告。
F041 选中附有流的空节点或瀑布流底部流按钮，共用「流信息」分页，显示流名称、工作树路径、分支和主线。
「主线」下方可开启流记忆，自动保存，支持 `/` 命令和技能、`//` 网络技能。仅本流对话（含置顶、自动执行）从下一轮共享。
空白、关闭或超过 2,000 字符时不发送，保留原文。流改名、切换工作树、对话归档恢复不影响记忆；删除流后不再保留。
工作树旁可切换至同仓库未绑定其他流的工作树。全量切换嵌套和归档对话；任一成员忙时拒绝，失败回滚，不删除原目录。
流节点和流内任务在对话树中不可拖动，禁止在其下新建、派生、拖入或提升普通对话和空节点。流任务通过面板或置顶对话的 `flow create` 创建。
选中流任务时，顶部「新建」在项目根级创建普通对话。归档区仅展示和恢复直属流的任务。
流内对话仅空闲时可归档。归档后禁止输入并暂停定时任务，取消归档回到只读准备区，不自动排队或恢复计划。
废纸篓恢复时跟随原流当前工作树回准备区，绑定失败保留在废纸篓；原流已删除则恢复为普通对话。不自动排队或继续。
F012 同项目对话拖入输入框时与 F061 共用行内标签，按正文位置发送，服务端按项目复核 ID 并填入标题。
标签不展开对话全文，保留草稿、撤回、点击跳转及 F038 等待状态。
F012 空节点仅存入树布局，不创建会话。悬停普通空节点可新建子空节点（◇）或子对话（＋），子对话使用项目的工作树选项。
双击名称重命名，支持拖动排序、嵌套和折叠；右键删除后子项原位上移一级。
回归：`tests/test_conversation_tree.py`、`tests/test_web_conversation_tree.py`。
对话树当前选中行仅在鼠标悬停时显示右侧新建子对话和更多按钮，移开即隐藏；右键菜单与状态图标保留。
F015 侧栏取消底部服务网址按钮，列表与树占满剩余高度。瀑布流（F041）是左侧独立面板，隐藏添加项目按钮，记住选中视图；切换不改变当前对话和草稿。
F012、F015 列表与树共用手动未读状态。活动按会话 ID 去重，分开显示待答、运行和未读；重开或标为已查看后消除未读。
普通列表和置顶区保留服务端顺序，运行、完成、已读或草稿变化只更新标记。置顶与对话树的层级顺序不变。
F018、F024、F030 发送失败或首发中途切换时，原文、图片、文件和对话引用回到所属草稿，排在后续输入之前。
F014 已撤销或不属于当前目录的快照不可恢复文件；保留仅回退对话的选项。索引在快照锁内更新并原子替换。

F011 现有对话可在界面手动切换工作树，或通过 F018 显式请求回合结束后切换。原生 Git/Hg 命令、`cd`、刷新都不改变绑定；重开只复核已保存的目录。
不提供模型专用切换命令或回合内换目录机制。保留旧快照的目录隔离和独立任务交接（F018）。

F011 Git 面板删除工作树时，根目录或子目录仍有对话绑定（含归档）或运行中的内置终端均拒绝删除。
Git 合并回主工作树与官方一致：检查当前目录忙碌及两端 Git 状态，不因目标及子目录有运行中对话而拒绝。不限制原生 Bash 命令。

F011 macOS 的 PATH 指向 `/usr/bin/git` 且该版本拒绝 `worktree list --porcelain -z` 时，
在临时裸仓库验证 `/opt/homebrew/bin/git`、`/usr/local/bin/git`，工作树操作共用首个支持 NUL 分隔的版本。
不更改 PATH，不覆盖自选 Git。没有兼容版本时仍提示实际版本、路径和处理办法，不降级切换校验。

F013 每个对话最多绑定一个计划，复用该对话的模型和工作目录，不自动创建新对话或新工作树。
本地服务运行时调度，支持延迟和指定时间。按普通对话权限发送消息，在原工作树执行；未确认此权限的计划不运行。
复用服务内 Controller；手动忙碌跳过不丢原计划。开启 AI 自主续行时自动使用内置约定。
权限、触发及费用见 [定时任务说明](scheduler.zh-CN.md)。

F016 已移除。F018 将 `/init`、`/plan`、`/dispatch`、`/worktree`、`/merge`、`/review`、`/simplify`、`/refactor`、`/optimize`、
`/ui-polish`、`/verify`、`/acceptance`、`/qa`、`/debug`、`/test`、`/impact`、`/commit`、`/handoff`、`/cleanup`、`/docs`、
`/explore`、`/compare`
作为内置消息命令，不自动列入新对话的技能列表。
受信任的项目命令、个人命令、同名技能均可覆盖默认命令。个人版 `commands/worktree.md` 移出后才使用内置版。
消息命令和技能名后可用空格、换行或制表符分隔参数。终端行内补全仅列技能，不把普通 Markdown 命令作为行内技能。
网页和桌面端允许正文穿插或重复消息命令和技能，在光标处补全，用行内标签展示；对话引用随正文排布，文件附件仍属于整条消息。
聊天、Bot 记忆（含整理预览）、项目记忆和流记忆的候选框右上角可手动刷新，保留草稿和筛选词，无匹配时也可刷新。
`/` 重读对应目录的命令和技能，`//` 仅重读已激活的网络技能索引，不下载仓库；刷新失败保留原列表。`@` 文件补全不显示刷新按钮。
各命令以后一条有效调用为参数边界，按原文顺序展开成一个模型回合，跳过代码、路径、界面命令和内置 `/trim`。
复制、撤回和回退使用原文。日志保留发送时的命令类型，旧记录不反推命令。
`/review` 默认只读审核暂存、未暂存及新增文件，也可指定提交、分支或文件。检查需求符合度和代码质量，区分新增与已有问题，按严重程度说明位置、触发条件和影响。
`/simplify` 只在有明确收益时简化指定代码或本次任务的改动，以可读性和可维护性而非行数为准，验证行为不变。
`/refactor` 重构指定范围的代码，避免过度设计和夹带功能变更。较大重构分步验证行为不变，性能优化尽可能提供前后实测对比。
`/optimize` 优先实测定位瓶颈，保持行为不变，在可比条件下报告优化前后数据。无法实测时明确说明。
区分测量波动与实际收益，确认无效或引发回归时只撤销自身对应的优化改动。
`/ui-polish` 默认精修本次任务涉及的界面，保留原有功能、交互和设计风格，按实际渲染调整布局与排版，提供前后截图或说明未实测原因。
`/verify` 默认只验证本次改动，以最终改动对应的实测证据区分通过、失败和未验证，不把本地结果当成目标环境结果。
`/acceptance` 依据已确认需求逐项核对交付证据，检查遗漏、偏差和额外改动，测试通过不等于验收通过。
`/qa` 用隔离数据模拟用户操作，默认测试本次改动，重点探索组合操作和状态变化，核对反馈与实际结果并报告复现证据，不改代码。
审核、验证、验收不主动改代码；这些约定由命令正文表达，不额外调度。
`/debug` 依据复现和证据定位根因，区分只排查与修复。`/test` 按预期行为补充测试，尽可能验证回归用例修复前失败、修复后通过。
`/impact` 只读分析依赖和影响范围，区分事实与推测。`/commit` 默认只提交本次任务改动，保留无关暂存状态，不默认推送。
`/handoff` 只整理可独立使用的交接说明，不默认创建对话、工作树或派发任务。实际交接使用 `/worktree`。
`/cleanup` 默认只清理本次任务确认无用的遗留项。`/docs` 按实际实现同步相关文档。两者只要求检查时不改文件。
`/explore` 只读追踪代码和调用关系。`/compare` 只读对比方案、实现或版本，不切换分支或改动工作区。
首次 `/plan` 开始规划，普通讨论不算开启。规划中再次调用只汇总、不授权执行；明确要求动手后在当前对话组织执行。
对照需求和现有实现按需拆分可独立验收的任务，按依赖和关键路径安排顺序，权衡并行收益、协调成本及修改冲突后建议分工。
方案详略按任务规模决定，区分预算和预计耗时；用 `/worktree` 交接时传递完整方案，包括时间预算和退出条件。
规划、只读调查、时间预算与退出条件都依赖对话中的提示词，不新增持久状态、强制只读、精确定时或自动调度。
`/dispatch` 由 AI 自行分工、处理阻塞、核实成果。需要隔离时用 `worktree start` 创建子对话，或登记获准复用的同项目对话。
桌面和网页父回合用 `dispatch start [--budget 秒数]` 获取 ID，`add`、`remove` 管理名单，`status` 立即查询。
`status`、`watch` 返回成员待答问题组的 ID、等待状态、问题及选项，不传草稿。父对话在授权内回答，需裁决的汇总询问用户。
`answer 调度ID 对话ID 问题组ID` 从标准输入接收按题序排列的 JSON 答案数组，复用原提问接口，已答或失效的问题不再投递。
`watch` 由前台 CLI 每 10 秒查询这些成员，问题或状态变化、无运行或待答成员、父对话有新输入或到时就返回。
默认及最长等待均为 300 秒，`/dispatch` 提示 AI 将本次 Bash 工具的 `timeout_s` 设为 330，不改变全局超时。
`send` 从标准输入向空闲成员发送后续指令，不插队、不自动重试。预算按共享实际时间限制等待和追加投递，不是子进程计时器。
`finish`、父回合结束或服务重启即失效，不中止已启动的子对话，无回调、后台续行或自动验收。
网页和桌面端在父对话输入框上方显示可折叠的只读调度面板，列出已用时间、可选预算和最近查询的成员状态，点击名称打开对话。
面板随调度开始和结束显示、隐藏，切换或刷新从会话状态恢复；不单独轮询，不展示提问或草稿，空闲不代表任务完成。
交接默认从父对话当前工作副本的已提交版本创建，`--base` 优先；无父对话时从主目录当前提交创建。Git 仍使用独立分支。
交接命名遵循用户指定和项目惯例，支持大写、数字开头和层级分支；`--title` 可另取子对话标题，目录名由任务名派生。
按项目、发起对话、模式和名称防重。未投递且无遗留资源可以重试；清理后名称可复用，投递未确认时不重发。
两种交接共用创建流程。子对话首发前核对实际工作目录；当前对话只记录待切换和结果，同路径替换也不切换。
Hg 交接和 `-s` 默认在新 Share 中创建任务同名的命名分支并绑定对话，不建书签；`--bookmark` 改用独立书签。
`/worktree` 默认沿用发起对话连接；仅用户指定分组或授权跨连接选择时，查询和创建可用 `--connection` 指定 ID 或唯一名称。
`models --json` 只列连接名称、ID 和所选连接的候选信息。`--model`、`--effort` 首条消息前生效，不改变父对话或全局默认值。
`--manual-model` 仅用于用户明确指定的未验证模型。`-s` 不切换连接或模型。
默认新建子对话并投递一条消息；`/worktree -s`（`--no-child`）在本回合成功结束后切换当前对话，不派发或自动续行。
主线由 AI 判断后用 `--mainline` 指定，`--no-mainline` 保存无主线。独立于 `--base`，不自动合并、推送或清理。
交接需当前实例的后台服务。切换前复核版本、登记、信任、会话与终端占用，成功后底栏三个按钮刷新。
原工作分支正常前进或仅回同步偏好改变不拦截切换；原分支回退、改选主线或新副本版本变化仍拒绝。

F017 仅在对话树删除确认框提供，默认不清理。完整检查其他会话（含归档、未发消息、子目录），可从名单跳转。
手动勾选时，Git 以仓库实时登记的附加工作树为准，不限目录、不要求 Freehand 创建凭证。确认时复核目录身份、
分支和提交，目标变化须重新确认；删除保留分支。Hg Share 连同本地书签一起移动：
macOS 15 及以上、Windows 和 Linux（需要 `gio trash`）均移入系统废纸篓或回收站。
系统回收不可用或移动失败时保留登记并报错，不改为永久删除。
右侧工作树和删除对话时，手动勾选可回收外部 Hg Share，无需创建登记。主目录和外部 Share 须均已信任，
现场核对共享仓库和目录身份；不勾选不动磁盘文件。AI 和瀑布流清理仍限托管 Share。
移除 Hg Share 不要求提交已合入主线，共享仓库保留提交历史。
系统废纸篓放回文件夹不会恢复托管登记。
清洁度按 Git / Hg 原生忽略规则判断，已跟踪改动及普通未跟踪文件仍阻止移除。被忽略文件不阻止清理：
Git 随工作树删除，Hg 随整个 Share 移走。版本面板的 Hg 移除复用同一检查。
普通删除与勾选清理在快照尚未写完或资源争用时返回 409，待完成后手动重试，不排队删除。
后台快照保存到回调结束持有共享锁。两种删除独占该锁，并通过 `Controller.session_lock()` 保护移除与移入废纸篓；锁冲突时拒绝删除，异常退出后释放锁。
恢复废纸篓中的会话不会重建工作树。

F019 右侧工作树分页当前目录置顶，其余只按检出提交时间倒序（Git HEAD 提交者时间、Hg 第一父提交时间）。
同时间保持列表原顺序，未知时间不显示并排在末尾。文件修改、书签移动和对话活动不影响时间或排序。
Git/Hg 工作树快照均不统计文件改动数量。占用标签和跳转独立于排序，操作前的核验不变。
工作树、分支和书签的时间紧跟左侧名称，悬停可查来源和本地时间。分支和书签显示所指提交时间，不代表切换或移动时间。Hg 工作树标题不显示修订号。

F019 右侧「分支」只读本地引用。Git 批量读取分支、当前标识、提交和时间；未出生或游离时补查当前名称，
有上游时只计算当前分支的本地同步计数。Hg 并行读取当前检出、命名分支和书签。不等文件状态、工作树、占用、PR 或项目脚本。
分页结果更新当前标识，不替换公共摘要；打开顶部工作区菜单时再核对操作，点击面板推送时另查目标。

F019 Git 对话分支页保留主线选择，顶部同排提供「搜索」「新建」「AI 清理」。搜索只过滤列表，新建从当前提交建立分支，
不切换或修改对话绑定。AI 清理按需读取所选主线和各分支末端提交时间，将请求追加到输入框，不自动发送或删除。
草稿要求 AI 先分析至少七天无新提交的分支，列出建议及依据；另收用户明确确认后才复核并非强制删除所确认的本地分支。

F019 Hg 对话分支页同样在主线下搜索本地书签和命名分支；「新建」创建非激活书签，命名分支另设下一次提交的名称。
「AI 清理」只追加草稿，按所选主线和变更集时间分析至少七天无新提交的项，分别列出删除书签与关闭命名分支的建议。
用户另发确认后才复核执行；激活书签须明确确认取消激活并删除，关闭命名分支须无人使用且仅有一个未关闭的头。

F019 右侧工作树页「AI清理」加到新建和刷新之间。仅为已有对话追加草稿，用户自行发送；至少七天无新提交才建议清理，
按 Git HEAD 提交者时间或 Hg 第一父修订时间核对，不按工作树创建时间。AI 先只读列出候选，等用户另发确认后逐项复核。
Git 仅用非强制原生命令；Hg 复用托管 Share 退役和登记清理。二次确认由 AI 遵守，不另存提案，不调用自动刷新，
也不在回合结束时重读已打开的工作树列表。手动刷新后才移除旧行。实时检查使用桌面或本地后台服务，不用展示快照授权。

F019 项目和对话的工作树页共用一次确认和移除进度提示。Git 删除干净的附加工作树并保留分支历史，
Hg 可移除的 Share 移入系统废纸篓；只能取消登记或从列表移除时明确标示且保留文件。取消不操作，失败保留行并可重试。
成功提示目标名称，按路径和身份从当前列表和 F033 快照移除对应工作树及占用信息，不重新扫描仓库；
连续操作时按下工作树行至点击完成期间延后移行和重绘。快照写入失败另行提示手动刷新。

F019 在进入或重开对话、界面操作完成及回合结束时核对实际目录。工作树列表改用 F033。
不按 Bash 命令逐条刷新，不轮询。除右侧移除成功同步对应行外，工作树列表仅在明确刷新后同步。
已绑定对话的普通摘要不附带工作树候选列表。切换时由可见版本分页一并更新底栏，不再为同一目录重复读取摘要。
窗口获焦时只轻量核对 F022 当前分支，不刷新版本面板。右栏保留占用会话标签和跳转。

F022 在已有对话输入框下方分别选择工作树和分支。底栏三个菜单间距 12px（窄屏 6px），竖线居中。
底栏显示本对话指定的 Git 分支或 Hg 命名分支，版本面板显示实际检出。新对话按创建时的工作位置初始化，
仅记录缺失时补记。记录损坏或目录不符时底栏提示，保留原文件。
主动切换工作树、切换或新建并切换分支成功才更新；刷新、重开、外部命令不改指定值。
窗口、输入框或分支按钮获焦及悬停分支时只读核对，不轮询。不一致时显示黄色三角叹号，悬停查看两个分支名。
工作台拒绝发送并保留草稿。分支菜单置顶显示当前分支；不一致时改为「对话分支 / 切回」和「实际分支 / 采用」两行，
搜索只筛选其他分支和书签。「切回」走原切换流程，失败保留指定值和警告；「采用」仅改本对话，不执行检出。
不比较主线合并目标和 Hg 书签。不自动切回，不拦截外部命令。

F022 底部分支菜单通过 `checkout_picker.py`（`perf/checkout-picker`）单独读取，不等待右侧分页、文件状态、
活动时间、对话占用或 PR 查询。工作树菜单共用 F033。
已有对话的底栏分支与主线菜单（含右栏主线入口）共用 `branch_snapshot.py` 本地持久化候选快照。
首次缺少快照时读取一次，此后不轮询、不过期，点击右上角刷新才重新查询；悬停查看上次刷新时间。
刷新保留搜索和原列表，查询失败可重试。Git 本地分支按仓库共享，Hg 命名分支按存储共享，书签按目录隔离。
当前分支菜单读取当前目录书签，主线菜单使用主仓快照并自动补充已登记 Share 的书签。当前检出及活动书签不从快照推断。
切换前实时核对候选类型，失效时不回退到远端分支、同名书签或修订号。回归：`test_branch_snapshot.py`。
工作树与分支菜单顶部直接显示路径或分支名，不加“当前”前缀。搜索只筛选其他选项，工作树搜索匹配完整路径、
缩写路径及可用的分支和书签。工作树菜单按最长路径自适应宽度，绝对路径不缩写、单行显示，超出窗口时可横向滚动。
底栏三个菜单悬停或键盘聚焦可复制工作树完整路径、分支名或书签名。工作树还可在系统文件管理器打开，
操作不切换对话目录、不关闭菜单。工作树下拉不提供管理入口；分支下拉不重复路径，不提供新建分支或打开面板入口。管理功能保留在右侧面板。
Git 和 Hg 分支候选项只显示图标与名称。Hg 以书签图标区分活动书签和其他书签，支持同时搜索命名分支和书签；
底栏和菜单不显示修订号，移除菜单中的手动切换版本入口，不影响面板和后端的版本操作。

F024 输入框默认一行，换行、折行和改变可用宽度时重新计算高度，超过窗口高度的 40% 后在框内滚动。
输入框可见边框与 F023 对话内容等宽。新对话左侧「新建」按 F030 选定的工作位置创建对话，不发送消息；
输入文字按手动标题保存，空标题显示「未命名对话」，首次发送后仍可自动命名。保留附件，创建成功后左侧恢复附件按钮。
右侧发送按钮和 Enter 仍按原方式发送。回归：`test_web_checkout_draft.py`、`test_web_child_checkout.py`。
下方工作树按钮、模型按钮分别与输入框左右边框对齐。模型与 F022 各自控制显隐，不依赖仓库状态。
模型名和连接来源使用工具栏剩余空间，仅在空间不足时省略，优先保留模型名、推理强度和菜单箭头。
窄屏工具栏保持单行，优先压缩右侧模型信息，再省略过长的工作树和分支名称，极窄时只显示两者的图标。

F027 和 F018 共用 Markdown 发现与覆盖规则。仅内置 `/trim` 由网页、终端本地接管，不进入普通消息路径，不提供 `freehand trim` 子命令。
本地扫描不受 F026 的 64 轮窗口限制。按需发起一次独立、无工具的模型请求；提示词与含意图、统计和摘录的 JSON
合计最多 4,608 个 UTF-8 字节（非精确计费 Token）。超限、无可删范围或分析失败时不删除，也不回退到主对话。
AI 可拒绝或提出轮数与两个清理开关，待确认方案只在内存中有效。分析、取消、确认均不添加模型消息。
收到「确认裁剪」后重新核对文件和引用，变化即作废。`history_trim` 记录保留的前置图片数，完整和分页重放必须一致。

F028 在已有 Git / Hg 对话底栏的分支选择器右侧显示第三个菜单，默认目标为主工作树分支。
Git 按对话选择本地分支，不切换检出。在刷新和打开菜单时复核两个方向的提交包含关系。
右侧「分支」页顶部也可搜索、选择或取消主线，与底栏双向同步。该菜单只选主线，双向合并按钮仍在底栏。
无主线或所选主线就是当前分支且两端版本一致时，底栏菜单上方推送、下方拉取，左侧本地、右侧云朵图标标识远端。
无主线时操作当前分支，不写入主线配置。已选目标失效时不回退到远端操作；不同分支即使提交相同也不显示远端操作。
Hg 还要核对工作目录和活动书签。服务端拒绝自合并。
`mainline_push.py` 仅点击后联网，确认后复核目标和版本。Git 徽标读取本地跟踪记录，推送目标和拉取上游分别解析。
Hg 优先推至 default-push、从 default 拉取，限指定版本或当前命名分支及必要祖先，不发布其他分支头或移动远端书签。
主线菜单的拉取仅快进干净工作目录，保留分支和活动书签；原 Hg 远端面板拉取仍只下载，不更新工作目录。
推送遇到远端待整合提交、确认拉取遇到分叉或 Hg 多头时交给当前对话。权限、网络、占用、未提交修改等不交接。
不自动提交、强推或交给 AI 重试推送，整合完仍需用户重新确认。测试见 `test_mainline_push.py`。
菜单首项「无主线」按对话记住取消选择，隐藏两个合并按钮与「AI 自动合并」。
F068 底栏「分支」菜单的「AI 自动提交」默认关闭、每对话独立，与「AI 自动合并」分开；开启时显示星标。
后续回合复核当前工作树、分支与 Hg 活动书签，仅为匹配的可写回合追加内置 `/commit` 规则。
AI 只提交本轮开发的改动，不推送、不自动合并。与自动合并同开时先提交再合入，不重复提交。
只读、显式 `/commit` 或 `/merge` 回合不追加自动提交规则；关闭时不为此功能读取版本库。

F028「AI 自动合并」仅在已有对话底栏主线菜单中设置，默认关闭。新对话首发不授权自动合并。
开关按对话保存。开启后底栏显示星标；取消或更换主线清除授权，来源目录、分支或
活动书签不匹配时不生效。同一目标不能开启。
由 `extensions/auto_merge.py` 在 Web 每轮开始时读取设置，不干预已启动的回合，不在后台执行合并。
未开启时普通回合不追加合并提示，也不为自动合并查询版本库。
本轮合并指令临时附在系统提示词末尾，固定规则在前、仓库数据在后，不写入用户消息或对话历史。
开启后 AI 判断开发任务及执行时机，开发前按需只同步主线，交付前复用内置 `commands/merge.md` 完整流程。
`/merge` 可独立调用，默认同步主线、验证、合入并回同步，冲突在开发工作树解决后继续。可限定方向或本次目标。
显式命令回合读取当前主线，不额外触发自动合并，不修改开关。用户明确限制优先。手动按钮、快捷合并独立不变。
模型执行不保证成功；中断后不自动续做。`test_ai_merge.py` 用模拟服务核对指令顺序、关闭和来源保护。
仅当主线有提交待合入当前分支时，下箭头高亮蓝色，点击双箭头直接合入当前分支。主线名称和下拉箭头仍打开菜单。
底栏上箭头 → 表示主线是否包含当前分支，下箭头 ← 表示当前分支是否包含主线。已包含的箭头淡至 20% 不透明度，
待合入主线的上箭头使用正常文字颜色，
无主线或状态未知时为灰色；悬停显示两向说明。对话树仅在当前分支有提交待合入主线时显示双向箭头。菜单不重复显示状态摘要。
底栏双箭头旁只显示当前分支落后主线的提交数，随后台摘要刷新。菜单两个按钮右侧分别显示对应方向的待合并提交数。
数字为零、状态未知或无需合并时隐藏。不计未提交修改；Hg 纯回合并仅保留历史差异说明，不显示待合并数字。
打开已有对话先显示目录、绑定分支及已保存的主线或书签；明确取消才预览「无主线」。
Hg 默认主线及匹配的书签按对话和目录预览上次确认的名称，尚无名称时显示「主线」。预览不复用提交、计数或合并权限。
普通首屏只请求实际分支与双向包含摘要，候选列表点开再查，项目脚本和完整仓库操作按需读取。
预览不授权合并，不更新会话树标记；后台核实后才更新警告、书签与箭头。主线菜单顶部固定显示当前分支或
书签名称，可悬停复制；未设置时显示「无主线」。搜索仅筛选其他选项，有主线时「无主线」排在候选首行。
名称预览只读；摘要确认后即可操作，无需等待其他候选。
Hg 摘要一次取得双向计数；主仓分支和书签使用 F022 候选快照，手动刷新同时复核当前主线状态。
复用同一对话和目录的候选及进行中查询，原位刷新保留搜索；读取超过 15 秒或失败可重试。执行合并前再次校验。
Hg 外部 Share 与仓库主目录均受信任且共享关系核实后，可作为当前对话来源，无需登记；目标仍限主目录或已登记 Share。
Hg 主线菜单将未关闭的命名分支和书签分组单选，也可选「无主线」。书签仅在重名时标注工作树，悬停可查看所属分支和完整路径。
打开菜单先显示主仓候选和已选目标，自动分批并行读取其他已登记 Share 的私有书签，不切换分支或激活书签。
命名分支跟随本地修订号最大的未关闭分支头，每个名称仅一项；不按提交日期排序，不自动合并或删除旧头。
书签按所属目录和名称跟随；保留已明确绑定其他 Share 的旧目标，失效时不回退到同名主仓引用。
上方「当前分支 → 主线」、下方「当前分支 ← 主线」显示实际分支名，按提交关系独立启用并复核两端提交。
Hg 同名分支用书签区分，仍同名则标注当前和主线。两方向均单独操作。
后者只更新当前分支，不写主线。前者在双方分叉时先把主线合入当前分支，复核两端后再合回主线，全程留在原分支。
Git 执行合并只查询两端分支，主线只快进到整合后的提交；目标未检出时借用临时工作树，不强制清理。
合入主线不以目标会话忙碌为失败原因，仍检查当前操作目录、检出身份、未提交修改和未完成的 Git 操作。中途分支变化则停止，保留已完成的整合。
双向手动合并（含快捷箭头）成功后，发起对话的时间线显示一次来源 → 目标，并在模型历史中写入一次工作区事件，
包含来源、目标、当前分支和 Hg 书签。记录不启动新回合，不计为用户提问；后续请求随历史携带，已包含时不记。
工作目录占用、未提交修改等阻止合并时只弹出提示。仅确认合并冲突后向发起对话发送一次普通消息，忙时排队。
不自动重试、不推送，不直接转发钩子输出。
合入主线发生冲突时，要求在原分支解决并验证，通过后再合回主线。

Hg 未配置时默认主仓的活动书签或命名分支。选择命名分支不隐式绑定主仓活动书签。
双向操作在仓库写锁内复核当前目录、分支、书签和两端提交；菜单打开后目标变化则拒绝旧请求。
反向合并仅读取已核实的主线提交，不检查独立主线目录的占用和文件状态，只更新当前工作目录。
正向合并在目标检出完全匹配时原地执行，未检出时用临时 Share，
不切换现有目录；选择非活动书签只快进该书签。旧版明确绑定的 Share 保留工作父提交语义和额外分叉保护。
同分支可快进，跨命名分支保留目标分支。
跨命名分支回合并后，若主线尚未包含的提交全是从主线合回且未改动内容的合并提交，不再提示合入主线。
两个按钮都提交干净的合并，冲突时仅撤销本次合并后交给对话；旧面板的非快进合并仍需审阅并提交。

F030 新对话从左到右独立编辑前缀、工作树、分支、书签（仅 Hg）和主线。聚焦输入框时，下方只显示对应面板，按框内文字过滤。
默认显示工作树全宽列表，主工作树置顶；输入前缀后优先展示对应分组。工作树按路径、分支名和书签过滤，分支面板只读显示占用。
已列项目先恢复对应草稿及工作位置，侧栏独立刷新。
关联对话数、忙碌状态和最近使用时间来自 F033；没有快照时仍可在当前目录首发。
单项目归属校验见 `project_access.py`，复用侧栏会话编号提示但重新核对磁盘记录，不缓存授权或跨项目复用。
选择工作树按实际目录与检出分支回填。主线面板直接列出候选，选择主线只更新主线框，留空表示无主线。
打开草稿时 Git 项目根目录使用实际检出。手输名称时的勾选、新建和冲突提示只作预览，首发按实时登记解析目录并由仓库核验分支。
手输名称匹配缓存项不改变新建工作树的来源。已移除的名称可以复用；明确选中的目录被替换时须重新选择。
前缀默认留空，同时作为新工作树的上级目录和分支前缀；Git 和 Hg 按受管根目录内的相对路径区分同名工作树。
粘贴完整分支名按最后一个 `/` 拆分。子对话默认保留完整的带编号分支名，填入前缀后替换原分支前缀。
编辑工作树名时分支名称跟随，改前缀不解除跟随，手动改名称才解除。从列表重选工作树时按实际检出填入。
`web/branch-prefix.js` 的候选只来自本浏览器新对话成功创建分支的历史和内置常用前缀，按最近使用优先去重。
不从项目分支提取候选。输入后仅显示不区分大小写的开头匹配项，不限制自定义前缀。
首发绑定工作树实际检出，或按输入创建新分支和可选的新工作树。禁止切换已有分支，使用已有分支须选择对应工作树。
子对话默认使用直接父对话的工作树名与分支名，追加相同的 `-01` 起递增编号，任一重名就顺延。默认主线为父工作分支，允许改选。
父目录按实际路径核对，无法预填时说明原因并允许手选工作树。使用父目录建议时，首发复核父绑定。
普通对话和子对话均从来源工作树首发时的实际提交创建分支或工作树，不要求快照提交号一致。新工作树不带入未提交改动。
主线默认沿用项目上次首发选择或主工作树分支，可选「无主线」；允许主线与工作分支相同。选择主线不检出、不合并。
Hg 新对话建分支和子对话编号也避开工作目录中尚未提交的分支名。父分支未首次提交时，子对话仍保存并显示其名称，
不为此创建空提交；父分支有实际提交后才可合并。主线可手动改选或清空。
Hg 先显示工作目录，按选中目录读取分支和书签；首次打开主线面板时自动补充其他已登记目录的书签。只在当前新对话页面
复用同目录请求和成功结果，不持久化或跨页面复用。重新新建、切换项目后重读，迟到结果不覆盖当前目录。
项目脚本仅手动运行。
F030 关闭弹窗时释放表单与取消、键盘回调。离开新对话、首发进入会话或重新新建时，解除旧页面的菜单、快照按压监听，
取消其未完成的只读请求；保留 F033 共享刷新及已提交的写操作。只在 Chrome 回归测试中主动触发垃圾回收。
F030 切换主线只更新主线面板与主线输入框。Hg 顶部自动摘要复用本页初次检出，命名分支在本页共享，
目录状态和活动书签按选中目录读取，主线搜索不重复请求。占用统计只随工作树快照更新。
Hg 主线与已有对话一样分组单选，输入框只显示名称，图标区分类型。同名条目须点选来源，主线不改变活动书签。
书签框回填当前活动书签，候选仅来自当前目录；可选择同分支书签，
也可输入新名称。清空只停用，不删除或移动原书签。新 Share 不继承来源目录的私有书签，书签名不加共用前缀。
点击「新建」或首次发送时执行选择，可同时创建 Share、命名分支及书签。
右侧工作台新建 Git 工作树与 Hg Share 共用起点、目录、分支和实时结果预览。
Hg 分支「沿用／新建」、书签「不使用／新建」分别选择。输入框常显，默认只读显示继承的命名分支和无书签。
切到新建时才使用建议名称；手动修改后解除该项联动，切回默认不提交该名称，同次弹窗再切到新建保留手填值。
工作台确认即创建。同名目录报错，不随机改名。
普通首发选择的是已有目录，不锁定快照里的提交、分支或活动书签。核实身份、同仓归属和信任后绑定实际检出，
同名主线随提交前进，不自动切换或刷新列表。其他对话使用中和未提交文件不阻止普通绑定；已有对话的分支提醒不变。
建树、建分支仍核对目录身份、仓库归属、来源分支和活动书签。新建或停用书签仍复核起点与引用。失败保留草稿，不换目录重试。
非仓库、无项目或初次读取时缺少对应 Git/Hg 命令，隐藏选择区，在原目录正常对话；已有对话仍用 F022。
选定工作位置后工具才不可用，仍拒绝首发并保留草稿。升级时核对项目切换、迟到响应、低窗口和 F023 宽度设置。

F031 仅当已选项目及其上级未受版本管理且有可用工具时，输入区左下角提供创建入口。单一工具直接显示名称。
明确确认后立即初始化，不等首发，不创建会话。Git 初始分支优先读取用户配置；Hg 初始书签须显式创建空提交。
默认只初始化；即便创建空提交也不添加项目文件。不推送，不安装。成功后刷新 F030，保留输入、模型和附件。

F032 两条下划线均为 50% 不透明度，从标题文字左侧起依次排列，绿线紧跟蓝线，间隔 2px。蓝线消失时绿线与标题左对齐。
右侧绿线按空闲会话的更新时间随树刷新，默认 60 分钟后消失。左侧蓝线在树中选中会话时填满，
默认再点击其他会话 8 次后消失。折叠、菜单、自动重开不计数。两项均可在「设置 → 外观」调整。

F033 右侧工作树分页的搜索、新建、刷新及 Hg 收集固定在同一行，窄栏只显示操作图标（`fix/worktree-toolbar`）。
搜索仅筛选快照中可见的路径、分支、书签与占用对话名，不触发查询，手动刷新后保留关键词。
同仓库共用一份工作树快照。底栏工作树菜单、新对话工作树栏、右侧工作树页均有手动刷新入口。
三个入口共用刷新和 Hg 收集按钮；底栏工作树菜单与新对话工作树栏在刷新左侧显示收集图标。
首次无快照不扫描。仅点刷新或主动收集 Hg Share 时，依次显示路径、占用对话、检出版本及提交时间。
只收集未归档对话。归档或取消归档后手动刷新，右栏名单、搜索、工作树菜单和新对话的数量与悬停名称同步更新。
快照不可读或版本不符时提示手动刷新，不显示过期数据、不自动扫描或改写。删除工作树时仍独立检查包括归档对话在内的所有绑定。
失效不自动重查，创建、换对话、搜索、回合结束、重启都不改快照。切换、删除和首发独立实时复核。
手动切换（含瀑布流）采用工作树实际分支或书签，Git 移除也不要求版本与列表一致。上次读取失败不阻止重新选择；
仍核对目录身份与仓库归属，目录被替换时拒绝。

F034 任务数据固定存放在当前 Git 工作树或 Hg Share 的 `.tasks/`，按需创建。项目共享多个平级资料目录，
输入工作树相对路径，以中英文分号分隔，回车保存，选择目录追加。修改资料目录不清空列表、不影响正在编辑的任务。
面板不提供手动新建；通过对话调用 `freehand task create --json` 创建，或指定资料目录后请 AI 增量整理。
列表隐藏编号，标题右侧显示本地修改时间，创建时间排序时显示创建时间，详情和悬停显示完整时间。
新任务文件名为 `<任务名称>-<8位短编号>.json`，完整编号保存在文件内，改名不换编号。刷新时从 `active/` 同名移到
`completed/`，恢复时移回。不支持的任务文件名逐项提示，不改写；不处理集中 `tasks.json`。
资料目录仅接受路径列表，格式错误时提示并保留原配置。切换工作树清空列表，手动刷新才加载。
单任务编辑、执行、恢复只校验该任务版本，其他任务变化不阻塞；同一任务并发修改提示冲突且不覆盖。
单个任务文件损坏、格式错误或含合并冲突标记时隔离并提示文件和原因，不删除、修复或覆盖；其他任务照常使用。
归档同样隔离；普通刷新只按文件名计数，不读取归档正文。展开后按完成时间或更新时间倒序并校正完成率。
刷新发现异名归档与待归档任务短编号相同时，保留两份原文件并提示核对完整编号，不覆盖、不重复归档。
AI 批量整理写入中断时，保留已写入任务，报告新增、写入失败和未处理数量及失败原因；重试跳过已保存的任务。
完成率排除已取消任务；活动区不展示已完成的重复项，并提示已完成任务位于归档。
操作按状态区分：已取消提供恢复，待验收提供继续开发和验收（验收仅改状态不发送消息），待确认提供处理，
已阻塞提供处理阻塞；状态变更与发送消息分开，实际执行需二次确认，子对话选项默认不勾选，取消不发送。
创建和整理检查活动及归档标题，归档按文件名预筛选；编辑改名检查活动标题。子对话继承当前工作位置。
AI 执行进度只通过 `freehand task update` 更新指定任务的执行字段，校验工作位置、目标和版本，保留用户手改。
有提交要求时在 Git/Hg 提交前更新任务文件，无提交要求也使用同一命令。执行结束不解析回复或再次写任务文件，
未调用或命令失败不从回复补写。只有「AI 整理任务」从回复 JSON 导入新增项。面板不自动暂存、提交、合并或推送。
未保存编辑在搜索、筛选、排序、修改资料目录时保留，刷新、切换分页或关闭面板需要放弃时复用确认弹窗。

F035 对话树中按项目顺序为偶数位置的 `.proj` 分组增加略亮底色：浅色主题 `#ffffff`，深色主题 `#1e1e24`。仅作用于 `#tree-groups > .proj:nth-child(even)`，不改变边距、行高、点击区域、折叠、层级和滚动，列表视图与其他界面不受影响。

F036 仅在离开时未跟随最新的会话恢复阅读点。按轮次、正文块和字符偏移定位；跨页按需读取，超出 F026 范围时停在最早可见轮。
滚动、切换或重新选择时间轴可中断恢复。保存不涉及模型上下文、日志和消息正文，回到底部后清除书签。

F060 最近 64 轮每轮可存一枚书签，当前轮记录阅读行，其他轮记录提问位置。旧轮从时间轴分组预览操作。
点击书签沿用时间轴平滑滚动，开启减弱动态效果时直接定位。自动恢复阅读位置不播放动画。
位置和短摘要随本地界面状态保存，不改变正文、模型历史和自动阅读进度的存储格式。

## 回归测试索引

测试路径相对 `tests/`。在项目根运行 `uv run pytest -q tests/文件名`，涉及浏览器时追加 `--require-browser`。
跨模块升级另跑 `test_extension_boundaries.py`，特别检查独立运行时导入、请求计量和适配器清理。
0.2.0 平台与联网策略：`test_osutil.py`、`test_winpty.py`、`test_copilot.py`、`test_web_copilot.py`、
`test_catalog_auto_sync.py`、`test_updates.py`。发布配置和首页分别见 `test_release_workflows.py`、`test_readme_i18n.py`。

| 编号 | 相关测试文件 |
|---|---|
| F001、F012、F014 扩展边界 | `test_extension_boundaries.py` |
| F001 编辑恢复 | `test_runtime.py`、`test_interactive.py`、`test_image_snapshots.py`、`test_retry.py` |
| F001 轮中保存 | `test_runtime.py`、`test_extension_boundaries.py`、`test_compaction.py`、`test_context_window.py` |
| F001、F014 | `test_snapshots.py`、`test_runtime.py`、`test_providers.py`、`test_compaction.py`、`test_rewind_preview.py` |
| F001、F014 恢复 | `test_headless_history.py`、`test_provider_conformance.py`、`test_local_action_boundaries.py` |
| F002 图片 | `test_web_streamed_images.py`、`test_web_images.py`、`test_web_svg.py`、`test_server.py` |
| F002 跨页折叠 | `test_web_paged_turns.py` |
| F002–F005 | `test_asked_count.py`、`test_history_pages.py`、`test_session_history.py`、`test_server.py`、`test_acp.py` |
| F006 | `test_web_svg.py`、`test_web_images.py`、`test_web_streamed_images.py` |
| F008 流式绘制及恢复 | `test_web_pacer.py`、`test_web_composer.py`、`test_web_feel.py`、`test_server.py` |
| F007、F008 | `test_web_timeline.py`、`test_web_reading_position.py`、`test_history_pages.py`、`test_web_feel.py` |
| F009 | `test_mercurial.py`、`test_hg_management.py`、`test_web_mercurial.py` |
| F010 | `test_hgshares.py`、`test_web_mercurial.py`、`test_worktree_files.py` |
| F011 | `test_workspace_context.py`、`test_web_model_worktree.py`、`test_gitflow.py`、`test_web_branch_picker.py` |
| F011 Git | `test_git_executable.py`、`test_worktree_files.py` |
| F011 重开 | `test_reopen_checkout.py`、`test_extension_boundaries.py`、`test_web_sessions.py` |
| F012 | `test_conversation_tree.py`、`test_web_conversation_tree.py`、`test_web_sessions.py` |
| F013 | `test_scheduler.py`、`test_workspace_context.py` |
| F015 | `test_web_layout.py`、`test_web_conversation_tree.py`、`test_web_no_project.py`、`test_web_e2e_more.py` |
| F016 | `test_usercommands.py`、`test_setup.py`、`test_web_workbench.py` |
| F017 | `test_tree_delete.py`、`test_web_tree_delete.py`、`test_gitflow.py`、`test_hgshares.py`、`test_server.py` |
| F018 | `test_usercommands.py`、`test_tui_fixes.py`、`test_web_server_extras.py`、`test_web_e2e_more.py` |
| F018 对话调度 | `test_dispatch.py`、`test_web_e2e_more.py` |
| F018 候选刷新 | `test_web_workbench.py`、`test_web_bot_panel.py`、`test_project_memory.py`、`test_flow_memory.py`、F063 回归 |
| F018 行内标签 | `test_web_composer.py`、`test_web_e2e_more.py`、`test_web_server_extras.py` |
| F018 终端 | `test_inputs.py`、`test_interactive.py`、`test_status_line_command.py` |
| F018 交接 | `test_worktree.py`、`test_web_model_worktree.py`、`test_workspace_context.py`、`test_packaging.py` |
| F018 选型 | `test_worktree_models.py`、`test_model_efforts.py`、`test_connections.py`、`test_saved_model_lists.py` |
| F019 工作树 | `test_checkout_views.py`、`test_web_vcs_review.py`、`test_web_mercurial.py`、`test_web_checkout_menus.py` |
| F019 分支 | `test_branch_view.py`、`test_web_checkout_refresh.py`、`test_checkout_picker.py`、F009、F022 |
| F019 移除 | `test_tree_delete.py`、`test_web_worktree_removal.py`、`test_web_vcs_review.py`、`test_web_mercurial.py` |
| F019 | `test_checkout_views.py`、`test_web_checkout_refresh.py`、`test_web_vcs_review.py`、`test_web_ui.py`、F011、F022 |
| F020 | 已移除；旧数据兼容见 `test_workspace_context.py` |
| F021 | `test_web_composer.py`、`test_web_e2e_more.py` |
| F022 菜单读取 | `test_checkout_picker.py`、`test_web_checkout_refresh.py` |
| F022 分支核对 | `test_conversation_branch.py`、`test_web_branch_warning.py`、`test_checkout_picker.py`、F011 重开 |
| F022 | `test_web_branch_picker.py`、`test_web_mercurial.py`、`test_web_checkout_menus.py`、`test_web_model_worktree.py` |
| F023 | `test_web_conversation_width.py`、`test_web_reading_position.py`、`test_web_layout.py` |
| F024 | `test_web_compact_composer.py`、`test_web_attachments.py`、`test_web_suggestions.py`、F021 和 F022 回归 |
| F024 模型菜单 | `test_web_model_picker.py`、`test_web_model_picker_groups.py`、`test_web_ui.py` |
| F025 | `test_web_user_message.py`、`test_web_timeline.py`、`test_web_sent_files.py`、`test_web_layout.py` |
| F007、F026 | `test_web_history_window.py`、`test_web_timeline_history.py`、`test_web_reading_position.py` |
| F027 | `test_trim.py`、`test_usercommands.py`、`test_history_pages.py`、`test_rewind_preview.py` |
| F028 | `test_merge_target.py`、`test_web_merge_target.py`、`test_hg_merge_target.py`、`test_web_hg_merge_target.py` |
| F029 | `test_button_perf.py`；实测显式指定 `button_perf.py`，主线用 `FREEHAND_BUTTON_GROUP=mainline`，无 CI 耗时门槛 |
| F010、F019 工作树表单 | `test_web_hg_draft.py`、`test_web_mercurial.py`、`test_web_checkout_refresh.py`、`test_hg_draft.py` |
| F030 子对话 | `test_web_child_checkout.py`、`test_checkout_draft.py`、F012 和 F033 |
| F030 释放 | `test_web_draft_cleanup.py`、`test_web_dialogs.py`、`test_web_daily.py`、F031、F033 |
| F030 首屏 | `test_project_access.py`、`test_web_draft_speed.py`、`test_web_e2e_more.py`、F012、F019 |
| F030 跨项目草稿 | `test_web_slow_service.py`、`test_web_composer.py`、`test_web_attachments.py` |
| F030 首发 | `test_web_slow_service.py`、`test_web_child_checkout.py`、`test_web_attachments.py` |
| F030 首发连接 | `test_web_model_picker.py`、`test_web_model_worktree.py`、`test_web_hg_draft.py` |
| F030 | `test_checkout_draft.py`、`test_web_checkout_draft.py`、`test_hg_draft.py`、`test_web_hg_draft.py`、F010、F028 |
| F031 | `test_project_init.py`、`test_web_project_init.py`、F030 |
| F032 | `test_web_tree_underlines.py`、`test_web_conversation_tree.py` |
| F033 | `test_worktree_snapshot.py`、`test_web_worktree_snapshot.py`、F019、F022、F030 |
| F034 | `test_task_panel.py`、`test_task_panel_hg.py`、`test_web_task_panel.py`、`test_web_workbench.py` |
| F035 | `test_web_conversation_tree.py` |
| F036 | `test_reading_bookmark.py`、`test_web_reading_bookmark.py`、`test_web_sessions.py`、F008 |
| F037 | `test_bot_memory.py`、`test_web_bot_panel.py`（原对话整理与预览） |
| F028、F037 | `test_ai_merge.py`、`test_bot_context.py`、`test_extension_boundaries.py` |
| F037 | `test_bot_panel.py`、`test_web_bot_panel.py`、`test_scheduler.py`、`test_web_e2e.py`、`test_web_workbench.py` |
| F038 | `test_wait.py`、`test_web_wait.py` |
| F039 | `test_read_only.py`、`test_web_read_only.py`、`test_web_compact_composer.py` |
| F040 | `test_web_project_panel.py`、`test_web_conversation_tree.py` |
| F041 | `test_waterfall.py`、`test_web_waterfall.py`、`test_web_layout.py`；[跨平台验收](todo/瀑布流.md#跨平台验收) |
| F041 流记忆 | `test_flow_memory.py`、`test_web_waterfall.py` |
| F041 流命令 | `test_flow_command.py`、`test_web_waterfall.py` |
| F042 | `test_session_connection_move.py`、`test_terminal_model_connections.py`、`test_web_model_picker_groups.py` |
| F043 | `test_web_timeline.py`、`test_web_history_window.py`、`test_history_pages.py` |
| F044 | `test_inputs.py`、`test_server.py`、`test_web_daily.py` |
| F045 | `test_web_composer.py`、`test_web_model_worktree.py` |
| F046 | `test_user_input.py`、`test_web_user_input.py`、`test_bot_memory.py`、`test_read_only.py` |
| F046 全局设置 | `test_question_settings.py`、`test_progress_settings.py`、`test_web_suggestions.py` |
| F046 回放 | `test_web_tool_titles.py`、`test_web_history_window.py`、`test_terminal.py` |
| F047 | `test_snapshot_limits.py`、`test_snapshots.py`、`test_mercurial.py`、`test_snapshot_stale_lock.py` |
| F047 预热与等待 | `test_web_snapshot_warm.py`、`test_web_snapshot_wait.py` |
| F048 | `test_persistent.py`、`test_web_model_picker.py`、`test_model_efforts.py` |
| F049 别名与数量 | `test_web_project_panel.py`、`test_web_polish.py`、`test_config_schema.py`、`test_web_e2e_more.py` |
| F049 缓存与搜索 | `test_session_search.py`、`test_web_slow_service.py`、`test_web_ui.py`、`test_web_storage.py` |
| F049 概览 | `test_server.py`、`test_web_sessions.py`、`test_web_workbench.py`、`test_web_draft_speed.py` |
| F049 活动 | `test_workbench.py`、`test_web_workbench.py`、`test_web_server_extras.py`、`test_server.py` |
| F049 | `test_web_e2e_more.py`、`test_web_no_project.py`、`test_web_server_extras.py`、`test_web_layout.py` |
| F050 | `test_web_polish.py`、`test_web_retry.py`、`test_web_e2e_more.py`、`test_server.py` |
| F051 | `test_interactive.py` |
| F052 | `test_setup.py`、`test_server.py`、`test_history_pages.py` |
| F053 | `test_shared_skills.py`、`test_skill_disable_model_invocation.py`、`test_web_workbench.py` |
| F054 | `test_web_polish.py`、`test_web_timeline.py`、`test_web_sessions.py` |
| F055 | `test_setup.py`、`test_terminal_startup_cleanup.py` |
| F056 | `test_terminal_model_connections.py`、`test_tui.py` |
| F057 | `test_mcp_oauth.py`、`test_mcp.py`、`test_mcp_redirect.py`、`test_acp_mcp.py`、`test_server.py` |
| F057 常驻进程 | `test_mcp_persistent_folder.py`、`test_mcp_socket_paths.py` |
| F058 Windows | `test_desktop_service_ui.py`、`test_desktop_notifications.py`、`test_desktop_window_chrome.py`、`test_server.py` |
| F058 链接与终端 | `test_web_preview.py`、`test_tui.py`、`test_terminal.py`、`test_inputs.py` |
| F058 语言 | `test_web_locales.py`、`test_web_languages.py`、`test_web_branch_picker.py`、`test_web_model_settings.py` |
| F058 | `test_web_layout.py`、`test_web_workbench.py`、`test_web_suggestions.py`、`test_export_rewind.py`、`test_tui.py` |
| F059 | `test_web_polish.py`、`test_web_daily.py`、`test_web_composer.py` |
| F060 | `test_web_timeline_bookmarks.py`、`test_web_timeline.py`、`test_web_reading_bookmark.py` |
| F061 动图 | `test_web_animation.py` |
| F061 | `test_web_text_quotes.py`、`test_web_composer.py`、`test_usercommands.py`、`test_session_search.py` |
| F062 | `test_web_session_info.py`、`test_web_workbench.py`、`test_workbench.py`、`test_session_connection_move.py` |
| F063 | `test_net_skills.py`、`test_web_project_panel.py`、`test_usercommands.py` |
| F064 | `test_server.py`、`test_web_project_panel.py`、`test_waterfall.py` |
| F065 | `test_project_memory.py`、`test_web_bot_panel.py`、`test_web_project_panel.py`、`test_net_skills.py` |
| F066 | `test_image_thumbnails.py`、`test_web_streamed_images.py`、`test_web_images.py`、F061 回归 |
| F067 | `test_commit_stats.py`、`test_web_project_panel.py` |
| F068 | `test_ai_commit.py`、`test_web_checkout_menus.py` |

新增功能时分配新编号，补齐以上三表。变更时更新对应行；移除时保留编号和替代说明，避免旧记录指向其他功能。

F037 Bot 是现有对话的一种模式，不是单独的助手或聊天窗口。对话右侧面板的「Bot」分页始终可见，打开不等于启用；
新旧对话缺少配置时均为关闭。开启或关闭只保存本对话的开关，关闭保留配置、历史、草稿和工作位置，恢复时照旧可用。
名称、模型、项目、工作位置和运行状态均取原对话，改名后分页同步显示；同名对话按会话 ID 隔离，互不影响。
开关和编辑本身不发消息、不调用模型、不改变工作树或定时任务，普通对话照常使用定时任务。

职责和记忆各有一个文本框，自动保存到当前对话，不写入聊天草稿。技能并入记忆，不再单独配置。
行首或空白后输入 `/` 补全内置命令、自定义命令和本地技能，输入 `//` 补全已激活的网络技能。
与项目记忆共用候选和解析，按首次引用顺序去重，跳过代码、路径和不可用项。
开启时，控制器每轮临时附加职责、记忆和可供模型使用的引用索引（名称、描述、路径），不改技能本体。
记忆限 2,000 个字符，超限提示并保留原文，整段不发送。改动及关闭从下一轮生效，同轮工具续请求复用。
点击记忆框右上角「AI 整理」在原对话发起普通回合，沿用当前可用上下文和工具权限，忙时提示等待。
请求和回复留在对话历史。仅解析该次成功回合的最终回复，不注册全局命令，不调用独立模型。
整理提示要求保留命令及技能引用和使用条件。预览可编辑、可补全技能，不参与自动保存；取消恢复原文，采用前复核原记忆和开关。不自动收集记忆。
关闭时不扫描技能、不查计划。开启后例行任务只读当前对话的计划摘要，不申请写锁，状态文案复用定时任务分页。
排队和启动中不显示为运行中；计划文件不可读时只在该行提示「暂不可用」。整行始终跳到原「定时任务」分页，
Bot 内不提供管理操作。不做自动学习、隐藏注入或后台执行。

F038 网页和桌面端以 `/wait` 开头，拖入同项目对话引用，正文可含其他消息命令。每个对话最多一条等待消息，
不影响普通发送。当前和全部引用对话均空闲时立即发送，否则后台每 5 秒复查；链式等待计入忙碌，拒绝循环依赖。
停止或失败后不再运行即视为空闲。可从排队区撤回，目标删除或发送失败时保留消息并提示。后台服务退出后不恢复。

F040 项目页只读显示信任状态，复用 F044 管理 `@` 文件补全的额外文件夹，与任务资料目录分开。
展开 AI 项目规则后才读取文件，
仅列出固定规则文件和 `.claude/rules`、`.cursor/rules`、`.github/instructions` 下的分类规则。
直接导入需确认，复核来源和目标未变后原样创建或覆盖 `AGENTS.md`。AI 整理只追加到进入项目前的同项目对话，
否则追加到项目新对话草稿，不自动发送、不写文件，不改变会话加载规则。

F039 默认正常，创建对话时隐藏模式按钮，首发后显示。模型工作时不能切换。只读模式下 Web/桌面对话在加载提示时附加只读指令，
AI Bash 命令在用户的 `pre_bash` 钩子前检查。只防常见误写，不是沙箱，不能识别任意脚本内部行为，
不拦截用户手动执行的 `!` 命令。关闭后恢复原提示，不改历史记录。

F039 禁止输入时保留草稿，阻止手动输入、附件、发送与重试，并暂停该会话定时任务（含立即唤醒）。
解除后计划仍暂停，需要手动启用。瀑布流自动执行不受手动输入限制。
