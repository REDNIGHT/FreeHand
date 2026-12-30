#!/usr/bin/env bash
# Construct the remote homepage tree offline. Never check out files, move refs, commit or push.
set -euo pipefail

die() { echo "github-publish: $*" >&2; exit 1; }
[[ $# == 2 ]] || die '用法：homepage-tree.sh 首页提交 已核对的远端local-dev完整SHA'
[[ $(git symbolic-ref -q HEAD) == refs/heads/sync/upstream-stability ]] || die '不是指定开发分支'
cd "$(git rev-parse --show-toplevel)"
page=$(git rev-parse --verify --end-of-options "$1^{commit}")
base=$(git rev-parse --verify refs/remotes/fork/local-dev^{commit})
[[ $base == "$2" ]] || die 'fork/local-dev 与已核对版本不同，请重新检查'
git merge-base --is-ancestor "$page" HEAD || die '首页提交不在当前开发分支历史中'
parent=$(git show -s --format=%P "$page")
[[ -n $parent && $parent != *' '* ]] || die '必须指定单父的独立首页提交'

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
export GIT_INDEX_FILE="$scratch/index"
# Raw records include both modes and both full blob IDs. Check both sides of a rename.
delta() { git diff --no-ext-diff --no-textconv --no-renames --no-abbrev --raw -z "$1" "$2" --; }
delta "$parent" "$page" > "$scratch/change"
paths=()
while IFS= read -r -d '' record && IFS= read -r -d '' path; do
    [[ $record =~ ^:(000000|100644)' '(000000|100644)' ' ]] || die '首页仅允许普通非可执行文件'
    case $path in
        README.md|README.zh-CN.md|README.ja.md|README.ko.md|README.fr.md|README.es.md) ;;
        scripts/check_readme_i18n.py|tests/test_readme_i18n.py) ;;
        *) [[ $path =~ ^docs/assets/rednight/[a-z0-9-]+-(zh|en)\.(png|gif)$ ]] || die '提交含首页范围外的文件' ;;
    esac
    paths+=("$path")
done < "$scratch/change"
[[ -s "$scratch/change" ]] || die '没有首页改动'
# An already published change is a no-op. Do not replace a concurrently edited README with a local copy.
if git diff --quiet "$base" "$page" -- "${paths[@]}"; then
    echo '首页已一致，无需生成提交' >&2
    git rev-parse "$base^{tree}"
    exit 0
fi
git diff --quiet "$parent" "$base" -- "${paths[@]}" || die '远端已改动同一批文件，停止并人工核对差异'
git read-tree "$base"
git restore --staged --source="$page" -- "${paths[@]}"
tree=$(git write-tree)
delta "$base" "$tree" > "$scratch/result"
cmp -s "$scratch/change" "$scratch/result" || die '候选树与首页提交的差异不一致，停止发布'
echo "$tree"
