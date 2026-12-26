#!/usr/bin/env bash
# 计算 MovieVault 构建版本（规则见 docs/CICD.md）。
# - 当前 commit 带 v* 发布标签：版本 = 该标签（忽略 + 及后续信息）
# - 否则：版本 = <最近上一个 v* 版本号>+<自该 tag 起新增的 commit 数>-<7 位短 SHA>
# - 首次发布之前：版本 = v0.0.0+<自最初 commit 到 HEAD 的总 commit 数>-<7 位短 SHA>
# Docker 镜像标签不允许 '+'，镜像 tag 将 '+' 替换为 '-'。
# 输出写入 $GITHUB_OUTPUT（若在 Actions 中），并打印到 stdout。
set -euo pipefail

exact_tag="$(git tag --points-at HEAD --list 'v*' | sort -V | tail -n 1 || true)"
base_tag="$(git describe --tags --abbrev=0 --match 'v*' HEAD 2>/dev/null || true)"

if [ -n "$exact_tag" ]; then
  version="${exact_tag%%+*}"
elif [ -n "$base_tag" ]; then
  prev="${base_tag%%+*}"
  count="$(git rev-list --count "${base_tag}..HEAD")"
  sha="$(git rev-parse --short=7 HEAD)"
  version="${prev}+${count}-${sha}"
else
  count="$(git rev-list --count HEAD)"
  sha="$(git rev-parse --short=7 HEAD)"
  version="v0.0.0+${count}-${sha}"
fi

# Docker tag 合法字符集：[A-Za-z0-9_][A-Za-z0-9_.-]*，'+' 用 '-' 替代
docker_tag="${version//+/-}"

{
  echo "version=${version}"
  echo "docker_tag=${docker_tag}"
} >> "${GITHUB_OUTPUT:-/dev/null}"
echo "MovieVault version: ${version} (docker tag: ${docker_tag})"
