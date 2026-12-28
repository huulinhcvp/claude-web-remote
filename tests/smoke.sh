#!/bin/bash
# ./tests/smoke.sh [--chat]   Uses its own port, password and data folder; the running web is not touched.
cd "$(dirname "$(readlink -f "$0")")/.." || exit 1
[ -f config.env ] && { set -a; . ./config.env; set +a; }
exec .venv/bin/python tests/smoke.py "$@"
