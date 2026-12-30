# 每批先试合、再验证、最后落地

以下是供人工核对的 Bash 分步操作，不是无人值守脚本。仅在完整同步且已完成预检时使用。
本流程只接受已核实的微软提交。若另行获准整合并行主线，单独锁定 `local-dev` 的 SHA，不能把它当作官方批次。

## 1. 锁定本批

在已核实的仓库根目录执行。`root`、`dev_ref` 是任务开始时的工作树绝对路径和完整分支引用，
`before` 是本批开始前的 HEAD，`up` 是本次已取回的微软目标，`batch` 是选定的本批终点。均用完整 SHA。

```bash
set -euo pipefail
check_head() {
  case ${dev_ref:?} in refs/heads/local-dev|refs/heads/main|refs/heads/pr/*) return 1 ;; esac
  [[ $(pwd -P) == "${root:?}" && $(git symbolic-ref -q HEAD) == "${dev_ref:?}" ]] || return 1
  [[ $(git rev-parse HEAD) == "${before:?}" ]] || return 1
}
check_head
git merge-base --is-ancestor "${batch:?}" "${up:?}"
git log --reverse --topo-order --oneline "$before..$batch"
git diff --stat "$before...$batch"
```

确认范围与上次已合入的官方祖先连续。若已包含此批，跳过。若分叉、目录或分支已变，暂停重审。

## 2. 隔离解冲突

```bash
stage=$(mktemp -d)
mkdir "$stage/edit" "$stage/test"
rc=0
git merge-tree --write-tree --name-only "$before" "$batch" >"$stage/result" || rc=$?
[[ $rc == 0 || $rc == 1 ]] || exit "$rc"
raw=$(head -n 1 "$stage/result")
cat "$stage/result"
git archive "$raw" | tar -xf - -C "$stage/edit"
```

`rc=1` 是冲突，不代表可以忽略。用共同祖先、两侧原文、自动合并结果四方核对，逐处处理文本和行为冲突。
仅在 `$stage/edit` 改动需要人工处理的文件，保留双方有效实现和测试。新功能配套测试也在此补全。
二进制、重命名、删除或权限冲突不能确定时先询问。不要运行带冲突标记的副本。

把手工处理过的相对路径逐项填入 Bash 数组 `fix`（包括所有冲突、增删两端及新增测试；无需手改则 `fix=()`）。
不得传目录、通配符或仓库外路径。不要把未跟踪的测试产物加入候选。

```bash
check_head
gitdir=$(git rev-parse --absolute-git-dir)
(
  export GIT_INDEX_FILE="$stage/index"
  git read-tree "$raw"
  if (( ${#fix[@]} )); then
    git --git-dir="$gitdir" --work-tree="$stage/edit" --literal-pathspecs add -A -- "${fix[@]}"
  fi
  git write-tree >"$stage/tree"
)
tested=$(cat "$stage/tree")
git diff --check "$before" "$tested"
git diff --stat "$before" "$tested"
git diff "$raw" "$tested"
git archive "$tested" | tar -xf - -C "$stage/test"
```

检查全部变更、冲突标记、权限、删除和预期保留项。按验证指南在 `$stage/test` 运行测试，不能误用当前工作树的源码。
若修订则用新临时目录重新导出并验证，不把已测树与后来修改的代码混用。

## 3. 写入当前分支

复核工作树、源 SHA、锁和占用；若有他人变更则停下询问。确认本批已通过必要验证后，在仓库根执行：

```bash
check_head
pending=$(git status --porcelain --untracked-files=all)
[[ -z $pending ]]
rc=0
git -c rerere.enabled=false -c merge.autoStash=false merge --no-ff --no-commit --no-edit \
  --no-overwrite-ignore "$batch" || rc=$?
[[ $rc == 0 || $rc == 1 ]] || exit "$rc"
check_head
[[ $(git rev-parse MERGE_HEAD) == "$batch" ]]
git diff --name-only --diff-filter=U
```

实际冲突须与预演一致。先核实没有并行改动，再只写入已审查的冲突和适配文件。异常时停下，保留现场说明原因，
不清空工作区、不覆盖他人修改、不在主线上解决冲突。

```bash
if (( ${#fix[@]} )); then
  git --literal-pathspecs restore --source="$tested" --staged --worktree -- "${fix[@]}"
fi
check_head
[[ $(git write-tree) == "$tested" && $(git rev-parse MERGE_HEAD) == "$batch" ]]
git diff --quiet
git diff --cached --check
untracked=$(git ls-files --others --exclude-standard)
[[ -z $untracked ]]
git commit -m "${subject:?}"
[[ $(git rev-parse HEAD^1) == "$before" && $(git rev-parse HEAD^2) == "$batch" ]]
[[ $(git rev-parse 'HEAD^{tree}') == "$tested" && $(git symbolic-ref -q HEAD) == "$dev_ref" ]]
git status -sb
```

记录本批提交和测试结果。工作区干净且父提交、树、分支均符合预期才进入下一批。最终只预演合回。
