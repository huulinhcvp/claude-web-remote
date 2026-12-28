"""Signing in and out of Claude, against a stand-in for the CLI. Touches no real account or network."""
import asyncio, os, secrets, socket, subprocess, sys, tempfile
from pathlib import Path

import aiohttp

ROOT = Path(__file__).resolve().parent.parent
PW = secrets.token_urlsafe(16)
FAKE = r'''#!/usr/bin/env python3
import json, os, sys
f = os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "who")
who = open(f).read() if os.path.exists(f) else None
cmd = sys.argv[2] if sys.argv[1:2] == ["auth"] else ""
if cmd == "status":
    print(json.dumps({"loggedIn": bool(who), "authMethod": "claude.ai" if who else "none", "email": who, "subscriptionType": "pro"}))
    sys.exit(0 if who else 1)
if cmd == "logout":
    who and os.remove(f)
elif cmd == "login":
    print("Opening browser...\nvisit:\nhttps://claude.ai/oauth/authorize?z-test\nPaste code here if prompted > ", end="", flush=True)
    for line in sys.stdin:
        c = line.strip()
        if "#" not in c:
            print("That doesn't look like the full code.", flush=True)
        elif c.startswith("good"):
            open(f, "w").write(c.split("#")[1] + "@example.com")
            sys.exit(0)
        else:
            print("Couldn't log in: That code wasn't accepted.", flush=True)
            sys.exit(1)
else:
    sys.exit(1)
'''
bad = 0


def check(name, ok, info=""):
    global bad
    bad += not ok
    print(("ĐẠT  " if ok else "HỎNG ") + name, "" if ok else info)


async def main(tmp):
    cli = Path(tmp, "claude")
    cli.write_text(FAKE)
    cli.chmod(0o755)
    Path(tmp, "cfg").mkdir()
    Path(tmp, "cfg/who").write_text("first@example.com")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    drop = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX")
    env = {**{k: v for k, v in os.environ.items() if k not in drop},
           "CW_DATA": f"{tmp}/data", "CW_CLAUDE": str(cli), "CLAUDE_CONFIG_DIR": f"{tmp}/cfg"}
    cmd = [sys.executable, str(ROOT / "server.py")]
    subprocess.run([*cmd, "--set-password"], input=PW + "\n", text=True, env=env, check=True, stdout=subprocess.DEVNULL)
    log = open(f"{tmp}/log", "w")
    srv = subprocess.Popen([*cmd, "--host", "127.0.0.1", "--port", str(port)], env=env, stdout=log, stderr=log)
    try:
        async with aiohttp.ClientSession(f"http://127.0.0.1:{port}", cookie_jar=aiohttp.CookieJar(unsafe=True)) as s:
            async def call(path, data=None):
                async with s.request("GET" if data is None else "POST", "/api/" + path, json=data, headers={"X-CW": "1"}) as r:
                    return r.status, await r.json()
            for _ in range(50):
                try:
                    st, _d = await call("account")
                    break
                except aiohttp.ClientError:
                    await asyncio.sleep(0.2)
            check("chưa vào web thì không xem được tài khoản", st == 401)
            await call("login", {"password": PW})
            d = (await call("account"))[1]
            check("dùng phiên đăng nhập có sẵn", d["email"] == "first@example.com" and d["loggedIn"], d)
            st, l = await call("account/login", {})
            check("lấy được link", st == 200 and l["url"] == "https://claude.ai/oauth/authorize?z-test", l)
            d = (await call("account"))[1]
            check("tải lại trang vẫn còn lượt đăng nhập", d["login"] == l and d["email"] == "first@example.com", d)
            st, d = await call("account/code", {"id": l["id"], "code": "half"})
            check("mã thiếu thì được dán lại", st == 400 and d.get("again"), d)
            st, d = await call("account/code", {"id": l["id"], "code": "wrong#x"})
            check("mã sai thì phải lấy link mới", st == 400 and not d.get("again"), d)
            check("mã sai không làm mất tài khoản cũ", (await call("account"))[1]["email"] == "first@example.com")
            check("lượt cũ không dùng lại được", (await call("account/code", {"id": l["id"], "code": "good#x"}))[0] == 409)
            l = (await call("account/login", {}))[1]
            await call("account/cancel", {})
            d = (await call("account"))[1]
            check("hủy thì giữ như cũ", d["login"] is None and d["email"] == "first@example.com", d)
            l = (await call("account/login", {}))[1]
            st, d = await call("account/code", {"id": l["id"], "code": " good#\n second "})
            check("mã đúng thì đổi tài khoản", st == 200 and (await call("account"))[1]["email"] == "second@example.com", d)
            st, d = await call("account/logout", {})
            check("đăng xuất", st == 200 and not (await call("account"))[1]["loggedIn"], d)
    finally:
        srv.terminate()
        srv.wait(20)
        log.close()
    text = Path(f"{tmp}/log").read_text()
    check("mã không bị ghi vào log", "good#" not in text and "wrong#" not in text)
    if bad:
        print("--- log máy chủ\n" + text[-3000:])


with tempfile.TemporaryDirectory(prefix="claude-web-test-") as t:
    asyncio.run(main(t))
print("TẤT CẢ ĐẠT" if not bad else f"{bad} mục hỏng")
sys.exit(bool(bad))
