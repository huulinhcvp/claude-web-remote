#!/bin/bash
# update.sh <dir with new server.py and static/>: install once every web session is idle.
# Run detached (setsid) so it survives the restart; rolls back if the new version does not answer.
START=$PWD; cd "$(dirname "$(readlink -f "$0")")" || exit 1
[ -f config.env ] && { set -a; . ./config.env; set +a; }
NEW=$(cd "$START" && readlink -f "$1"); PORT=${CW_PORT:-8888}; OLD=data/previous
./ctl.sh status >/dev/null || { echo "Web chưa chạy, hãy dùng ./ctl.sh start"; exit 1; }
.venv/bin/python -m py_compile "$NEW/server.py" && [ -s "$NEW/static/app.js" ] || exit 1
idle() { # no Claude process under the server is mid-turn or has a background shell
  .venv/bin/python - "$(cat data/supervisor.pid)" <<'P'
import json,os,subprocess,sys
kids=lambda p: subprocess.run(["pgrep","-P",str(p)],capture_output=True,text=True).stdout.split()
for srv in kids(sys.argv[1]):
    for c in kids(srv):
        try: d=json.load(open(os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"),"sessions",f"{c}.json")))
        except OSError: continue
        shells=subprocess.run(["ps","--ppid",c,"-o","comm="],capture_output=True,text=True).stdout.split()
        if d.get("status")!="idle" or {"bash","sh","zsh"} & set(shells): sys.exit(f"busy: {d.get('name')} {d.get('status')} {shells}")
P
}
up() { for _ in $(seq 20); do [ "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/api/sessions")" = 401 ] && return 0; sleep 1; done; return 1; }
put() { cp "$1/server.py" . && cp "$1"/static/* static/; }
bounce() { # stop only the server; the supervisor (ctl.sh run) starts the new one, with or without systemd
  p=$(pgrep -P "$(cat data/supervisor.pid)" -f server.py) || return
  kill "$p"; for _ in $(seq 40); do [ -d "/proc/$p" ] || return; sleep 0.5; done; kill -9 "$p"
}
n=0; for i in $(seq 21600); do
  if idle 2>/dev/null; then n=$((n+1)); else n=0; fi
  [ $n -ge 6 ] && break; sleep 1
done
[ $n -ge 6 ] || { echo "$(date) vẫn bận sau 6 giờ, chưa cập nhật"; exit 1; }
mkdir -p $OLD/static && cp server.py $OLD/ && cp static/* $OLD/static/
put "$NEW"; bounce
if up; then echo "$(date) đã cập nhật"; else echo "$(date) bản mới lỗi, quay về bản cũ"; put $OLD; bounce; up && echo "bản cũ chạy lại"; fi
