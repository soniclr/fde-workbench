#!/bin/zsh
cd -- "${0:A:h}" || exit 1
if [[ -x /opt/homebrew/bin/python3 ]]; then
  /opt/homebrew/bin/python3 start.py
elif command -v python3 >/dev/null 2>&1; then
  python3 start.py
else
  print '需要本机已有 Python 3。请按 README 的环境说明准备后再启动。'
  read '?按回车关闭'
fi
