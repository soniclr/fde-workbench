#!/bin/zsh
cd -- "${0:A:h}" || exit 1
if command -v uv >/dev/null 2>&1; then
  exec uv run --frozen python start.py --mode demo "$@"
else
  print '请先按 README 安装 uv 并执行 uv sync --frozen。'
  read '?按回车关闭'
fi
