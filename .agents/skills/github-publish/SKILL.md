---
name: github-publish
description: 管理 REDNIGHT/FreeHand 的 GitHub 推送和六语首页更新。可只检查、预览、推开发分支、只发首页或同时发布。默认只检查。
disable-model-invocation: true
---

# FreeHand 项目发布

仅按本次明确要求操作。先读仓库根目录的 `AGENTS.md`，全程留在指定工作树的 `sync/upstream-stability`。
这是 Git 分支名，`sync-upstream-stability` 是目录名。分支不符立即停止，不自行切换、建分支或建工作树。

涉及首页预览、编辑或发布时，先读 [首页维护与验收](references/homepage.md)。

## 选择范围

| 调用示例 | 执行范围 |
| --- | --- |
| `/github-publish` | 只读检查本地和远端状态、待推提交与首页差异，不修改文件或引用 |
| `/github-publish 预览首页，补充任务面板` | 仅在临时目录做预览，给截图和遗漏清单，不改仓库 |
| `/github-publish 更新首页，不推送` | 按首页指南更新、验证并在开发分支单独提交，不写远端 |
| `/github-publish 推送开发分支` | 仅推已审查的提交到同名分支，不改默认分支 |
| `/github-publish 只发布首页` | 只让 GitHub `local-dev` 接收指定的首页改动，无产品代码 |
| `/github-publish 更新首页并同时推送两条分支` | 开发分支推完整历史，默认分支只收首页，原子发布 |

区分“更新内容”和“发布已有提交”。只有要求更新时才编辑；已有首页提交可直接指定 SHA。
范围或要发布的提交不清楚时先列差异询问。不要把“推送”推断为合并到默认分支、发布版本或打标签。
不移动本地 `local-dev`，由用户自行合回。不得推送微软上游、`main`、PR 分支、其他仓库或标签。

## 检查与准备

从仓库根目录运行。先在本地核实 `fork` 所有读取和推送 URL 都唯一指向 `github.com/REDNIGHT/FreeHand`；
异常、多目标、镜像推送或 URL 带凭据时停止，不打印敏感值。不要自动改远端配置。核实后再联网：

```bash
git status -sb --untracked-files=all
git log -1 --oneline HEAD
git ls-remote --symref fork HEAD 'refs/heads/*'
```

- 记录默认 HEAD 和全部分支原始 SHA。默认分支应为 `local-dev`。只检查时不 fetch，缺对象说明未核实。
  用 `git rev-list --left-right --count <远端SHA>...HEAD` 核对分叉，区分本地分支和远端跟踪引用。
- 发布前用 `git fetch --no-tags fork <分支名>` 更新所需的跟踪引用，与线上 SHA 对照。
  检查分支、HEAD、索引、工作区、进行中的合并或变基；不清理或夹带并行改动。
  确认待推的每个提交、差异、提交身份及授权范围，不自动合并或强推。
- 如需认证，优先用系统中已登录的 `gh`，确认 `gh api user --jq .login` 为 `REDNIGHT` 及目标仓库可写。
  必要时经用户同意使用官方 `gh auth login --hostname github.com --git-protocol https --web`，
  由用户在 Ego Lite 完成确认。使用浏览器前读 ego-browser 技能并执行 `ego-browser skill`。
  保留系统钥匙串登录，不撤销、不导出凭据，不记录设备码、令牌或个人配置。不依赖上次的临时目录。

## 准备两个独立目标

**开发分支**：`dev=$(git rev-parse HEAD)`。只在要求推开发分支时纳入它。若同名远端分支已存在，
必须确认原 SHA 是 `dev` 的祖先，检查 `git log --oneline <原SHA>..HEAD` 和 `git diff --stat <原SHA> HEAD`。
首次建远端同名分支需明确授权。不得使用本地 `local-dev` 代替开发分支。

**默认首页**：只使用经审查的单父首页提交 `page`，
不能直接将 `dev` 推到 `local-dev`。将 `base` 设为刚核实的 GitHub `local-dev` 完整 SHA，
`page` 和 `base` 都要固定，不在后面用可能移动的分支名替代。下列命令在 Bash 中分步执行，失败即停。

```bash
set -euo pipefail
tree=$(bash .agents/skills/github-publish/scripts/homepage-tree.sh "$page" "$base")
git diff --stat "$base" "$tree"
git diff --check "$base" "$tree"
```

工具仅在临时索引中生成树，核实变动路径、文件模式和前后内容与首页提交一致；不会联网、提交或推送。
若 `tree` 等于 `git rev-parse "$base^{tree}"`，跳过首页目标，不做空提交。若基线冲突或混入其他改动，
停止并说明差异，不从开发分支整目录覆盖。按指南验证候选树；通过后才生成无本地分支的发布提交：

```bash
home=$(git commit-tree "$tree" -p "$base" -m "Update the six REDNIGHT landing pages from $page")
```

## 发布与回读

每个目标验证通过且确实有变化后，重新核对分支、工作区、已测 SHA 和远端原始指针。变化则停下重审。
只对确实要更新的目标设置 `scope`（`dev`、`home` 或 `both`）。使用已核实的完整提交 SHA，
不能用分支名、短 SHA 或空值。先预演并核对目标：

```bash
set -euo pipefail
refs=()
case "${scope:-}" in
  dev)  refs=("${dev:?}:refs/heads/sync/upstream-stability") ;;
  home) refs=("${home:?}:refs/heads/local-dev") ;;
  both) refs=("${dev:?}:refs/heads/sync/upstream-stability" "${home:?}:refs/heads/local-dev") ;;
  *) exit 1 ;;
esac
publish() {
  git -c http.version=HTTP/1.1 -c http.postBuffer=16777216 -c push.followTags=false \
    push --atomic --porcelain --no-follow-tags --recurse-submodules=no "$@" fork "${refs[@]}"
}
publish --dry-run
```

预演只包含获准的快进或首次创建同名开发分支，且复查远端和已测 SHA 没有变化后，才以相同参数执行
`publish`（不带 `--dry-run`）。任何目标失败都不要单独补推另一个目标。

HTTPS 仅有 `gh` 登录时，在上述 `git` 命令的 `push` 前追加单次配置
`-c credential.helper= -c 'credential.helper=!gh auth git-credential'`。不要改全局配置。

无论返回成功还是断连，都重新执行 `git ls-remote --symref fork HEAD 'refs/heads/*'`。
确认目标分支均已到达预期 SHA，默认 HEAD 仍指向 `local-dev`，其他分支未变。
若发布首页，父提交须为 `base`、树为 `tree`；若推开发分支，远端须与已测提交一致。
若 HTTP 400 或超时，已到达则不重推；只有所有目标均未变化、原因明确时才重试同一组 SHA。
状态不明、部分成功或出现并行提交时停止报告，不能降级为逐个覆盖。

发布首页后按指南验收六个实际页面。用中文报告各分支前后 SHA、链接、文件与测试范围、线上验收及未完成项。
只提交或只预览时明确未推送，不把本地检查当作线上结果。
