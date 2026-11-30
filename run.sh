#!/usr/bin/env bash
# macOS / Linux: ./run.sh
set -e
cd "$(dirname "$0")"
PY=${PYTHON:-python3}
if [ ! -x .venv/bin/python ]; then
  echo "Lần đầu chạy: đang tạo môi trường Python..."
  "$PY" -c 'import sys; sys.exit(sys.version_info < (3,10))' || { echo "Cần Python 3.10 trở lên"; exit 1; }
  "$PY" -m venv .venv
fi
echo "Đang kiểm tra thư viện..."
.venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt
PYTHONUTF8=1 exec .venv/bin/python -m messclone
