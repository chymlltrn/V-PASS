from html import escape as e
import math
from vpass.reporting.trace import article, card, tbl, prob
from vpass.reporting.briefs import _CSS, CHAPTERS, CHAPTER_STYLE

KINDS = {
    "RR": "相同观察期限下事件风险之比",
    "PR": "同一时点患病比例之比",
    "OR": "病例与对照的暴露优势之比",
    "IRR": "每单位人时事件率之比",
    "HR": "随访风险集中瞬时风险之比",
    "MD": "暴露组减参照组的均值差",
    "Δ": "同一个体后测减前测的平均变化",
    "配对 OR": "转阳与转阴的不一致对之比",
    "Δ斜率": "暴露组减参照组每单位时间均值变化量之差",
}
VALID_UNITS = [
    "分",
    "天",
    "年",
    "周",
    "月",
    "人日",
    "人年",
    "人月",
    "小时",
    "分钟",
    "人时",
    "mmHg",
    "mg/dL",
    "mmol/L",
    "kg",
    "分/年",
    "分/月",
    "岁",
    "次",
    "kg/m²",
    "cm",
    "g/L",
    "mL",
    "天数",
]


def figure(r):
    f = math.log if r["null"] else float
    vals = [f(x) for x in [*r["ci"], r["estimate"], r["null"]]]
    a = min(vals)
    b = max(vals)
    loc = [6 + 88 * (x - a) / (b - a) for x in vals]
    lo, hi, est, zero = loc
    return (
        f'<div style="height:31px;position:relative;margin:10px 0;border-bottom:1px solid #9dbdbd"><i style="position:absolute;height:30px;border-left:1px dashed #475366;left:{zero}%"></i><b style="position:absolute;top:14px;left:{lo}%;width:{hi-lo}%;border-top:3px solid #006963"></b><i style="position:absolute;top:9px;left:{est}%;width:12px;height:12px;border-radius:50%;background:#006963;transform:translateX(-50%)"></i></div><small>圆点为估计值，横线表示 95% 区间，虚线为无效值 {r["null"]}。采用'
        + ("对数" if r["null"] else "线性")
        + "刻度。</small>"
    )


def report(j, brief=False):
    p = j["plan"]
    r = j["result"]
    sp = p["spec"]
    rule = p["rule"]
    flow = p["flow"]
    version = p["environment"]
    unit = sp.get("unit", "")
    if unit and unit not in VALID_UNITS:
        unit = "见受控协议"
    status = "合成数据 · 模拟审核 · 禁止用于决策" if j["demo"] else "已复算签发 · 仅供授权范围内交流"

    def paras(lines):
        return "".join("<p>" + e(s) + "</p>" for s in lines)

    summary = (
        f'<div class="hero"><b class="number">{e(r["metric"])} = {r["estimate"]:.5g}</b><p>95% CI　{r["ci"][0]:.5g} – {r["ci"][1]:.5g}　　双侧 P {e(prob(r["p"]) if r["p"]<.001 else "= "+prob(r["p"]))}</p>'
        + paras([KINDS[r["metric"]] + "。" + r["direction"], *r["extras"]])
        + figure(r)
        + "</div>"
    )
    summary = (
        CHAPTERS
        + summary
        + '<p>此处仅描述研究样本中的关联或变化。用于行动前，请核对研究设计、偏倚和实际意义。</p><h2 id="cdc">疾控报告</h2>'
    )
    count = flow["unique"]
    intro = f'共 {count:,} 名个体，{flow["kept"]:,} 条可分析记录。'
    if flow["removed"] == 0:
        intro += "所选字段无缺失。"
    elif flow["removed"] >= 5:
        intro += f'按计划排除 {flow["removed"]:,} 条不完整记录。'
    else:
        intro += "小计数纳排细节不披露。"
    intro += f'调整变量 {len(sp.get("adjust",[]))} 项。'
    if unit:
        intro += "单位为 " + unit + "。"
    summary += card(
        "01",
        "分母与比较方向",
        paras([intro]) + tbl(["组别或变化", "人数", "描述"], r["groups"]),
        rule["check"],
    )
    caution = (
        [p["source_note"]]
        + r["flags"]
        + [
            "这里只描述研究样本中的关联或变化，不能直接推断因果关系。结果需结合研究目标、误差和临床重要性解释。"
        ]
    )
    summary += paras([p["source_note"], "解释前请复核样本代表性、病例定义及其适用人群。"])
    summary += '<h2 id="technical">统计技术报告</h2>'
    summary += card(
        "02",
        "统计推导",
        paras([rule["method"], *r["steps"]]),
        "主比较双侧 α = 0.05。比较多项结局时需预设多重检验策略。",
    )
    summary += card("03", "模型检查与解释边界", paras([*r["checks"], *caution]))
    refs = [[z["kind"], z["name"], str(z["page"]), z["sha"][:12]] for z in p["references"]]
    summary += card(
        "04",
        "方法学依据",
        tbl(["用途", "教材", "PDF 页", "来源指纹前缀"], refs) if refs else "<p>本机未接入教材索引。</p>",
        "PDF 页序从 1 起算。扫描文本仅用于定位，统计计算由锁定程序执行。候选页面不代表已完成专家审核。",
    )
    summary += f'<footer><b>复核索引　{j["id"]}</b><p>{e(sp.get("source","local").upper())} · {e(p["format"].upper())} · Python {version["python"]} · statsmodels {version["statsmodels"]} · {e(j["at"])}</p>'
    for label, value in [
        ("数据", p["source_sha"]),
        ("方案", j["plan_hash"]),
        ("程序", version["code"]),
        ("结果", j["result_hash"]),
    ]:
        summary += f'<div class="hash"><span>{label}</span><code>{value}</code></div>'
    summary += "</footer>"
    return article(
        rule["label"] + " · " + r["metric"] + " 分析报告",
        sp.get("source", "local").upper() + "　/　" + j["id"][:8],
        status,
        "<header><b>V-PASS　3.2</b>　方法与复核</header>",
        rule["method"],
        '<div class="vp-trace">' + summary + "</div>",
        _CSS + CHAPTER_STYLE,
    )


def comparison(jobs):
    plans = [j["plan"] for j in jobs]
    if not 2 <= len(jobs) <= 10 or any(j["stage"] != "SIGNED" for j in jobs):
        raise ValueError("请选择 2 至 10 份已签发结果")
    if len({p["source_sha"] for p in plans}) != len(jobs) or len(
        {p["spec"].get("source", "local") for p in plans}
    ) != len(jobs):
        raise ValueError("须来自不同来源及不同数据快照")
    if (
        len(
            {
                (
                    p["spec"]["design"],
                    p["rule"]["metric"],
                    p["spec"].get("unit", ""),
                    len(p["spec"].get("adjust", [])),
                    p["spec"].get("missing", "stop"),
                )
                for p in plans
            }
        )
        != 1
    ):
        raise ValueError("设计、尺度、单位、调整项数或缺失策略不一致，请先协调方案")
    label = plans[0]["rule"]["label"]
    rows = []
    for j in jobs:
        r = j["result"]
        p = j["plan"]
        rows.append(
            [
                p["spec"].get("source", "local").upper(),
                p["flow"]["unique"],
                r["metric"],
                f"{r['estimate']:.5g}",
                f"{r['ci'][0]:.5g} – {r['ci'][1]:.5g}",
                prob(r["p"]),
            ]
        )
    body = card(
        "01",
        "逐库估计",
        tbl(["来源", "人数", "尺度", "估计", "95% CI", "双侧 P"], rows),
        "不同来源按各自分母展示，未拼接个人记录、合计样本或计算合并效应。",
    )
    for i, j in enumerate(jobs, 2):
        p = j["plan"]
        body += card(
            f"{i:02}",
            p["spec"].get("source", "local").upper(),
            "".join("<p>" + e(t) + "</p>" for t in [p["source_note"], *j["result"]["flags"]]),
            "运行 " + j["id"] + " · 结果 SHA-256 " + j["result_hash"],
        )
    return article(
        "多来源研究交流报告",
        label,
        "合成演练" if any(j["demo"] for j in jobs) else "域内交流 · 逐库复算",
        "<header>V-PASS 3.2　/　分库比较</header>",
        "机械检查仅覆盖设计、尺度、单位、调整项数和缺失策略。需人工确认表型、时间零点、调整集含义及测量工具可比性。",
        '<div class="vp-trace">' + body + "</div>",
        _CSS,
    )
