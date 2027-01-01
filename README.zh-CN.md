[English](README.md) · **简体中文** · [日本語](README.ja.md) ·
[한국어](README.ko.md) · [Français](README.fr.md) · [Español](README.es.md)

[运行定制版](#运行定制版) ·
[查看源码](https://github.com/REDNIGHT/FreeHand/tree/local-dev) · [微软原项目](https://github.com/microsoft/FreeHand) ·
[FreeHand Discord](https://discord.gg/FPwy4egNnw)

# Freehand · REDNIGHT 定制版

用书签回到上次的讨论，在独立工作树里验证改动。需要说明问题时，直接引用图片中的区域或动画里的一帧。

这是基于 Microsoft Freehand 的社区定制版，不是微软官方发行版。

[图片预览与标注](#03-图片预览与标注) ·
[网络 Skill](#05-网络-skill) ·
[任务面板](#07-任务面板) ·
[Bot](#09-bot) ·
[工作流](#10-工作流) ·
[完整功能清单](docs/local-features.md)

> **`local-dev` 是默认分支。** 直接克隆本仓库即可获取 REDNIGHT 定制版。
> 部分截图来自[开发分支](https://github.com/REDNIGHT/FreeHand/tree/sync/upstream-stability)，默认版的按钮和布局可能不同。

![图片分发示例：左边是对话树，正文旁是时间轴，回复中直接显示 SVG 请求路径图](docs/assets/rednight/conversations-zh.png)

## 功能导览

| 模块 | 可以做什么 |
| --- | --- |
| [01 时间轴与书签](#01-时间轴与书签) | 从长对话中找回原来的提问和回答 |
| [02 工作树与版本控制](#02-工作树与版本控制) | 在独立工作目录中开发，确认方向后再合并 |
| [03 图片预览与标注](#03-图片预览与标注) | 指出具体的图片区域，或定位动画中的某一帧 |
| [04 项目](#04-项目) | 按需加载对话、查看提交统计、管理项目记忆与规则 |
| [05 网络 Skill](#05-网络-skill) | 从 GitHub 技能库中选用当前任务需要的技能 |
| [06 对话树](#06-对话树) | 把分散的讨论整理成一棵树 |
| [07 任务面板](#07-任务面板) | 把需求整理成可以逐项验收的任务 |
| [08 定时任务](#08-定时任务) | 让原对话在指定时间继续工作 |
| [09 Bot](#09-bot) | 为当前对话设定长期职责和专属记忆 |
| [10 工作流](#10-工作流) | 让同一工作树里的任务按顺序执行 |

[杂项](#杂项) ·
对话模式 · 主动提问 · 分支前缀 ·
分支与书签搜索 · 上下文用量 · 压缩阈值

## 01 时间轴与书签

**从长对话中找回原来的提问和回答。**

- **操作改进**：时间轴展示最近 64 轮。悬停预览提问，点击跳转。切换对话再回来时，自动恢复上次的阅读位置。
- **新增功能**：每轮可手动添加一枚书签。正在阅读的这一轮可以定位到正文行，其他轮定位到提问。右键可删除书签。

> **示例**：第 2 轮讨论 JPEG 回退，第 5 轮列出上线基线。给两处分别加书签，以后不用再翻完整段历史。

![同一分组中两条提问的书签](docs/assets/rednight/bookmarks-zh.png)

<details>
<summary>更多操作：预览提问并跳回回答</summary>

![预览提问并跳回回答](docs/assets/rednight/timeline-zh.gif)

</details>

<details>
<summary>引用原话继续追问</summary>

从书签跳回回答，选中一句话，按空格或右键选择「添加引用」。引用会插入草稿的光标位置。
输入框里只显示短标签，发送时会带上选中的完整原文。

> **示例**：引用「如果浏览器不支持 WebP，就返回 JPEG。」再问「缓存键该怎么设计？」

![选中 JPEG 回退说明，右键添加引用，草稿中保留后续问题](docs/assets/rednight/excerpt-zh.png)

</details>

<details>
<summary>性能实测：3,520 个事件的会话，首次打开从 39.47 秒降到 174 毫秒</summary>

在 Intel Mac 的 Chrome 中，交替点击短会话和包含 1,600 次工具调用的合成长会话。
从点击侧栏到历史绘制后的第二帧计时，重复切换取三次测量的中位数。

| 指标 | 优化前 | 第一阶段优化后 |
| --- | ---: | ---: |
| 首次打开 | 39.47 秒 | 174 毫秒 |
| 重复切换中位数 | 40.18 秒 | 62.5 毫秒 |
| 首屏响应体积 | 11.83 MB | 13.16 KB |

另一轮增量索引测试使用两个各含 5 万事件的合成会话，连续切换 500 次，中位数为 **46.7 毫秒**。
这是不同开发阶段的本地测试，不是当前版本在所有设备上的性能承诺。

</details>

## 02 工作树与版本控制

**在独立工作目录中开发，确认方向后再合并。**

- **操作改进**：切换会话使用的工作目录时保留已有对话。工作台按仓库类型展示改动、历史、分支、远程和工作树。
- **新增功能**：创建 Git Worktree 或 Mercurial Share，让不同任务使用独立目录。选择主线后，既能同步主线，也能把验证过的改动合回去。

> **示例**：在两个工作目录里分别调整缓存和图片格式。先把 `main` 同步到工作分支，验证后再决定是否合回。

![切换对话使用的工作树](docs/assets/rednight/worktrees-zh.png)

<details>
<summary>更多操作：双向合并与主线选择 · Git 分支操作 · Mercurial 命名分支和书签</summary>

![双向合并与主线选择](docs/assets/rednight/merge-zh.png)

使用 `git worktree list` 查看 Git 工作树，或用 `hg root` 确认当前 Mercurial 工作目录。

![Git 分支操作](docs/assets/rednight/git-zh.png)

![Mercurial 命名分支和书签](docs/assets/rednight/hg-zh.png)

</details>

## 03 图片预览与标注

**指出具体的图片区域，或定位动画中的某一帧。**

- **操作改进**：支持的本地静态 SVG（不超过 2 MB）可以直接显示在回复中。打开查看器后，可以缩放、平移、切换背景或查看源码。
- **新增功能**：按住鼠标中键拖动，或按住 Alt（Mac 上为 ⌥ Option）并用左键拖动框选。按空格或右键添加引用。在支持的浏览器中暂停 GIF、动态 WebP 或 APNG，引用还会附上时间和帧号。

> **示例**：框出架构图中的「边缘缓存」，再问「这里应该如何区分不同尺寸的图片？」引用记录图片路径和原图像素坐标，不会改动原图。

![框选边缘缓存并添加引用](docs/assets/rednight/annotate-zh.png)

![引用标签插入输入框](docs/assets/rednight/quote-zh.png)

<details>
<summary>更多操作：动图帧定位与 SVG 预览对比</summary>

![动图暂停在 1.250 秒的第 2 帧](docs/assets/rednight/region-zh.png)

![SVG 查看器与源码](docs/assets/rednight/viewer-zh.png)

![上游基线 31462c9 仅显示路径](docs/assets/rednight/before-zh.png)

![同一张 SVG 直接嵌入回复](docs/assets/rednight/after-zh.png)

</details>

## 04 项目

**在对话树中点击项目名即可打开右侧项目面板，无需先进入对话。**

[按需加载](#按需加载) ·
[提交统计](#提交统计) ·
[项目记忆与规则](#项目记忆与规则)

### 按需加载

- **操作改进**：在侧栏的项目菜单里选择「卸载项目」，只保留项目行。点项目名仍可查看项目页，不会删除或归档对话，也不会暂停定时任务。
- **新增功能**：点击「未加载」即可重新加载对话。从全局搜索打开该项目的结果，也会自动加载项目。

> **示例**：写发布说明时，先卸载 `edge-atlas`，只看 `release-notes` 的对话。回来打开「缓存策略」，未发送的草稿还在。

| 卸载前 | 卸载后 |
| --- | --- |
| ![展开的项目](docs/assets/rednight/loaded-zh.png) | ![保留项目行](docs/assets/rednight/unloaded-zh.png) |

### 提交统计

> 提交统计目前仅在[开发分支](https://github.com/REDNIGHT/FreeHand/tree/sync/upstream-stability)可用，默认分支 `local-dev` 尚未包含。

打开右侧「提交统计」，查看本地 Git 或 Mercurial 仓库今日、本周和本月的提交数。无需加载项目对话。

- **按天或按周查看**：每页显示 30 天或 12 周的趋势、区间总数、平均值和峰值。悬停查看日期和提交数，用箭头翻看历史。
- **排除合并提交**：勾选后，顶部汇总和趋势图一起更新。示例中，30 天内的提交数从 187 次变为 130 次。

![30 天提交趋势及今日、本周和本月汇总](docs/assets/rednight/commits-day-zh.png)

<details>
<summary>查看排除合并提交后的日趋势和周趋势</summary>

![排除合并后，30 天内有 130 次提交](docs/assets/rednight/commits-filtered-zh.png)

![排除合并后的 12 周提交趋势](docs/assets/rednight/commits-week-zh.png)

</details>

### 项目记忆与规则

- **操作改进**：在项目页展开「AI 项目规则」，直接预览和编辑 `AGENTS.md`。查看其他规则文件不会改变对话加载规则的方式。
- **新增功能**：把需要反复交代的约定写进项目记忆。启用后，同一项目的对话从下一轮开始共享，不用反复粘贴同一份说明。

> **示例**：把「缩略图保持原图比例」写进项目记忆，把发布前需要运行的测试写进项目规则文件。

![同项目对话共享记忆](docs/assets/rednight/memory-zh.png)

<details>
<summary>更多操作：在项目页预览规则文件</summary>

![在项目页预览规则文件](docs/assets/rednight/rules-zh.png)

</details>

## 05 网络 Skill

**从 GitHub 技能库中选用当前任务需要的技能。**

- **操作改进**：在设置里查看每个技能库的来源和技能数量。可以整库启用、停用或更新，暂时不用时不必删除。
- **新增功能**：添加并启用可信的公开 GitHub 技能库后，在输入框里键入 `//`，按名称筛选技能。候选项会显示来源和用途。

> **示例**：准备发布图片服务时，输入 `//`，从示例库 Edge Atlas 中选择 `//image-audit`，检查不同尺寸下的图片显示和格式回退。

![激活与更新技能库](docs/assets/rednight/library-zh.png)

![输入双斜线选择网络技能](docs/assets/rednight/skills-zh.png)

## 06 对话树

**把分散的讨论整理成一棵树。**

- **操作改进**：拖动对话调整父子关系和顺序。折叠一组对话后，仍能看到其中的任务状态。
- **新增功能**：用空节点把同类对话放在一起。需要引用另一条讨论时，直接把它拖到输入框。

> **示例**：在「图片分发」下分别讨论请求路径、缓存策略和图片格式。讨论请求路径时，拖入「缓存策略」作为参考。

![父子对话分组](docs/assets/rednight/tree-zh.png)

<details>
<summary>更多操作：输入框里的跨对话引用</summary>

![输入框里的跨对话引用](docs/assets/rednight/reference-zh.png)

</details>

## 07 任务面板

**把需求整理成可以逐项验收的任务。**

- **操作改进**：可按优先级、最近更新或价值与难度排序。卡片显示单项进度和下一步操作，面板汇总整份清单的完成率。
- **新增功能**：选择多个资料目录，让 AI 整理新增任务。任务保存在当前工作树的 `.tasks/`。
- **继续任务**：默认版 `local-dev` 会先弹窗确认。开发版的「执行」只把任务信息追加到当前草稿，不会自动发送或创建子对话。

> **示例**：5 项任务已完成 2 项。回源策略待验收，缩略图适配完成 65%，旧浏览器的回退方案还缺版本要求。

![任务完成率、单项进度和待验收操作](docs/assets/rednight/tasks-zh.png)

<details>
<summary>默认版：在当前对话还是子对话中继续任务？</summary>

在普通对话中，点击「小尺寸缩略图适配」旁的「继续」，核对工作树和进度。
想把这项工作单独讨论，就勾选「创建子对话执行此任务」，再点「确认执行」。不勾选则在当前对话中继续。

![缩略图适配进度为 65%，已勾选在子对话中执行，等待确认](docs/assets/rednight/task-confirm-zh.png)

</details>

## 08 定时任务

**让原对话在指定时间继续工作。**

- **操作改进**：选择延迟时长或具体时刻，沿用原对话的历史、模型和工作目录。对话忙碌时默认跳过当次触发。
- **新增功能**：单独授权后，AI 可以在本轮结束时安排下次唤醒、暂停或结束计划。每条对话可配置一个计划。

> **示例**：让原对话 30 分钟后检查负载测试报告。若仍在等待数据，可以授权它自行安排下一次检查。

![唤醒消息、触发条件与执行权限](docs/assets/rednight/schedule-zh.png)

> **定时任务使用普通对话权限，直接在原工作目录执行。** 仅在本地服务运行期间调度。
> 只有点击「保存并启用」后才允许无人值守执行。定时模型调用可能产生费用，不另设每日上限。
> 切换工作树会暂停计划。[触发条件、权限和限制](https://github.com/REDNIGHT/FreeHand/blob/local-dev/docs/scheduler.zh-CN.md)

## 09 Bot

**为当前对话设定长期职责和专属记忆。**

- **操作改进**：已有对话可以直接开启 Bot，不用重新交代背景。职责、记忆和例行任务在同一面板，关闭后仍保留设置。
- **新增功能**：把审查重点和判断标准写进 Bot 记忆，只对当前对话生效。让 AI 整理记忆时，可以先预览、编辑，确认采用后再替换。

> **示例**：把「发布评审」设为 Bot。每次评审先核对缓存过期和 JPEG 回退的测试结果，再给出上线建议。

![Bot 的职责、记忆和下次唤醒时间](docs/assets/rednight/bot-zh.png)

## 10 工作流

在默认版侧栏中，这个面板叫「瀑布流」；开发版改名为「工作流」。

**让同一工作树里的任务按顺序执行。**

- **操作改进**：每列对应一条流。沿着「准备 → 排队 → 执行中 → 结束」查看进度，可以单独暂停或继续某一列。
- **新增功能**：把流绑定到工作树，开始后按队列依次执行。工作树或分支不匹配时停在原任务。流记忆只在这条流内共享。

> **示例**：看第三列 `checks`：基线记录已经结束，回滚演练正在执行，性能对比和冒烟测试还在排队。

![工作流：三个工作树分别排队执行](docs/assets/rednight/board-zh.png)

<details>
<summary>更多操作：只在当前流中共享的记忆</summary>

![只在当前流中共享的记忆](docs/assets/rednight/flow-notes-zh.png)

</details>

## 杂项

展开各项查看对应的操作界面。

<details>
<summary>对话模式</summary>

为当前对话选择正常、只读或禁止发送。只读用于减少误写，不是沙箱。

![对话模式](docs/assets/rednight/modes-zh.png)

</details>

<details>
<summary>主动提问</summary>

遇到需要你决定的事项，可选择候选答案或自行补充，多个问题分步回答。

![主动提问](docs/assets/rednight/ask-zh.png)

</details>

<details>
<summary>分支前缀</summary>

从最近使用或常用前缀中选择 feature，和 image-cache 组合成 feature/image-cache。

![分支前缀](docs/assets/rednight/prefix-zh.png)

</details>

<details>
<summary>分支与书签搜索</summary>

Git 搜索分支；Mercurial 同时搜索命名分支和版本书签。

开发版可在这里为当前工作目录单独开启「AI 自动提交」。自动合并需要另行授权。

![左侧搜索 Git 分支，右侧搜索 Mercurial 分支和书签](docs/assets/rednight/picker-zh.png)

</details>

<details>
<summary>上下文用量</summary>

右栏对照已用 Token、窗口和触发阈值。这里已用 48,000 / 128,000，即 37.5%，压缩阈值是 80%。

![上下文用量](docs/assets/rednight/budget-zh.png)

</details>

<details>
<summary>压缩阈值</summary>

只为当前对话调整自动压缩。示例改为 75%，按 96,000 Token 保存，切换窗口大小后百分比可能改变。

![压缩阈值](docs/assets/rednight/slider-zh.png)

</details>

## 运行定制版

准备好 Git 和 [uv](https://docs.astral.sh/uv/)。在 macOS、Linux 或 WSL2 中执行：

```bash
git clone https://github.com/REDNIGHT/FreeHand.git
cd FreeHand
uv sync --frozen
export FREEHAND_HOME="$HOME/.freehand-rednight"
uv run --frozen freehand web
```

如果想使用终端版，改用 `uv run --frozen freehand`。首次使用需单独配置模型。打开新终端后请重新设置上述 `FREEHAND_HOME`。
该变量只隔离设置和会话，**不会隔离项目文件，也不会把普通对话的命令放进沙箱**。请只打开可信项目。

[桌面版](desktop/README.md)支持 macOS、Linux x64 和 Windows x64（预览）。从源码运行还需 Node 22.12 或更高版本，
并确保终端能找到 `freehand`。

**[原生 Windows](docs/windows.md)（0.2.1 预览）：** 需要 Freehand 0.2.0 或更高版本。
先安装 Git for Windows 和 uv。要使用 REDNIGHT 定制版，
请在本仓库根目录用 PowerShell 运行 `.\install.ps1`，再用 `freehand doctor` 检查 Git Bash。
`uv tool install --python 3.12 freehand-ai` 安装的是微软原版，**不含本仓库的定制功能**。

网页和桌面端可在「设置 → 外观」中选择 [16 种界面语言](docs/workbench.md#interface-languages)。
「设置 → 通用」中的进度更新、主动提问和下一问建议作用于所有交互对话，从下一轮起生效，不会改动单个对话的压缩设置。

Windows 桌面版在系统托盘可用时，关闭窗口会隐藏到托盘。按 **Ctrl+Q** 完全退出时，会先检查任务和内置终端，
确认空闲并保存草稿后再关闭应用和本地服务。[Windows 使用说明](docs/windows.md)

<details>
<summary>稳定性与资源管理</summary>

- **工具调用与恢复。** 默认分支 `local-dev` 在编辑或回退 OpenAI Responses 对话时检查工具调用和结果是否配对，
  拒绝拆散配对的编辑，并备份异常记录，减少因孤立结果引起的重复 HTTP 400 错误。
  开发版采用微软官方实现，由模型接口校验编辑，不再在本地提前拦截。
- **历史索引。** 增量位置索引可从磁盘复用，请求结束后释放内存。工具输出在展开时分段读取，不需要缩短模型上下文。
- **回退与空间管理。** 可以只回退对话，也可以先预览受影响的文件。快照排除超过 10 MiB 的文件和下载临时文件。
  `freehand gc --snapshots` 只预览可清理项，确认后加 `--yes` 才执行，不会按天数淘汰仍在用的检查点。[撤销与清理](docs/usage.md#undo)
- **草稿恢复。** 保留最近编辑的 40 份文字草稿。首条消息的附件在服务确认接收前可恢复；Shell 命令启动失败时，
  只回到原对话，不覆盖后来输入的新草稿。

</details>

| 分支 | 用途 |
| --- | --- |
| [`local-dev`](https://github.com/REDNIGHT/FreeHand/tree/local-dev) | 默认分支 · 日常使用的完整定制版 |
| `main` | 微软上游代码快照，不含定制功能 |
| `pr/729-svg-preview` | 独立的 [SVG 预览投稿 #758](https://github.com/microsoft/FreeHand/pull/758) |

## 关于上游

感谢 Microsoft Freehand 项目及其贡献者。以上实拍使用虚构的 `edge-atlas` 项目与模拟会话。

[上游中文说明](https://github.com/microsoft/FreeHand/blob/main/README.zh-CN.md) ·
[官方文档](https://microsoft.github.io/FreeHand/) · [全部分支](https://github.com/REDNIGHT/FreeHand/branches/all) ·
[MIT 许可证](LICENSE)

<details>
<summary>运行基准测试</summary>

**进行基准评测时，请使用 Freehand 的无交互运行时（Headless Runtime）。** 它与交互式产品共用相同的 Agent Loop 和基础系统提示词，
但不要求模型生成面向用户的命令描述。交互式进度汇报和下一句建议默认关闭。

- **基于 Harbor 的基准测试：** 使用内置的 [Harbor 适配器](docs/benchmarks.md#using-harbor)。
- **其他评测框架：** 在任务环境中直接运行 [Freehand Runtime](src/freehand/runtime/)。使用默认的 Responses API 时，
  仅需 Python 3.9+ 和标准库。
- **简单自动化：** 使用 `freehand -p` 进行非交互式执行，同时保留本地配置。

安装和配置方法见[基准测试文档](docs/benchmarks.md)。

</details>
