#!/bin/bash
# ./ctl.sh start | stop | restart | status | log | password | run (foreground, for systemd)
cd "$(dirname "$(readlink -f "$0")")" || exit 1
mkdir -p -m 700 data
[ -f config.env ] && { set -a; . ./config.env; set +a; }
PIDF=data/supervisor.pid
running() { [ -s $PIDF ] && grep -qa "ctl.sh" "/proc/$(cat $PIDF)/cmdline" 2>/dev/null; }
case "$1" in
  start)
    running && { echo "Đang chạy rồi (pid $(cat $PIDF))"; exit 0; }
    setsid nohup "$PWD/ctl.sh" run </dev/null >>data/server.log 2>&1 &
    sleep 2; ./ctl.sh status ;;
  run)
    umask 077
    unset "${!CLAUDE_CODE_@}" CLAUDECODE CLAUDE_PID CLAUDE_EFFORT CLAUDE_AGENT_SDK_VERSION AI_AGENT
    echo $$ > $PIDF
    trap 'kill $child 2>/dev/null; wait $child; rm -f $PIDF; exit 0' TERM INT
    while true; do
      .venv/bin/python server.py --host "${CW_HOST:-0.0.0.0}" --port "${CW_PORT:-8888}" & child=$!
      wait $child; echo "server exited ($?), restarting in 3s"; sleep 3
    done ;;
  stop)
    running || { echo "Không chạy"; exit 0; }
    p=$(cat $PIDF); kill "$p"
    for _ in $(seq 40); do [ -d "/proc/$p" ] || { echo "Đã dừng"; exit 0; }; sleep 0.5; done
    echo "Chưa dừng được pid $p"; exit 1 ;;
  restart) ./ctl.sh stop && ./ctl.sh start ;;
  status) running && echo "Đang chạy (pid $(cat $PIDF))" || { echo "Không chạy"; exit 1; } ;;
  log) tail -n 50 -f data/server.log ;;
  password) .venv/bin/python server.py --set-password ;;
  *) sed -n 2p "$0" ;;
esac
