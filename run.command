#!/bin/bash
cd "$(dirname "$0")" || exit 1

MIN_MINOR=10

fail() {
  echo
  echo "$1"
  read -r -p "Nhấn Enter để đóng cửa sổ." _
  exit 1
}

# Prints the minor version of a Python 3 that is at least 3.MIN_MINOR, and fails for anything else.
minor_of() {
  "$1" -c "import sys; v = sys.version_info; sys.exit(1) if v[:2] < (3, $MIN_MINOR) or v[0] != 3 else print(v[1])" 2>/dev/null
}

PY=""
BEST=-1
for candidate in python3 python3.{30..10} /opt/homebrew/bin/python3 /usr/local/bin/python3 \
  /Library/Frameworks/Python.framework/Versions/Current/bin/python3; do
  command -v "$candidate" >/dev/null 2>&1 || continue
  minor=$(minor_of "$candidate") || continue
  if [ "$minor" -gt "$BEST" ]; then
    PY=$candidate
    BEST=$minor
  fi
done
[ -n "$PY" ] || fail "Không tìm thấy Python 3.$MIN_MINOR trở lên.
Cài từ https://www.python.org/downloads/ hoặc chạy: brew install python
Rồi bấm đúp run.command lại."

# A .venv whose Python was upgraded away or is too old no longer runs, so it is built again.
if ! minor_of .venv/bin/python >/dev/null; then
  echo "Đang tạo môi trường .venv bằng Python 3.$BEST ..."
  "$PY" -m venv --clear .venv || fail "Không tạo được .venv."
fi
echo "Dùng Python 3.$(minor_of .venv/bin/python) trong .venv."

if ! cmp -s requirements.txt .venv/requirements.installed; then
  echo "Đang cài thư viện (cần internet) ..."
  if [ ! -f .venv/requirements.installed ]; then
    .venv/bin/python -m pip install --quiet --upgrade pip || fail "Không nâng cấp được pip. Kiểm tra kết nối internet."
  fi
  .venv/bin/python -m pip install -r requirements.txt || fail "Cài thư viện thất bại. Kiểm tra kết nối internet."
  cp requirements.txt .venv/requirements.installed
fi

exec .venv/bin/python tether.py --open "$@"
