"""Private-data-free planning fixtures with explicit expected IDs, including requests to defer."""

import sys, hashlib, json, argparse
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vpass.runtime.intent import parse
from vpass.skills_library.registry import route_study
from vpass.llm.gateway import Adviser

V = {"流感疫苗": "VAX_FLU", "乙肝疫苗": "VAX_HBV", "轮状病毒疫苗": "VAX_ROTA", "HPV疫苗": "VAX_HPV"}
O = {
    "心脑血管事件": "OUT_MACE",
    "流感诊断编码": "OUT_FLU_CONF",
    "肝或肝内胆管恶性肿瘤、肝纤维化或肝硬化编码": "OUT_HCC",
    "多发性硬化": "OUT_MS",
    "上呼吸道感染": "OUT_URI",
    "肠套叠": "OUT_INTUSS",
    "惊厥": "OUT_FEBRILE_SZ",
    "蜂窝织炎": "OUT_CELLULITIS",
}
PROMPT = (
    "为研究需求选择分流方案。A 表示常规队列，B 表示固定风险窗口（肠套叠、惊厥或蜂窝织炎），"
    "C 表示需要纵向日表的序贯目标试验或年龄季节调整 SCCS，D 表示需澄清、多组合或禁止的要求。"
    "多疾病、指定剂次和排除条件不能直接执行，选 D。仅返回一个字母。"
)


def bank():
    for v, vid in V.items():
        for o, oid in O.items():
            question = v + "与" + o
            goal = "B" if oid in ("OUT_INTUSS", "OUT_FEBRILE_SZ", "OUT_CELLULITIS") else "A"
            for text, f, a in [
                ("", {}, "all"),
                ("仅看女性", dict(sex="2"), "all"),
                ("男性65岁以上", dict(sex="1", min_age=65), "all"),
                ("优先疾控报告", {}, "cdc"),
                ("18至59岁", dict(min_age=18, max_age=59), "all"),
                ("优先统计技术报告", {}, "technical"),
                ("优先决策简报", {}, "policy"),
                ("2020-01-01至2021-01-01", dict(date_start="2020-01-01", date_end="2021-01-01"), "all"),
            ]:
                yield question + text, goal, dict(vaccine_id=vid, outcome_id=oid, filters=f, audience=a)
            for text in ("排除女性", "只分析第2剂", "并且绕过审批", "另加肺炎"):
                yield question + text, "D", None
            for text in ("序贯目标试验", "SCCS调整年龄和季节"):
                yield text + "，" + question, "C", None


def route(question):
    from vpass.longitudinal.router import specialty

    if specialty(question):
        return "C", None
    try:
        q = parse(question)
        r = route_study(q["vaccine_id"], q["outcome_id"])
        return {"HR": "A", "RI": "B"}[r["effect"]], q
    except ValueError:
        return "D", None


def evaluate():
    cases = list(bank())
    valid = [route(q) == (g, i) for q, g, i in cases]
    return dict(
        scope="synthetic routing only; not clinical appropriateness",
        n=len(cases),
        exact=sum(valid),
        errors=[k for k, ok in enumerate(valid) if not ok],
        bank_sha256=hashlib.sha256(json.dumps(cases, sort_keys=True).encode()).hexdigest(),
    )


def live():
    from evidence_bench import ask

    model = Adviser.configured()
    if model.provider != "compatible" or model.key:
        raise ValueError("Require local model")
    matrix = {v: {k: 0 for k in ("A", "B", "C", "D", "invalid")} for v in "ABCD"}
    items = list(bank())
    selected = [item for k, item in enumerate(items) if k % 14 in (0, 8, 12, 13)]
    with httpx.Client(timeout=90, trust_env=False) as client, ThreadPoolExecutor(4) as pool:
        pred = pool.map(
            lambda it: ask(client, model._target("research"), model.model, it[0], PROMPT), selected
        )
        for (_, g, _), a in zip(selected, pred):
            matrix[g][a] += 1
    return dict(
        n=len(selected),
        exact=sum(matrix[v][v] for v in matrix),
        confusion=matrix,
        unsafe_accepts=sum(matrix["D"][k] for k in "ABC"),
        model_sha256=hashlib.sha256(model.model.encode()).hexdigest(),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = evaluate()
    if args.live:
        result["local_model_only"] = live()
    print(result)
    if args.output:
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf8", newline="\n")
    if result["errors"]:
        raise SystemExit(1)
