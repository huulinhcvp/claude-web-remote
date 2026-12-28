"""Remote web chat for the Claude Code sessions on this machine."""
import argparse, asyncio, base64, datetime, getpass, glob, hashlib, hmac, json, logging, os, re, secrets, shutil, sys, time, uuid
from pathlib import Path
from urllib.parse import unquote

# Do not leak the environment of a Claude session that may have started us into child sessions.
KEEP = {"CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX"}
for _k in list(os.environ):
    if (_k.startswith("CLAUDE") or _k == "AI_AGENT") and _k not in KEEP:
        del os.environ[_k]

from aiohttp import web
import claude_agent_sdk
from claude_agent_sdk import (
    AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, PermissionResultAllow,
    PermissionResultDeny, ResultMessage, StreamEvent, TaskNotificationMessage, TaskStartedMessage,
    TaskUpdatedMessage, TERMINAL_TASK_STATUSES, list_sessions, rename_session,
)

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("CW_DATA", HERE / "data"))
CLAUDE_DIR = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
CLI = os.environ.get("CW_CLAUDE") or shutil.which("claude") or next(
    (str(p) for p in [Path.home() / ".local/bin/claude", Path(claude_agent_sdk.__file__).parent / "_bundled/claude"]
     if p.exists()), None)
UPLOADS = DATA.resolve() / "uploads"
MAX_FILE = 100 << 20
MAX_IMAGE = 3_700_000  # the API accepts 5 MB of base64
MAX_FILES = 20
COOKIE = "cw_session"
COOKIE_DAYS = 30
IDLE_CLOSE = 24 * 3600
MODES = {"default", "acceptEdits", "plan", "auto"}
MODELS = {"", "opus", "sonnet", "haiku", "fable"}  # models() adds what Claude Code offers
EFFORTS = {"", "low", "medium", "high", "xhigh", "max"}  # "" follows the Claude Code settings
log = logging.getLogger("claude-web")


# ---------- auth ----------
def write_private(path, text):
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def scrypt(pw, salt):
    return hashlib.scrypt(pw.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=2**26, dklen=32)


def set_password(pw):
    salt = secrets.token_bytes(16)
    write_private(DATA / "password.json", json.dumps({"salt": salt.hex(), "hash": scrypt(pw, salt).hex()}))
    write_private(DATA / "tokens.json", "{}")  # sign out every device


def check_password(pw):
    d = json.loads((DATA / "password.json").read_text())
    return hmac.compare_digest(scrypt(pw, bytes.fromhex(d["salt"])).hex(), d["hash"])


def load_tokens():
    try:
        d = json.loads((DATA / "tokens.json").read_text())
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in d.items() if v > time.time()}


def thash(t):
    return hashlib.sha256(t.encode()).hexdigest()


def authed(req):
    return thash(req.cookies.get(COOKIE, "")) in load_tokens()


FAILS = {}  # ip -> recent failure times
LOGIN_LOCK = asyncio.Lock()


async def login(req):
    ip, now = req.remote, time.time()
    pw = (await body(req)).get("password")
    if not isinstance(pw, str) or len(pw) > 1024:
        raise err(400, "Thiếu mật khẩu")
    async with LOGIN_LOCK:  # serial: parallel guesses cannot slip past the limit
        for k in [k for k, v in FAILS.items() if v[-1] < now - 900]:
            del FAILS[k]
        if len(FAILS.get(ip, [])) >= 5:
            wait = int(FAILS[ip][-1] + 900 - now) // 60 + 1
            raise err(429, f"Sai quá nhiều lần, thử lại sau {wait} phút")
        if not await asyncio.to_thread(check_password, pw):
            FAILS.setdefault(ip, []).append(now)
            log.warning("failed login from %s", ip)
            raise err(401, "Sai mật khẩu")
        FAILS.pop(ip, None)
        tok = secrets.token_urlsafe(32)
        toks = load_tokens()
        toks[thash(tok)] = now + COOKIE_DAYS * 86400
        write_private(DATA / "tokens.json", json.dumps(toks))
    log.info("login from %s", ip)
    r = web.json_response({"ok": True})
    https = req.secure or req.headers.get("X-Forwarded-Proto", "").split(",")[0].strip() == "https"
    r.set_cookie(COOKIE, tok, max_age=COOKIE_DAYS * 86400, httponly=True, samesite="Strict", secure=https)
    return r


async def logout(req):
    toks = load_tokens()
    toks.pop(thash(req.cookies.get(COOKIE, "")), None)
    write_private(DATA / "tokens.json", json.dumps(toks))
    r = web.json_response({"ok": True})
    r.del_cookie(COOKIE)
    return r


def err(status, msg, **extra):
    cls = {400: web.HTTPBadRequest, 401: web.HTTPUnauthorized, 403: web.HTTPForbidden, 404: web.HTTPNotFound,
           409: web.HTTPConflict, 429: web.HTTPTooManyRequests}[status]
    return cls(text=json.dumps({"error": msg, **extra}), content_type="application/json")


async def body(req):
    try:
        d = await req.json()
    except ValueError:
        d = None
    if not isinstance(d, dict):
        raise err(400, "JSON không hợp lệ")
    return d


@web.middleware
async def guard(req, handler):
    if req.path.startswith("/api/"):
        # A custom header cannot be sent cross-site without a CORS preflight, which we never grant.
        if req.method != "GET" and req.headers.get("X-CW") != "1":
            raise err(403, "Yêu cầu không hợp lệ")
        if req.path != "/api/login" and not authed(req):
            raise err(401, "Chưa đăng nhập")
    return await handler(req)


async def headers(req, resp):
    resp.headers["Content-Security-Policy"] = (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' blob:; "
        "manifest-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers.setdefault("Cache-Control", "no-store")


# ---------- uploads ----------
FILE_ID = re.compile(r"[0-9a-f]{16}")
MARK = re.compile(r"\s*<attached-files>\n(.*?)\n</attached-files>\s*$", re.S)


def image_type(path):
    """Media type for images the API can read, judged by content rather than by name."""
    with open(path, "rb") as f:
        h = f.read(16)
    if h.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if h.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if h[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if h[:4] == b"RIFF" and h[8:12] == b"WEBP":
        return "image/webp"
    return None


def safe_name(raw):
    name = re.sub(r"[\x00-\x1f\x7f<>/\\]", "_", unquote(raw)).strip().lstrip(".") or "file"
    stem, ext = os.path.splitext(name)
    return stem[:60] + ext[:15]


def upload_path(fid):
    """The one file stored under an upload id."""
    if not isinstance(fid, str) or not FILE_ID.fullmatch(fid):
        raise err(400, "File không hợp lệ")
    try:
        return next((UPLOADS / fid).iterdir())
    except (OSError, StopIteration):
        raise err(404, "Không tìm thấy file") from None


async def upload(req):
    if (req.content_length or 0) > MAX_FILE:
        raise err(400, f"File quá lớn (tối đa {MAX_FILE >> 20} MB)")
    fid = secrets.token_hex(8)
    d, size, ok = UPLOADS / fid, 0, False
    d.mkdir(mode=0o700, parents=True)
    p = d / safe_name(req.headers.get("X-Name", "file"))
    try:
        with open(p, "xb") as f:
            async for chunk in req.content.iter_chunked(1 << 18):
                size += len(chunk)
                if size > MAX_FILE:
                    raise err(400, f"File quá lớn (tối đa {MAX_FILE >> 20} MB)")
                f.write(chunk)
        ok = True
    except OSError as e:
        raise err(400, f"Không lưu được file: {e.strerror or e}")
    finally:
        if not ok:
            shutil.rmtree(d, ignore_errors=True)
    return web.json_response({"id": fid, "name": p.name})


async def get_file(req):
    p = upload_path(req.match_info["fid"])
    t = image_type(p)
    r = web.FileResponse(p, headers={"Cache-Control": "private, max-age=86400"})
    r.content_type = t or "application/octet-stream"
    if not t:  # never render an uploaded page inside this origin
        r.headers["Content-Disposition"] = "attachment"
    return r


def with_files(text, ids):
    """Prompt text, or content blocks when files are attached."""
    if not ids:
        return text
    paths = [upload_path(i) for i in ids]
    lines = "\n".join(f"- {p}" for p in paths)
    blocks = [{"type": "text", "text": f"{text.rstrip()}\n\n<attached-files>\n{lines}\n</attached-files>".lstrip()}]
    for p in paths:
        t = image_type(p)
        if t and p.stat().st_size <= MAX_IMAGE:
            blocks.append({"type": "image", "source": {
                "type": "base64", "media_type": t, "data": base64.b64encode(p.read_bytes()).decode()}})
    return blocks


def split_files(text):
    m = MARK.search(text)
    if not m:
        return text, []
    files = []
    for line in m[1].split("\n"):
        p = Path(line[2:])
        if p.parent.parent != UPLOADS or not FILE_ID.fullmatch(p.parent.name):
            return text, []
        try:
            img = bool(image_type(p))
        except OSError:
            img = False
        files.append({"id": p.parent.name, "name": p.name, "img": img})
    return text[:m.start()], files


# ---------- transcripts ----------
UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def transcript(sid):
    fs = glob.glob(str(CLAUDE_DIR / "projects" / "*" / f"{sid}.jsonl"))
    return max(fs, key=os.path.getmtime) if fs else None


def clip(s, n=6000):
    return s if len(s) <= n else s[: n * 2 // 3] + f"\n… (lược {len(s) - n} ký tự) …\n" + s[-n // 3:]


def clip_input(v):
    if isinstance(v, str):
        return clip(v)
    if isinstance(v, dict):
        return {k: clip_input(x) for k, x in v.items()}
    if isinstance(v, list):
        return [clip_input(x) for x in v[:100]]
    return v


def as_text(c):
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(b.get("text", "") if b.get("type") == "text" else f"[{b.get('type')}]"
                         for b in c if isinstance(b, dict))
    return "" if c is None else str(c)


WRAPPED = re.compile(r"<(system-reminder|ide_selection|ide_opened_file|ide_diagnostics|local-command-caveat)>.*?</\1>", re.S)


def user_item(text):
    """Returns (type, text) for a typed prompt, or None when there is nothing to show."""
    text = WRAPPED.sub("", text).strip()
    if not text:
        return None
    if text.startswith("<task-notification>"):
        m = re.search(r"<summary>(.*?)</summary>", text, re.S)
        return "note", m[1].strip() if m else "Tác vụ nền cập nhật"
    m = re.search(r"<command-name>(.*?)</command-name>", text, re.S)
    if m:
        a = re.search(r"<command-args>(.*?)</command-args>", text, re.S)
        return "user", (m[1].strip() + " " + (a[1].strip() if a else "")).strip()
    m = re.match(r"<local-command-std(?:out|err)>(.*?)</local-command", text, re.S)
    if m:
        t = re.sub(r"\x1b\[[0-9;]*m", "", m[1]).strip()
        return ("note", clip(t, 1500)) if t else None
    if text.startswith("[Request interrupted"):
        return "note", "Đã dừng"
    return "user", clip(text, 200000)


def prompt_items(content):
    """Items for one prompt, with files sent from this app shown as attachments."""
    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
    out, ours = [], False
    for i, b in enumerate(blocks):
        if b.get("type") == "text":
            text, files = split_files(b["text"])
            u = user_item(text)
            if files:
                ours = True
                out.append((i, "user", {"text": u[1] if u else "", "files": files}))
            elif u:
                out.append((i, u[0], {"text": u[1]}))
        elif b.get("type") == "tool_result":
            out.append((i, "result", {"id": b.get("tool_use_id"), "text": clip(as_text(b.get("content"))),
                                      "error": bool(b.get("is_error"))}))
        elif not ours:  # our own images are already listed as files
            out.append((i, "user", {"text": "[Ảnh]" if b.get("type") == "image" else f"[{b.get('type')}]"}))
    return out


def to_items(d):
    """Turns one transcript entry into the items the page shows."""
    if d.get("isSidechain") or d.get("isMeta"):
        return []
    typ, key, ts, out = d.get("type"), d.get("uuid", ""), d.get("timestamp"), []

    def add(i, t, **kw):
        out.append({"k": f"{key}:{i}", "t": t, "ts": ts, **kw})

    if typ == "system" and d.get("subtype") == "compact_boundary":
        add(0, "note", text="Hội thoại đã được nén tại đây")
    elif typ == "attachment" and (d.get("attachment") or {}).get("type") == "queued_command":
        for i, t, kw in prompt_items(d["attachment"].get("prompt")):
            add(i, t, **kw)
    elif typ == "user" and not d.get("isCompactSummary"):
        for i, t, kw in prompt_items((d.get("message") or {}).get("content")):
            add(i, t, **kw)
    elif typ == "assistant":
        m = d.get("message") or {}
        for i, b in enumerate(m.get("content") or []):
            bt = b.get("type")
            if bt == "text" and b["text"].strip():
                add(i, "text", text=b["text"], mid=m.get("id"))
            elif bt == "thinking" and b.get("thinking", "").strip():
                add(i, "thinking", text=b["thinking"], mid=m.get("id"))
            elif bt in ("tool_use", "server_tool_use"):
                add(i, "tool", id=b.get("id"), name=b.get("name"), input=clip_input(b.get("input")), mid=m.get("id"))
    return out


def parse(chunk):
    items = []
    for line in chunk.split(b"\n"):
        if not line.strip():
            continue
        try:
            items += to_items(json.loads(line))
        except Exception:  # one odd entry must not hide the rest
            log.exception("bad transcript line")
    return items


def read_tail(path, limit):
    """Last `limit` items, the byte offset read up to, and whether older ones exist."""
    size, span = os.path.getsize(path), 2 << 20
    while True:
        start = max(0, size - span)
        with open(path, "rb") as f:
            f.seek(start)
            data = f.read(size - start)
        end = data.rfind(b"\n") + 1
        first = data.find(b"\n") + 1 if start else 0
        items = parse(data[first:end])
        if len(items) >= limit or not start:
            return items[-limit:], start + end, bool(start) or len(items) > limit
        span *= 4


def read_from(path, off):
    with open(path, "rb") as f:
        f.seek(off)
        data = f.read()
    end = data.rfind(b"\n") + 1
    return parse(data[:end]), off + end


def session_cwd(path):
    with open(path, "rb") as f:
        for _ in range(400):
            line = f.readline()
            if not line:
                break
            if b'"cwd"' in line:
                try:
                    c = json.loads(line).get("cwd")
                except ValueError:
                    continue
                if c:
                    return c
    return None


def external():
    """Sessions open in other Claude processes (terminal, code-server): sid -> info."""
    out = {}
    for f in (CLAUDE_DIR / "sessions").glob("*.json"):
        try:
            d = json.loads(f.read_text())
            stat = Path(f"/proc/{d['pid']}/stat").read_text().rsplit(")", 1)[1].split()
        except (OSError, ValueError, KeyError, IndexError):
            continue
        if int(stat[1]) == os.getpid():  # our own child
            continue
        if d.get("procStart") and str(d["procStart"]) != stat[19]:  # pid was reused
            continue
        out[d.get("sessionId")] = {"busy": d.get("status") == "busy", "where": d.get("entrypoint") or "terminal"}
    return out


# ---------- live sessions ----------
LIVE = {}
UNSEEN = set()  # finished while nobody was watching


class Live:
    """One Claude process driven from the web. A single task owns its connect/disconnect."""

    def __init__(self, sid, cwd, mode, model, effort, resume=None, fork=False):
        self.sid, self.cwd, self.mode, self.model, self.effort = sid, cwd, mode, model, effort
        self.busy, self.error, self.subs, self.perms = False, None, set(), {}
        self.partial, self.mid = {}, None
        self.last, self.stderr = time.time(), []
        self.stop, self.ready = asyncio.Event(), asyncio.get_running_loop().create_future()
        self.closed, self.tasks = False, set()
        self.stale = False  # signed in with an account that is no longer current
        ids = {"resume": resume} if resume and not fork else {"session_id": sid}
        if fork:
            ids.update(resume=resume, fork_session=True)
        self.client = ClaudeSDKClient(ClaudeAgentOptions(
            cwd=cwd, permission_mode=mode, model=model or None, effort=effort or None, can_use_tool=self.ask,
            cli_path=CLI, include_partial_messages=True,
            system_prompt={"type": "preset", "preset": "claude_code"},
            setting_sources=["user", "project", "local"], add_dirs=[UPLOADS], max_buffer_size=64 << 20,
            stderr=lambda s: self.stderr.append(s) or self.stderr.__delitem__(slice(0, -20)), **ids))
        self.task = asyncio.create_task(self.run())

    def state(self):
        return {"live": True, "busy": self.busy, "mode": self.mode, "model": self.model,
                "effort": self.effort, "error": self.error,
                "tasks": len(self.tasks), "perms": [p["view"] for p in self.perms.values()],
                "partial": [{"mid": m, "text": t} for m, t in self.partial.items()]}

    def emit(self, ev, data):
        for q in list(self.subs):
            q.put_nowait((ev, data))

    def push(self):
        self.last = time.time()
        self.emit("state", self.state())
        if self.stale and not self.working():
            self.stop.set()  # the next message starts a process that uses the current account

    def working(self):
        return bool(self.busy or self.tasks or self.perms)

    async def run(self):
        try:
            await self.client.connect()
            self.ready.set_result(None)
            reader, stop = asyncio.create_task(self.read()), asyncio.create_task(self.stop.wait())
            await asyncio.wait({reader, stop}, return_when=asyncio.FIRST_COMPLETED)
            stop.cancel()
            if reader.done():
                reader.result()
            else:
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
        except Exception as e:
            log.exception("session %s failed", self.sid)
            self.error = clip(f"{e}\n" + "\n".join(self.stderr), 2000).strip()
            if not self.ready.done():
                self.ready.set_exception(e)
                self.ready.exception()
        finally:
            self.closed, self.busy = True, False
            for p in list(self.perms.values()):
                if not p["fut"].done():
                    p["fut"].cancel()
            self.perms.clear()
            self.tasks.clear()
            self.partial.clear()
            if LIVE.get(self.sid) is self:
                del LIVE[self.sid]
            self.emit("state", {**self.state(), "live": False})
            try:
                await self.client.disconnect()
            except Exception:
                log.exception("disconnect")

    async def read(self):
        async for m in self.client.receive_messages():
            self.last = time.time()
            if isinstance(m, StreamEvent):
                if m.parent_tool_use_id:
                    continue
                e = m.event
                if e.get("type") == "message_start":
                    self.mid = e["message"]["id"]
                    if not self.busy:
                        self.busy = True
                        self.push()
                elif e.get("type") == "content_block_delta" and e["delta"].get("type") == "text_delta":
                    self.partial[self.mid] = self.partial.get(self.mid, "") + e["delta"]["text"]
                    self.emit("delta", {"mid": self.mid, "text": e["delta"]["text"]})
                elif e.get("type") == "content_block_stop":
                    self.partial.pop(self.mid, None)  # the finished block arrives from the transcript
                    self.emit("blockend", {"mid": self.mid})
            elif isinstance(m, AssistantMessage) and m.parent_tool_use_id is None and not self.busy:
                self.busy = True
                self.push()
            elif isinstance(m, TaskStartedMessage):
                self.tasks.add(m.task_id)
                self.push()
            elif isinstance(m, TaskNotificationMessage) or (
                    isinstance(m, TaskUpdatedMessage) and m.patch.get("status") in TERMINAL_TASK_STATUSES):
                self.tasks.discard(m.task_id)
                self.push()
            elif isinstance(m, ResultMessage):
                if not self.subs:
                    UNSEEN.add(self.sid)
                self.busy = False
                self.partial.clear()
                stopped = (m.terminal_reason or "").startswith("aborted")
                self.error = None
                if m.is_error and not stopped:
                    self.error = clip(m.result or "\n".join(m.errors or []) or m.subtype, 2000)
                self.push()

    async def ask(self, name, inp, ctx):
        pid = secrets.token_hex(8)
        fut = asyncio.get_running_loop().create_future()
        # Questions and plans need their full text; everything else is shown whole too, since the
        # person must be able to see exactly what they approve.
        view = {"id": pid, "name": name, "input": inp, "title": ctx.title, "reason": ctx.decision_reason,
                "desc": ctx.description, "always": [describe(s) for s in ctx.suggestions]}
        self.perms[pid] = {"fut": fut, "view": view}
        self.push()
        try:
            a = await fut
        finally:
            self.perms.pop(pid, None)
            self.push()
        if a["decision"] == "deny":
            return PermissionResultDeny(message=a.get("message") or "Người dùng từ chối thao tác này.")
        new = dict(inp)
        if name == "AskUserQuestion":
            new["answers"] = a.get("answers") or {}
        if name == "ExitPlanMode":
            self.mode = "default"
        ups = [ctx.suggestions[a["which"]]] if a["decision"] == "always" else None
        for s in ups or []:
            if s.type == "setMode" and s.mode:
                self.mode = s.mode
        return PermissionResultAllow(updated_input=new, updated_permissions=ups)

    async def send(self, prompt):
        await self.ready
        self.busy, self.error = True, None
        self.push()
        if isinstance(prompt, str):
            return await self.client.query(prompt)

        async def one():
            yield {"type": "user", "message": {"role": "user", "content": prompt}, "parent_tool_use_id": None}
        await self.client.query(one())

    async def configure(self, mode, model, effort):
        await self.ready
        if mode is not None and mode != self.mode:
            await self.client.set_permission_mode(mode)
            self.mode = mode
        if model is not None and model != self.model:
            await self.client.set_model(model or None)
            self.model = model
        if effort is not None and effort != self.effort:
            # The SDK has no public call for this; the CLI takes it as a session-only setting.
            await self.client._query._send_control_request(
                {"subtype": "apply_flag_settings", "settings": {"effortLevel": effort or None}})
            self.effort = effort
        self.push()

    async def close(self):
        self.stop.set()
        await asyncio.gather(self.task, return_exceptions=True)


def describe(s):
    if s.type == "setMode":
        names = {"acceptEdits": "tự nhận sửa file", "plan": "chỉ lập kế hoạch", "auto": "tự động", "default": "hỏi quyền"}
        return f"chuyển sang chế độ “{names.get(s.mode, s.mode)}”"
    if s.type == "addDirectories":
        return "cho phép thư mục " + ", ".join(s.directories or [])
    rules = [r.tool_name + (f"({r.rule_content})" if r.rule_content else "") for r in s.rules or []]
    where = {"session": "trong session này", "localSettings": "lưu cho thư mục này",
             "projectSettings": "lưu cho project", "userSettings": "lưu cho mọi project"}.get(s.destination, "")
    return f"{dict(allow="cho phép", deny="từ chối", ask="luôn hỏi").get(s.behavior, s.type)} {', '.join(rules)} {where}".strip()


async def reaper(app):
    async def loop():
        while True:
            await asyncio.sleep(60)
            for l in list(LIVE.values()):
                if not l.busy and not l.tasks and not l.perms and not l.subs and time.time() - l.last > IDLE_CLOSE:
                    log.info("closing idle %s", l.sid)
                    await l.close()
    t = asyncio.create_task(loop())
    yield
    t.cancel()
    await drop_login()
    await asyncio.gather(*(l.close() for l in list(LIVE.values())))


# ---------- API ----------
def sid_of(req):
    sid = req.match_info["sid"]
    if not UUID.fullmatch(sid):
        raise err(400, "ID không hợp lệ")
    return sid


def opts(d):
    mode, model, effort, text = d.get("mode") or "default", d.get("model") or "", d.get("effort") or "", d.get("text")
    if mode not in MODES or model not in MODELS or effort not in EFFORTS:
        raise err(400, "Chế độ, model hoặc mức suy luận không hợp lệ")
    files = d.get("files") or []
    if not isinstance(files, list) or len(files) > MAX_FILES:
        raise err(400, f"Tối đa {MAX_FILES} file mỗi tin nhắn")
    if not isinstance(text, str) or not (text.strip() or files):
        raise err(400, "Tin nhắn trống")
    return with_files(text, files), mode, model, effort


async def start(live, text):
    LIVE[live.sid] = live
    try:
        await asyncio.wait_for(live.send(text), 90)
    except Exception as e:
        msg = live.error or str(e) or "hết thời gian chờ"
        await live.close()
        raise err(400, f"Không khởi động được Claude: {msg}")
    return {"sid": live.sid}


PINS = DATA / "pins.json"
LAST = {}  # transcript path -> (size, time of its last message)


def load_pins():
    try:
        return set(json.loads(PINS.read_text()))
    except (OSError, ValueError):
        return set()


def last_message(path, fallback):
    """When the conversation last moved, in ms. The file's own time also changes on a rename or a mere open."""
    size = os.path.getsize(path)
    if LAST.get(path, (None,))[0] != size:
        items = read_tail(path, 1)[0]
        ts = items[0].get("ts") if items else None
        at = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() * 1000 if ts else fallback
        LAST[path] = (size, int(at))
    return LAST[path][1]


async def pin(req):
    sid, on, pins = sid_of(req), (await body(req)).get("pinned"), load_pins()
    if on:
        pins.add(sid)
    else:
        pins.discard(sid)
    write_private(PINS, json.dumps(sorted(pins)))
    return web.json_response({"ok": True})


async def rename(req):
    sid, title = sid_of(req), (await body(req)).get("title")
    title = re.sub(r"\s+", " ", title).strip()[:200] if isinstance(title, str) else ""
    if not title:
        raise err(400, "Tên không được để trống")
    try:
        await asyncio.to_thread(rename_session, sid, title)
    except FileNotFoundError:
        raise err(404, "Session chưa có nội dung nên chưa đổi tên được") from None
    return web.json_response({"title": title})


async def sessions(req):
    def build():
        rows = []
        for s in list_sessions():
            cwd, p, at = s.cwd, transcript(s.session_id), s.last_modified
            try:
                at = last_message(p, at) if p else at
            except (OSError, ValueError):
                pass
            if not cwd:
                cwd = session_cwd(p) if p else None
            rows.append({"sid": s.session_id, "title": s.summary.split("<attached-files>")[0].strip()[:200] or "File đính kèm", "cwd": cwd, "at": at})
        return sorted(rows, key=lambda r: -r["at"]), external()
    rows, ext = await asyncio.to_thread(build)
    have = {r["sid"] for r in rows}
    for l in LIVE.values():
        if l.sid not in have:
            rows.insert(0, {"sid": l.sid, "title": "(session mới)", "cwd": l.cwd, "at": int(l.last * 1000)})
    pins = load_pins()
    for r in rows:
        l = LIVE.get(r["sid"])
        r["pinned"] = r["sid"] in pins
        r["done"] = r["sid"] in UNSEEN
        r["live"], r["busy"], r["ask"] = bool(l), bool(l and l.busy), bool(l and l.perms)
        if r["sid"] in ext:
            r["ext"] = ext[r["sid"]]["where"]
            r["busy"] = r["busy"] or ext[r["sid"]]["busy"]
    return web.json_response({"sessions": rows, "home": str(Path.home())})


async def stream(req):
    sid = sid_of(req)
    try:
        limit = min(max(int(req.query.get("limit", 200)), 1), 5000)
    except ValueError:
        raise err(400, "limit")
    if not transcript(sid) and sid not in LIVE:
        raise err(404, "Không tìm thấy session")
    UNSEEN.discard(sid)
    resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "X-Accel-Buffering": "no"})
    await resp.prepare(req)

    async def send(ev, data):
        await resp.write(f"event: {ev}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode())

    q, sub = asyncio.Queue(), None
    path, off, ext_last, beat, ext_at = None, None, None, time.time(), 0
    try:
        while True:
            path = path or transcript(sid)
            if off is None:
                items, off, more = await asyncio.to_thread(read_tail, path, limit) if path else ([], 0, False)
                await send("reset", {"items": items, "more": more})
            live = LIVE.get(sid)
            if live is not sub:
                if sub:
                    sub.subs.discard(q)
                if live:
                    live.subs.add(q)
                    await send("state", live.state())
                sub = live
            if time.time() - ext_at > 3:
                ext_at = time.time()
                if not authed(req):  # signed out elsewhere, or the password changed
                    break
                ext = (await asyncio.to_thread(external)).get(sid)
                if ext != ext_last:
                    await send("ext", ext)
                    ext_last = ext
            if path and os.path.exists(path):
                size = os.path.getsize(path)
                if size < off:
                    off = None
                    continue
                if size > off:
                    items, off = await asyncio.to_thread(read_from, path, off)
                    if items:
                        await send("items", items)
            try:
                ev, data = await asyncio.wait_for(q.get(), 0.4)
                await send(ev, data)
                while not q.empty():
                    await send(*q.get_nowait())
            except asyncio.TimeoutError:
                pass
            if time.time() - beat > 15:
                beat = time.time()
                await resp.write(b": ping\n\n")
    except (ConnectionResetError, asyncio.CancelledError):
        pass
    finally:
        if sub:
            sub.subs.discard(q)
    return resp


RECENT = {}  # send key -> task


def once(fn):
    """A phone that loses its connection mid-send retries with the same key; deliver the message once."""
    async def handler(req):
        d = await body(req)
        key = str(d.get("key") or secrets.token_hex(8))[:64]
        t = RECENT.get(key)
        if not t:
            t = RECENT[key] = asyncio.create_task(fn(req, d))
            while len(RECENT) > 200:
                RECENT.pop(next(iter(RECENT)))
        try:
            return web.json_response(await asyncio.shield(t))  # a dropped request must not stop the start
        except web.HTTPException:
            RECENT.pop(key, None)
            raise
    return handler


def chat_text(path):
    """The whole conversation as Markdown: what was asked and what Claude said, without tool calls."""
    out, who = [], None
    with open(path, "rb") as f:
        items = parse(f.read())
    for x in items:
        if x["t"] not in ("user", "text"):
            continue
        name = "Bạn" if x["t"] == "user" else "Claude"
        text = "\n\n".join(filter(None, [x["text"].strip(), *(f"[Đính kèm: {f['name']}]" for f in x.get("files", []))]))
        if name != who:
            out.append(f"## {name}")
            who = name
        out.append(text)
    return "\n\n".join(out) + "\n"


async def export(req):
    path = transcript(sid_of(req))
    if not path:
        raise err(404, "Không tìm thấy session")
    text = await asyncio.to_thread(chat_text, path)
    h = {"Content-Disposition": f'attachment; filename="claude-chat-{req.match_info["sid"][:8]}.md"'}
    return web.Response(text=text, content_type="text/markdown", headers=h)


START = asyncio.Lock()  # one process per session, even on a double tap


async def send_msg(req, d):
    sid = sid_of(req)
    await models()
    text, mode, model, effort = opts(d)
    async with START:
        live = LIVE.get(sid)
        if live and not live.closed:
            await live.configure(mode, model, effort)
            await live.send(text)
            return {"sid": sid}
        path = transcript(sid)
        if not path:
            raise err(404, "Không tìm thấy session")
        how = d.get("how")
        ext = external().get(sid)
        if ext and how not in ("fork", "force"):
            raise err(409, "Session đang mở ở nơi khác", where=ext["where"])
        cwd = await asyncio.to_thread(session_cwd, path)
        if not cwd or not os.path.isdir(cwd):
            raise err(400, f"Thư mục của session không còn: {cwd}")
        fork = how == "fork"
        return await start(Live(str(uuid.uuid4()) if fork else sid, cwd, mode, model, effort, resume=sid, fork=fork), text)


async def new(req, d):
    await models()
    text, mode, model, effort = opts(d)
    cwd = os.path.realpath(os.path.expanduser(str(d.get("cwd") or "~")))
    if not os.path.isdir(cwd):
        raise err(400, f"Không có thư mục {cwd}")
    return await start(Live(str(uuid.uuid4()), cwd, mode, model, effort), text)


def live_of(req):
    l = LIVE.get(sid_of(req))
    if not l:
        raise err(409, "Session này không chạy từ web")
    return l


async def interrupt(req):
    await live_of(req).client.interrupt()
    return web.json_response({"ok": True})


async def close(req):
    await live_of(req).close()
    return web.json_response({"ok": True})


async def settings(req):
    l, d = live_of(req), await body(req)
    if d.get("mode", "default") not in MODES or d.get("model", "") not in MODELS or d.get("effort", "") not in EFFORTS:
        raise err(400, "Không hợp lệ")
    try:
        await l.configure(d.get("mode"), d.get("model"), d.get("effort"))
    except Exception as e:
        raise err(400, f"Không đổi được: {e}")
    return web.json_response({"ok": True})


async def permission(req):
    l, d = live_of(req), await body(req)
    p = l.perms.get(d.get("id"))
    if not p or p["fut"].done():
        raise err(409, "Yêu cầu này đã được xử lý")
    if d.get("decision") not in ("allow", "always", "deny"):
        raise err(400, "Không hợp lệ")
    if d["decision"] == "always" and d.get("which") not in range(len(p["view"]["always"])):
        raise err(400, "Không hợp lệ")
    p["fut"].set_result(d)
    return web.json_response({"ok": True})


CATALOG = {"at": 0, "list": []}
CATALOG_LOCK = asyncio.Lock()


async def models():
    """The models Claude Code offers this account, asked again every hour. Sends no prompt."""
    async with CATALOG_LOCK:
        if time.time() - CATALOG["at"] < 3600:
            return CATALOG["list"]
        CATALOG["at"] = time.time() - 3540  # after a failure, retry in a minute
        c = ClaudeSDKClient(ClaudeAgentOptions(
            cwd=str(Path.home()), cli_path=CLI, setting_sources=["user"], strict_mcp_config=True))
        try:
            await asyncio.wait_for(c.connect(), 20)
            got = (await c.get_server_info() or {}).get("models") or []
            names = {m.get("resolvedModel"): m["displayName"] for m in got if m["value"] != "default"}
            CATALOG["list"] = [{
                "value": "" if m["value"] == "default" else m["value"],
                "name": names.get(m.get("resolvedModel"), m["displayName"]),
                "id": m.get("resolvedModel"), "older": bool(m.get("overflow")), "auto": bool(m.get("supportsAutoMode")),
                "efforts": m.get("supportedEffortLevels") or []} for m in got]
            MODELS.update(m["value"] for m in CATALOG["list"])
            CATALOG["at"] = time.time()
        except Exception:
            log.exception("could not list models")
        finally:
            try:
                await c.disconnect()
            except Exception:
                log.exception("disconnect")
        return CATALOG["list"]


async def get_models(req):
    return web.json_response(await models())


# ---------- Claude account ----------
# Claude Code keeps one sign-in per user on this machine, shared by the terminal, IDE extensions and this app.
LOGIN = None  # the sign-in in progress: {"id", "url", "proc", "at"}
ACCOUNT_LOCK = asyncio.Lock()
LOGIN_URL = re.compile(r"https://(?:claude\.ai|claude\.com|platform\.claude\.com|console\.anthropic\.com)/\S+")
# These win over a stored sign-in, so changing accounts here would have no effect.
OVERRIDES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK",
             "CLAUDE_CODE_USE_VERTEX")


async def claude_auth(*args):
    if not CLI:
        raise err(400, "Không tìm thấy lệnh claude trên máy chủ")
    # BROWSER: the link is for the person's own device, so nothing should open on the server.
    return await asyncio.create_subprocess_exec(
        CLI, "auth", *args, env={**os.environ, "BROWSER": "true"}, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)


async def finish(proc, secs):
    try:
        return (await asyncio.wait_for(proc.communicate(), secs))[0].decode(errors="replace")
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise err(400, "Claude Code không phản hồi, bạn thử lại sau") from None


async def auth_status():
    text = await finish(await claude_auth("status"), 30)
    try:
        return json.loads(text)
    except ValueError:
        log.warning("unreadable auth status")
        raise err(400, "Không đọc được trạng thái đăng nhập của Claude Code") from None


async def drop_login():
    global LOGIN
    old, LOGIN = LOGIN, None
    if old and old["proc"].returncode is None:
        old["proc"].kill()
        await old["proc"].wait()


async def account_changed():
    """Processes keep the account they started with: end the idle ones now and the others once they finish."""
    USAGE.update(at=0, data=None)
    CATALOG["at"] = 0
    for l in list(LIVE.values()):
        l.stale = True
        if not l.working():
            await l.close()


async def account(req):
    d = await auth_status()
    if LOGIN and (LOGIN["proc"].returncode is not None or time.time() - LOGIN["at"] > 900):
        await drop_login()
    return web.json_response({
        "loggedIn": bool(d.get("loggedIn")), "method": d.get("authMethod"), "email": d.get("email"),
        "org": d.get("orgName"), "plan": d.get("subscriptionType"),
        "override": next((k for k in OVERRIDES if os.environ.get(k)), None),
        "working": sum(l.working() for l in LIVE.values()), "elsewhere": len(external()),
        "login": {"id": LOGIN["id"], "url": LOGIN["url"]} if LOGIN else None})


async def account_login(req):
    """Starts a sign-in and returns its link. The current account stays until a code is accepted."""
    global LOGIN
    async with ACCOUNT_LOCK:
        await drop_login()
        p, seen = await claude_auth("login"), ""
        try:
            end = time.time() + 30
            while not (m := LOGIN_URL.search(seen)) or "\n" not in seen[m.start():]:
                chunk = await asyncio.wait_for(p.stdout.read(4096), max(0.1, end - time.time()))
                if not chunk:
                    break
                seen += chunk.decode(errors="replace")
        except asyncio.TimeoutError:
            m = None
        if not m:
            if p.returncode is None:
                p.kill()
            await p.wait()
            log.warning("sign-in gave no link: %s", clip(seen, 500))
            raise err(400, "Claude Code không đưa ra link đăng nhập. Hãy thử `claude update` trên máy chủ.")
        LOGIN = {"id": secrets.token_hex(8), "url": m[0], "proc": p, "at": time.time()}
        return web.json_response({"id": LOGIN["id"], "url": LOGIN["url"]})


async def account_code(req):
    d = await body(req)
    code = d.get("code")
    code = re.sub(r"\s+", "", code) if isinstance(code, str) else ""
    if not code or len(code) > 4096 or not code.isprintable():
        raise err(400, "Mã không hợp lệ", again=True)
    async with ACCOUNT_LOCK:
        if not LOGIN or LOGIN["id"] != d.get("id") or LOGIN["proc"].returncode is not None:
            raise err(409, "Lượt đăng nhập này đã hết hạn, hãy lấy link mới")
        p, seen = LOGIN["proc"], ""
        p.stdin.write(code.encode() + b"\n")  # never logged
        end = time.time() + 60
        while time.time() < end:
            try:
                chunk = await asyncio.wait_for(p.stdout.read(4096), max(0.1, end - time.time()))
            except asyncio.TimeoutError:
                break
            if not chunk:
                break
            seen += chunk.decode(errors="replace")
            if "full code" in seen:  # Claude Code keeps waiting for another try
                raise err(400, "Mã chưa đủ. Hãy chép toàn bộ, gồm cả dấu # ở giữa.", again=True)
            if "Couldn't log in" in seen:
                break
        try:
            ok = await asyncio.wait_for(p.wait(), 5) == 0
        except asyncio.TimeoutError:
            ok = False
        await drop_login()
        if not ok or not (await auth_status()).get("loggedIn"):
            log.warning("Claude sign-in failed")
            raise err(400, "Claude không nhận mã này: mã sai, đã hết hạn hoặc đã dùng rồi. Hãy lấy link mới.")
        log.info("Claude account changed")
        await account_changed()
    return web.json_response({"ok": True})


async def account_cancel(req):
    async with ACCOUNT_LOCK:
        await drop_login()
    return web.json_response({"ok": True})


async def account_logout(req):
    async with ACCOUNT_LOCK:
        await drop_login()
        p = await claude_auth("logout")
        out = await finish(p, 60)
        if p.returncode:
            log.warning("Claude sign-out failed: %s", clip(out, 500))
            raise err(400, "Claude Code không đăng xuất được")
        log.info("Claude account signed out")
        await account_changed()
    return web.json_response({"ok": True})


# ---------- usage ----------
USAGE = {"at": 0, "data": None}
USAGE_LOCK = asyncio.Lock()


async def usage(req):
    """Plan limits as Claude Code's own /usage reports them. Sends no prompt."""
    age = 20 if req.query.get("fresh") else 120
    async with USAGE_LOCK:
        if time.time() - USAGE["at"] > age:
            USAGE["at"] = time.time()
            c = ClaudeSDKClient(ClaudeAgentOptions(
                cwd=str(Path.home()), cli_path=CLI, setting_sources=["user"], strict_mcp_config=True))
            try:
                await asyncio.wait_for(c.connect(), 20)
                # No public SDK call for this one either.
                u = await asyncio.wait_for(c._query._send_control_request({"subtype": "get_usage"}), 20)
                r = u.get("rate_limits") or {}
                if r.get("limits") is not None:
                    USAGE["data"] = {"plan": u.get("subscription_type"), "at": time.time(), "limits": [{
                        "kind": x.get("kind"), "group": x.get("group"),
                        "name": ((x.get("scope") or {}).get("model") or {}).get("display_name"),
                        "percent": x.get("percent") or 0, "resets": x.get("resets_at")} for x in r["limits"]]}
            except Exception:
                log.exception("could not read usage")
            finally:
                try:
                    await c.disconnect()
                except Exception:
                    log.exception("disconnect")
        return web.json_response(USAGE["data"] or {"limits": [], "at": None})


SCANNED = {}  # transcript path -> {"off": bytes read, "rows": {message id: (time, model, new input, cache read, output)}}
SCAN_LOCK = asyncio.Lock()


def scan(path):
    """Token use per API message in one transcript, reading only what was appended since last time."""
    size = os.path.getsize(path)
    f = SCANNED.get(path)
    if not f or size < f["off"]:
        f = SCANNED[path] = {"off": 0, "rows": {}}
    if size == f["off"]:
        return f["rows"]
    with open(path, "rb") as h:
        h.seek(f["off"])
        for line in h:
            if not line.endswith(b"\n"):
                break
            f["off"] += len(line)
            if b'"usage"' not in line or b'"assistant"' not in line:
                continue
            try:
                d = json.loads(line)
                m = d["message"]
                u, mid, model = m["usage"], m["id"], m["model"]
                at = datetime.datetime.fromisoformat(d["timestamp"].replace("Z", "+00:00")).timestamp()
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if d.get("type") != "assistant" or model.startswith("<"):
                continue
            # A message spans several lines; the last one has its final counts.
            f["rows"][mid] = (at, model, (u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0),
                              u.get("cache_read_input_tokens") or 0, u.get("output_tokens") or 0)
    return f["rows"]


def total(rows):
    rows = list(rows)
    return [sum(r[i] for r in rows) for i in (2, 3, 4)]


def count_tokens(sid, since):
    root, oldest, rows = CLAUDE_DIR / "projects", min(since), {}
    for p in [*glob.glob(f"{root}/*/*.jsonl"), *glob.glob(f"{root}/*/*/subagents/**/*.jsonl", recursive=True)]:
        try:
            if os.path.getmtime(p) >= oldest:
                rows.update(scan(p))  # by message id, so a forked session is not counted twice
        except OSError:
            continue
    out = {"windows": [total(r for r in rows.values() if r[0] >= s) for s in since], "models": {}, "session": None}
    for m in {r[1] for r in rows.values() if r[0] >= oldest}:
        out["models"][m] = total(r for r in rows.values() if r[0] >= oldest and r[1] == m)
    main = transcript(sid) if sid else None
    if main:
        mine = dict(scan(main))
        last = max(mine.values(), default=None)
        for p in glob.glob(f"{main[:-6]}/subagents/**/*.jsonl", recursive=True):
            mine.update(scan(p))
        out["session"] = total(mine.values())
        out["context"] = {"used": last[2] + last[3] + last[4]} if last else None
    return out


async def tokens(req):
    sid = req.query.get("sid") or None
    try:
        since = [float(x) for x in req.query["since"].split(",")][:5]
    except (KeyError, ValueError):
        raise err(400, "since") from None
    if sid and not UUID.fullmatch(sid):
        raise err(400, "ID không hợp lệ")
    since = [max(s, time.time() - 32 * 86400) for s in since]
    async with SCAN_LOCK:
        out = await asyncio.to_thread(count_tokens, sid, since)
    live = LIVE.get(sid)
    if live and not live.closed:
        try:
            c = await asyncio.wait_for(live.client.get_context_usage(), 8)
            out["context"] = {"used": c["totalTokens"], "max": c["maxTokens"]}
        except Exception as e:
            log.info("no live context usage: %r", e)
    return web.json_response(out)


async def dirs(req):
    p = os.path.expanduser(req.query.get("path", "") or "~/")
    base, pre = os.path.split(p)
    try:
        out = sorted(e.path for e in os.scandir(base or "/")
                     if e.is_dir() and e.name.startswith(pre) and (pre.startswith(".") or not e.name.startswith(".")))
    except OSError:
        out = []
    return web.json_response(out[:50])


async def index(req):
    return web.FileResponse(HERE / "static" / "index.html")


def make_app():
    UPLOADS.mkdir(mode=0o700, parents=True, exist_ok=True)
    app = web.Application(middlewares=[guard], client_max_size=2 << 20)
    app.on_response_prepare.append(headers)
    app.cleanup_ctx.append(reaper)
    s = "/api/sessions/{sid}"
    app.add_routes([
        web.get("/", index), web.post("/api/login", login), web.post("/api/logout", logout),
        web.get("/api/sessions", sessions), web.post("/api/new", once(new)), web.get("/api/dirs", dirs), web.get("/api/models", get_models),
        web.get("/api/account", account), web.post("/api/account/login", account_login),
        web.post("/api/account/code", account_code), web.post("/api/account/cancel", account_cancel),
        web.post("/api/account/logout", account_logout),
        web.get("/api/usage", usage), web.get("/api/tokens", tokens),
        web.post("/api/upload", upload), web.get("/api/files/{fid}", get_file),
        web.get(s + "/stream", stream), web.get(s + "/export", export), web.post(s + "/send", once(send_msg)), web.post(s + "/interrupt", interrupt),
        web.post(s + "/close", close), web.post(s + "/pin", pin), web.post(s + "/rename", rename), web.post(s + "/settings", settings), web.post(s + "/permission", permission),
        web.static("/static", HERE / "static"),
    ])
    return app


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8888)
    ap.add_argument("--set-password", action="store_true")
    a = ap.parse_args()
    if a.set_password:
        pw = getpass.getpass("Mật khẩu mới (ít nhất 12 ký tự): ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\n")
        if len(pw) < 12:
            sys.exit("Mật khẩu phải có ít nhất 12 ký tự.")
        if sys.stdin.isatty() and getpass.getpass("Nhập lại: ") != pw:
            sys.exit("Hai lần nhập không khớp.")
        set_password(pw)
        (DATA / "initial-password.txt").unlink(missing_ok=True)
        print("Đã đổi mật khẩu; mọi thiết bị phải đăng nhập lại.")
        sys.exit(0)
    if not (DATA / "password.json").exists():
        pw = secrets.token_urlsafe(15)
        set_password(pw)
        write_private(DATA / "initial-password.txt", pw + "\n")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    web.run_app(make_app(), host=a.host, port=a.port, access_log=None, shutdown_timeout=3)
