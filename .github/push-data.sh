#!/usr/bin/env bash
# 提交数据并推送。别的任务刚好也推了就合并后重试，最多 3 次；同一处都改了以这次的新数据为准。
# 用法：push-data.sh "提交说明" 文件...
set -u
msg=$1; shift
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
for f in "$@"; do [ -e "$f" ] && git add -- "$f"; done
git diff --cached --quiet && { echo "数据没有变化"; exit 0; }
git commit -q -m "$msg" || exit 1
branch=${GITHUB_REF_NAME:-main}
for i in 1 2 3; do
  if git pull -q --rebase -X theirs origin "$branch"; then
    for f in "$@"; do
      case $f in *.json) [ ! -e "$f" ] || python3 -c 'import json,sys; json.load(open(sys.argv[1],encoding="utf-8"))' "$f" || { echo "::error::合并后 $f 坏了，不推送"; exit 1; } ;; esac
    done
    git push -q origin "HEAD:$branch" && exit 0
  else
    git rebase --abort 2>/dev/null
  fi
  echo "第 $i 次推送没成功，稍后重试"; sleep "${RETRY_WAIT:-10}"
done
echo "::error::3 次都没推送成功"; exit 1
