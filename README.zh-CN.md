[English](README.md) · **简体中文** · [日本語](README.ja.md) ·
[한국어](README.ko.md) · [Français](README.fr.md) · [Español](README.es.md)

[运行定制版](#运行定制版) ·
[查看源码](https://github.com/REDNIGHT/FreeHand/tree/local-dev) · [微软原项目](https://github.com/microsoft/FreeHand)

# Freehand · REDNIGHT 定制版

把相关对话整理成树，先讨论方案，再把任务交给独立工作树里的子对话。处理多个任务时，可以直接看出谁在用哪个目录。
这是基于 Microsoft Freehand 的社区定制版，不是微软官方发行版。

> **`local-dev` 是默认分支。** 直接克隆本仓库即可获取 REDNIGHT 定制版。

![图片分发示例：左边是对话树，正文旁是时间轴，回复中直接显示 SVG 请求路径图](docs/assets/rednight/conversations-zh.png)

## 新增功能一览

| 模块 | 可以做什么 |
| --- | --- |
| [01 对话管理](#01-对话管理) | 建立父子对话、拖动排序、引用另一条对话 |
| [02 长对话与时间轴](#02-长对话与时间轴) | 查看最近 64 轮、跳转到提问、预览旧记录清理方案 |
| [03 工作树管理](#03-工作树管理) | 切换工作目录，把任务交给独立子对话 |
| [04 Git 与 Mercurial](#04-git-与-mercurial) | 搜索并切换分支或 Hg 书签，查看改动和提交历史 |
| [05 定时任务](#05-定时任务) | 延迟唤醒、指定时间、检测文件事件、授权 AI 安排下一次唤醒 |
| [06 SVG 预览](#06-svg-预览) | 在回复中查看矢量图，放大、切换背景、查看源码和下载原图 |

## 01 对话管理

**在侧栏整理任务，把需要的参考对话拖进输入框。**

<table>
<tr>
<td width="30%" valign="top"><img src="docs/assets/rednight/tree-zh.png" alt="展开图片分发与上线检查两组父子对话"></td>
<td valign="top">

在「对话列表」和「对话树」之间切换。比如把「请求路径」「缓存策略」和「图片格式选择」设为「图片分发」的子对话，
再把「过期响应」放进「缓存策略」下面。

拖动项目可调整顺序，拖动对话可改变层级。展开和折叠状态会保留。把「缓存策略」拖到「请求路径」的输入框，
就能在下一条消息里引用它，无需手动复制整段历史。

![输入框中的缓存策略对话引用](docs/assets/rednight/reference-zh.png)

</td>
</tr>
</table>

在「设置 → 外观」中调整正文与输入框的共同宽度。输入框会随内容增高，模型和推理强度在下方选择。

**先讨论，再动手。** 输入 [`/plan`](docs/usage.md#plan-a-task) 和目标，例如「为图片缓存增加过期测试」。
再次输入 `/plan` 只汇总方案，不会启动开发。

## 02 长对话与时间轴

**正文、时间轴和会话内查找共用最近 64 轮。** 首屏优先加载最近 3 轮。最近 16 轮各有一个圆点，
更早的可见轮次每 16 轮一组。超过 64 轮时，左侧时钟显示总轮数和可见范围，不会删除更早的记录。

悬停预览提问，点击圆点或分组中的条目跳转。上下滚动自动加载相邻内容。阅读旧回复时，
新消息和图片加载不会把你拉回底部；点击「返回最新」可继续跟随生成中的回复。

![在 34 轮会话中预览第 18 轮，跳到对应回答，再回到最新图示](docs/assets/rednight/timeline-zh.gif)

**清理旧记录是单独的操作。** [`/trim`](docs/usage.md#trim-older-display-history) 可检查可见范围以外的记录。
例如 `/trim 7d` 至少保留最近 7 天。分析可能将统计及问答摘录单独发给模型并产生费用。
预览后回复 `取消裁剪` 放弃，或回复 `确认裁剪` 永久移除选中的早期完整轮次及方案列出的无引用副本。
此操作不可撤销，不改模型上下文或项目原件。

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

## 03 工作树管理

**换工作目录，不必重开对话。** 例如，一个会话在 `cache-policy` 调整缓存策略，另一个在 `image-formats` 测试格式转换，
两者各自修改自己的文件。

- 创建 Git Worktree 或 Mercurial Share，再决定是否把当前会话切过去。创建目录不会自动切换对话。
- 在工作树列表中直接切换到同一仓库的其他工作副本，保留已有对话历史。
- 使用 `git worktree list` 查看 Git 工作树，或用 `hg root` 确认当前 Mercurial 工作目录。

<img src="docs/assets/rednight/worktrees-zh.png" width="480" alt="主工作目录与两个可切换的 Git 工作树">

**核对对话分支。** 输入框下方显示本对话指定的分支。实际分支不一致时，底栏保留原分支名并显示黄色三角警告，
重新打开对话也不会自动改用其他分支。点「切回」检出对话指定的分支，或点「采用」让本对话使用实际分支，不改文件。草稿会保留。

**希望在另一条对话中实施方案？** 在受信任的主工作目录中使用 [`/worktree`](docs/usage.md#hand-off-a-task)。
内置命令把任务说明交给独立 Git 工作树或 Hg Share 中的子对话，不复制原对话历史，不自动合并或推送。

## 04 Git 与 Mercurial

**快速切换。** 在输入框下方点击分支名即可搜索。Git 按分支名查找；Hg 可同时搜索命名分支和书签，图标不同。
下图左侧是 Git 的 `main` 分支，右侧是 Hg 的 `default` 分支和当前活动书签 `image-formats`。

![左：Git 分支选择器。右：Hg 分支与书签共用搜索框。](docs/assets/rednight/picker-zh.png)

### 右侧工作台

**两种版本控制系统共用五类入口：改动、历史、分支、远程、工作树。** 需要在本机安装对应的 `git` 或 `hg`。

| Git · 分支与合并 | Mercurial · 书签与命名分支 |
| --- | --- |
| ![Git 分支的切换、删除和合并](docs/assets/rednight/git-zh.png) | ![Hg 书签和命名分支](docs/assets/rednight/hg-zh.png) |

工作台按仓库类型显示可用操作。Git 项目可查看差异、历史和分支；Hg 项目还可创建或切换书签、管理命名分支、
识别已有的 Share。切换分支与切换对话所在的工作目录是两个不同操作。

工作树列表置顶当前目录，其余按最近活动排序。点击使用该目录的对话标签即可跳转。
分支和书签旁的时间是对应提交的时间，不是上次切换时间。

## 05 定时任务

**让当前对话稍后继续，无需重新交代任务背景。** 例如，30 分钟后检查负载测试报告，或明天上午 9 点汇总改动。

在受信任的项目中打开「定时任务」，填写唤醒消息。每条对话可配置一个计划：

- **延迟或指定时间**：沿用原会话的历史、模型和工作目录。默认遇到忙碌的对话或工作目录会跳过本次触发。
- **文件事件检测（macOS）**：用受限的 Python 检测脚本查询文件是否存在、大小或修改时间，不读取文件内容。
- **AI 自主续行**：单独授权后，AI 可以安排下次唤醒、暂停或结束，不能提高自己的权限或预算。

<img src="docs/assets/rednight/schedule-zh.png" width="500" alt="定时任务的唤醒消息、触发条件和执行权限">

> **保存前请检查权限。** 新计划默认勾选「允许修改工作目录中的文件」，取消勾选即为只读。
> 只有点击「保存并启用」后才允许无人值守执行。定时模型调用可能产生费用，每个会话每天最多 30 次（UTC）。
> 切换工作树会暂停计划。[触发条件、权限和限制](https://github.com/REDNIGHT/FreeHand/blob/local-dev/docs/scheduler.zh-CN.md)

## 06 SVG 预览

**流程图、电路图或架构图可以直接显示在对话里，不必先导出 PNG。** 下面是相同的 Markdown 回复和本地 SVG 文件。

| 上游基线 `31462c9` · 文件路径 | 定制版 · 内嵌矢量图 |
| --- | --- |
| ![原版只显示文件路径](docs/assets/rednight/before-zh.png) | ![定制版显示图片请求路径图](docs/assets/rednight/after-zh.png) |

点击图片或本地文件链接，可以缩放、拖动、适应窗口，或切换自动、白色、深色和棋盘格背景。
还可以查看和复制源码、复制为 PNG，或下载未改动的 SVG 原件。

<details>
<summary>查看 SVG 大图查看器</summary>

![矢量图查看器、背景选择和源码切换](docs/assets/rednight/viewer-zh.png)

</details>

仅预览 2 MB 以内的受支持静态 SVG，不会把 SVG 作为新图片格式直接发给模型。
[上游 PR #758](https://github.com/microsoft/FreeHand/pull/758) 已提交审核，范围仅限静态 SVG 预览及相关操作。

## 稳定性与资源管理

- **工具调用配对保护。** 编辑上下文或回退时，双向检查 OpenAI Responses 的工具调用和结果。
  拒绝会拆散配对的编辑，并备份异常记录，减少因孤立工具结果引起的持续 HTTP 400，不靠重跑工具修复历史。
- **历史索引。** 增量位置索引可从磁盘复用，请求结束后释放内存。工具输出在展开时分段读取，不需要缩短模型上下文。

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

**[原生 Windows](docs/windows.md)（0.2.0 预览）：** 先安装 Git for Windows 和 uv。要使用 REDNIGHT 定制版，
请在本仓库根目录用 PowerShell 运行 `.\install.ps1`，再用 `freehand doctor` 检查 Git Bash。
`uv tool install --python 3.12 freehand-ai` 安装的是微软原版，**不含本仓库的定制功能**。

| 分支 | 用途 |
| --- | --- |
| [`local-dev`](https://github.com/REDNIGHT/FreeHand/tree/local-dev) | 默认分支 · 日常使用的完整定制版 |
| `main` | 跟踪微软官方源码，不含定制功能 |
| `feature/*`、`fix/*`、`refactor/*` | 功能开发、修复及重构 |
| `pr/*` | 准备向上游贡献的独立补丁 |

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
