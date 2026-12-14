"""Project-scoped longitudinal studies with explicit problem selection and two reviews."""

import hmac, json, uuid
from html import escape
from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, StrictBool, Field
from starlette.concurrency import run_in_threadpool
from vpass.agent.plan import env, source_hash
from vpass.agents.referee import inspect
from vpass.workflow.service import Conflict, VACCINES, OUTCOMES, canonical, digest, now
from .engine import TRIAL, SERIES, estimate, panel
from .sample import sample

METHODS = {
    TRIAL: (
        "序贯目标试验模拟",
        "每 7 天启动一轮，限当日合格、此前无接种且无事件者。当天接种与持续不接种策略均从当日开始随访 14 天。"
        "人日顺序为风险指标、接种决策、事件。对照改接种时在该天事件前删失。每日接种模型含年龄、日历日线性项和当日暴露前风险指标。"
        "按基线接种概率与持续未接种概率连乘的倒数加权，从每日风险集累计两策略风险，报告风险比和风险差。",
    ),
    SERIES: (
        "年龄与季节调整 SCCS",
        "限单次接种，按个人总事件数条件化。接种后第 1–7 天为主窗，接种前 14 天、接种日、第 8–21 天各单列，"
        "其余观察日为基准。按出生后每 90 天分层，月份作为分类变量。使用条件泊松似然估计相对发生率及模型区间。",
    ),
}
PAIRS = {TRIAL: ("VAX_FLU", "OUT_MACE"), SERIES: ("VAX_ROTA", "OUT_INTUSS")}


def title(p):
    return (
        VACCINES[p["vaccine"]]["label"]
        + " × "
        + OUTCOMES[p["outcome"]]["label"]
        + " · "
        + METHODS[p["design"]][0]
    )


def report(j):
    if j["stage"] != "SIGNED":
        raise PermissionError
    p = j["plan"]
    r = j["result"]
    label = escape(title(p))
    warn = "合成数据演练" if p["demo"] else "受控项目探索性分析"
    notes = "".join(
        "<li>" + escape(x) + "</li>" for x in r["warnings"] + [v["text"] for v in r["referee"]["questions"]]
    )
    fields = {
        "people": "独立人数",
        "starts": "试验轮数",
        "vaccinated_entries": "接种组入组人次",
        "control_entries": "对照入组人次",
        "crossovers": "改接种删失人次",
        "minimum_ess": "最小有效人数",
        "treated_risk": "接种策略风险",
        "control_risk": "持续不接种策略风险",
        "difference": "风险差",
        "events": "事件数",
        "person_days": "人日",
        "age_bands": "年龄层数",
        "months": "覆盖月份类别数",
        "risk_days": "主窗人日",
        "risk_events": "主窗事件",
        "baseline_days": "基准人日",
        "baseline_events": "基准事件",
        "parameters": "参数数",
        "max_score": "最大绝对得分",
        "se_log": "对数效应标准误",
    }
    rows = "".join(f"<tr><th>{v}</th><td>{r[k]:.7g}</td></tr>" for k, v in fields.items() if k in r)
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
    <title>{label}</title><style>body{{max-width:800px;margin:5% auto;padding:16px;font:17px/1.8 system-ui;color:#183744}}
    h2{{color:#006c66;border-top:1px solid #97bfb9}}table{{width:100%}}td,th{{text-align:left;border-bottom:1px solid #cee}}code{{overflow-wrap:anywhere}}</style>
    <body><header>V-PASS　/　{warn}</header><h1>{label}</h1><h2>决策简报</h2>
    <p>{r['metric']} {r['effect']:.4g}　95% CI {r['ci'][0]:.4g} – {r['ci'][1]:.4g}。仅报告给定设计下的估计，不能据此作因果判断或调整接种建议。</p>
    <h2>疾控报告</h2><p>覆盖 {r['people']} 人。请复核接种和事件定义、数据完整性与人群适用性。</p><ul>{notes}</ul>
    <h2>统计技术报告</h2><p>{escape(p['method'])}</p><table>{rows}</table>
    <p>快照 <code>{p['source_sha']}</code></p><p>方案 <code>{j['plan_hash']}</code></p>
    <p>结果 <code>{j['result_hash']}</code></p><p>程序 <code>{p['environment']['code']}</code></p></body></html>"""


class Registry:
    def __init__(self, s, memory):
        self.s = s
        self.memory = memory
        with s.txn() as db:
            db.execute("CREATE TABLE IF NOT EXISTS daily_data(sha TEXT PRIMARY KEY,data BLOB NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS daily_log(seq INTEGER PRIMARY KEY,body TEXT,mac TEXT)")

    def state(self, db):
        jobs = {}
        prev = "ROOT"
        for body, mac in db.execute("SELECT body,mac FROM daily_log ORDER BY seq"):
            if not hmac.compare_digest(self.s._mac("daily:" + body), mac):
                raise Conflict("纵向研究档案校验失败")
            rec = json.loads(body)
            if rec["prev"] != prev:
                raise Conflict("纵向研究顺序错误")
            jobs[rec["job"]["id"]] = rec["job"]
            prev = mac
        return jobs, prev

    def store(self, db, j, prev, role):
        body = canonical(dict(job=j, prev=prev, role=role, at=now()))
        db.execute("INSERT INTO daily_log(body,mac) VALUES(?,?)", (body, self.s._mac("daily:" + body)))
        return j

    def propose(self, role, design, vaccine, outcome, payload=None):
        if role != "analyst" or (payload is None) != (self.s.mode == "demo"):
            raise PermissionError
        if design not in METHODS or vaccine not in VACCINES or outcome not in OUTCOMES:
            raise ValueError("请选择登记的纵向问题")
        if payload is None:
            if PAIRS[design] != (vaccine, outcome):
                raise ValueError("请按演练问题提交")
            payload = sample(design)
        panel(payload, design)
        sha = source_hash(payload)
        p = dict(
            design=design,
            vaccine=vaccine,
            outcome=outcome,
            environment=env(),
            source_sha=sha,
            demo=self.s.mode == "demo",
            method=METHODS[design][1],
            lessons=self.memory.recall(design),
        )
        j = dict(id=uuid.uuid4().hex, title=title(p), plan=p, plan_hash=digest(p), stage="PROTOCOL_REVIEW")
        with self.s.txn() as db:
            prev = self.state(db)[1]
            db.execute("INSERT OR IGNORE INTO daily_data VALUES(?,?)", (sha, payload))
            return self.store(db, j, prev, role)

    def compute(self, db, j):
        p = j["plan"]
        rec = db.execute("SELECT data FROM daily_data WHERE sha=?", (p["source_sha"],)).fetchone()
        if (
            not rec
            or source_hash(rec[0]) != p["source_sha"]
            or env() != p["environment"]
            or digest(p) != j["plan_hash"]
            or (self.s.mode == "demo") != p["demo"]
        ):
            raise Conflict("纵向数据、方案或环境改变")
        r = estimate(rec[0], p["design"])
        r["referee"] = inspect(p["design"], r)
        if r["referee"]["blocks"]:
            raise Conflict("独立统计复核阻断")
        return json.loads(canonical(r))

    def gate(self, role, jid, stage, binding, approve):
        first = stage == "PROTOCOL_REVIEW"
        if (
            stage not in ("PROTOCOL_REVIEW", "RESULT_REVIEW")
            or role != ("reviewer" if first else "signer")
            or type(approve) != bool
        ):
            raise PermissionError
        with self.s.txn() as db:
            jobs, prev = self.state(db)
            j = jobs.get(jid)
            if not j or j["stage"] != stage or j["plan_hash" if first else "result_hash"] != binding:
                raise Conflict("纵向研究版本已变化")
            if not approve:
                j["stage"] = "REJECTED"
            else:
                result = self.compute(db, j)
                if first:
                    j.update(result=result, result_hash=digest(result), stage="RESULT_REVIEW")
                elif digest(result) != binding or digest(j["result"]) != binding:
                    raise Conflict("复算不一致")
                else:
                    j["stage"] = "SIGNED"
                    j["signed_at"] = now()
                    j["report_hash"] = digest(report(j))
            return self.store(db, j, prev, role)

    def verified(self, jid):
        with self.s.txn() as db:
            j = self.state(db)[0].get(jid)
            if not j or j["stage"] != "SIGNED":
                raise PermissionError
            body = report(j)
            if (
                digest(self.compute(db, j)) != j["result_hash"]
                or digest(j["result"]) != j["result_hash"]
                or digest(body) != j["report_hash"]
            ):
                raise Conflict("纵向签发报告无法复现")
            return body


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    query: str = Field(min_length=2, max_length=180)


class Vote(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    jid: str
    stage: str
    binding: str
    approve: StrictBool


def mount(app, service, identity, memory):
    reg = app.state.daily = Registry(service, memory)

    @app.post("/api/longitudinal/route")
    def route(data: Question, role=Depends(identity)):
        from .router import specialty

        return {"design": specialty(data.query)}

    @app.get("/api/longitudinal")
    def history(jid: str = "", role=Depends(identity)):
        with service.txn() as db:
            jobs = reg.state(db)[0]
            selected = list(reversed(list(jobs.values())))[:100]
            if jid in jobs and jobs[jid] not in selected:
                selected.append(jobs[jid])
            return dict(
                jobs=selected,
                methods=METHODS,
                pairs=PAIRS,
                vaccines={k: v["label"] for k, v in VACCINES.items()},
                outcomes={k: v["label"] for k, v in OUTCOMES.items()},
            )

    @app.post("/api/longitudinal/propose")
    async def propose(req: Request, design: str, vaccine: str, outcome: str, role=Depends(identity)):
        if role != "analyst":
            raise PermissionError
        buf = bytearray()
        async for b in req.stream():
            if len(buf) + len(b) > 96 * 1024**2:
                raise HTTPException(413, "文件超过限制")
            buf.extend(b)
        return await run_in_threadpool(
            reg.propose, role, design, vaccine, outcome, bytes(buf) if buf else None
        )

    @app.post("/api/longitudinal/gate")
    def decide(v: Vote, role=Depends(identity)):
        return reg.gate(role, **v.model_dump())

    @app.get("/api/reports/daily/{jid}/combined")
    def export(jid: str, role=Depends(identity)):
        return HTMLResponse(
            reg.verified(jid),
            headers={"Content-Disposition": 'attachment; filename="VPASS-longitudinal.html"'},
        )
