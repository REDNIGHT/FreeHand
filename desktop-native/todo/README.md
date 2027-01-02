# Freehand Rust 核心层复刻 TODO

后续推进核心层复刻时，从本目录挑任务继续工作。每个文件是一个独立任务，完成后勾选清单、把「状态」改为已完成并提交。

## 扫描结论（2026-12-30）

- 已用 `rust-anything analyze .` 扫描仓库：它只把 Python 包识别为迁移单元（132 个源文件 / 9 个单元，全部是 `src/freehand/` 后端），且报告 `0 UI files`，看不到 `src/freehand/web/*.js`。按既定三层约定，**Python 后端继续复用、不重写**，所以这些单元不进入本 todo。
- 核心层是否完整，改以 `src/freehand/web/*.js`（约 6 万行，含 locale）对照 `desktop-native/crates/core/src/` 逐文件核查得出。
- 当前核心层已覆盖 P0–P5 的主干：HTTP/SSE 客户端、事件折叠、64 轮历史窗口与翻页、发消息/排队/取消排队、drafts/偏好同步、侧边栏排序与未读、会话树折叠、模型选择、工作台数据模型、基础 Markdown 解析；45 个测试 + 真实守护进程集成测试通过。
- **结论：T01–T23 已全部完成并提交。** 核心层覆盖 `web/*.js` 的非 DOM 逻辑；显示层（GPUI）与 Python 后端不在本批范围。

## 2026-12-31 新分支合并差异扫描

`feature/gpui-desktop` 的 `27e00704` 合并了上游分支 `4a352f46`（其历史同时带入
`local-dev-分支`、`feature/session-tree-panel`、`项目分页`、`commands-skills`、`mainline-counts`、
`FreeHand-Waterfall`、`net-skills` 等分支）。相对本分支上次开发基线 `4e665da`，`src/freehand`
共变更 114 个文件（+4658/-1059）；其中 locale/CSS/HTML/命令 Markdown 与 Python 后端按三层约定继续复用，
下面记录需要在 Rust 侧复刻或对接的逻辑差异。后续批次可直接勾选本清单，完成一项改一项。

### 已由 `ed14cbc1` 复刻

- [x] `merge.rs` 对齐 `merge-target.js` 的主线远端流程：`showRemote` / `showMergeFooter` /
  `isMainline`、`actionFor` 与 `ai-merge` 请求体、`MergeRef.extra`（保留 destination identity）、
  `MergeState` 服务端 camelCase 字段、`push-info`/预览/传输请求体、`remoteRow` 成功/失败行视图、
  预览零态度量与 handoff 文案、传输结果与 `{pr:false}` 刷新判定。
- [x] 新增 `remote_rows.rs`：`remote-rows.js` 的分支/项目远端行选择、方向三按钮、地址 tooltip、
  编辑/删除对话框与 `remote-select/edit/remove` 最终 `git` 请求体。
- [x] 新增 `project_skills.rs`：`project-skills.js` 的列表标题/信任空态、展开与懒加载失败中止、
  invocation 更新、删除确认/提示、`load_commands=true` 刷新标记与 `project-skills` 请求体。

上述三模块仍未覆盖的局部差异一并列在下面（`remoteRow` 初始 Loading、`RemotePanel.private` 等）。

### 待复刻清单（按建议优先级）

- [x] **P0-1 Slash 命令刷新、内置命令名与首消息 picker**（本批已完成
  `Service::refresh_commands`、`state::load_commands_with_refresh`、`command_names/command_detail/
  command_menu_header`、`session_picker_payload/create_session_with_picker`；剩 `suggest` 菜单的
  kind 传递调用与 `ensureSession` 创建后的 `chosen.model/reasoning_effort/compactThreshold` 应用）
  - `app.js::loadCommands`：`!refresh` 时先清空 `view.commands`；`refresh && view.session` 改为
    `POST /api/sessions/{id}/refresh-commands`（body `{}`），否则仍 `GET /api/commands?...`；
    非 refresh 失败吞掉并保持空列表，refresh 失败抛出（调用方再按请求序号忽略过期响应），refresh 不执行
    `updateOpenCommandMenu("/")`，非 refresh 成功后在菜单仍打开且 prefix 匹配时自动 `suggest()`。
    后端新路由在
    `server.py` 调 `control.enable_trusted_project_instructions()`：仅当会话配置
    `project_instructions is False`、项目已信任且 cwd 不是未信任目录时写入 `project_instructions:true`。
  - `app.js::suggest` 把命令 `kind` 带入弹窗条目；`command-chips.js` 新增 `commandNames` 静态英文名表
    与 `commandDetail(key, description, builtin)`（builtin 且有映射时 `<strong class="command-name">名称</strong>: 描述`，
    非 builtin 的 detail 加 `raw`），并新增 `commandMenuHeader`（无匹配/Network skills/Commands · Skills、
    Refresh 按钮禁用与 toast 处理）。新增内置名包括 `/architecture`、`/investigate`、`/logic-review`、
    `/regression`、`/release-check`、`/simple-design`、`/tdd`、`/test-review`、`/ui-polish`。
  - `app.js::createSession/ensureSession/send`：首次发送保存并在创建会话请求带
    `picker: {connection, models_scope, model}` 与 `next` 快照；后端校验 connection 字符串、按
    shown profile 物化配置、校验 model 与 `models_scope`（不一致 409），`next` 优先于 `view.next`。
  - 需补 `api::Service` 的 `refresh_commands` 便捷方法，更新 `state.rs::load_commands` 与命令缓存测试。
- [x] **P0-2 Dispatch 暂停计时、watch 轮询与 Activity 运行标签**（本批完成 Rust 侧模型：
  `DispatchRun` 改收 `elapsed`/`paused`、`elapsed_at/time_text/run_title` 与 `SyncBox` 标题/时间字段，
  `workbench::doing_text/doing_view`；后端 `commands/dispatch.py` 的 watch/sync_wait 继续复用 Python）
  - `commands/dispatch.py`：`Dispatch.started` 改为 `init=False` 的 monotonic 时间，新增 `paused_at`、
    `elapsed()`、`remaining()`、`sync_wait(parent_blocked, watching)`；活动成员集合
    `ACTIVE={running,queued,stopping}`，关注集合 `WATCHED=ACTIVE∪{waiting_input}`；有等待输入/
    parent 阻塞且无 ACTIVE 成员时暂停（剩余预算为 0 时不再暂停），恢复时平移 started；status/poll
    返回 `elapsed`、`paused`（不再返回 `started`）；`operate` 用 `remaining()!=0` 判预算，`watch` 每轮
    传 `watching = now < deadline`，暂停时不再用剩余预算缩短 sleep，且 `WATCHED` 含 waiting_input。
    `control.py` 在 `questions_changed` 与 bash `tool_end` 时对 dispatch 调 `sync_wait`。
  - `dispatch-panel.js`：时间文本改为 `floor(dataset.elapsed + (dataset.since ? (performance.now()-since)/1000 : 0))`，
    暂停时标题 `Paused`、`since=""`（时间冻结），否则 `Dispatching`；`dispatch.rs` 的 `DispatchRun`
    需接收 `elapsed`/`paused`（不能再要求 `started`）并更新 `elapsed/time_text/sync` 测试。
  - `workbench.js` Activity `doingText` 仅保留结构化标签：`thinking→Thinking`、`writing→Writing`、
    `retrying→Retrying…`、`compacting→Compacting the context…`，其余回落 `Working`；不再显示
    `command` 的原始命令文本，只有 `doing.label` 才加 `model-status`/shimmer 模型文本。`control.py::doing`
    同步新语义：`tool` 仅在 `description` 非空时带 `label`，`command` 的 text 取首行截 160，
    `retrying` 包含 `turn_resume`/`retry`，`model_call` 保持 retrying 直到首个响应事件。
- [x] **P0-3 流式阶段、重试恢复、发送锁与 pacing**（本批完成 Rust 纯状态模型：
  `live.rs` 的 phase/标签/tick/tryAgain/resumeTurn/flowDraftOnly/isSendLocked/发送按钮/锁定占位，
  `state.rs` 接入 `live.phase` 及事件与 `resume_live_turn`；`pacing.rs` 的 `PacedBlock` 与
  `ScrollFollow`；剩余显示层 DOM 绘制、`settle`/`catchUpReplies` 调用顺序与既有 Python 后端复用）
  - `app.js`：`view.workDescription` 改为 `view.phase`（初始 `Thinking`）。`turn_resume`/`retry` 进入
    `Retrying…`，`model_call` 在非 `Retrying…` 时设 `Thinking`，`assistant`/`reasoning`/`tool_start`/
    `tool_end`/`retry_end`/`transport_notice` 设 `Thinking`，`text` 在非 `Writing` 时设 `Writing`
    （大小写敏感）；`working(phase)` 去重；`liveIsModelText()` 仅在非 stopping/非等待回答且
    `toolDescription(args)` 有值时为真；`liveLabel()` 优先 `Stopping…`、等待回答、tool 描述或
    `Working`、否则 phase；`tick` 同时检查 label 与 `model-status` class 变化。`tryAgain` 重试中按钮文案
    `Retrying…`，失败恢复 `Try again` 与 disabled=false。`resumeTurn()` 删除 receipt、把末段 turn 标记
    live/part、设置 phase `Retrying…`、非 replay 且 state 非 busy 时置 busy/stopping=false、foldLive/announce。
  - `control.py`：state 新增 `resuming = doing.kind == 'retrying'`；`turn_end interrupted` 的 `give_back`
    生成 `return_id` 并缓存到 pending_returns；`flow_handoff` 随 send 保存并传给 worker，prompt suffix
    统一清理；`app.js` 据 `return_id` 走 `restoreFollowups`。
  - `flowDraftOnly()` / `isSendLocked()`：`input_locked || waterfall_locked` 时仍允许草稿编辑
    （只有 `waterfall_stage` 下的发送锁才禁用 input/attach/thumbs），发送按钮对 `/wait`、`!!` 和已知命令
    之外的内容在 busy 流程中保持 Stop；`send()` 用 `isSendLocked()` 守卫，`flowDraftOnly()` 在清理
    trimPreview 后提前返回；发送按钮/状态 title 增加 `Sending disabled` 与 `Enter sends · Shift+Enter new line`；
    `suggestions.js` 锁定占位文案改为 `Sending disabled. You can still edit your draft.`。
  - Pacing：`PACE.stream=0.12`，`paced` 增加 `received`；`paceFrame` 计算
    `incoming = raw.length - received`、`streamRate = p.rate && dt>0 ? min(incoming*1000/dt, behind/PACE.stream) : 0`，
    更新 `received=raw.length`、`rate=max(rate, PACE.min, behind/PACE.catchup, streamRate)`。
    `followScroll` 在 `delta<0 && fromBottom>0` 且存在未绘出缓冲文本（`drawn < raw.length`）时设
    `unseenContent=true`；`show` 对继续的 `text` 事件跳过 `followScroll`，且仅当未 unseen 时标记新内容；
    `settle` 对滑出视口的新 flush `.say.final` 不做位移动画；`close` 把 `catchUpReplies()` 并入
    `settle` 后清 `pacedChanged`。这些可抽成 `timeline`/新 pacing 模块的纯状态函数并补单测。
- [x] **P0-4 Waterfall/flow 新任务控制、idle 驱动与交接/自动提交提示**（本批完成 Rust 侧
  `move/queue` 校验与重排：`waterfall.rs::plan_task_move`/`apply_task_move` 对齐 `flow.py::move_task`
  与 `waterfall.py::change` 的 destination/位置/anchor/run 校验、front/back 选 anchor 和阶段插入；
  新增 `manages_own_flow`/`plan_flow_control`；剩 `waterfall.py` 去轮询改 `on_idle`/`flow_handoff`/
  `auto_commit` 等见下）
  - `commands/flow.py`：`operate` 新增 `move`、`queue`、`start`、`pause`、`resume` 及 `move_task` 校验：
    仅 prep/queued/done 可移；queue 位置 front/back/before/after 只能选一个且仅对 queued 有效；
    同阶段移动必须带位置；`run` 只允许非 queued→queued 并保存 run 配置；front/back 按方向选
    queued anchor（排除自身），before/after 要求 anchor 为同阶段任务；`start/pause/resume` 仅限
    pinned 且 active desktop/web turn 的会话，`resume` 要求 held 或 problem，pause 调 `board.action('pause')`
    否则 `start`，并 emit `waterfall_changed`；create 返回 stage=prep。
  - `waterfall.py`：移除 5 秒 `tick` 轮询，改由 `control.py` 在会话 idle/外部结束/流结束调用
    `on_idle(c, info)`；`waiting_for_idle` 合并 busy/elsewhere/locked_elsewhere；`refresh` 只 settle
    不 dispatch；`change` 允许同阶段 anchor 重排（校验 anchor 存在且同 stage）并推进空闲 head；
    `flow_handoff.snapshot(visible, current, last_execution)` 产出 `{done_count, queued_count,
    previous{id,title,reply≤300}, next{id,title}}`，`flow_handoff.prompt_suffix` 生成 `<flow_handoff>`；
    `last_execution` 由 running→done 记录并随 flow 持久化，`inspect` 输出时移除；`waiting_for_idle` 在
    watch 期间把 locked_elsewhere 标成 elsewhere。现有 `waterfall.rs::move_payload`/流程状态需对齐。
  - `extensions/auto_commit.py` + `conversation_branch.py` + `workbench.py::ai-commit`：
    `commit_source(state)` 为 `[root, branch, bookmark||'']`；`conversation_branch.save` 在 cwd 或 branch
    变化时移除 `aiCommit`，`describe` 新增 `aiCommit = bool(branch && branch==data.branch &&
    saved.aiCommit == commit_source(data))` 且 assigned 改读 saved branch；`auto_commit.set_enabled`
    校验 `aiCommit` bool、`expected_cwd == cwd`、session cwd、saved branch 且 live source 与请求一致，
    返回 `{aiCommit}`；prompt suffix `<ai_commit>` 内含 RULES、内置 `/commit` 正文与 JSON 数据（转义 `<`/`>`）。
- [x] **P1-1 Workbench 工作树/分支/远端面板与新动作**
  - `workbench.js::worktreeRow` 统一 Git/Hg 工作树行：当前标记（仅 sid 且 `tree.path===data.root`，
    `aria-current=true`+check+`Current`）；Switch 按钮仅在 `sid && (!hg || identity && (!unregistered ||
    selectable || needsTrust))` 出现，Git 下 disabled 当 `!view.state?.project || bare || prunable`；
    Open project 仅 `!hg || !tree.error`；Register external Share 条件不变；remove 图标
    `trash/close`、`aria-busy`、回收 finally 清 busy 并恢复图标；Hg 标题
    `error || refs.join(" · ") || Branch unavailable`（含 `Pending first commit`/`Merging`），Git 标题
    `branch || Detached HEAD`；Git tooltip `[branch,node,path].join("\n")`，Hg tooltip
    `${kind} · ${title}\n${path}`；current 行不显示 switch/merge/delete。
  - `workbench.js::selectedPaths(action)`：`unstage` 时对 index 为 `R` 的重命名文件先加入 `file.from`
    再加入 `file.path`；`checkoutActions(kind,title,create,clean,label="New")` 支持 `New bookmark` 标签；
    Hg 面板按钮文案与 `New branch` 对话框（prompt `Create and switch with a first commit that includes
    no file changes. An active bookmark follows the commit.`，action Create；已有 pending branch 时
    确认 replace，请求 `{name,node,replace?}`）；`branch-create` 成功 toast 改为
    `Branch created: $1`；Git/Hg 分支行当前态不再创建 switch/merge/delete，ref 工具按钮使用
    `checkout-activity` 新 `ref`/copy 结构（见 P1-3）；`branchHeader` 合并到现有工具条并带 Refresh 文案。
  - `hgflow.py::manage` 的 `branch-create` 语义变化：必须显式传当前 `node`（不再默认当前 revision），
    仅校验 `replace == pending`；执行 `hg branch -- <name>` 后紧接
    `hg commit --message "Create branch <name>" --exclude glob:**` 创建不含用户文件改动的首个提交，
    失败且仍处于同一 node/new branch 时恢复原分支名（pending 用 `-- <old>`，否则 `--clean`）；
    `hgshares.operate` 的托管 Share 校验动作集合加入 `branch-create`。
  - `workbench.js::remotePanel/projectRemotes`（项目 Remotes 分页与侧边栏）：无会话的空 items 显示
    `Remotes · Not set`；Git 项目顶部提示 `Git uses its own credentials. Do not put passwords in remote URLs.`；
    Hg session 提示 `Review incoming or outgoing changes first. Pull never updates files. Push is never forced.`；
    项目 Tab 项列表新增 `projectRemotes`（位于 Branches 后、Commit stats 前）与 action
    `project-remotes`，`manageRemotes()` 选择项目（缺项目 toast `Choose a project`）后打开该分页；
    项目远程的 `Add remote…`/`Add path…` 对话框（空 items 时默认 path 名 `default`；Git add
    `{name,url,confirm:true}`，Hg add `{name,url,mainPaths:true,confirm:true}`）；Hg session 的
    Incoming/Outgoing 预览：confirm 后请求 `incoming`/`outgoing`（target `{name,url}` 不带 mainPaths），
    展示 `total`、前 100 条 changesets（`node.slice(0,12) · branch · desc` 首行）、超出提示 `First 100 shown`，
    total>0 时显示 `Pull…/Push…` 并带 `preview` 发起确认；`remote_rows.rs` 的 project 模式已覆盖行与
    编辑/删除请求，但仍缺预览流程、`RemotePanel.private` 字段、`busy()` 三态并发锁与 `current()` 过期守卫。
  - `workbench.py` / `remote_choices.py` / `hgremote.py` / `hgshares.py` / `mainline_push.py` 对接：
    会话（带 session）禁止 `remote-add/edit/remove`（409 提示去 Project → Remotes），项目允许且 Hg
    add/remove 强制 `mainPaths:true`；`remote_choices.panel` 的 Hg 分支面板新增 `private` 标记，
    owner 由 `hgremote.remote_root(root, main)` 决定（私有 [paths] 且 root!=main 时用 root 并要求
    trusted，否则 main）；编辑/删除/预览/传输/推送的目标和 settings 文件随 private owner 变化；
    `git_url` 校验 URL 非空白、长度<2048、https 或 scp 形式，并拒绝凭据/异常 endpoint；`push_target`
    只在 upstream 同名或 push.default 为 upstream/tracking 时沿用 upstream refspec，避免把
    origin/main 跟踪分支推到 main；`remote_choices.configure` 校验 `confirm is True`、`expected == panel(...)`、
    name 属于 items，按 push/pull/both 写 local config 或 Hg remotes.json；`mainline_push.operate`
    校验 state 的 branch/sourceId/destination/noMainline/bookmark 与 `plan` 完全一致、非 push-info 需
    `confirm is True`，返回 `total/preview` 或 `integrate/handoff`（含 hg 单 head ff、分叉交接）；
    `RemotePlan` 还需保留 Git `push-info` 的 `endpoint`/`pullEndpoint`（当前 Rust 模型未存，重发 `plan`
    会丢字段导致 `_check_plan` 失败），以及 `tab == "Remotes"` 时 workbench git/Hg 摘要附 `remotePanel`
    （Hg 同时保留 `paths` 兼容）且 Git 仅非 Remotes 才查 PR。
- [x] **P1-2 Project 面板接入 Project skills / Remotes 与剩余显示行**（本批补齐
  `project_tabs`/`project_tab_action` 的 `projectRemotes`/`project-remotes`，并补
  `project_settings_sections`（`sharedMemory`→`projectSkills`→`projectRules` 区块顺序）与
  `project_skills.rs` 的 busy 控件、load/删除 current 过期守卫；剩项目打开动作分发与分支行接入见下）
  - `project.rs::project_tabs`/`project_tab_action` 增加 `projectRemotes`；项目页区块顺序由
    `project_settings_sections` 覆盖（`sharedMemory` 与 `projectRules` 之间为 `projectSkills`）；
    `project_skills.rs` 已补 `project_skills_busy_controls`、`project_skills_apply_load` 和
    `project_skill_delete_plan`（确认后/删除后的 `current()` 守卫与 `loadCommands` + reload 串接）。
    剩余 project-panel 打开动作到 `freehandWorkbench.projectRemotes` 与 `freehandProjectSkills` 的
    显示层分发及调用方串接。
  - `project-panel.js` 分支/书签行改用 `checkout-activity.ref(value, stamp, bookmark, current)`；
    分支筛选等已有逻辑保持。
- [x] **P1-3 checkout 系列新模型（bar / draft / activity / picker / snapshot）**（本批补齐
  `checkout_bar.rs`：`BranchBar.ai_commit` 星标/title 后缀与 `ShownBranch.title`、`ai_commit_option`/
  `ai_commit_payload`/`ai_commit_menu_ready`/`ai_commit_saved`、`shortcut_buttons`/`open_folder_payload`、
  `tree_chip_choices`；`checkout_picker.rs`：`picker_menu_classes`（`targets-menu`）与
  `picker_menu_aria_label`；`checkout_draft.rs`：`TreeChoice.title`；剩显示层图标名与 DOM 绑定见下）
  - `checkout-bar.js`：branch chip 在 `s.aiCommit` 为真时有 `star` + `ai-commit-mark`，title 追加
    `\nAI auto-commit` 并同步 aria-label；分支菜单 footer 用通用 `aiCheckoutOption('commit', 'AI auto-commit',
    hint, s.aiCommit, disabled, save)`，`disabled = !s.branch || s.branch_error || s.assigned_branch !== s.branch`，
    hint 为 `AI commits only the changes from this task before delivery, without pushing.`；保存前校验
    footer 仍连接且 `key === placeKey()`，`POST ai-commit {aiCommit, expected_cwd, root, branch, bookmark}`，
    返回后更新 `s.aiCommit = saved.aiCommit` 并 `refresh({pr:false})`；picker 仅 `footer && anchor !== branchChip`
    加 `targets-menu` class（`checkout_picker.rs` 已有 footer 几何，需补菜单描述）；treeChip 目录图标改
    `worktree` 并前置到 tree-path，操作顺序 open/register 后 copy；`shortcuts` 对 folder 先 open 后 copy，
    open-folder 请求体 `{worktree: value}`；treeChip 条目过滤条件为
    `path !== data.root && !bare && !prunable && identity && !(unregistered && !selectable && !needsTrust)`，
    match 字符串 `[path, short(path), branch, bookmark].join(" ")`，class `other-tree`；snapshots.watch/
    update/no-snapshot 的空态与监听仍属显示层，但快照选择模型需同步。
  - `checkout-draft.js`：`TreeChoice` 需要新增 `title`（`[branch_label, bookmark].filter(Boolean).join(' · ')`，
    drawTrees 的 draft-option 使用）；directory 图标名 `folder→worktree`（`checkout-draft.js` 与
    `worktree-form.js`）。`checkout-bar`/`waterfall` 的 `folder→worktree`、`mainlineIcon→switchRef` 图标名
    同步到模型/显示层常量。
  - `checkout-activity.js`：新增 `entry(cls)`（touch pointerdown 聚焦首个 enabled button）、`copyButton(value,
    title='Copy', cls='ref-copy')`（disabled=!value、title/aria-label、mousedown preventDefault）、
    `ref(name,stamp,bookmark,current)`（code.file-name.raw、vcs-entry、current 时 ref-current check 与
    aria-current=true、bookmark/gitbranch 图标、vcs-caption 时间与 `Bookmark/Branch tip commit`
    tooltip、copy 按钮）；需在核心层补对应视图模型并覆盖 project-panel 调用。
- [x] **P1-4 远端与合并目标的剩余局部状态**（本批补齐 `merge.rs` 纯模型：`remote_row_loading`（`Loading…`/禁用
  Push/Pull/非 preview 调度）、`remote_plan_current` 双守卫、`remote_actions_key`/`RemoteActionsCache`
  缓存与强制清空、`merge_footer`（主/反向按钮文案/count/`already included`/disabled/目标 destination、
  `destination_path`、return/changes/conflict notes、`MergeAutoOption`）、`merge_actions_busy` 三态，
  以及 `aiCheckoutOption` 通用 toggle/rollback/`merge_ai_save_ready`/`merge_ai_saved`；随后补齐
  `remote_rows.rs`：`RemotePanel.private` 解析、`remote_panel_view`（会话空态 `Remotes · Not set`、Git
  project 凭据提示、Hg session 提示、Add remote…/Add path… 对话框与默认值）、`remote_add_request`
  （Git/Hg `mainPaths`/confirm payload）、Hg Incoming/Outgoing 检查控件、结果 heading/changeset
  首行/`First 100 shown`/Pull…/Push… 确认与 `{name,url,confirm,preview}` payload；`gitops.rs` 的
  `valid_remote_url` 对齐 `remote_choices.git_url`+`workbench.endpoint`（长度/空白/HTTPS 凭据、query、
  fragment/SCP 字符）。后续批次补齐 `merge.rs` 的 `RemotePlan.endpoint`/`pull_endpoint` 与
  `remote_plan_check`（`mainline_push._check_plan` 的 Git/Hg 四字段对比），`remote_rows.rs` 的
  `STALE`/`CONFIRM_REMOTE_CHANGE`/`INVALID_GIT_REMOTE_NAME`/`INVALID_GIT_REMOTE_URL`/`INVALID_HG_PATH`、
  `valid_hg_destination`、`remote_configure_check`（confirm/expected/name/editable/URL/direction/branch 校验
  与 push/pull 选择、Hg private settings 标记），以及 `gitops.rs::GIT_ACTIONS` 补入
  `remote-select`/`remote-edit` 与对应 confirm/direction/url 校验；随后再补 `remote_rows.rs` 的
  `git_remote_save_plan`（`_save_git` 不完整选择写 pending、完整选择写 pushRemote/merge/remote
  并清 pending）、`hg_remote_settings_update`（remotes.json 单分支覆盖）与 `git_remote_scope_check`
  （会话拒绝地址动作 409、项目 trust/expected_cwd 403、Hg mainPaths 与允许动作集合）。剩下述后端响应
  字段/`remote-choices` `private` 消费者/真实配置写入执行与显示层对接）
  - `merge-target.js::remoteRow`：初始状态渲染 `Loading…` 与 disabled Push/Pull（preview 模式不发起
    push-info，按钮保持 disabled）；`loadPlan` 仅在仍连接且 placeKey 未变时更新；`remoteActions` 以
    `JSON.stringify([branch, bookmark, sourceId, noMainline])` 缓存并在强制 load 时清空；
    footer 的 `direction()`/`incoming`/`outgoing`/`merge-now` 文案与 disabled 规则；
    `aiCheckoutOption` 通用 busy/rollback 行为（Rust 目前只有 merge 请求体与远端行结果模型）。
  - `workbench.py`/`remote_choices.py` 的错误与响应字段：`remote-choices` 的 `private`、`RemotePanel.expected`
    必须原样回传（含 Hg `url`/`mainPaths` 规则）；`remote-select`/`remote-edit` 的纯校验与 stale 文案、
    会话地址动作 409 文案、`_save_git` 命令计划与 Hg `_hg_settings` 内存更新已由
    `remote_configure_check`/`git_remote_scope_check`/`git_remote_save_plan`/`hg_remote_settings_update`
    覆盖；剩余实际 `git config`/remotes.json 写入执行与 `api.rs` 调用层、显示层对接。
- [x] **P2-1 Markdown 表格可选外框竖线**（本批完成）
  - `md.js::markdownBlocks` 表格数据行循环改为 `lines[i].includes("|")`；当 `cells` 仅 1 列且该行不同时匹配
    `/^\s*\|.*\|\s*$/` 时停止，避免行内代码/数学中的 `|` 被误判为表格行。`markdown.rs::parse_blocks`
    已同步该 break 条件，`table_cells` 同时处理反引号代码跨度、数学跨度和转义 `\|`，并补
    `table_data_rows_do_not_require_outer_pipes` 测试。
- [x] **P2-2 Workbench Activity 分页/实时预览与连接登录状态**
  - `workbench.js` Activity：每页 50 条与 `More…` 追加、筛选切换重置 limit、mark-reviewed 只重绘；
    `activityRows(view.overview)` 先渲染 sid 侧已知的 busy/question_count 行（filter 优先 answers，
    否则 running，fill 用 `{kind:"working"}` 与 asked 时间），加载后替换；轮询每 3 tick 一次带
    `refreshing` 锁，失败在 bar 后显示错误节点，成功移除；tap `doingText` 见 P0-2。
  - 连接设置：`connectionService` 先按 preset id 匹配，否则按 api_base + provider（缺省
    `openai-responses`）+ chatgpt auth 匹配；`refreshConnections` 统一重载；未完成连接保存 payload 改
    `{id, name, config: unfinished.config, preset: config, key, default}`；`signInVersion` 版本守卫
    覆盖 Cancel/切换服务/交叉登录结果（`settings.signin.service` 缺省 chatgpt），consent 通过
    Promise 等待且不重复启动 poller，错误/状态用 reveal 滚动显示（display）。
- [x] **P2-3 其余需要跟进的纯状态/接口细节**（本批补齐 `live.rs::question_note`（等待组
  `Questions a–b · ` 前缀、`Waiting for answers a–b` / `Waiting for your answer (n / total)` /
  忙碌与空闲状态文案）与 `sidebar.rs::project_head`（标题/缺失后缀、图标、browse current/meta、加号工具、
  菜单项顺序与 `Load project` 禁用、`Loading…`/`Unloaded`/`Load` 节点与标题）；剩下列各项）
  - `app.js`：`setState` 仅在 `dispatches` 引用变化时 `dispatchPanel.sync`；
    `questionForm.update` 的等待组 note 计算（按 `pages.find(p=>p.group.wait)?.group` 取等待组，
    多个问题显示 `Waiting for answers a–b`，单个显示 `Waiting for your answer (n / total)`）；
    `copy()` 对 `.web-copy` 改移除 title、设置 aria-label 并调 `showLinkConfirmation`（显示层位置计算）；
    `bindMarkdown` 把 web link 包进 `.web-ref` 并加 `.web-copy`（细节在显示层，但纯结构可测试）；
    `projectHead` 的 Loading/Unloaded/Load 节点文案；`findTextRanges` 排除 `.web-copy`；
    `clearSession` 非 loading/非 project/非 going 时加载项目 commands；`openFolder` 不再在已知文件夹
    分支单独 loadCommands；`drawSendButton`/`drawStopping` 的 flow draft 提示与按钮状态见 P0-3。
  - `server.py`/`workbench.py`/`git_executable.py`：`linked_file` 用 `session.local_path(raw)`，非本地路径
    400 `That is not a local file path.`；editor 动作只接受 code/cursor/windsurf/zed 并在服务端映射
    executable（不再信任请求字段）；`open_folder` 抽离并供 `open-folder` 动作使用；Git 能力探测新增
    `SNAPSHOT_ADD`/`INITIAL_BRANCH`/`MAINLINE_FETCH`/`FETCH_PROBE`，`workbench.run` 对 129 产出
    `unsupported_option(...)` 与 `git_fetch_options` 409 错误，`snapshots` 用 `SNAPSHOT_ADD`；
    `workbench.tasks` 只列 interactive 且已加载项目的会话，activity 详情按 config/.state 的 stamp
    缓存（model/outcome/summary），`usage` 才填 cost/model/service/plan/input/output；
    `workbench.py` 的 `gitflow.summary` 无 upstream 时用 `remote_choices.git_targets` 选默认 remote，
    `push_plan` 返回的 track 标记随同名/新 upstream 判定；`project_skills.py` 后端 catalog/operate
    的 trust/version/path/confirm 校验与前端模型保持一致。
  - `scheduler.js`/`suggestions.js` 的 “Input locked” 文案改为 “Sending disabled” 相关文案，属于
    i18n/显示层；若后续逻辑模型保存提示字符串需同步替换。

### 本次合并的边界说明

- `locale-*.js`、`i18n.js` 的界面文案与翻译、CSS/HTML、命令 Markdown 内容。
- Python 后端 `src/freehand/`（继续复用 `freehand web`，不重写；上列只记录与其对接的字段/动作/错误码）。
- GPUI 显示层（`desktop-native/crates/app`）；P1/P2 中的 DOM 事件绑定、滚动/布局与动效在显示层实现。

## 2027-01-01 新分支合并差异扫描（Workflow 重命名、移除 `/trim` 与工作流约束）

`feature/gpui-desktop` 的 `5165c246` 合并了 `ad7d4e64`（`waterfall-panel` 合入 `f248ee86`）。
相对合并前第一父 `42eeb947`，`src/freehand` 共 70 个文件变更（+2241/-1610），带入 44 个提交
（30 个非合并提交）。主要来源：`879bca2e` Waterfall→Workflow 重命名、`db2c458b` 移除内置 `/trim`、
`41430ae5` 运行中禁止修改绑定工作树、`680c1b26` 本地化、`ad9cdc81` 冲突暂停派发、
`2675e66d`/`c965e530` 置顶对话权限、`84c55199` 上下文窗口抽离、`5f968655` 问题草稿跨会话保留、
`c08831f8` 引用点击详情，以及 `02a79851`/`388cd72f`/`766d6f68`/`5d75e833`/`5cc8ecf8`/
`5de0c8ca`/`d0445189` 等工作流发送、运行恢复与 transcript/rewind 语义。

`c8a7bc2c` 在合并后已经提前覆盖的模型，不要重复实现：`waterfall.rs::update_last_execution`
（同 sid 重跑清除旧 `last_execution`）、`flow_handoff_prompt_suffix` 的「工作流」文案、
`uses_worktree(active_worktrees, root)` 基础谓词、`flow_idle_actions` 的 `RecoverRunning` 分支、
`merge.rs::mainline_error_transfer`/`mainline_transfer_receipt`、`workbench.rs::worktree_row` 的
`workflow_stage` 参数（流程内已禁用单会话切换工作树）、`command.rs::slash_suggestions` 仅在首词后跳过
内置 `wait`。下面只记录仍缺或需要改名的部分；旧任务 T02 的 `/trim` 部分和 T17 的 Waterfall 命名以本节为准。

### 待复刻清单（按建议优先级）

- [x] **P0-1 Workflow 全栈重命名、路由/状态/事件与多端刷新协议**
  - `Workflow` 对外 API 改为 `GET /api/workflow/flows`、`GET /api/workflow/flows/events`、
    `POST /api/workflow/flows/{action}`（`workflow.js` 的 `url`、`server.py` 路由）；会话任务信息仍是
    `GET /api/sessions/{sid}/flow`；`api.rs` 的 `waterfall_flows`/`waterfall_action` 改为
    `workflow_flows`/`workflow_action`。后端存储文件名仍是 `waterfall.json`，`conversation-tree.js` 的
    `freehand.waterfall`/`freehand.waterfallSelected` 两个 localStorage 键也保持兼容不改，其余
    DOM id `#workflow`、全局名 `window.freehandWorkflow`、MIME `application/x-freehand-workflow` 已改名。
  - 状态与事件字段：`SessionState` 由 `waterfall_stage`/`waterfall_locked` 改为
    `workflow_stage`/`workflow_locked`，并新增 `workflow_pinned`（`control.py::state` 从
    `flow_pinned_at` 取值）；`state.rs`、`transcript.rs`、`live.rs`、`workbench.rs`、`waterfall.rs`
    里的旧字段/函数注释同步。事件名改为 `workflow`（`stage`/`locked`）、`workflow_changed`
    （`project`/`client`）、`workflow_queue`（`locked`）、`workflow_checkout`（`root`/`active`）；
    `Transcript` 保存 `workflow_changed`/`workflow_queue`；`workflow` 清空 `stage` 时触发
    `workflowPermissionsChanged()`（重载命令并唤醒 `.wake-panel` 的 `input-mode`），非空时刷新任务面板；
    `flags` 带 `workflow_stage` 时也触发权限刷新；`workflow_queue` 只在本地 stage 为 `queued` 时更新
    `workflow_locked`。`app.js::loadCommands` 完成后若 `workflow_stage && busy` 需重绘发送按钮。
  - 客户端刷新协议：`workflow.js` 创建面板级 `client = crypto.randomUUID()`，所有 `act()` 请求体都带
    `client`（与 `path`、动作参数并列）；`tasksChanged({id, project, client})` 先对当前会话
    `refreshTask()`，若 `project !== path || client === sender` 直接返回；无 `id` 且已有
    `lanes.some(f => f.watching)` 的流式面板不再重拉，否则 `load(path)`。后端
    `Workflow.notify(path, tree=None, client=None)` 除通知流监听者外，仅当 `tree` 传入（非 `edit` 动作）
    时向同一项目内所有带 listener 的打开会话广播 `workflow_changed`；`edit` 只唤醒本项目的流。
    需在核心层建模该广播条件、`Workflow.action` 返回 `{id,stage}`/`{flow,active,running}` 等结果，
    以及 `Hub.__init__` 构造后调用 `workflow.recover()`、`shutdown` 调用 `workflow.close()`。
  - `workflow.js` 的标签使用 `freehandI18n`（`Pinned tasks`/`Prep`/`Queue`/`Executing`/`Finished`/
    `Stopped`/`Archive`/`Versions`，停止原因 `Paused`/`Interrupted`/`Execution failed`/
    `Previous run unfinished`），`taskPanel` 保存最后一次快照并在 `freehand-language` 事件只重渲染不重拉、
    不覆盖未保存文本；`workflow.js`/`workflow.css` 改名，所有 `panels.js`、`task-panel.js`、`bot-panel.js`、
    `project-panel.js`、`conversation-tree.js`、`suggestions.js`、`workbench.js`、`app.js` 的
    `freehandWorkflow`/`workflow_stage` 接线与 `flow_memory` 的 `memory` 动作路径一起迁移。
    `workflow.rs::flow_info_rows` 的阶段标签与 `describe_flow`/面板文案也需按新词表更新。

- [x] **P0-2 全链路移除内置 `/trim` 与裁剪状态**
  - 删除后端 `commands/trim.py`、`extensions/trim_model.py`、提示词 `trim.md`，以及前端
    `web/trim.js`/`trim.css`。`server.py` 不再注册 `/trim` 端点与 `trim` 内置命令；`control.py`
    移除 `trim_preview`/`trim_dialog` 及其 `can_evict`/恢复分支；`ui.py` 移除 trim 交互；
    `project_memory.py`/`usercommands.py` 不再对 trim 做特判。`/trim` 现在就是普通未注册 slash 文本：
    按 `send()` 的未知命令规则本地拒绝，若项目自己提供同名命令才按普通命令走。
  - 核心清理：`command.rs` 去掉 `InputKind::{TrimAnalyze,TrimConfirm,TrimCancel}`、`is_trim_command`、
    `trim_payload`、`COMMAND_NAMES` 中的 `/trim`、`draft_commands` 的 trim 过滤与早退、`classify_input`
    对「确认裁剪/取消裁剪」的识别；`state.rs` 去掉 `trim_preview`、`clear_trim_preview`、`run_trim`、
    `send_text` 的 trim 分支及「No matching preview」等错误；`api.rs` 删除 `Service::trim`。
    保留 `/trim` 作为普通输入时应有的引号/shell/未知命令处理。相关旧单测与 T02 文档同步标记删除/改写。

- [x] **P0-3 Workflow 运行生命周期、派发通知、冲突暂停与发送守卫**
  - `ActiveFlow(worktree, sid=None)`：排队头尚未启动时 `sid=None` 也占住 worktree；`uses_worktree`
    在 active 任意项工作树匹配时为真；`close()` 清空 active/pending。`notify_inputs` 对工作树内所有带
    listener 的打开会话（包括普通对话的工作台）广播 `workflow_checkout {root, active}`，`active =
    not held and fid in active`；queued 子会话收到 `workflow_queue`，done 子会话收到
    `workflow {stage:'done', locked: running}`。该事件驱动 `panels.workflowCheckout` 和工作台锁定。
  - `recorded_stop(c,row)`：读取 `.state/workbench.json`，仅当 marker.time ≥ row.started_at 时用
    `stop_reason(outcome, summary)`，否则 `{'reason':'restart'}`；`recover_running` 在 `waiting_for_idle`
    为假时用它收尾（pause=true）；`settle` 无 `last_turn` 且不是 pause 中断时也回退到它。
    `recover()` 改由 `Hub.__init__` 显式调用；`on_idle` 在 active 外部或没有 sid 时按当前 layout
    `recover_running`，并修复 `waiting_for_idle`/`locked_elsewhere` 的外部释放同步。
  - `advance(start=True)` 要求可见行中无 `running`（错误 `Wait for the previous run to finish...`）；
    启动前按 `flow['vcs']` 检查 `hgflow.unresolved` 或 `conflicts.unresolved`（新增
    `hgflow.unresolved(root)` 解析 `hg resolve -l` 的 `U ` 行），有冲突 409
    `Unresolved merge conflicts...` 并在 `fail` 中记录；`ready` 要求无 `wait_message`/shell 进程且
    `sync_read_only`；`start` 动作先占位 `active[fid]` 再检查控制器，失败回滚；`action` 成功后
    `notify(path, tree if action != 'edit' else None, client)`。`change` 进入 running 时写 `started_at`
    （busy 用 `asked_at`，否则当前时间），由 `conversation_tree.update_flow(..., starting=sid)` 清除
    同一 sid 的旧 `last_execution`（核心已有 `update_last_execution`，注意接入调用链）。
  - `flow.py::operate` 的 `start`/`pause`/`resume` 改为只调用 `board.action('pause'|'start', ...)`
    并返回 `{flow, active, running}`，不再在 `finally` 里手动 emit/workflow_changed；`flow_config`
    输出 `stage` 等字段同步。`control.py::send` 的条件顺序改为：`workflow_stage == 'running' &&
    flow_handoff is not None` 只走 `_check_input_mode()`（允许合并交接继续，不被忙碌锁拦）；
    其余 `workflow_stage`、`Resume`、`queue_id` 才走 `check_input()`；`input_locked(c)` 改为按 active
    状态判断 done 流、queued 的 `held` 以及 running。需把这些判断抽成核心纯模型并补状态测试。
  - `workflow_checkout.switch` 要求流程内每个成员（含 archived）无 `wait_message`
    （`Withdraw /wait before switching. 请先撤回等待消息：{title|sid}`）；`workflow_checkout` 额外受
    P1-2 的工作树写锁保护。`Workflow.fail` 将当前 active 运行标记 stopped/failed 并保留问题文本；
    `TaskInfo`/`taskPanel` 的 pinned、blocked/held、position、stop 字段保持。

- [x] **P1-1 置顶管理权限、内置管理命令过滤与调度器锁文案**
  - 新增 `workflow.py::is_unpinned_task(folder, info=None)`：存在 `waterfall.json` 且
    `flow_pinned_at` 为假；`MANAGER_COMMANDS={'wait','dispatch','worktree'}`。
    `server.commands(..., for_send=False)` 对未置顶任务且非 `for_send` 时从菜单过滤 `kind=='builtin'`
    且命中 `MANAGER_COMMANDS` 的命令；发送路径仍先做命令展开（`for_send` 语义），若展开后的
    invocation 命中则 `ControlError('工作流内仅置顶对话可使用 /{name}。')`。`commands/wait.py`
    在锁内先于目标校验拒绝 `/wait`（`工作流内仅置顶对话可使用 /wait。`）；`dispatch.py::start`
    409 `工作流内仅置顶对话可发起调度。`；`scheduler/binding.py` 409
    `工作流内仅置顶对话可使用定时任务。`
  - `Workflow.task_action('pin'|'unpin')`：只允许 prep 且未归档；unpin 前要求无 `wait_message`
    (`请先撤回 /wait 等待消息，再取消置顶。`)，执行 `scheduler.revoke(sid)`，更新 `set_flow_pin` 并
    `emit({'type':'flags','state':c.state()})`；pinned 行不可 edit/move（`Pinned conversations do not run.`
    / `Unpin the conversation before moving it.`）。`flow.py::operate` 自身仅置顶 prep 会话可管理
    flow；`flow_handoff` 与 `scheduler` 路径复用 `is_unpinned_task`。
  - `app.js::runCommand` 对 `workflow_stage && !workflow_pinned` 且命令名为
    `wait|dispatch|worktree` 提示 `Only pinned conversations can use $1 in a workflow.` 并返回
    `unknown`；`suggest` 仍只在首词后隐藏内置 `wait`；`flowDraftOnly` 改为：首词按空白截取，
    仅当 `command.toLowerCase() === '/wait'` 且 `view.commands` 中存在 `{name:'wait', kind:'builtin'}`
    时才豁免；其余则要求 `command.startsWith('!!')` 为假且精确匹配内置 `COMMANDS` 表（区分大小写）。
    `scheduler.js::lockReason` 增加
    `workflow_stage && !workflow_pinned` → `Only pinned conversations can schedule tasks in a workflow.`
    并保留输入锁文案优先级。核心需补 `scheduler_lock_reason`/`flow_draft_only` 新模型与测试。

- [x] **P1-2 Workflow 工作树写锁（后端守卫 + 工作台锁定模型）**
  - `workbench.py::check_checkout_write(root)`：`uses_worktree(root)` 时 409
    `Pause the workflow before changing this worktree. 请先暂停工作流，再修改该工作树。`。调用点：
    `workbench.py` 的 git 动作集合（stage/unstage/discard/resolve-file/stash/stash-pop/add/commit/
    commit-all/commit-push/merge/merge-ref/switch/branch/branch-create/branch-close/bookmark-activate/
    bookmark-deactivate、带 message 的 create-pr、非 Hg pull、Hg merge-back），以及
    `merge_target.py::operate`（incoming 或 state.incoming 检查 root；outgoing 有目标工作树时检查 dest）、
    `hg_merge_target.py`（同规则 414/416 行）、`mainline_push.py::_operate` 的 pull 检查 root。
    `workbench.py` 的 `switch-worktree`、`conversation_branch.py::change`、
    `commands/worktree_switch.py::queue` 都要求 `not c.workflow_stage`，否则 409 `FLOW_CHECKOUT =
    Switch the entire flow from Flow info. 流内对话请在「流信息」中整体切换工作树。`。
    `hgflow.unresolved` 与冲突面板编辑拒绝保持不变（`resolve-file` 仍不接受 Hg 冲突）。
  - 工作台响应新增 `workflow_active`：`workbench.py::get` 的 `worktree-snapshot` 动作在含 controller
    且 `snapshot.root` 存在时写入 `hub.workflow.uses_worktree(Path(snapshot.root))`；`git-summary`
    在请求带 `tab` 且结果含 `root` 时通过 `describe()` 写入同一字段（`workbench.py` 746/801 行附近）。
    核心 `workbench.rs`/`worktree_snapshot.rs` 需保留该字段并在快照/摘要模型里消费。
  - `workbench.js` 锁定模型：`bindButton` 的 `finally` 根据 `node.classList.contains('workflow-locked')`
    恢复 disabled（不是无条件 false）；`panel.workflowCheckout(path, running)` 只在 `sid && root===path`
    生效，状态变化时关闭 `view.menuFrom` 菜单，插入/移除提示 `Workflow running. Pause it to change this
    worktree.`（zh `工作流运行中，暂停后可修改此工作树。`），对 `.checkout-write`、`.git-selection button`、
    `.git-commit button` 设置/恢复 disabled 并切换 `workflow-locked` class；刷新时传
    `data.workflow_active ?? (tab === 'Worktrees' && !!panel.locked)`。工作流内隐藏单会话 Switch 工作树按钮，
    Git branch merge/switch、Hg bookmark 切换/取消/建分支/切换分支等按钮带 `checkout-write`；
    Git 操作菜单在 locked 时禁用 pull/stash/stash-pop。`panels.workflowCheckout` 代理给
    `checkout().workflowCheckout`，`app.js` 的 `workflow_checkout` 事件调用它。核心已实现
    `worktree_row` 的 `workflow_stage` 参数，仍需补 `workflow_active` 字段与锁定状态机。

- [x] **P1-3 上下文窗口按连接/模型作用域解析（`context_limits.py`）**
  - 新增 `extensions/context_limits.py`：`_window_key(config, model) =
    "{connection_id or 'current'}/{model}"`；`resolve(config, model, lookup)` 优先级为
    `session_windows[key]` → 该模型 `model_options[model].context_window` →
    `model_defaults.context_window` → `lookup(model)` 目录；若 `provider == copilot && model == 'auto'`
    且前三级为空，直接返回 `None`，不落到共享目录里的同名 `auto`。所有空值按 truthy 判定。
    `set_window(config, value, lookup)` 在 `None` 时删除当前 key，否则写入，再用合并后的
    `session_windows` 重新 `resolve`，返回 `{session_windows, context_window}`，不覆盖连接/model
    默认项；`fill_missing_window` 只在 `context_window is None` 且已有 model 时补齐；
    `apply_override(config, changes, removed)` 在切换连接后恢复目标会话覆盖值，并把
    `context_window` 从 removed 中移除。
  - 调用点迁移：`session.py::model_changes` 用 `resolve`；`control.py::configure('session_window')`
    用 `set_window`；`connections.move_session` 用 `apply_override`；`ui.py` 用
    `fill_missing_window`；原 `session.py` 内的窗口查找/写入函数删除。核心 `models.rs` 当前只有
    `context_window` 字段，需新增等效纯模型（建议新 `context_limits.rs` 或并入 `models.rs`），保留
    `session_windows`/`model_options`/`model_defaults`/`provider`/`connection_id` 输入并补覆盖优先级测试。

- [x] **P1-4 `remote_result` 回执、远端传输进行态与 handoff 原文对话归属**
  - 后端 `merge_target.record_receipt(c, kind, **fields)` 在 controller 锁内写 `round(time.time(), 3)`
    时间戳、`agent.journal(kind, **fields, ts=stamp)`、`c.mine()` 并 `emit({type:kind, **fields, at})`；
    `record_merge` 改用该 helper，并在 journal 后执行 `agent.sync()`/`load_transcript_if_edited(
    when='between turns')` 再 append note（失败不重试合并）。`mainline_push.operate` 包裹 `_operate`：
    捕获 `WorkbenchError` 时仅对 `confirm is True` 的 push/pull 记录 `remote_result`，
    `status='changed'` 当错误等于 `CHANGED`/`merge_target.STALE`，否则 `'failed'`，只带
    `{action,status}`；成功/`handoff`/`deliveryError` 时记录
    `{action:'pull'|'push', status, local: state.bookmark or state.branch, remote:
    plan.pullRemote|remote}`，仅 `status=='ok'` 附带 `total`。`history.py::display_events` 与
    `export.py::_timeline` 透传 `remote_result`（和 `merge_success` 一样保留 `transfer`/`merge`）。
  - 前端 `merge-target.js`：`checkoutReceipt(cls,title,from,arrow,to,detail)` 统一渲染；
    `remoteResultNote({action,status,local,remote,total})` 输出 `.receipt.remote-result`，ok 标题
    `Pull successful: `/`Push successful: `、`($1 commit(s))`；失败按 `status` 给出默认
    `Check the working directory and remote.`、`changed` `Branch or remote changed. Review it again.`、
    `handoff` ` · Integration needed. Sent to AI.`、`deliveryError` ` · Integration needed. AI handoff
    failed.`；`mergeSuccessNote` 改用同一 `checkoutReceipt`。`showHandoff(result, source='')` 在传 source
    时用原文对话措辞：queued → `Queued for AI in the original conversation.`，普通 → `Sent to AI in the
    original conversation.`，失败 → `AI handoff failed: ...`，无 source 才用旧 `Merge failed...`；
    source 为 `${label} · ${route} · `。`remoteRow` 新增 `remoteJobs` Map（键 placeKey）与
    `actionsBusy`：预览/执行期间禁用 anchor/对应旧控件、设置 `aria-busy`、chip 显示
    `Checking connection…`/`Pulling…`/`Pushing…`，`draw(state)` 重绘时保留进度；确认后 toast 为
    `${Pulled|Pushed} · ${route}${count}`（`kind='done'`），异常 toast 带 source 前缀并恢复节点/disabled
    后抛出，finally 清 `remoteJobs.delete(here)` 并在仍同 place 时重绘，成功仅同 place 才 `refresh({pr:false})`；
    handoff 后仅同 place 且 row 仍连接才关闭菜单。`app.js` 的 `showEvent` 增加 `remote_result` 渲染，
    `show()` 在非 replay 且存在 `log.timelinePage` 时只保留 `merge_success`/`remote_result` 到
    `replayed`（带 `merge`/`transfer`），否则重置 `timelinePage = null`。核心 `merge.rs` 已有回执字段 helper，
    仍需 `remote_result_note`、带 source 的 handoff 文案/结果、`remoteJobs`/`actionsBusy` 状态机，以及
    `transcript.rs`/`history.rs`/`state.rs` 对 `remote_result` 的保存与重放。

- [x] **P1-5 问题表单草稿跨会话保留与工作流迟到回答锁定**
  - `app.js::questionPage` 支持 `saved` 快照精确恢复：`{choice: radios.findIndex(checked) 或 -1,
    text: custom.value}`；有 `saved` 时按精确 index 选 radio，否则用草稿值匹配 radio value，再不中则填
    custom；`snapshot()` 记录精确选择与原文（即使与选项同文）。`questionForm` 每个 group 记 `edited`
    （`oninput` 置真），`keepDrafts()` 只把 edited 的 group 按 request id 存入 tab 级
    `questionDrafts: Map<sid, Map<id, snapshots>>`；`refreshQuestions(requests, drafts)` 在新卡片
    挂载时消费 `drafts?.get(id)` 并初始化 `edited=Boolean(saved)`；`syncQuestions(state)`：
    `state` 为 null 时先把当前表单 `keepDrafts()`（导航不是回答/过期），再取当前会话草稿并删除条目，
    按新状态重建/刷新。`setState` 不再调用 `syncQuestions`；改由 `drawStopping()` 在 `tick`/
    发送按钮/任务面板同步之后调用 `syncQuestions(state)`（并拆出 `drawSendHint(state)`）。
  - 迟到回答锁：`const locked = !group.wait && view.state?.workflow_stage &&
    (atWork(view.state) || isSendLocked())`；`skip.disabled = group.sending || locked`，
    `submit.disabled = group.sending || (last ? locked || !pages.every(p => p.read()) : !current.read())`；
    非等待组且 locked 且没有 `waiting` 组时，note 显示 `Sending disabled. You can still edit your draft.`
    （当 `isSendLocked()`）否则 `You can edit your draft. Send it after this turn finishes or stops.`；
    等待组仍优先显示等待文案。`test_unsent_answers_follow_their_pending_questions_across_conversations`
    覆盖切换会话保留未发送答案、提交只发一次。
  - 核心 `live.rs` 当前 `QuestionGroup` 只有 `wait/pages`、`question_note(groups,current,busy)` 无锁定
    与草稿状态；需扩展 `QuestionGroup`/`question_note` 的 locked/sendLocked 参数与等待组优先级，并新增
    问题草稿 store/snapshot 模型。

- [x] **P1-6 对话 transcript 静默编辑、工具对恢复、rewind/branch 与 headless 顺序**
  - 删除 `runtime/toolpairs.py`、`extensions/rewind.py`；`providers.py`/`agent.py` 不再做本地
    `valid_pairs`/`valid_edit_pairs`/`archive_unpaired` 或写 `transcript.unpaired.*.json`，不再发
    `tool_pair_warning`；Responses `pair_calls(items, NO_RESULT)` 只为缺失结果的调用补错误结果，
    `Agent.repair_tool_pairs` 仅在 `start()` 恢复且未 `locked_elsewhere()` 时调用一次。移除
    `tool_pair_warning` 后，核心 `transcript.rs`/`state.rs` 里的旧事件处理与文案同步删除。
  - `Agent` 语义恢复为上游 + FreeHand 边界：`save_transcript(good=True)` 在
    `edited_pending` 时把 `_edit_tail` 写入 `meta.transcript_edit_tail`，仅 `good && !edited_pending`
    复制 `last_good`；`load_transcript_if_edited(when)` 的 `start` 为 mid-turn 时的 `step_len` 否则
    `saved_len`，保留当前 turn tail；append-only 图片编辑在 mid-turn 时跟随已生成前缀；记录
    `viewed/tokens/images` 并置 `edited_pending`；`sync()` 在 meta sha 与 self 不同且磁盘文件 hash
    等于 meta sha 时 `load_state()`，不再因 `locked_elsewhere()` 直接跳过；`load_state()` 在
    transcript hash 不匹配时从 `last_good` 恢复内存状态但保留磁盘上的 live 编辑；`save_mid_turn`
    用 `load_transcript_if_edited(when='mid-turn')` + `save_transcript(good=False)` + `save_meta()`；
    移除旧 accepted-prefix 恢复块。
  - `submit()` 顺序：先 `sync()`/`resolve_cancel`/`load_transcript_if_edited(when='between turns')`，
    校验 `Resume` 仍可恢复，记录 `before = len(items)`，flush notes，写 user/`turn_resume` journal，
    置 `status='running'`、`save_transcript()`（若 edited_pending 再 `save_meta()`），再进入
    headless checkpoint / `run_turn`；未开始就失败的 resume/setup 不改写上次结果；API 拒绝编辑时
    恢复 `last_good`+`_edit_tail` 并清 pending，下一次不再二次恢复。`run()` 首次 headless 先写 user
    journal/transcript 再进 checkpoint；`interrupted()` 仍补 tool result。
  - `control.py::cut_point`/`ui.py::cut_point` 改读当前活跃 `agent.items`（磁盘编辑在 Agent 加载前
    不算）：先收集 `ui.user_item_text(item)` 包含 `text.strip()[:200]` 的所有下标；若 messages record
    存在且其中有下标落在 `[record.items, record.items+2]` 则返回 `record.items`，否则返回
    `found[min(nth, len(found)-1)]`（无匹配返回 `None`）。`rewind_preview`/`rewind` 与 `branch`
    直接 `agent.cut_items(cut)`、`save_transcript()`，不再 `prepare_rewind`，也不再 pop
    `meta['workspace']` 或清理 workspace；branch/rewind 使用 active history。`ui.py` 内部
    `user_item_text` 本地实现，删除 `_HeadlessHistoryError` 旧逻辑；`_headless_record(snaps,text)` 用
    `snaps.checkpoint(label)` 在回合前建立基线，`checkpoint(text, at)` 先算 commit，再在已持有 session
    lock 的上下文中调用 `_headless_message(session_dir,text,at,commit,time)` 追加
    `{items:at, commit, text, time}` 到 messages.json，finally `_headless_finish`；`run()` 的非
    resumed 路径先保存 user transcript 再进 checkpoint，避免被拒回合污染消息历史。
    `merge_target.record_merge`/`mainline_push` 记录事件前后的 transcript 同步也按上面的
    `sync + load_transcript_if_edited` 规则处理。需要为上述纯状态新增/扩展核心模型和
    `test_runtime.py`/`test_retry.py`/`test_rewind_preview.py`/`test_state_recovery.py`/
    `test_headless_history.py` 对应单测。

- [x] **P2-1 输入框行内引用点击详情与命令菜单交互**
  - `command-chips.js`：命令/文件/技能 token 不再设 `title`；token 内标签为
    `span[role=button][aria-expanded=false]`，仅图标/文本区域 clickable，remove 按钮仍独立；
    mousedown 标签 `preventDefault`，click 把 input 光标移到 token.end 后调用 `showDraftQuote(anchor,
    raw)`；支持 Enter/Space；`showDraftQuote` 切换/重建 `.pop.draft-quote-detail.raw` 显示完整原始
    引用（文本/图片/文件名），根据 anchor 与视口 clamp 左右/上下并设最大高度，保持 `watchMenu` 与
    菜单互斥；再次点击或外部关闭时清理 detail/aria-expanded，不影响草稿与命令识别。
    `drawCommandMarks` 若菜单来源位于 `#command-marks` 内则关闭菜单；input `scroll` 在菜单来源位于
    command-marks 时也关闭；`leaveMenu` 对 command-marks 内来源只回焦 input（不隐藏菜单）。
    核心 `quotes.rs` 已有 `draft_quotes` raw，显示层需新增可点击 token 与当前 detail 状态模型；DOM
    几何/定位仍归显示层。

- [x] **P2-2 其余重命名清理与测试对齐**
  - `conversation_tree.py::update_flow` 的错误文案从 waterfall 改 workflow，`starting` 清理同 sid
    旧 `last_execution`（核心 `update_last_execution` 已有）；`session.py`、`control.py`、
    `workbench.py`、`task_turn.py`、`turn_prompt.py`、`flow_config.py`、`bot_panel`/`task_panel`/
    `project_panel`/`suggestions` 的业务字段统一 `workflow_stage`，`turn_prompt` 的 flow 提示词和
    `flow_handoff` 的 `<flow_handoff>` 文案同步为「工作流」（核心 `flow_handoff_prompt_suffix`
    已覆盖新文案，其它调用点检查是否仍有旧「瀑布流」）；`control.py` 移除 `trim_dialog` 的
    `can_evict` 分支并改用 `context_limits`；`ui.py`/`session.py` 不再引用已删除的 rewind/trim 模块。
  - 测试改名/重排验证参考：`tests/test_workflow.py`（原 `test_waterfall.py`）、
    `tests/test_web_workflow.py`（原 `test_web_waterfall.py`）、删除 `tests/test_trim.py`；
    本轮新增/改写的重点用例分布在 `tests/test_web_merge_target.py`（remote_result 原对话归属、
    远端进度与回执）、`tests/test_web_text_quotes.py`（点击引用详情）、`tests/test_web_user_input.py`
    （跨会话草稿）、`tests/test_web_composer.py`、`tests/test_web_scheduler.py`、
    `tests/test_context_window.py`、`tests/test_runtime.py`、`tests/test_retry.py`、
    `tests/test_rewind_preview.py`、`tests/test_state_recovery.py`、`tests/test_headless_history.py`、
    `tests/test_mainline_push.py`、`tests/test_flow_handoff.py`、`tests/test_vcs_review.py`。
    后续批次逐项复刻时，以这些测试的行为断言补核心单测。

### 本次合并的边界说明

- `locale-*.js`、`i18n.js` 的最终翻译文本与新增语言文件不在核心层复刻；核心模型只保留 `tr()` 键、
  标签枚举和按语言重渲染所需的状态（如 `Workflow.taskPanel` 保存最后快照）。
- `workflow.css`/`workflow.js` 的 DOM 布局、拖拽动画、SVG 连线、popover 定位等继续由 GPUI 显示层实现；
  核心层保留这里列出的状态机、请求体、事件与守卫判断。
- Python 后端 `src/freehand/` 继续复用；上述 Python 侧条目是 Rust 核心需要对齐的共享契约、校验文案或
  纯决策模型，不重写 Python 实现。

## 2027-01-01 22:27 拉取批次差异复刻记录（工作树固定与归档隔离）

- [x] **W1** 对齐最新 `workflow.py` / `workflow.js`：移除整条流切换工作树的旧
  `switch` / `switch-options` 动作模型与等待守卫，更新 `FLOW_CHECKOUT`；
  `workflow_checkout` 事件增加并保存 `conflict`，补冲突判定与 Changes 刷新模型。
- [x] **W2** 对齐 `conversation_tree.py` / `session.py` / `workflow.py` 的归档隔离：补
  `registered_archive`、保留损坏归档 ID 的 `ordered_ids`、缺失任务文件报错模型及侧边栏可见性判定。
- [x] **W3** 对齐 `workflow.js::applyUpdates`：流列表按服务端顺序重建（支持新增/移除流），新增流与运行结束流进入版本刷新列表，问题提示保持原条件。

## 2027-01-01 23:27 拉取批次差异复刻记录（自动提交工作树、分叉预检与引用预览）

- [x] **A1** 对齐 `auto_commit.py` / `conversation_branch.py` / `checkout-bar.js`：新增
  `aiWorktree` 保存、清理、描述与 `checkout_permissions` 共享判定；`<ai_worktree>` 与工作流续跑规则、
  提交/工作树选项禁用和树标签标记。
- [x] **A2** 对齐 `mainline_push.py` / `merge_target.py` / `git_executable.py`：Git 分叉拉取预览保持预览，
  实际拉取按 fast-forward 或 merge-tree 预检结果决定干净合并、冲突交接或阻断；补父提交校验与失败撤销模型。
- [x] **A3** 对齐 `text-quotes.js` / `command-chips.js`：`quoteLabel` 支持区域/帧、已保存回复图片与本地图片名；
  共享点击详情支持会话打开与图片预览及区域缩放百分比。

## 2027-01-02 00:41 拉取批次差异复刻记录（任务面板摘要、任务发现与流程文档）

- [x] **B1** 对齐 `task_panel.py` / `task-panel.js` / `workflow.js`：新增未完成任务计数与最高优先级
  `todo` 摘要、任务徽标状态（0 仍显示但弱化、右键打开面板）、当前对话/置顶管理/执行区草稿文案与追加去重、
  工作流任务面板请求体和 `draft` 预检；`applyUpdates` 仅在实时流合并时提示问题，并补流程信息页签模型。
- [x] **B2** 对齐 `commands/flow_doc.py` / `project_rules.py`：新增 `flow_doc.rs`，复刻任务资料目录 Markdown
  文档路径校验（规则/任务数据排除、配置目录匹配、普通子目录、嵌套版本库、符号链接与普通文件）、冲突/版本
  守卫与 CRLF 保持逻辑。
- [x] **B3** 对齐 `extensions/task_turn.py` / `extensions/turn_prompt.py`：新增 `task_turn.rs`，复刻 AI 任务
  发现消息、末尾 JSON 代码块提取与完成状态/目录绑定守卫；`workflow.rs` 补置顶管理对话的 `flow doc`
  单例外提示与普通流会话提示。

## 2027-01-02 01:33 拉取批次差异复刻记录（任务资料目录、流程文档编排与任务面板守卫）

- [x] **C1** 对齐 `task_panel.py` 的目录配置与路由：新增 `task_folders.rs`，复刻工作树相对目录/原生选择器路径
  校验、资料目录文本拆分与去重、`location` 并发更新守卫、`files` cwd 守卫、普通/工作流任务面板分流，以及
  `discover` 可用/缺失目录分类与无可用目录报错。
- [x] **C2** 对齐 `commands/flow_doc.py::operate`：`flow_doc.rs` 新增 `FlowDocOperation` 与 `plan_operation`，
  按真值组合冲突写守卫、缺省文档列出目录、路径解析、版本校验与 Markdown 文本规范化。
- [x] **C3** 对齐 `workflow.py::panel` / `task-counts` / `task-panel`：新增 `flow_task_panel.rs`，复刻面板动作分流、
  `discover` 最新置顶管理者与工作树复核、`draft` 流顺序/阶段/cwd/父流守卫、`binding`/`refresh` 报告目录归属、
  任务计数流 ID 过滤与错误状态映射。

## 2027-01-02 02:33 拉取批次差异复刻记录（任务校验、任务板导入归档与发现收尾）

- [x] **D1** 对齐 `task_panel.py` 记录模型：新增 `task_records.rs`，复刻普通/执行字段校验与错误文案、
  任务编号/短编号/归档文件名匹配、归档条目问题分类、合并冲突标记识别、归档时间解析与稳定倒序，
  以及 `load_task` 的纯文件解析/编号/归档状态守卫。
- [x] **D2** 对齐 `task_panel.py::Board`：新增 `task_board.rs`，复刻 `add` 行字段筛选、AI 建议跳过带编号项、
  相对资料路径校验、同名去重（标题归一化由调用方钩子提供）、编号冲突、部分发布错误文案，以及
  `refresh` 已归档/已完成/短编号冲突/重载变更决策与 `snapshot.duplicates` 顺序。
- [x] **D3** 对齐 `extensions/task_turn.py::finish_discovery`：`task_turn.rs` 新增发现结果模型与编排，
  对齐根目录变更跳过、未完成回合拒绝、任务解析失败提示、增量导入成功计数、部分发布专用提示与
  `{root, message}` 状态文件内容。

## 2027-01-02 03:33 拉取批次差异复刻记录（任务写操作、面板动作路由与执行标记守卫）

- [x] **E1** 对齐 `task_panel.py` 任务写操作：新增 `task_ops.rs`，复刻 `active_path` 编号/文件名/单匹配选择、
  普通与执行补丁校验、`update_task` 版本冲突、标题变更时任务板变化与同名守卫、完成时间设置/清除、
  重命名写策略（同文件原子写/大小写同文件重命名/硬链接新建后删旧）、`create_task` 目标与已存在文案，
  以及 `reopen_task` 归档选择、版本校验、恢复为 `todo`、剩余计数与同编号活动任务冲突守卫。
- [x] **E2** 对齐 `task_panel.files` / `api` / `discover` 与响应组装：新增 `task_actions.rs`，
  复刻 `files` 动作分流与 cwd 守卫顺序、`edit/reopen/draft` 参数提取、`api` 工作流阶段与 `discover`
  分流、资料目录发现计划与响应、任务快照 `duplicates` 可选字段、列表消息/工作流摘要合并、
  `binding` 可选 board、编辑/重开/草稿回复载荷与已完成/已取消草稿拒绝文案。
- [x] **E3** 对齐 `task_panel.py` 执行态与 CLI 守卫：新增 `task_execution.rs`，复刻状态文件/回合状态/锁文件路径、
  回合状态规范化、工作台锁与回合锁判定、`update_execution_cli` 的 root/id/执行锁守卫、版本与文件名参数提取、
  更新后的状态版本合并及执行标记载荷。

说明：Unicode `title_key`/`task_name`/`casefold`、SHA-256 `digest`、文件锁与原子/硬链接写入仍由调用方注入或后续 IO 层承接。

## 2027-01-02 04:33 拉取批次差异复刻记录（任务值规范化、任务文件存储与资料目录设置）

- [x] **F1** 对齐 `task_panel.py` 任务值：新增 `task_values.rs` / `task_casefold.rs`，复刻排序 JSON 的
  SHA-256 `digest`（Python `ensure_ascii` 转义、浮点/分隔符格式）、NFKC + 完整 Unicode casefold 的
  `title_key` / `title_hint`、NFC + 非法字符替换 + UTF-8 200 字节截断的 `task_name`，以及任务文件
  `indent=1` JSON 文本；开启已在本地锁文件中的 `sha2`、`icu_normalizer`（仅 `compiled_data`）依赖。
- [x] **F2** 对齐 `task_panel.Board` / 任务文件 IO：新增 `task_store.rs`，复刻根目录与符号链接校验、
  活动/归档文件收集与问题归类、归档文件名与重复编号处理、`snapshot` 的版本与 `duplicates`、
  `workflow_summary`、`_matching_archive_titles`、`refresh` 硬链接归档与 suspect 标记、`create_task`
  硬链接发布、`update_task` 原子写/仅大小写重命名/先建后删、`reopen_task` 归档恢复、
  `list_archived` 时间倒序与 `listing` 状态消息加载。
- [x] **F3** 对齐资料目录持久化：新增 `task_settings.rs`，复刻 `project_settings` / `flow_settings` /
  `settings_file` 的 SHA-256 路径选择、`location` 读取与 `bind` 更新原子写入、并发目录列表守卫及
  符号链接/非普通文件错误。

说明：执行态 OS 文件锁与状态文件读写、`task_panel.files`/`discover` 完整 IO 路由接线仍待后续批次。

## 2027-01-02 05:32 拉取批次差异复刻记录（执行态文件锁与任务面板文件路由）

- [x] **G1** 对齐 `task_panel.py` 执行态文件与锁：`task_execution.rs` 新增 `.state` 路径 safepath 校验、
  `read_turn_state`/`write_turn_state` 真实 JSON 读写、锁文件符号链接拒绝、`begin_execution` 非阻塞排他锁
  与退出清理守卫、`executing` 共享锁探测、`lock_task_panel` 阻塞 `task-panel.lock` 锁；
  `update_execution_cli_file` 完整落地 `update_execution_cli` 的 root/id/执行锁/版本校验与状态版本回写。
- [x] **G2** 对齐 `task_panel.Board.add` 与 CLI create：`task_store.rs` 新增真实文件发布的 `Board::add`
  （标题/编号冲突、归档标题预筛、硬链接创建、发现模式部分写入错误与成功项入板）、`load_active_file`
  版本加载守卫和 `new_task_id`（`/dev/urandom` 优先的 12 位十六进制编号）；`task_panel_io.rs` 补
  `create_task_cli` 的加锁建任务路径。
- [x] **G3** 对齐任务面板目录与 `files`/`discover`/`api` 端到端 IO：`task_folders.rs` 新增真实工作树
  canonical 解析、绝对 picker 路径约束、符号链接/非目录拦截与真实 `source_directories`/可用目录判定；
  `task_settings.rs` 新增 `location_file_in`；新增 `task_panel_io.rs`，落地 `binding`/`bind`/`open`/
  `refresh`/`completed`/`edit`/`reopen`/`draft`、`discover` 根目录与可用/缺失分类、`api` 工作流拒绝与
  `task-panel.lock` 加锁路由，以及平台文件夹打开辅助。

说明：`task_panel.files` 与 `discover` 的上述路径现已由核心层直接执行真实文件系统读写；`task_turn.start`
（AI 发现轮次启动）与 `TaskPanelContext` 的会话/cwd 来源接线仍由调用方提供。

## 2027-01-02 06:41 拉取批次差异复刻记录（流程文档 IO、会话树流程绑定与任务发现落盘）

- [x] **H1** 对齐 `commands/flow_doc.py` 文件系统侧：`flow_doc.rs` 新增真实工作树文档解析
  `resolve_document_file`（配置目录、符号链接/非目录、嵌套仓库、链接/非普通文件拒绝）、
  `save_document`（新建硬链接发布防覆盖、已有文件保留权限原子替换、CRLF 保持与版本摘要）及
  `operate_document`（任务面板锁、资料目录设置读取、冲突/版本守卫、读写与状态码映射），并同步纯模型
  状态码（校验 400、配置目录 403、冲突/过期/IO 409）与 Unicode casefold 规则名判定。
- [x] **H2** 对齐 `conversation_tree.py` 保存流程绑定：新增 `conversation_tree.rs`，复刻布局校验
  `valid_layout`/`load_saved_layout`、`project_flows`、`task_flow`（补 `id`）、`registered_archive`、
  `flow_for_restore` 与带 `config.lock` 排他锁和原子写的 `update_flow`（held/order/last_execution/
  starting 清理/aiWorktree 与 revision 递增）。
- [x] **H3** 对齐 `extensions/task_turn.py` 发现收尾落盘：`task_turn.rs` 新增按字节偏移读取日志最后
  assistant 回复的 `discovery_reply_text`，以及 `finish_discovery_file`（面板锁、当前 `.tasks` 根校验、
  发现导入 `Board::add`、部分发布错误文案与 `.state/task-panel.json` 状态文件原子写入）。

说明：`flow_doc.operate` 的 checkout target/check_send 前置守卫、会话 cwd/settings 来源装配以及
`task_turn.start` 的监听器与发送动作仍由调用方接入；`conversation_tree` 完整布局编辑/重建不在本批。

## 2027-01-02 17:27 手动触发批次复刻记录（Git 能力选择、项目规则 IO 与对话分支守卫）

- [x] **I1** 对齐 `git_executable.py`：新增 `git_executable.rs`，复刻六个受支持参数族的能力探测
  `git_command`/`git_command_for`、macOS 本地 Git 候选选择（系统 Git 探针、空仓库 init、状态码
  128/129、worktree 输出前缀与 NUL 结尾校验、2 秒超时与临时目录清理）、`GIT_*` 环境隔离、
  `unsupported_option` 升级提示以及容量 8 的探测结果 LRU 缓存与 `clear_probe_cache`。
- [x] **I2** 对齐 `project_rules.py` 文件系统侧：新增 `project_rules.rs`，复刻 `safepath` 的
  `check_within`/`make_parents` 非跟随检查、固定与分组规则文件枚举排序、`catalog` 首批失败保留
  列表/模板并写 `error`、`read`/`read_value` 的普通文件与 1 MB 限制及严格 UTF-8 报错、
  `save` 的 `previous` 冲突、仅导入 `AGENTS.md`、源文件冲突、CRLF 保持、大小限制与保留权限的
  临时文件原子替换；`flow_doc::utf8_decode_message` 提升为 `pub(crate)` 复用。
- [x] **I3** 对齐 `conversation_branch.py`：新增 `conversation_branch.rs`，复刻 `worktree.json`
  的 `read`/`assigned`/`merge_prefs`/`save_merge`/`save`/`initialize`（无效记录不覆盖、分支或目录
  变化清理 AI 权限、`hg` 选择移除陈旧 `hgRef`、验证移动不覆盖同伴分配）、`hg_root`/`current`
  只读优先的仓库与分支读取、`preview` 的 Git/Hg 标签与 bookmark/目标解析、`check_flow` 与
  `check_send` 的工作树/分支/工作目录守卫及流绑定错误文案。

说明：本批新增能力尚未接入现有 `server_compat`/`workflow` 调用点；`conversation_branch.describe`/
`change` 与 `workflow_checkout.py` 的 `check_target`/`restore_files`/`rebind_restored` 仍未移植。

## 2027-01-02 18:27 定时任务批次复刻记录（工作树恢复守卫、分支描述/切换与文档前置校验）

- [x] **J1** 对齐 `workflow_checkout.py`：新增 `workflow_checkout.rs`，复刻 `restore_files`（按 JSON
  比较后原子还原或删除新建文件）、`same_repository`（隔离 `GIT_*` 的 `rev-parse --show-toplevel
  --git-common-dir`）、`check_target`（真实路径/目录、信任根与目标、Git 共享仓库守卫，保留 403/409
  状态与文案）以及 `rebind_restored`（工作树/分支/Hg 主根校验后更新 `worktree.json` 与 `workdir`、
  保存流绑定并返回 undo 映射），外部依赖通过 `RebindEnv` 闭包注入；`checkout_draft.rs` 补齐
  `STALE`/`REPLACED`/`BRANCH_CHANGED` 错误常量。
- [x] **J2** 补齐 `conversation_branch.py` 的 `describe`/`change`：`describe` 返回无效记录与错误、
  为缺分配记录选择分支并保存、校验 `workflow_stage` 流绑定、附加 `aiCommit`/`aiWorktree` 权限；
  `change` 校验打开/空闲/工作目录/分配分支，支持 `use-current-branch` 与 `post_git` 回调、检查
  当前分支并保存，控制类错误统一按 HTTP 409 映射。另修正 `auto_commit::commit_source` 缺省
  `root`/`branch` 返回 `null` 而非空字符串。
- [x] **J3** 对齐 `commands/flow_doc.py::operate` 前置守卫：`flow_doc::check_document_guards` 先调
  `workflow_checkout::check_target`（保留 400/403/409），再以显式流调用
  `conversation_branch::check_send`（流绑定/工作树/分支错误统一 409），保证 target 失败时不读取
  当前分支。

说明：`workflow_checkout` 的信任、Hg 主根、当前分支与 `bind_workdir` 依赖仍由调用方注入；`server.py`
/ `workflow.py` 路由层实际接线与 GPUI 显示层留待后续批次。

## 2027-01-02 19:27 定时任务批次复刻记录（对话树布局编辑、附件引用格式与引用插入）

- [x] **K1** 对齐 `conversation_tree.py` 的 `Tree` 与 `parent_metadata`：新增纯内存森林模型
  `Tree::new`/`visible`/`walk`/`edit_empty`/`move_project`/`move_node`/`remove_missing`/
  `saved_layout`，复刻首次可见边、归档父节点提升（`promoted` 重组）、空节点创建/重命名/删除、
  普通父子流内拒绝、项目重排、可见祖先定位与本项目子树/流节点移动守卫，以及 `parent_metadata`
  的保存树读取与流内普通父拒绝；磁盘目录裁剪与 session 扫描由调用方注入。
- [x] **K2** 新增 `attachments.rs` 对齐 `attachments.py` 的纯文本侧：`conversation_references`
  （Python 默认 JSON 空格、保留非 ASCII、转义尖括号）、`reference_titles`、`message_title`、
  `image_budget`（`OUTPUT_MAX`/`OUTPUT_MIN` 与仅接受正整数上限）及 `unique_ids`。
- [x] **K3** 补齐 `conversation_tree.references`/`insert_references`：`references_with` 与
  `insert_references_with` 通过注入的成员查询校验 interactive/id/项目归属，按首次出现去重并
  以 Unicode 字符偏移插入引用块，保持无效引用与偏移错误文案。

说明：`conversation_tree.layout` 的共享锁、损坏布局备份与 `session.info`/目录扫描接线，以及
附件图片重编码（Pillow 路径）仍留待后续批次。

## 2027-01-02 20:27 定时任务批次复刻记录（对话树文件级布局、状态判定与会话信息读取）

- [x] **L1** 对齐 `conversation_tree.py::layout` 文件层：`conversation_tree.rs` 新增
  `layout_file`/`layout_edit`（共享 `config.lock`、损坏布局重命名 `.corrupt-<ns>`、
  `sessions/*/waterfall.json`/`trash/*/waterfall.json` 缺失守卫、`flow_layout` 409 错误、
  读取失败只读回落与变更拒绝、Python 数值/布尔 revision 相等、回调失败不落盘、脏树原子写回
  `revision/projects/children/promoted/empty_nodes` 与恢复后 stale 错误），并补 `Tree::prune_home`
  对齐 `_prune` 的 sessions/trash 目录扫描（含 trash 冲突后缀）与缺失父节点裁剪。
- [x] **L2** 对齐 `conversation_tree.status` 与 `workbench.locked`：新增 `session_lock_path`、
  `workbench_locked`（共享锁非阻塞探测）、`status_at`/`status`（运行锁优先，其次
  `.state/workbench.json` 的 truthy `outcome`，最后 `info.meta.status`，仅 idle/replied/done 为
  idle）。
- [x] **L3** 新增 `session_info.rs` 对齐 `session.info`/`_details`/`first_user_text`/`clip_title`：
  读取 `session.json`、`.state/meta.json`、`messages.json`（asked/has_messages/command_title）、
  `transcript.json` 标题回退（`</context>` 截断、分片 content、conversation references 标题与
  `<q>` quoted_title、80 字符词边界裁剪）；`conversation_tree.rs` 新增 `member`/`references`/
  `insert_references` 真实接线，复用既有注入式 `references_with`/`insert_references_with`。

说明：`layout` 的会话全量扫描（`session.all_sessions` 及 sidebar_visible 过滤）仍由调用方传入
`found`；`attachments.prepare` 图片重编码与 `workflow.py` 运行时 `Workflow` 类方法待后续批次。

## 2027-01-02 21:27 定时任务批次复刻记录（侧边栏会话扫描、会话文件工具与图片帧检查）

- [x] **M1** 对齐 `session.sidebar_visible`/`all_sessions` 与 `SidebarIndex`：`session_info.rs`
  拆出 `details_with_header`（支持空/损坏 header 的侧边栏摘要读取），新增 `sidebar_visible`、
  `all_sessions`（`sessions/*/session.json` 扫描、truthy turns/has_messages/keep_empty、
  `empty-` 流任务 waterfall/归档注册判定、按 `asked` 降序）和 `SidebarIndex`（`new`/`unload`/`read`，
  按 session/meta/messages/按需 transcript 的文件戳缓存摘要、header 过滤前移、摘要 meta 仅保留
  `status`/`model_calls`/`bash_calls`、会话被移走时跳过、目录消失清理缓存）。
- [x] **M2** 新增 `session_files.rs` 对齐 `session.matching_sessions`/`find`/`copy_journal`：
  前缀目录匹配、唯一匹配查找、journal 只复制完整行（256KB 分块、临时文件原子替换、无完整行不覆盖、
  源缺失为空操作、清理临时文件）。
- [x] **M3** 新增 `image_files.rs` 并补 `attachments::read`：对齐 `runtime/imagefiles.py` 的
  `image_mime`、`complete_png`/`looks_complete`（PNG 分块边界与 CRC32、JPEG/GIF/WEBP 帧检查）、
  `read_limited`（普通文件、limit+1 上限、完整帧校验）与 `local_path`/`local_data`（file URL 解码、
  Windows 盘符/UNC 拒绝、NUL 拒绝、工作目录/临时目录/home images 越界保护）；`attachments::read`
  限制读取 `INPUT_MAX + 1` 字节。

说明：`attachments.prepare` 的超限重编码仍待接入图像编解码路径；`imagefiles._store`/`capture`/
`outgoing` 与 provider 块替换尚未移植；侧边栏 `unloaded_projects`/项目列表逻辑待后续批次。

## 2027-01-02 22:27 定时任务批次复刻记录（图片快照捕获/发送、会话设置读取与网关路由）

- [x] **N1** 补全 `image_files.rs` 对齐 `runtime/imagefiles.py` 的快照与发送流程：`store`
  （SHA-256 命名、0700 目录、目录/目标软链拒绝、临时文件写入与失败清理、replace 重试）、`capture`
  （pending `data:image/;base64,` 严格解码与尺寸/完整帧校验、本地路径/`file:` 快照、scheme 忽略、
  `workdir`/`image_max_bytes` 限制，错误转为 `[harness] image not sent: ...` 并保留 `cache_control`）、
  `outgoing`（`freehand-image:` 摘要校验、软链/缺失/篡改拒绝、按 provider 展开 data URL 与错误块差异）及
  严格 base64 编解码；新增 5 个单测。
- [x] **N2** 新增 `session_settings.rs` 对齐 `session.settings_path`/`read_settings`/`load_settings`/
  `unloaded_projects`：缺失返回 `{}`、不可读/非法 JSON/非对象错误文案、`gateway.model_providers`
  与前缀/空白/provider 校验、`compaction` 百分比/token 预算/`model_overrides` 校验、`load_settings`
  容错与 `unloaded_projects` 的 falsy/truthy 形状；新增 4 个单测。
- [x] **N3** `session_settings.rs` 新增 `gateway`/`gateway_provider`/`gateway_route` 与
  `apply_conversation_settings`：模型 ID 精确与最长 `*` 前缀覆盖、`claude-`/`gemini-`/聊天模型族边界
  匹配、路由 `api_base` 去尾斜杠与 Anthropic `anthropic_api_base`/`/v1` 规则、布尔会话偏好覆盖与
  `reload_prompt` 标记；新增 2 个单测。

说明：`attachments.prepare` 超限重编码仍待接入图像编解码路径；`write_settings`/`save_setting` 写侧
与 `workflow.py` 运行时 `Workflow` 类方法待后续批次。

## 2027-01-02 23:27 定时任务批次复刻记录（设置写入、项目分组与侧边栏列表查询）

- [x] **O1** `session_settings.rs` 补设置写侧对齐 `session.write_settings`/`save_setting`/`sync_connection`：
  `atomic_write_json` 以临时兄弟文件写入 Python `indent=1` JSON 并原子替换、失败清理临时文件；`write_settings`
  写 `config.json`；`sync_connection` 仅同步 13 个 `CONNECTION_SETTINGS` 键到活动 profile 的 `config`（缺省/非对象
  无副作用）；`save_setting` 持有共享 `config.lock`，读取失败或非对象时拒绝覆盖；新增 3 个单测。
- [x] **O2** 新增 `sidebar_projects.rs` 并登记 `lib.rs`，对齐 `server.py::Hub` 的项目列表编排：
  `project_names`（真值别名 + 最短唯一尾路径 + 根/相对/`./`/双斜杠边界）、`project_matches`/`path_name`（casefold
  与目录名匹配）、`row`（标题/项目别名/分支/waiting/no_messages/calls/busy/question_count/pinned/archived 及 live
  状态）、`projects`/`projects_at`（`web_projects` 的 `unloaded`/`added`/`hidden`/`names`，cwd 保留例外，缺失标记，
  archived 计数，未加载空项目，按最后询问排序，pinned 优先，每项目 60 条上限及 `every` 豁免，`sessions=false`）；
  新增 6 个单测。
- [x] **O3** `sidebar_projects::sidebar` 对齐 `Hub.sidebar` 分页列表查询：`projects`/`conversations`/`sessions`
  三种列表、未加载项目/非交互/已归档过滤、`q` 去空白并 casefold 匹配标题或项目名、pinned 稳定置顶、十进制
  `offset`/`pages` 默认与切片、`{rows,total,matches}` 响应及 `Choose a sidebar list.` 错误；新增 1 个单测。

说明：`write_settings` 的对象键顺序为 serde_json 的字典序（JSON 语义与内容不变）；`projects` 的 `found`
入参沿用 `Hub.projects` 约定（调用方已按 unloaded 过滤，`sidebar` 会自行过滤并排序）。

## 2027-01-03 01:36 定时任务批次复刻记录（额外目录、连接配置与服务预设）

- [x] **P1** `session_settings.rs` 补 `session.py` 设置辅助与连接守卫：
  `additional_directories_with`/`additional_directories`（按项目解析后的 key 读取、绝对路径字符串去重保序、保留已缺失目录）、
  `local_path`（仅展开当前用户 `~`/`~/...`，`~user` 按原文报错）、`set_additional_directory`（去首尾空白与成对引号、
  相对 cwd 解析、非目录与项目自身拒绝、共享 `config.lock`、写回 `additional_directories`、移除时优先匹配原路径以保留
  失效链接指向的目标）、`file_search_roots`（cwd 起头，仅追加仍存在且非符号链接的已保存目录）；`connection_identity`
  对齐 `connections.identity`（provider 默认 base/key_env、`auto` 在非默认地址或非 Responses 时转 `api_key`）；
  `save_session_setting` 仅当活动连接 ID、gateway 与连接身份一致时写入并 `sync_connection`，否则静默跳过；新增 2 单测
  （含失效符号链接移除场景）。
- [x] **P2** 新增 `service_presets.rs` 并登记 `lib.rs`，对齐 `session.py` 的 23 个内置服务预设：
  `service_label`/`service_preset_config`；`service_places_with_env`/`service_places`（提取地址 `{place}`，
  region 读 `AWS_REGION`/`AWS_DEFAULT_REGION`，project 读 `GOOGLE_CLOUD_PROJECT`/`CLOUDSDK_CORE_PROJECT`/`GCLOUD_PROJECT`，
  只采纳 trim 后匹配的值，否则回落到预设 `region`）；`place_problem`（空值/格式不符的原文提示，region/resource/project
  三个模式手写校验）；`service_settings_with_env`/`service_settings`（填充地址、空值回落默认、校验失败返回错误、
  透传 `api_key_env`/`model`/`auth`，非空 `model` 覆盖预设）；`service_of`（provider 匹配 + 模板字面量/占位符全串匹配，
  防止 Azure 等地址被后缀绕过）；新增 4 个单测（含注入环境以避免宿主变量干扰）。
- [x] **P3** 新增 `connection_profiles.rs` 并登记 `lib.rs`，对齐 `connections.py` 与 `session.set_default_provider`：
  `config_of`、`label`（copilot/Gateway/服务预设标签按 key_env 一致才采用，否则 `Current connection`）、`materialize`
  （校验 connections 对象与 ≤100 条及每条 name/config 形状、缺省 active 时补 `current` 或新建 12 位小写 hex ID、同步活动
  profile）、`activate`（切出前同步旧 profile、清除顶层 13 个连接键、写入目标 profile config、缺 provider 补
  `openai-responses`）、`switch_provider`（忽略 null extra 字段、按 identity 复用已有 profile 否则新建、按
  `PROVIDER_SETTINGS` 顺序返回变更时被丢弃且不在 extra 中的旧字段、保留其他 profile 与 web_theme 等无关设置）、
  `set_default_provider`（`config.lock` 下读取/写回，坏配置原样保留）；新增 4 个单测。与 Python 真值片段核对了标签、
  `service_places`/`service_settings`、`service_of`（Bedrock/Azure 边界）及 `switch_provider` 丢弃字段和 profile config。

说明：`place_problem` 对未知 place 返回 `None`（Python 会 KeyError），调用点均来自预设占位符；新连接 ID 用进程内计数
+ 时间哈希生成 12 位小写 hex（格式同 `uuid.uuid4().hex[:12]`，未引入 uuid 依赖）；`activate` 的连接不存在错误为纯文本
`Connection not found.`，未携带 WorkbenchError 的 404 状态码。

## 2027-01-03 02:36 定时任务批次复刻记录（模型元数据、模型努力度与上下文窗口）

- [x] **Q1** 新增 `model_metadata.rs` 并登记 `lib.rs`，对齐 `modelmetadata.py`：
  `clean`/`capabilities`（类型严格的上下文/输出上限、输入模态排序去重、推理布尔）、`build`（精确 ID 优先、
  仅在不遮蔽精确 ID 时补裸别名、多来源合并取最小上限/模态交集/推理全真）、`effort_levels`
  （`effort`/`toggle` 选项转为 `LEVELS` 顺序字符串，仅预算选项返回 `None`）、`clean_efforts`/`build_efforts`
  （按 API 主机或 provider 名分服务表，同主机多来源取交集）、`efforts`（主机后缀映射 `HOST_PROVIDERS` + 精确主机，
  模型名/去 `@` 名/末段名/`@default` 查找）、`bundled_efforts`/`bundled`/`lookup`（编译期内嵌
  `src/freehand/model-metadata.json`，`OnceLock` 缓存）；`url_hostname` 对齐 `urllib.parse` 的 scheme/netloc/
  userinfo/IPv6/端口与空白清洗规则；新增 7 个单测（含内置快照抽查）。
- [x] **Q2** 新增 `session_model.rs` 并登记 `lib.rs`，对齐 `session.py` 及 `agent.py` 的模型辅助：
  `AuthState`（注入登录状态与已解析 API key）、`plan_signs`（provider/api_base/auth/api_key_env/登录规则）、
  `supports_persistent`（`gpt-6.3-astra`、OpenAI Responses 自有地址、无 gateway、auth 为 auto/api_key 且不需
  ChatGPT 登录）、`model_efforts`（同步表→内置表→默认固定等级，支持时追加 `persistent`）、`fit_effort`
  （最近固定等级、平局取更高、不为固定等级落到 `none`、支持 `persistent` 与空列表保持原值）、`model_changes`
  （`model_options` 真值时写入四个连接默认键与默认 `reasoning_effort`，忽略 null 选项覆盖，`context_limits::resolve`
  解析上下文窗口，同模型 `persistent` 不再拟合，否则调用 `model_efforts` 拟合）、`apply_run_overrides`
  （仅模型切换时跑 `model_changes`，随后显式覆盖写回，重复保存模型跳过）；读侧 `models_cache_at`/
  `synced_efforts_at`/`model_efforts_at`（读 `$FREEHAND_HOME/models.json`，缺失/坏 JSON/非对象回落 `{}`，
  `efforts` 经 `clean_efforts`）；新增 6 个单测。
- [x] **Q3** `session_model.rs` 补上下文窗口与模型元数据：`CONTEXT_WINDOWS`（62 项内置表）、`PRICING_MODELS`
  （`agent.PRICING` 53 个模型键，仅用于 `base_model` 家族匹配）、`model_slug`/`base_model`（去 `@`/provider 前缀/
  `:tag`，精确定价键→家族子串→最长价格后缀）、`context_window_with`/`context_window_at`（缓存清理结果→内置表精确/
  去前缀/小写→内置快照）、`model_metadata_with`/`model_metadata_at`（内置快照按原名或 base_model 回落，叠加清理后的
  缓存条目并重算上下文窗口）、`model_changes_at`/`apply_run_overrides_at`（从 `models.json` 一次读取 catalog 与
  efforts 并接入 lookup）；新增 4 个单测。

说明：`model_metadata` 的内置快照由 `include_str!` 编译进核心层（Python 侧快照更新后需重新编译 Rust）；
`session_model::AuthState` 目前由调用方注入 `has_login` 与已解析 key，`providers.api_key` 为直接读环境/`auth.json`
尚未移植；`models_cache_at` 不做进程内 stamp 缓存（每次按当前文件内容读取）；`PRICING_MODELS` 只复刻定价表键名，
`PRICING` 价格数值与 `catalog_pricing`/`cached_pricing` 仍未移植；模型输入超过基础 JSON 类型的异常分支按纯 Rust
约定绕过。`session_settings::python_string` 改为 `pub(crate)` 供 `session_model` 复用。

## 2027-01-03 03:35 定时任务批次复刻记录（连接校验、凭据状态与模型目录价格同步）

- [x] **R1** `connection_profiles.rs` 补 `connections.validate` / `valid_icon` / `clean_models` / `saved_models_at` 与
  `workbench.endpoint` / `validate_advanced`：`endpoint` 对齐 Python 规则（含 `require` 抛出的 `ValueError`
  被自身 `except` 捕获、所有地址校验失败统一为 `Invalid endpoint URL.`，以及 HTTP 仅回环、用户信息/查询/片段拒绝、
  IPv6 方括号校验与尾 `/` 截断）；`validate_advanced` 覆盖 `compaction`（复用 `session_settings` 校验）、`gateway`
  的键集合/模型路由/地址/账户/键变量名、provider/auth/api_key_env/service_tier/context_window/max_output_tokens/
  image_max_bytes/model_options/request_extra/shell_environment_policy/超时/重试/空闲超时/布尔开关/未知字符串键；
  `validate` 加上连接允许键集合、100000 字符 Python `json.dumps` 长度、Null 字段剔除、默认 provider、Anthropic
  禁止 `auth=none`、Copilot 官方地址与限制、Google Vertex AI 的 provider/Claude 地址正则校验、ChatGPT 官方 Responses
  地址校验、地址占位符拒绝与规范化；`valid_icon` 校验 `{text,color}` 与 1–2 可打印字符/`#RRGGBB`；`clean_models`
  去空白/去重/1000 条与单条 1000 字符、控制字符检查及 100000 字符 JSON 长度；`saved_models_at(home, cfg)` 读取
  profile 模型列表并核对 gateway 与连接身份；新增 1 个综合单测。
- [x] **R2** `session_model.rs` 新增 `CredentialState` / `CopilotState` / 默认 Copilot 安装提示与 Google 错误常量、
  `provider_key_env` 与 `credentials_problem`，`connection_profiles::credential` 对齐 `connections.credential`：
  注入登录态、已保存 key、环境变量表、Google 登录问题与 Copilot available/ready/install_hint；`credentials_problem`
  覆盖 Copilot 安装/未登录/就绪、Google 问题透传、`auth=none`/openai-chat 放行、自定义地址放行、OpenAI 官方地址
  登录态与 API key 判定、Anthropic 默认/自定义键变量文案、ChatGPT 未登录与通用登录引导原文；`credential` 返回
  `{source,variable,ready,saved}`，区分 sign-in/environment/saved/none 且 `saved` 独立反映已保存 key；新增 1 个
  综合单测覆盖凭据文案、来源优先级与 `saved_models_at` profile 匹配/失效。
- [x] **R3** 新增 `model_catalog.rs` 并登记 `lib.rs`：`catalog_price`/`catalog_prices` 对齐 `session._catalog_price`
  与 `catalog_prices`（输入/输出/缓存价转每 token 价格、缓存写缺省回落输入价、单个 context 分层生成 `long` 与
  `long_above`、生产方 `canonical_model_id` 优先、否则取出现次数最多的价格且首个平局者胜）；`catalog_updates`
  合并 `modelmetadata.build` 能力、服务商模型 `display_name`（精确 ID 与裸名）和目录价格；`sync_catalog_at`/
  `sync_catalog_with` 通过注入 fetch 拉取目录，按 Python 语义合并既有 `models.json`（保留旧条目字段、`fetched`、
  目录 efforts 为空时回落旧 efforts、写入 `catalog_synced`），返回更新条数且空目录/禁用地址返回 0；`catalog_due_at`
  对齐 `model_catalog_auto is True`/地址启用/24 小时 TTL/1 小时失败重试窗口；`models_stale_at` 对齐 24 小时列表
  过期判断；新增 4 个单测覆盖价格、分层与异常字段、同步合并与 efforts 替换、opt-in/TTL/重试与过期判定。

说明：`connections.validate` 的键遍历顺序与 `catalog_prices`/`catalog_updates` 的服务商/模型遍历顺序跟随
`serde_json::Map`（BTreeMap 排序）而非 Python 输入插入顺序，多错误同时存在时首个报错或平局价格可能与原始 JSON
文本顺序不同；`python_json_len` 对连接配置中的浮点数字体按 `serde_json` 输出长度计算（常规整数/字符串/Unicode
与 Python 一致，极端浮点指数格式可能有长度差）；新连接校验/凭据函数不直接读环境或 auth.json，由调用方构造
`CredentialState`；`saved_models_at` 显式接收 home 参数。`model_catalog` 背景线程 `sync_catalog_later` 的
`CATALOG_AUTO`/线程锁、`auth.get_json` 网络层及 `refresh_models` 服务商模型列表刷新未移植（由调用方注入 fetch
并驱动 sync）；`models_stale_at` 遇非数值 `fetched` 返回错误字符串以对应 Python `float()` 异常；`catalog_prices`
保留 Python 对 bool 作为数字的宽松判定。

## 2027-01-03 04:35 定时任务批次复刻记录（服务预设/连接总览、新会话配置与 picker 配置）

- [x] **S1** 连接预设与总览：`service_presets.rs` 增加 `service_names`（保持 `SERVICES` 顺序）、
  `service_preset_header`（label/auth/api_base/deployment）与 `place_pattern`，并把 `place_description` 开放为
  `pub(crate)`；`connection_profiles::service_preset_with_env`/`service_preset` 对齐 `connections.service_preset`：
  预设配置去掉 `label`/`region`/`deployment`，用 `service_settings` 回填地址（Azure/Vertex 缺占位时忽略 ValueError
  保留模板地址），始终写入 `auth`（缺省 `api_key`），输出 `places`（value/pattern/what）与 `address`，仅
  Azure 两个预设带 `deployment: true`，Google 预设带 `signin` 文本；`overview_at` 对齐 `connections.overview`：
  `read_settings` + `materialize`，逐 profile 输出 id/name/config/credential/default_model（Responses=
  gpt-6.1-sol、Anthropic=claude-opus-5-5、Chat=nil、Copilot=auto）/icon（仅 valid_icon 保留）与 models（仅列表保留），
  并在 5 个固定预设（custom/copilot/chatgpt/ollama/lmstudio）后按顺序列出全部内置服务预设；新增 2 个单测覆盖
  Bedrock/Azure/Vertex/DeepSeek 预设字段、环境占位填充、总览条目与凭据刷新。
- [x] **S2** 新会话配置：新增 `compaction_settings.rs`，`defaults` 对齐 `compaction_settings.defaults`（enabled
  缺省 true，无 `threshold_tokens` 时补 `threshold_percent: 80`），`for_window` 对齐 `for_window`（移除百分比并按
  `max(1, int(window*percent/100+0.5))` 转 `threshold_tokens`，窗口缺失/0 写 null）；新增 `session_config.rs`，公开
  `DEFAULT_MODEL`/`USER_SETTINGS` 与 `default_model_for`，`new_config_at` 对齐 `session.new_config`：可选恢复
  `connection`（先清 `CONNECTION_SETTINGS` 再合并 connection 与 `model_defaults` 并写 `connection_id`）、活动
  gateway 路由（provider override 清 gateway）、按 provider 默认值初始化、按 `same` 规则复制用户设置、交互会话补
  `max_turns: null`/`reasoning_summary: "auto"`/`progress_updates: true` 与 compaction 默认、记录 `model_defaults`
  快照、调用 `model_changes`（上下文窗口与模型选项、effort 拟合，仅读一次 `models.json`）、应用 overrides、补算
  `context_window`（缺键分支）、非 persistent 时 `fit_effort`、compaction 百分比换算，最后按最终地址计算
  `api_key_env`（自建地址才用 provider 自带变量，否则命名变量或 null）；新增 3 个单测覆盖默认/交互/压缩比例、
  provider override/gateway 路由/连接恢复与模型切换、目录上下文窗口/同步 efforts/自有地址 key 规则。
- [x] **S3** picker 配置：`connection_profiles::picker_config_at` 对齐 `connections.picker_config`：`read_settings`
  + `materialize` 查找 profile，以该 profile 的 provider 调 `new_config_at(interactive=True)`，清除
  `CONNECTION_SETTINGS`/`accounts`/`model_defaults`/`connection_id`，重置 provider 默认 `api_base`/`api_key_env`/
  `auth: auto`/`gateway: null` 后覆盖 profile 配置，重算 `providers.key_env`、缺省 `model` 写 provider 默认值、
  有 profile gateway 时套用 `gateway_route` 并写回 `connection_id`；新增 1 个单测覆盖本地配置与活动 gateway
  隔离、profile gateway 路由、空模型与缺失连接报错。

说明：`overview_at` 的 `items` 遍历顺序与 Python 插入顺序一致性问题沿用 `serde_json::Map`（按 id 排序）边界；
`overview_at` 对地址占位使用进程环境（与 Python 一致），单测可用 `service_preset_with_env` 注入环境；总览与
picker 的认证状态由调用方注入 `CredentialState`/`AuthState`，不直接读 auth.json；`new_config_at` 对畸形
`connection.model_defaults` 按空对象忽略、`context_window` 非整数时按未知窗口计算 `for_window`，而 `cwd` 用
lossy 字符串；`compaction_settings.edit`/`compaction.settings` 与 `connections.mutate` 仍未移植。

## 任务索引

| 编号 | 优先级 | 主题 | 主要参考 |
| --- | --- | --- | --- |
| [T01](T01-session-actions.md) | P1 | 会话写操作封装（rewind/undo/branch/delete/answer 等） | `app.js`, `server.py` |
| [T02](T02-slash-shell-trim.md) | P1 | Slash 命令、`!`/`!!` shell、裁剪流程、command-chips 解析 | `app.js`, `command-chips.js`, `trim.js` |
| [T03](T03-text-quotes-references.md) | P1 | 文本引用、quotes 语法与发送 references 载荷 | `text-quotes.js`, `app.js` |
| [T04](T04-drafts-attachments-storage.md) | P1 | 草稿持久化结构、图片预算/读取、`state.js` 回执同步 | `app.js`, `state.js` |
| [T05](T05-event-stream-parity.md) | P0 | SSE 事件类型与语义补齐（含问题/回答、context_edit） | `app.js::showEvent` |
| [T06](T06-history-update-external.md) | P0 | 历史增量更新、external/缺口与分页边界 | `history-update.js`, `history-window.js` |
| [T07](T07-session-open-reconnect.md) | P0 | 会话打开恢复（restore/cancel）与服务器重连 | `session-open.js`, `app.js` |
| [T08](T08-timeline-reading.md) | P2 | 时间线、时间线书签与阅读位置计算 | `timeline.js`, `timeline-bookmarks.js`, `reading-bookmark.js` |
| [T09](T09-session-info-models-connections.md) | P3 | 会话设置编辑、模型/连接选择与 provider 登录 | `session-info.js`, `app.js` |
| [T10](T10-sidebar-paging.md) | P2 | 侧边栏分页/搜索状态机与增量刷新 | `app.js` |
| [T11](T11-tree-actions.md) | P2 | 会话树动作：新建/删除/拖拽重排/空节点 | `conversation-tree.js` |
| [T12](T12-workbench-git-changes.md) | P4 | 工作台 Git/Hg 面板与 changes 动作 | `panels.js`, `workbench.js` |
| [T13](T13-workbench-usage-connections.md) | P4 | 用量/限额/模型环、connections 与快照恢复 | `workbench.js`, `app.js` |
| [T14](T14-checkout-worktree-vcs.md) | P4 | checkout/worktree 选择、分支与 worktree 计划 | `checkout-*.js`, `worktree-*.js`, `hg-draft.js`, `branch-prefix.js` |
| [T15](T15-merge-target.md) | P4 | 合并目标与合并动作规则 | `merge-target.js` |
| [T16](T16-task-panel.md) | P4 | 任务面板统计、脏检查与 CRUD | `task-panel.js` |
| [T17](T17-waterfall.md) | P4 | Waterfall 流加载/监听/排序/增删/任务面板 | `waterfall.js` |
| [T18](T18-terminal.md) | P4 | 终端屏幕模型、按键输入与终端 API | `terminal.js` |
| [T19](T19-scheduler-bot.md) | P4 | 调度器状态/动作与 bot 面板设置 | `scheduler.js`, `bot-panel.js` |
| [T20](T20-project-panel-rules.md) | P2 | 项目面板/项目规则/项目初始化与 MCP 设置 | `project-panel.js`, `project-rules.js`, `project-init.js`, `app.js` |
| [T21](T21-markdown-extended.md) | P5 | Markdown 扩展：TeX 数学、高亮、diff、链接/文件图标 | `md.js` |
| [T22](T22-api-route-coverage.md) | P0 | Service 路由覆盖补齐（文件/图片/导出/设置登录等） | `server.py`, `api.rs` |
| [T23](T23-app-helpers.md) | P5 | 纯工具函数（路径、格式化、令牌预览、错误语义） | `app.js` |

## 不在核心层 todo 范围内

- `locale-*.js`、`i18n.js` 的界面文案与翻译（显示层/后续单独处理）。
- 纯 DOM/CSS/动效模块：`pen.js`、`welcome-motion.js`、`splash.js`、`animation-preview.js`、`file-icons.js` 的图标绘制等。
- Python 后端 `src/freehand/`（继续复用 `freehand web`，不重写）。
- GPUI 显示层（`desktop-native/crates/app`），等核心层补齐后再做。

## 约定

- 每个任务开始前先读对应参考源码和 `desktop-native/crates/core/src/` 现状，避免重复实现。
- 行为以 `src/freehand/web/*.js` 与 `src/freehand/server.py` 为准；新增/修改行为要配测试。
- 完成后在任务文件勾选条目、更新「状态」，并 `git commit`（自动提交，无需等待指令）。
