#!/bin/zsh
set -eu
umask 077
cd -- "${0:A:h}"
unset PYTHONPATH PYTHONHOME
PY="$(command -v python3)" || { echo '请先安装 Python 3.9 或更高版本。'; exit 1; }
"$PY" -sE -c 'import sys; sys.exit(sys.version_info < (3, 9))' || {
  echo '请使用 Python 3.9 或更高版本。'
  exit 1
}
echo '请在本机隐藏输入框填写 Oura 应用资料，在 Oura 官网仅同意 daily 权限。'
"$PY" -sE oura_sync.py auth
echo '正在同步，首次运行可能需要一会儿。'
"$PY" -sE daily_report.py
