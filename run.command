#!/bin/bash
cd "$(dirname "$0")" || exit 1

fail() {
  echo
  echo "$1"
  read -r -p "Nhấn Enter để đóng cửa sổ." _
  exit 1
}

PY=""
for candidate in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$candidate" >/dev/null 2>&1 \
    && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
    PY=$candidate
    break
  fi
done
[ -n "$PY" ] || fail "Không tìm thấy Python 3.10 trở lên.
Cài từ https://www.python.org/downloads/ hoặc chạy: brew install python@3.12
Rồi bấm đúp run.command lại."

if [ ! -x .venv/bin/python ]; then
  echo "Đang tạo môi trường .venv ..."
  "$PY" -m venv .venv || fail "Không tạo được .venv."
fi

if ! cmp -s requirements.txt .venv/requirements.installed; then
  echo "Đang cài thư viện (cần internet) ..."
  if [ ! -f .venv/requirements.installed ]; then
    .venv/bin/python -m pip install --quiet --upgrade pip || fail "Không nâng cấp được pip. Kiểm tra kết nối internet."
  fi
  .venv/bin/python -m pip install -r requirements.txt || fail "Cài thư viện thất bại. Kiểm tra kết nối internet."
  cp requirements.txt .venv/requirements.installed
fi

exec .venv/bin/python tether.py --open "$@"
