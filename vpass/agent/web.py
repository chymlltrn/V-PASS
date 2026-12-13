"""Authenticated local endpoints. POST bodies keep searches out of URLs."""

from pathlib import Path
from fastapi import Depends, Request, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from starlette.concurrency import run_in_threadpool
from vpass.workflow.service import Conflict
from vpass.library.search import search, dictionary, status, page
from .plan import routes, candidates, FORMATS, SOURCES
from .workflow import Lab
from .report import report, comparison


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    q: str = Field(default="", max_length=180)
    source: str = ""
    doc: str = ""
    pg: int = 1
    fmt: str = "csv"
    spec: dict = Field(default_factory=dict)
    sha: str = ""
    jid: str = ""
    ids: list[str] = Field(default_factory=list, max_length=10)
    stage: str = ""
    binding: str = ""
    approve: StrictBool = True
    comparable: StrictBool = False


def mount(app, service, identity):
    lab = Lab(service)
    app.state.lab = lab

    @app.get("/lab", response_class=HTMLResponse)
    def lab_page():
        return (Path(__file__).parents[1] / "server/static/lab.html").read_text("utf8")

    @app.post("/api/lab/file")
    async def intake(req: Request, role=Depends(identity)):
        if role != "analyst" or service.mode != "research":
            raise PermissionError()
        fmt = req.headers.get("X-File-Type", "").lower()
        if fmt not in FORMATS:
            raise ValueError("不支持的格式")
        buf = bytearray()
        async for b in req.stream():
            if len(buf) + len(b) > 96 * 1024**2:
                raise HTTPException(413, "文件超过 96 MiB")
            buf.extend(b)
        return await run_in_threadpool(lab.add, role, bytes(buf), fmt)

    @app.post("/api/lab/{action}")
    def invoke(action: str, m: Message, role=Depends(identity)):
        if action == "status":
            return dict(**status(), routes=routes(), formats=FORMATS, sources_allowed=SOURCES, role=role)
        if action == "books":
            return search(m.q, m.doc)
        if action == "page":
            return page(m.doc, m.pg)
        if action == "fields":
            return dictionary(m.q, m.source)
        if action == "recommend":
            return candidates(m.q)
        if action == "demo":
            return lab.add(role, None, m.fmt, m.q)
        if action == "compare":
            if not m.comparable or len(set(m.ids)) != len(m.ids):
                raise ValueError("请确认来源可比性")
            return HTMLResponse(comparison([lab.verified(jid) for jid in m.ids]))
        if action == "history":
            return lab.history(m.jid)
        if action == "propose":
            return lab.propose(role, m.sha, m.fmt, m.spec)
        if action == "gate":
            try:
                return lab.gate(role, m.jid, m.stage, m.binding, m.approve)
            except (ArithmeticError, RuntimeError) as ex:
                raise ValueError("计算未收敛，请复核有效样本、共线性、研究设计与模型诊断") from ex
        if action in ("brief", "report", "verify", "numbers"):
            j = lab.verified(m.jid)
            if action == "verify":
                return {"verified": True, "hash": j["result_hash"]}
            if action == "numbers":
                return dict(
                    id=j["id"],
                    demo=j["demo"],
                    result=j["result"],
                    result_hash=j["result_hash"],
                    plan_hash=j["plan_hash"],
                )
            from vpass.workflow.overview import attachment

            body = report(j)
            return HTMLResponse(body, headers=attachment(body, j["id"]))
        raise HTTPException(404, "未支持的操作")
