---
name: sync-upstream
description: 将 Microsoft FreeHand 官方 main 分批同步到当前开发分支，保护本地定制并验证能否合回 local-dev。可只检查。不会推送或修改主线。
disable-model-invocation: true
---

# 同步 Microsoft FreeHand 到本地开发分支

只在用户明确要求时使用。先读当前仓库的 `AGENTS.md`、`docs/local-features.md`、`docs/extensions.zh-CN.md`
及[冲突取舍与验证](references/verification.md)。讨论、查看或修改技能本身不算执行同步。

| 手动调用 | 范围 |
| --- | --- |
| `/sync-upstream` | 查询官方最新 `main` → 评估 → 分批适配和测试 → 本地合并提交 → 检查能否合回 |
| `/sync-upstream 只检查` | 只做官方差异分析、冲突预演，给出建议；需要复现时仅用临时副本 |
| `/sync-upstream 检查合回` | 离线检查当前分支能否合回本地 `local-dev`，核对双方功能及回归 |

显式范围优先。不认识的参数先询问，不回退到完整同步。两个检查模式都不编辑仓库，不写索引、引用或提交。
**全部模式均不切分支、不建分支或工作树、不移动 `local-dev`、不推送、不发 PR、不打标签、不打包或安装。**
不串联 `/github-publish`。不要把本地 `local-dev`、个人仓库 `fork/local-dev` 或本地 `main` 当成微软上游。

## 1. 固定起点和官方目标

- 用 `pwd -P`、`git worktree list --porcelain`、`git symbolic-ref -q HEAD` 核实用户指定的工作树和开发分支。
  以实际检出为准，不从目录名猜测。分支不符、分离 HEAD、`main`、`local-dev`、`pr/*` 均不得开始集成。
- 记录仓库根目录、完整分支引用、本地 HEAD 和本地 `local-dev` 完整 SHA。分别检查两端状态、占用和进行中的 Git 操作。
  有未提交内容（含未跟踪文件）、其他任务占用、未结束的合并或变基时，不清理、不暂存、不覆盖，先报告并询问。
- 以下在仓库根目录执行。只检查合回时跳到第 4 步，不联网。其余模式运行：

```bash
python3 -I -B .agents/skills/sync-upstream/scripts/preview.py upstream
```

该工具在临时对象库中查询 `https://github.com/microsoft/FreeHand.git` 并试合并。记录完整目标 SHA 为 `up`，
用真实共同祖先确定增量，不依赖缓存的 `origin/main`、旧版号或上次报告。临时树会被回收，不能直接拿它提交。
用 `git ls-remote --tags https://github.com/microsoft/FreeHand.git` 核实发布标签与后续提交，不临时扩大范围。
无新增提交则不造空合并。如历史不连续、共同祖先异常、官方回退或与登记基线不符，先查明原因。

## 2. 逐项评估

- 按提交及关联 PR 检查改动和依赖，列出新增功能、修复、本地等价实现、需要适配和明确排除项。
  结合双方都改过的文件与真实调用路径，区分程序、文档和测试冲突；无文本冲突不代表行为兼容。
- 对重要问题在合并前本地版、上游版、候选版做同条件验证。只检查时将额外 Git 对象也限制在临时目录。
  逐笔预演可用 `git merge-tree --write-tree --name-only --merge-base="$parent" "$start" "$commit"`，
  其中 `start` 是本地起点，`parent` 是该笔 `commit` 的直接父提交，遇合并提交先确认父链。
  中文报告版本、增量、冲突、推荐批次、保留项及未验证部分。**只检查到此结束。**
- 用户已明确长期授权本项目的微软官方内核合并、必要冲突适配和验证。实际修改前说明原因、替代方案及影响范围，
  无需为已授权的官方内核同步逐次询问。该授权不涵盖自行定制内核、改变模型行为或移除现有会话保护。
  遇到不能确定的冲突、保护缺少等价替代或本次要求有歧义时，停止并列出需要用户决定的事项。

## 3. 在当前分支分批集成

仅完整模式使用。重新核实官方来源和已固定的 `up`，只取该提交，不改远端配置或跟踪分支：

```bash
official=https://github.com/microsoft/FreeHand.git
[[ $(git ls-remote --get-url "$official") == "$official" ]] || exit 1
git -c credential.helper= -c http.followRedirects=false fetch --no-tags --no-write-fetch-head \
  --no-auto-maintenance --no-recurse-submodules "$official" "${up:?}"
```

- 沿上游主线按依赖选连续批次，逐批固定起点 `before` 和官方终点 `batch`。确认 `batch` 是 `up` 的祖先，
  且没有跨过未评估的改动。会话持久化、恢复协议等单独成批。不固定批次数或版本号。
  按依赖先处理基础修正，再适配运行时、连接、工作树、网页与终端；最后核对桌面依赖、版本和说明。
- 按[候选与合并步骤](references/merge.md)先在临时副本解决、测试，再在原分支生成真实双亲合并提交。
  每批核实父提交、最终文件树和干净状态。不可整包选择 ours/theirs，不用 squash、重写历史或复制上游目录代替同步。
- 最终执行 `git merge-base --is-ancestor "$up" HEAD` 和 `git rev-list --count HEAD.."$up"`，后者应为 0。
  核对受保护行为，在最终快照上做组合回归。按项目规则更新功能登记和升级记录，只提交本轮相关文档。

## 4. 检查能否合回，不执行合回

```bash
python3 -I -B .agents/skills/sync-upstream/scripts/preview.py return
```

- 重新读取实际 `local-dev`，不要沿用同步开始时的值。预演方向是 **`local-dev` 接收当前分支**。
  快进时核对预演树与开发分支的树相同。发生分叉时列出主线独有提交，分别核对冲突与可自动合并的重叠文件。
- 若主线有并行更新，不擅自合入。用户另行授权把主线带入当前分支时，核实两端后只在当前分支解决，
  再用合并后的快照复测并重新预演。不要在 `local-dev` 上解决冲突或替用户完成合回。
- 中文报告：起止 SHA 和批次、官方覆盖、保留或排除的功能、前后对照、成功/失败/跳过、实拍链接、已知问题和未测平台。
  最后明确给出“可快进合回 / 需先处理分叉 / 暂不建议合回”，说明原因。若主线变动，结论只对核实过的提交有效。
