#!/usr/bin/env bash
# The checkout name and its upstream may both differ from the local development branch.
set -eu
ref=$(git symbolic-ref -q HEAD) || { echo 'github-publish: 需要已检出分支的工作树' >&2; exit 1; }
case "$ref" in
    refs/heads/local-dev|refs/heads/main|refs/heads/pr/*) ;;
    refs/heads/*) printf '%s\n' "$ref"; exit 0 ;;
esac
echo 'github-publish: 不能将默认分支、上游或 PR 分支作为开发目标' >&2
exit 1
