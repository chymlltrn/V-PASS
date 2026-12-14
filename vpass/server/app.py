"""V-PASS V3.2 local HTTP boundary. No arbitrary query, model or filesystem endpoints."""

import sqlite3
from pathlib import Path
from fastapi import FastAPI, Request, HTTPException, Depends
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from typing import Literal
from vpass.workflow.service import StudyService, Conflict, resolve_query, K
from vpass.data_engine.directory import search
from vpass import __version__


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Question(Fields):
    query: str = Field(min_length=2, max_length=180)


class Lesson(Fields):
    code: str = Field(min_length=1, max_length=24)
    remove: StrictBool


class Draft(Question):
    dataset_id: str = Field(min_length=1, max_length=128)
    source_sha: str = Field(pattern=r"^[a-f0-9]{64}$")
    context_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    revision: int | None = Field(default=None, ge=1)


class Cursor(Fields):
    context_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    revision: int = Field(ge=1)


class Confirmation(Cursor):
    binding: str = Field(pattern=r"^[a-f0-9]{64}$")


class Proposal(Fields):
    dataset_id: str
    source_sha: str = Field(pattern=r"^[a-f0-9]{64}$")
    vaccine_id: str
    outcome_id: str
    filters: dict = Field(default_factory=dict)


class Vote(Fields):
    run_id: str
    stage: Literal["PROTOCOL_REVIEW", "RESULT_REVIEW"]
    approve: StrictBool
    binding: str = Field(pattern=r"^[a-f0-9]{64}$")


class Family(Fields):
    dataset_id: str
    source_sha: str = Field(pattern=r"^[a-f0-9]{64}$")
    vaccines: list[str] = Field(min_length=1, max_length=32)
    outcomes: list[str] = Field(min_length=1, max_length=64)
    filters: dict = Field(default_factory=dict)


class FamilyVote(Fields):
    action: Literal["approve", "reject", "resume", "sign", "decline"]
    binding: str = Field(pattern=r"^[a-f0-9]{64}$")


def create_app(data_dir=None, mode="demo"):
    service = StudyService(data_dir or Path.home() / ".vpass-v3.2" / mode, mode)
    app = FastAPI(title="V-PASS V3.2", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.service = service
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])

    @app.middleware("http")
    async def boundary(req, call):
        origin = req.headers.get("origin")
        if origin and origin != str(req.base_url).rstrip("/"):
            return JSONResponse({"detail": "只允许同源操作"}, 403)
        if req.method == "POST" and int(req.headers.get("content-length", "0") or 0) > (
            96 * 1024 * 1024
            if req.url.path in ("/api/datasets/import", "/api/lab/file", "/api/longitudinal/propose")
            else 32768
        ):
            return JSONResponse({"detail": "请求过大，请先在域内投影字段"}, 413)
        response = await call(req)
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
        return JSONResponse({"detail": "身份或工作区策略不允许该操作"}, 403)

    @app.exception_handler(Conflict)
    async def conflict(req, exc):
        return JSONResponse({"detail": str(exc)}, 409)

    @app.exception_handler(RequestValidationError)
    async def invalid(req, exc):
        return JSONResponse({"detail": "参数不完整或包含未获支持的选项"}, 422)

    @app.exception_handler(ValueError)
    async def invalid_data(req, exc):
        msg = (
            str(exc)
            if mode == "demo" or str(exc)[:1].isalpha() and not str(exc).isascii()
            else "输入格式或分析条件不符合要求"
        )
        return JSONResponse({"detail": msg[:140]}, 422)

    @app.exception_handler(ArithmeticError)
    def invalid_model(req, exc):
        return JSONResponse({"detail": "统计计算不稳定，请复核模型条件"}, 422)

    @app.exception_handler(sqlite3.Error)
    async def sql_error(req, exc):
        return JSONResponse({"detail": "数据源校验失败，请在本地确认数据格式及状态"}, 409)

    def identity(req: Request):
        service.check_mode()
        auth = req.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            raise PermissionError()
        return service.role(auth[7:])

    from vpass.agent.web import mount

    mount(app, service, identity)

    @app.get("/batch", response_class=HTMLResponse)
    @app.get("/dashboard", response_class=HTMLResponse)
    @app.get("/", response_class=HTMLResponse)
    def home():
        return (Path(__file__).parent / "static/index.html").read_text("utf8")

    if mode == "demo":

        @app.get("/samples/dashboard.html", response_class=HTMLResponse)
        @app.get("/samples/index.html", response_class=HTMLResponse)
        @app.get("/samples/lab.html", response_class=HTMLResponse)
        def samples(req: Request):
            name = req.url.path.rsplit("/", 1)[-1]
            file = Path(__file__).parents[2] / "docs" / name
            if not file.is_file():
                raise HTTPException(404, "当前安装缺少合成示例")
            return file.read_text("utf8")

    @app.get("/api/health")
    def health():
        remote_demo = (
            mode == "demo"
            and harness.adviser.allow_remote_demo
            and harness.adviser.provider in {"openai", "responses", "anthropic", "deepseek"}
            and harness.adviser.status(mode) == "configured"
        )
        return dict(version=__version__, mode=mode, local_only=not remote_demo, k=K)

    @app.get("/api/bootstrap")
    def bootstrap(role=Depends(identity)):
        return dict(role=role, mode=mode, datasets=service.datasets(), audit=service.integrity(), k=K)

    @app.get("/api/phenome/catalog")
    def catalog(dataset_id: str, role=Depends(identity)):
        return service.catalog(dataset_id)

    @app.get("/api/dictionary")
    def directory(q: str, role=Depends(identity)):
        return search(service.base / "fields.sqlite", q)

    @app.post("/api/plan")
    def plan(data: Question, role=Depends(identity)):
        return resolve_query(data.query)

    from vpass.runtime.harness import Harness

    harness = app.state.harness = Harness(service)

    def account(req: Request):
        who = getattr(req.state, "who", None)
        return who[0] if who else None

    @app.post("/api/agent/plan")
    def draft(data: Draft, req: Request, role=Depends(identity)):
        return harness.plan(role, account(req), **data.model_dump())

    @app.post("/api/agent/resume")
    def resume(data: Cursor, req: Request, role=Depends(identity)):
        return harness.resume(role, account(req), **data.model_dump())

    @app.post("/api/agent/forget")
    def forget(data: Cursor, req: Request, role=Depends(identity)):
        return harness.forget(role, account(req), **data.model_dump())

    @app.post("/api/agent/submit")
    def submit(data: Confirmation, req: Request, role=Depends(identity)):
        return harness.submit(role, account(req), **data.model_dump())

    @app.get("/api/agent/lessons")
    def lessons(role=Depends(identity)):
        from vpass.agents.referee import LESSONS

        if role != "reviewer":
            raise PermissionError()
        return dict(
            enabled=bool(harness.memory.path),
            items=LESSONS,
            saved=sorted(
                {
                    x["code"]
                    for k in ("SCCS", "COHORT_TTE", "sequential", "sccs")
                    for x in harness.memory.recall(k)
                }
            ),
        )

    @app.post("/api/agent/lessons")
    def learn(data: Lesson, role=Depends(identity)):
        harness.memory.remember(role, [data.code], data.remove)
        return {"ok": True}

    from vpass.longitudinal.workflow import mount as mount_longitudinal

    mount_longitudinal(app, service, identity, harness.memory)

    from vpass.workflow.batches import BatchRunner

    batches = app.state.batches = BatchRunner(service)

    @app.get("/api/batches")
    def batch_history(dataset_id: str, role=Depends(identity)):
        return batches.list(role, dataset_id)

    @app.post("/api/batches")
    def create_batch(family: Family, role=Depends(identity)):
        return {"id": batches.create(role, **family.model_dump())}

    @app.post("/api/batches/{bid}/gate")
    def vote_batch(bid: str, vote: FamilyVote, role=Depends(identity)):
        batches.gate(role, bid, vote.action, vote.binding)
        return {"id": bid}

    @app.post("/api/workflow/run")
    def propose(p: Proposal, role=Depends(identity)):
        return service.propose(role, p.dataset_id, p.vaccine_id, p.outcome_id, p.filters, p.source_sha)

    @app.post("/api/workflow/gate")
    def decide(v: Vote, role=Depends(identity)):
        return service.decide(role, v.run_id, v.stage, v.approve, v.binding)

    @app.get("/api/history/runs")
    def history(dataset_id: str, role=Depends(identity)):
        return service.history(dataset_id)

    @app.post("/api/history/verify/{jid}")
    def verify(jid: str, role=Depends(identity)):
        return service.verify(role, jid)

    @app.get("/api/board")
    def board(role=Depends(identity)):
        from vpass.workflow.overview import reviewed

        return reviewed(service, app.state.lab, role, app.state.daily)

    @app.get("/api/reports/{jid}")
    @app.get("/api/reports/{jid}/{aud}")
    def report(jid: str, aud: str = "combined", role=Depends(identity)):
        from vpass.workflow.overview import attachment

        body = service.report(role, jid, aud)
        return HTMLResponse(body, headers=attachment(body, jid))

    @app.get("/api/security/verify-ledger")
    def ledger(role=Depends(identity)):
        return service.integrity()

    @app.post("/api/datasets/import")
    async def ingest(req: Request, role=Depends(identity)):
        if mode != "research" or role != "analyst":
            raise PermissionError()
        suffix = req.headers.get("X-File-Type", "").lower()
        if suffix not in ("csv", "xlsx", "parquet"):
            raise HTTPException(422, "限 CSV、XLSX 或 Parquet")
        content = bytearray()
        async for b in req.stream():
            if len(content) + len(b) > 96 * 1024 * 1024:
                raise HTTPException(413, "请在域内先投影字段")
            content.extend(b)
        from starlette.concurrency import run_in_threadpool

        try:
            return await run_in_threadpool(service.ingest, role, "data." + suffix, bytes(content))
        except PermissionError:
            raise
        except Exception as exc:
            raise HTTPException(
                422, "导入失败。请检查表头、主键、编码类型、日期、观察期及扩展列数量。"
            ) from exc

    return app
