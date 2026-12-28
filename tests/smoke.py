"""Checks a private copy of the server end to end. With --chat it also sends one short prompt to Haiku."""
import asyncio, os, secrets, socket, subprocess, sys, tempfile
from pathlib import Path

import aiohttp

ROOT = Path(__file__).resolve().parent.parent
PW = secrets.token_urlsafe(16)
bad = 0


def check(name, ok, info=""):
    global bad
    bad += not ok
    print(("ĐẠT  " if ok else "HỎNG ") + name, info)


async def main(tmp):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "CW_DATA": f"{tmp}/data"}
    cmd = [sys.executable, str(ROOT / "server.py")]
    subprocess.run([*cmd, "--set-password"], input=PW + "\n", text=True, env=env, check=True, stdout=subprocess.DEVNULL)
    log = open(f"{tmp}/log", "w")
    srv = subprocess.Popen([*cmd, "--host", "127.0.0.1", "--port", str(port)], env=env, stdout=log, stderr=log)
    try:
        async with aiohttp.ClientSession(f"http://127.0.0.1:{port}", cookie_jar=aiohttp.CookieJar(unsafe=True),
                                         timeout=aiohttp.ClientTimeout(total=60)) as s:
            async def call(path, data=None, h={"X-CW": "1"}):
                async with s.request("GET" if data is None else "POST", path, json=data, headers=h) as r:
                    return r.status, await (r.json() if "json" in r.content_type else r.text())
            for _ in range(50):
                try:
                    await call("/")
                    break
                except aiohttp.ClientError:
                    await asyncio.sleep(0.2)
            check("trang chủ", "Claude Web" in (await call("/"))[1])
            check("chưa đăng nhập thì bị chặn", (await call("/api/sessions"))[0] == 401)
            check("chặn yêu cầu giả từ trang khác", (await call("/api/login", {"password": PW}, {}))[0] == 403)
            check("sai mật khẩu bị từ chối", (await call("/api/login", {"password": "x"}))[0] == 401)
            check("đăng nhập", (await call("/api/login", {"password": PW}))[0] == 200)
            st, d = await call("/api/sessions")
            check("danh sách session", st == 200, f"{len(d.get('sessions', []))} session")
            st, d = await call("/api/models")
            check("Claude Code trả về danh sách model", st == 200 and len(d) > 1, ", ".join(m["name"] for m in d[:5]))
            st, d = await call("/api/usage")
            n = len(d.get("limits", []))
            print("ĐẠT  hạn mức tài khoản" if n else "BỎ QUA  không có hạn mức (bình thường nếu dùng API key)")
            check("đếm token", (await call("/api/tokens?since=0"))[0] == 200)
            if "--chat" in sys.argv:
                os.mkdir(f"{tmp}/work")
                st, d = await call("/api/new", {"cwd": f"{tmp}/work", "model": "haiku", "text": "Reply with exactly: PONG"})
                check("tạo session", st == 200, "" if st == 200 else d)
                if st == 200:
                    sid, text = d["sid"], ""
                    for _ in range(60):
                        text = (await call(f"/api/sessions/{sid}/export"))[1]
                        if "## Claude" in str(text):
                            break
                        await asyncio.sleep(1)
                    check("Claude trả lời", "PONG" in str(text).split("## Claude")[-1], f"(session test {sid})")
                    await call(f"/api/sessions/{sid}/close", {})
    finally:
        srv.terminate()
        srv.wait(20)
        log.close()
    if bad:
        print("--- log máy chủ\n" + Path(f"{tmp}/log").read_text()[-3000:])


with tempfile.TemporaryDirectory(prefix="claude-web-test-") as t:
    asyncio.run(main(t))
print("TẤT CẢ ĐẠT" if not bad else f"{bad} mục hỏng")
sys.exit(bool(bad))
