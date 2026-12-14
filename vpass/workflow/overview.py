"""Project-scoped, signed aggregate projections used by the live and offline dashboards."""

import re
from html import unescape
from urllib.parse import quote
from vpass.stats.semantic_translator import CLINICAL_FRIENDLY_VAR_LABELS, OUTCOMES, VACCINES
from .service import Conflict, ROLES, digest, safe_result


def attachment(body, jid):
    title = unescape(re.search(r"<title>(.*?)</title>", body).group(1))
    name = quote(f"{title}_{jid[:8]}.html", safe="")
    return {"Content-Disposition": f"attachment; filename=V-PASS-{jid[:8]}.html; filename*=UTF-8''{name}"}


def vaccine_row(j):
    s = j.get("summary", {})
    if j["stage"] != "SIGNED" or s.get("redacted", True):
        raise PermissionError()
    p = j["protocol"]
    f = p["filters"]
    group = [{"ALL": "全部性别", "1": "男性", "2": "女性"}[f["sex"]]]
    group.extend(x["label"] for x in f["where_rules"])
    period = f["date_start"] + " 至 " + f["date_end"] if f["date_start"] else "不限日期"
    adjust = [
        CLINICAL_FRIENDLY_VAR_LABELS.get(k, {}).get("friendly_name", k) for k in f["adjustment_covariates"]
    ]
    return dict(
        kind="vaccine",
        id=j["id"],
        at=j["reviewed_at"],
        hash=j["result_sha256"],
        source=p["dataset"]["label"],
        dataset=p["dataset"]["id"],
        exposure=VACCINES[p["vaccine"]["id"]],
        outcome=OUTCOMES[p["outcome"]["id"]],
        group=" · ".join(group),
        period=period,
        adjust=adjust,
        method=(
            "自身对照 · 接种后第 1–7 天"
            if f["design"] == "SCCS"
            else f'加权 Cox · 随访上限 {f["followup_days"]} 天'
        ),
        metric=s["effect_metric_name"],
        estimate=s["primary_effect"],
        ci=s["primary_ci"],
        p=s["primary_p"],
        null=1,
        unit="",
        note=s["finding"],
        multiplicity=j.get("multiplicity"),
        vid=p["vaccine"]["id"],
        oid=p["outcome"]["id"],
        warning=bool(s["insufficient_power"]),
    )


def method_row(j):
    if j["stage"] != "SIGNED":
        raise PermissionError()
    p, r = j["plan"], j["result"]
    sp = p["spec"]
    from vpass.agent.report import VALID_UNITS

    unit = sp.get("unit", "")
    return dict(
        kind="method",
        id=j["id"],
        at=j["at"],
        hash=j["result_hash"],
        source=sp.get("source", "local").upper(),
        dataset=sp["design"],
        exposure="通用分析",
        outcome=p["rule"]["label"],
        group="方案入组人群",
        period=p["format"].upper(),
        adjust=sp.get("adjust", []),
        method=p["rule"]["method"],
        metric=r["metric"],
        estimate=r["estimate"],
        ci=r["ci"],
        p=r["p"],
        null=r["null"],
        unit=unit if unit in VALID_UNITS else ("方案单位 " + j["id"][:8] if unit else ""),
        note=r["direction"],
        warning=bool(r["flags"]),
    )


def daily_row(j):
    from vpass.longitudinal.workflow import METHODS

    p, r = j["plan"], j["result"]
    if j["stage"] != "SIGNED" or digest(p) != j["plan_hash"] or digest(r) != j["result_hash"]:
        raise Conflict("纵向结果核对未通过")
    cohort = p["design"] == "sequential"
    return dict(
        kind="vaccine",
        daily=True,
        id=j["id"],
        at=j["signed_at"],
        hash=j["result_hash"],
        source="纵向日表 · " + p["source_sha"][:8],
        dataset="longitudinal",
        vid=p["vaccine"],
        oid=p["outcome"],
        exposure=VACCINES[p["vaccine"]],
        outcome=OUTCOMES[p["outcome"]],
        group="每日合格人群" if cohort else "接种且发生事件的病例",
        period="每 7 天入组，随访 14 天" if cohort else "主窗 1–7 天",
        adjust=["年龄", "日历日", "每日接种前风险"] if cohort else ["个体", "年龄段", "月份"],
        method=METHODS[p["design"]][0],
        metric=r["metric"],
        estimate=r["effect"],
        ci=r["ci"],
        p=None,
        null=1,
        unit="",
        note=" ".join(r["warnings"]),
        warning=True,
        multiplicity=None,
    )


def reviewed(service, lab, role, daily=None):
    if role not in ROLES:
        raise PermissionError()
    service.integrity()
    allowed = {d["id"] for d in service.datasets()}
    rows = []
    with service.txn() as db:
        for record in db.execute("SELECT record,mac FROM jobs ORDER BY rowid DESC"):
            j = service._unpack(record)
            p = j["protocol"]
            if j["stage"] != "SIGNED" or p["mode"] != service.mode or p["dataset"]["id"] not in allowed:
                continue
            if digest(p) != j["protocol_sha256"] or digest(j["run"]) != j["result_sha256"]:
                raise Conflict("汇总前结果核对未通过")
            view = dict(j, summary=safe_result(j["run"], lite=True))
            if not view["summary"]["redacted"]:
                rows.append(vaccine_row(view))
        for j in lab.state(db)[0].values():
            if j["stage"] != "SIGNED" or j["demo"] != (service.mode == "demo"):
                continue
            if digest(j["plan"]) != j["plan_hash"] or digest(j["result"]) != j["result_hash"]:
                raise Conflict("通用分析结果核对未通过")
            rows.append(method_row(j))
        if daily is not None:
            for j in daily.state(db)[0].values():
                if j["stage"] == "SIGNED" and j["plan"]["demo"] == (service.mode == "demo"):
                    rows.append(daily_row(j))
    return sorted(rows, key=lambda r: r["at"], reverse=True)
