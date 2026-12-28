#!/bin/bash
# Prepares this folder on a new server. Safe to run again. Starts nothing.
cd "$(dirname "$(readlink -f "$0")")" || exit 1
fail() { echo "LỖI: $1" >&2; exit 1; }
[ "$(uname -s)" = Linux ] || fail "chỉ hỗ trợ Linux (app đọc /proc)."
for c in setsid pgrep ps curl; do command -v $c >/dev/null || fail "thiếu lệnh $c (Debian/Ubuntu: apt install procps util-linux curl)."; done
PY=${PYTHON:-python3}
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null || fail "cần Python 3.10 trở lên. Chỉ định bản khác: PYTHON=/đường/dẫn/python3 ./setup.sh"
[ -x .venv/bin/python ] || "$PY" -m venv .venv || fail "không tạo được venv (Debian/Ubuntu: apt install python3-venv)."
.venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt || fail "cài thư viện thất bại."
[ -f config.env ] && { set -a; . ./config.env; set +a; }
CLI=$(.venv/bin/python -c 'import server; print(server.CLI or "")') || fail "server.py không nạp được."
[ -n "$CLI" ] || fail "chưa có Claude Code. Cài: curl -fsSL https://claude.ai/install.sh | bash"
"$CLI" --version >/dev/null 2>&1 || fail "không chạy được $CLI. Kiểm tra CW_CLAUDE trong config.env."
echo "Claude Code: $CLI ($("$CLI" --version))"
"$CLI" auth status >/dev/null 2>&1 || echo "LƯU Ý: Claude Code chưa đăng nhập. Đăng nhập sau trong web app (Tài khoản), hoặc chạy '$CLI' bằng chính user này."
echo "Xong. Tiếp theo: ./tests/smoke.sh rồi ./ctl.sh start"
