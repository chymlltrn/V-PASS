"""Opt-in, single-worker development site. Never mount a production project."""

import hashlib
from dataclasses import asdict
from pathlib import Path
from urllib.parse import unquote
import io
import json
import os
import re
import tempfile
import threading

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field, ConfigDict

from .accounts import Accounts
from .store import ROOT, MAX_DOC, MAX_INPUT, DriveError, cards, card_text, kind, check_card, outside, linked

HERE = Path(__file__).parent
COOKIE = "vpass_dev_sid"
STAMP = "开发验证 · 允许同一账号模拟多角色 · 不作正式签发"
PAGES = ("/", "/dashboard", "/lab", "/batch")


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(max_length=32)
    password: str = Field(default="", max_length=128)
    code: str = Field(default="", max_length=80)
    op: str = ""


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str
    revision: int
    sha256: str
    target: str


def transfer_url(value):
    if value and not re.fullmatch(
        r"https://drive\.google\.com/drive/(?:u/[0-9]+/)?folders/[A-Za-z0-9_-]{10,160}", value
    ):
        raise DriveError("中转入口须为 Google Drive 普通文件夹地址。")
    return value


def development_folder(path, drive):
    path = outside(path)
    if path.is_relative_to(drive.root) or drive.root.is_relative_to(path):
        raise DriveError("开发项目与资料盘必须分开存放。")
    marker = path / ".vpass-development-only"
    if not any(path.iterdir()):
        marker.write_text("dev-1", "ascii")
    if not marker.is_file() or marker.read_text("ascii") != "dev-1":
        raise DriveError("请选择新的开发项目目录，不能使用已有研究项目。")
    if any(linked(p) for p in path.iterdir()):
        raise DriveError("开发目录不允许链接。")
    return path


def work_page(lab):
    name = "lab.html" if lab else "index.html"
    html = (ROOT / "vpass" / "server" / "static" / name).read_text("utf8")

    # Keep the audited engine, source templates and signed examples unchanged.
    def replace(a, b):
        nonlocal html
        if html.count(a) != 1:
            raise RuntimeError("工作台模板已变更，请检查团队版适配。")
        html = html.replace(a, b)

    bar = (
        '<div style="background:#ffedcd;color:#683c13;text-align:center;padding:7px;font-size:13px"><a href="/team" style="color:#064c57;font-weight:700">← 团队资料库</a>　'
        + STAMP
        + '　<a href="/team#exit" style="color:#064c57">退出登录</a></div>'
    )
    replace("<body>", "<body>" + bar)
    if lab:
        replace("if(mode==='demo')await login();else show('login')", "await login()")
        replace("html('identity',mode==='demo'?", "html('identity',true?")
        replace("if(mode==='demo'){$('role').value=token;", "{$('role').value=token;")
        replace("core:'方法教材', '':'全部书籍'", "'':'全部资料',core:'方法教材'")
        replace("fields:'十库字段'", "fields:'字段字典'")
        replace("books:'教材全文'", "books:'教材与知识'")
    else:
        replace("if(mode==='demo'){\n  $('who')", "{\n  $('who')")
        replace(
            """}else{$('who').innerHTML='<span class="tag">'+roles[role]+'</span><button id="logout">退出</button>';$('logout').onclick=()=>location.reload()}""",
            "}",
        )
        replace(
            "$('mode').textContent='● 本机 · 研究项目';show('unlock')",
            "$('mode').textContent='● 开发验证';token='analyst';await boot()",
        )
    snippet = (HERE / "select.html").read_text("utf8").replace("__LAB__", "true" if lab else "false")
    replace("</body>", snippet + "</body>")
    return html


def site(project, library, transfer="", host="127.0.0.1", tls=False):
    from vpass.server.app import create_app
    from vpass.workflow.service import init_auth
    from vpass.library.search import BASE

    if BASE != library.cache.resolve():
        raise DriveError("请通过 python -m team 单独启动团队服务。")
    transfer = transfer_url(transfer)
    if not tls and host != "127.0.0.1":
        raise DriveError("远程访问需要配置机构 HTTPS 服务。")
    drive = library.drive
    project = development_folder(project, drive)
    auth = Accounts(project)
    sandbox = project / "development"
    keyfile = project / "service.key"
    if not keyfile.exists():
        tokens = init_auth(sandbox)
        with keyfile.open("x", encoding="ascii") as f:
            json.dump(tokens, f)
    tokens = json.loads(keyfile.read_text("ascii"))
    core = create_app(sandbox, "research")
    for m in core.user_middleware:
        if m.cls is TrustedHostMiddleware:
            m.kwargs["allowed_hosts"] = [host]
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    app.state.accounts = auth
    index, lab = work_page(False), work_page(True)
    upload_lock = threading.Lock()

    @app.middleware("http")
    async def guard(req: Request, call):
        path = req.url.path
        method = req.method
        if req.url.hostname != host or (req.url.scheme == "https") != tls:
            return Response(status_code=403)
        if method not in ("GET", "HEAD"):
            if req.headers.get("origin") != str(req.base_url).rstrip("/"):
                return Response(status_code=403)
            if path.startswith("/team/") and req.headers.get("x-vpass") != "team":
                return Response(status_code=403)
            if (
                path.startswith("/team/")
                and path != "/team/publish"
                and (
                    not req.headers.get("content-length", "").isdigit()
                    or int(req.headers["content-length"]) > 8192
                )
            ):
                return Response(status_code=413)
        token = req.cookies.get(COOKIE)
        who = auth.session(token)
        public = (method == "GET" and path in ("/team", "/team/me")) or (
            method == "POST" and path == "/team/login"
        )
        if not who and not public:
            if path in PAGES:
                return RedirectResponse("/team", 303)
            return JSONResponse({"detail": "请重新登录团队网站。"}, 401)
        req.state.who = who
        role = req.headers.get("authorization", "").removeprefix("Bearer ")
        if path.startswith("/api/"):
            if role not in tokens and path != "/api/health":
                return Response(status_code=403)
            if role in tokens:
                headers = [(k, v) for k, v in req.scope["headers"] if k.lower() != b"authorization"]
                req.scope["headers"] = headers + [(b"authorization", ("Bearer " + tokens[role]).encode())]
        try:
            response = await call(req)
            if who and path.startswith("/api/") and method == "POST" and response.status_code < 400:
                route = req.scope.get("route")
                auth.log(who[0], role + " " + getattr(route, "path", "/api"))
            if path == "/api/lab/numbers" and response.status_code == 200:
                numbers = json.loads(b"".join([chunk async for chunk in response.body_iterator]))
                response = JSONResponse(dict(**numbers, development_only=True, notice=STAMP))
            if (
                response.status_code == 200
                and response.headers.get("content-type", "").startswith("text/html")
                and path.startswith("/api/")
            ):
                raw = b"".join([chunk async for chunk in response.body_iterator]).decode("utf8")
                raw = raw.replace("<title>", "<title>【开发验证】", 1)
                raw = re.sub(
                    r"<body\b[^>]*>",
                    lambda m: m[0]
                    + '<div style="padding:12px;border:2px solid #944522;color:#853912">'
                    + STAMP
                    + "</div>",
                    raw,
                    count=1,
                    flags=re.I,
                )
                response = HTMLResponse(
                    raw,
                    headers={
                        k: v
                        for k, v in response.headers.items()
                        if k.lower() not in ("content-length", "content-type")
                    },
                )
        except Exception:
            return JSONResponse({"detail": "操作未完成。请检查共享盘访问和文件格式。"}, 500)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": "default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            }
        )
        return response

    @app.exception_handler(PermissionError)
    async def denied(req, exc):
        return JSONResponse({"detail": "账号、密码、初始化码或操作权限不匹配。"}, 403)

    @app.exception_handler(DriveError)
    async def rejected(req, exc):
        return JSONResponse({"detail": str(exc)[:120]}, 409)

    @app.exception_handler(RequestValidationError)
    async def invalid(req, exc):
        return JSONResponse({"detail": "请核对输入格式。"}, 422)

    @app.get("/team", response_class=HTMLResponse)
    def portal():
        return (HERE / "portal.html").read_text("utf8")

    @app.get("/team/me")
    def me(req: Request):
        who = req.state.who
        return {"user": who, "setup": bool(auth.setup), "transfer": transfer if who else ""}

    @app.post("/team/login")
    def login(body: Credentials, req: Request):
        token = auth.login(body.name, body.password, body.code)
        auth.logout(req.cookies.get(COOKIE))
        result = JSONResponse({"ok": True})
        result.set_cookie(COOKIE, token, httponly=True, secure=tls, samesite="strict", max_age=28800)
        return result

    @app.post("/team/logout")
    def logout(req: Request):
        auth.logout(req.cookies.get(COOKIE))
        result = JSONResponse({"ok": True})
        result.delete_cookie(COOKIE)
        return result

    @app.get("/team/accounts")
    def members(req: Request):
        if not req.state.who[1]:
            raise PermissionError
        return {"members": auth.users(), "recent": auth.recent()}

    @app.post("/team/accounts")
    def change(req: Request, body: Credentials):
        auth.change(req.state.who, body.name, body.password, body.op)
        return {"ok": True}

    @app.get("/team/list")
    def listing():
        entries = cards()
        items = []
        for r in drive.latest():
            card = entries.pop(r.id, None)
            status = "一致" if card == r.card else ("有差异" if card else "未登记")
            items.append(dict(**asdict(r), catalog=status, indexed=library.indexed.get(r.id) == r.sha256))
        return {"items": items, "missing": list(entries)}

    @app.get("/team/history/{code}")
    def history(code: str):
        releases = [drive.get(code, n) for n in drive.revisions(code)]
        return [
            dict(**asdict(rec), relative=drive.content(rec).relative_to(drive.root).as_posix())
            for rec in releases
        ]

    @app.get("/team/text/{code}/{revision}")
    def read_text_version(code: str, revision: int):
        if kind(code) not in ("KB", "DD"):
            raise PermissionError
        r = drive.get(code, revision)
        if r.format not in ("md", "txt", "csv") or r.size > 1024**2:
            raise DriveError("仅支持编辑 1 MiB 内的知识文本和字典。")
        buffer = io.BytesIO()
        drive.verify(r, buffer, 1024**2)
        data = buffer.getvalue()
        return {
            "text": data.decode("utf-8-sig"),
            "bom": data.startswith(b"\xef\xbb\xbf"),
            "crlf": b"\r\n" in data,
            "sha256": r.sha256,
        }

    @app.get("/team/card/{code}")
    def card(code: str):
        revisions = drive.revisions(code)
        if not revisions:
            raise DriveError("没有已发布版本。")
        text = card_text(drive.get(code, revisions[0]).card)
        return Response(
            text,
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{code}.json"'},
        )

    @app.post("/team/index")
    def refresh(req: Request):
        library.refresh()
        auth.log(req.state.who[0], "刷新索引")
        return {"ok": True}

    @app.put("/team/publish")
    async def publish(req: Request):
        code = req.headers.get("x-id", "")
        expected = req.headers.get("x-version", "")
        fmt = req.headers.get("x-format", "")
        title = unquote(req.headers.get("x-title", ""), errors="strict")
        if not re.fullmatch("[0-9]{1,6}", expected):
            raise DriveError("需要上一个版次。")
        check_card({"id": code, "revision": int(expected) + 1, "format": fmt})
        limit = 2 * 1024**3 if kind(code) == "DS" else MAX_DOC
        supplied = req.headers.get("x-sha256", "")
        if supplied and not re.fullmatch("[a-f0-9]{64}", supplied):
            raise DriveError("中转指纹须为 64 位 SHA-256。")
        if not upload_lock.acquire(blocking=False):
            raise DriveError("有人正在发布，请稍后刷新。")
        try:
            with tempfile.TemporaryDirectory(dir=drive.root, prefix=".incoming-") as tmp:
                path = Path(tmp) / ("upload." + fmt)
                h = hashlib.sha256()
                with path.open("xb") as file:
                    async for block in req.stream():
                        if file.tell() + len(block) > limit:
                            raise HTTPException(413, "超出大小限制。资料上限 256 MiB，数据上限 2 GiB。")
                        h.update(block)
                        await run_in_threadpool(file.write, block)
                if supplied and supplied != h.hexdigest():
                    raise DriveError("中转指纹不匹配，请重新核对文件。")
                if auth.session(req.cookies.get(COOKIE)) != req.state.who:
                    raise PermissionError
                rec = await run_in_threadpool(drive.publish, code, title, path, int(expected), h.hexdigest())
                auth.log(req.state.who[0], f"发布 {code} v{rec.revision}")
            if kind(code) != "DS":
                try:
                    await run_in_threadpool(library.refresh, kind(code))
                except Exception:
                    return {"note": "版本已发布，索引未更新。请检查后点击刷新索引。"}
            return {"note": f"{code} v{rec.revision} 已发布。"}
        finally:
            upload_lock.release()

    @app.post("/team/import")
    def intake(req: Request, body: Selection):
        if kind(body.id) != "DS" or body.target not in ("lab", "vaccine"):
            raise DriveError("请指定研究数据和工作台。")
        rec = drive.get(body.id, body.revision)
        if rec.sha256 != body.sha256:
            raise DriveError("版本指纹已变化，请重新确认。")
        buffer = io.BytesIO()
        drive.verify(rec, buffer, MAX_INPUT)
        try:
            if body.target == "lab":
                result = core.state.lab.add("analyst", buffer.getvalue(), rec.format)
            else:
                result = core.state.service.ingest("analyst", "data." + rec.format, buffer.getvalue())
        except Exception as exc:
            raise DriveError("导入失败，请核查工作台支持的文件格式、字段和数据结构。") from exc
        auth.log(req.state.who[0], f"导入 {body.target} {rec.id} v{rec.revision} {rec.sha256}")
        return result

    @app.get("/lab", response_class=HTMLResponse)
    def lab_page():
        return lab

    @app.get("/", response_class=HTMLResponse)
    @app.get("/dashboard", response_class=HTMLResponse)
    @app.get("/batch", response_class=HTMLResponse)
    def main_page():
        return index

    app.mount("/", core)
    return app
