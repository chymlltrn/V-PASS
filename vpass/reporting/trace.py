"""The same aggregate calculation record feeds the workbench and approved exports."""

from html import escape as esc
import math, re
from pathlib import Path
from vpass.kb.evidence import selected_rules
from vpass.stats.protocol import protected_flow
from vpass.stats.semantic_translator import report_counts, _threshold

ASSETS = Path(__file__).parent / "assets"
NAMES = {
    "derived.age_years": "起点年龄（岁）",
    "person.gender_source_value": "男性比例",
    "person.domicile_type": "常住户籍比例",
    "person.baseline_hypertension": "高血压比例",
    "person.baseline_diabetes": "糖尿病比例",
    "person.smoke_flag": "吸烟史比例",
    "person.family_tumor_history": "家族肿瘤史比例",
    "derived.concomitant_drug": "基线用药比例",
    "derived.high_visit_utilization": "高频就诊比例",
    "derived.lab_unl_abnormal": "检验异常比例",
}
METHODS = {
    "CRUDE_IRR": "粗 IRR",
    "PSM_1TO1": "匹配后 IRR¹",
    "SIPTW_POISSON": "加权 IRR",
    "SIPTW_BRESLOW_COX": "加权 HR · 主分析",
    "CALIBRATED_PRIMARY": "校准 HR · 敏感性",
    "SCCS_PRIMARY_1_7D": "第 1–7 天 RI · 主分析",
    "SCCS_SECONDARY_8_21D": "第 8–21 天 RI · 探索",
    "SCCS_BUFFER": "第 −14 至 −1 天 RI · 探索",
    "SCRI_FIXED_28D": "短对照窗 RI · 敏感性",
    "SCCS_EMPIRICAL_CALIBRATED": "校准 RI · 敏感性",
}


def nfmt(x):
    if x is None:
        return "—"
    return f"{int(x):,}"


def num(x, d=3):
    return "—" if x is None else f"{float(x):,.{d}f}"


def prob(p):
    if p is None:
        return "未检验"
    return "<0.001" if p < 0.001 else f"{p:.4g}"


def tbl(cols, rows):
    return (
        '<div class="vp-grid"><table><thead><tr>'
        + "".join('<th scope="col">' + esc(c) + "</th>" for c in cols)
        + "</tr></thead><tbody>"
        + "".join("<tr>" + "".join("<td>" + esc(str(c)) + "</td>" for c in row) + "</tr>" for row in rows)
        + "</tbody></table></div>"
    )


def card(i, title, body, note=""):
    return (
        f'<div class="vp-step"><h3><span>{i}</span>{esc(title)}</h3>{body}'
        + (f'<p class="vp-source">{esc(note)}</p>' if note else "")
        + "</div>"
    )


def formula(s):
    return '<div class="vp-math">' + esc(s) + "</div>"


def study_bounds(run):
    f = run["filters"]
    rules = []
    for item in f.get("where_rules", []):
        v = item.get("value")
        if (
            item.get("var_id") == "derived.age_years"
            and item["op"] in (">=", "<=")
            and type(v) in (int, float)
        ):
            rules.append("年龄" + item["op"] + f"{v:g} 岁")
        if item.get("var_id") == "person.gender_source_value" and v in ("1", "2"):
            rules.append("男" if v == "1" else "女")
    ds = f.get("date_start")
    if ds or f.get("date_end"):
        rules.append((ds or "观察起点") + " 至 " + (f.get("date_end") or "观察终点"))
    else:
        rules.append("按个人可观察区间")

    def codes(x):
        return "、".join(str(c) for c in x if re.fullmatch("[A-Za-z0-9.]{1,16}", str(c)))

    return (
        f'疫苗代码 {codes(run["vaccine"]["codes"])}　·　结局前缀 {codes(run["outcome"]["icd_prefixes"])}　·　'
        + "，".join(rules)
    )


def trace_html(run, audience="technical"):
    data = run.get("method_trace")
    if not data or not report_counts(run) or run.get("review_blocks"):
        return ""
    k = _threshold(run)
    co = run["design_code"] == "COHORT_TTE"
    f = run["filters"]
    cal = run["calibration"]
    by_id = {r["method_id"]: r for r in run["estimators"]}
    labels = [
        "来源库在册",
        "研究人群、日历范围和有效观察",
        "既往病史筛查后",
        "进入随访" if co else "完整观察且无邻近剂次重叠",
        "主比较中贡献事件的个体",
    ]
    flow = protected_flow(run["reproducibility"]["attrition_steps"], k)
    rows = [[labels[t["step"] - 1], nfmt(t["count"]), nfmt(t["excluded"])] for t in flow]
    combined = "小计数所在步骤合并展示，减少利用相邻人数反推的风险。" if len(flow) < (4 if co else 5) else ""
    flow_html = tbl(["纳排节点", "保留人数", "较上一可见节点减少"], rows)
    subtitle = study_bounds(run)
    sub = {
        "ELDERLY_FLU": "合成老年流感队列",
        "INFANT_ROTA": "合成婴幼儿轮状病毒队列",
        "ADULT_HBV": "合成成人乙肝队列",
        "YOUTH_HPV": "合成 HPV 专库",
    }.get(data.get("cohort_hint"))
    if sub and run.get("dataset_id") in ("ds_yinzhou_benchmark", "ds_hpv_nip_pilot"):
        subtitle = sub + "　·　" + subtitle
    if co:
        methods = (
            f'按最早合格接种日入组。无目标接种记录者从接种日期分布确定性分配起点。须有至少 {int(f["washout_days"])} 天可见病史，排除洗脱期至起点当日的既往目标编码。'
            f'从次日起计时，取首个合格事件、研究截止、可见观察终点或 {int(f["followup_days"])} 天中的最早日期。'
        )
    else:
        methods = (
            "接种日为第 0 天。要求完整覆盖第 −14 至 63 天，排除前后 63 天内有其他同类剂次者。"
            f'在可见病史中核查第 −{int(f["washout_days"])} 至 −15 天既往事件。第 0 天不计入，主窗口内同人同日去重，多事件日需另行复核。'
        )
    if audience == "policy":
        if co:
            a, b = data["arms"]
            extra = (
                f'加权后有效样本量分别约 {a["ess"]:,.0f} 和 {b["ess"]:,.0f} 人。请核查提前删失和未测量混杂。'
            )
        else:
            extra = (
                f'主比较涉及 {data["cases"]:,} 名有事件的接种者。需复核病历、接种时点与事件对后续观察的影响。'
            )
        return (
            '<div class="vp-trace">'
            + card(
                "01",
                "适用人群与核查重点",
                "<p>" + esc(subtitle) + "</p><p>" + extra + "</p>",
                "诊断编码仅提示候选事件。",
            )
            + "</div>"
        )
    out = [
        card(
            "01",
            "研究对象与纳排流程",
            f"<p>{esc(subtitle)}</p><p>{methods}</p>" + flow_html,
            combined + "诊断编码用于定位候选事件，病例尚需独立确认。",
        )
    ]
    if co:
        arms = data["arms"]
        lab = ["接种", "参照"]
        ar = []
        for group, a in zip(lab, arms):
            if a["events"] + a["early"] + a["complete"] != a["n"]:
                raise ValueError("随访分母不一致")
            ar.append(
                [
                    group,
                    nfmt(a["n"]),
                    nfmt(a["events"]),
                    nfmt(a["days"]),
                    num(a["years"], 2),
                    num(a["rate"], 2),
                ]
            )
        a, b = arms
        rates = tbl(["组别", "人数", "首发事件¹", "人日", "人年", "每万人年"], ar)
        rates += formula(
            f"人年 = 人日 ÷ 365.25　　粗 IRR = ({a['events']} ÷ {a['days']:,}) ÷ ({b['events']} ÷ {b['days']:,}) = {data['crude']:.4f}"
        )
        rates += f'<p>粗率差为每万人年 {data["rate_difference"]:+.2f} 例。未调整混杂，不能解读为同一时点风险差。</p>'
        for group, a in zip(lab, arms):
            if min(a["early"], a["complete"]) >= k:
                rates += f'<p>{group}组无事件者中，提前结束观察 {a["early"]:,} 人，观察到随访上限 {a["complete"]:,} 人。</p>'
            else:
                rates += f"<p>{group}组删失细分不披露。仅凭观察终止日无法区分死亡、失访与行政截止。</p>"
        out.append(card("02", "事件与人时核算", rates, "¹ 仅指本协议规定的洗脱期后首次合格记录。"))
        fit = data["fit"]
        if fit:
            ps = tbl(
                ["组别", "PS 第 5 百分位", "中位数", "第 95 百分位", "有效样本量", "ESS / N"],
                [
                    [lab[i], *[num(x) for x in a["ps"]], num(a["ess"], 1), f'{a["ess_ratio"]:.1%}']
                    for i, a in enumerate(arms)
                ],
            )
            ps += formula(
                f"稳定权重　接种者 π / e，参照者 (1−π) / (1−e)　　π = {fit['prevalence']:.4f}　　ESS = (Σw)² / Σw²"
            )
            ps += f'<p>标准化协变量进入 L2 逻辑回归，惩罚系数 {fit["l2"]:g}。BFGS 迭代 {fit["iterations"]} 次，最终最大绝对梯度 {fit["gradient"]:.2g}。e 为接种倾向评分，计算权重前限制到 0.025–0.975，再按合并权重第 1、99 百分位截尾。</p>'
            ps += f'<p>权重五数概括为 {" / ".join(num(v) for v in data["weights"])}。原始评分位于两组取值范围交集内的个体占 {data["overlap"]:.1%}，该范围不能证明局部可比性。</p>'
            out.append(
                card(
                    "03",
                    "倾向评分与有效样本量",
                    ps,
                    "分位数采用截断前评分。ESS 衡量权重集中程度，不能代表新增样本。",
                )
            )
        bal = []
        for i, r in enumerate(x for x in run["covariate_balance"] if x["included_in_model"]):
            name = NAMES.get(r["covariate_id"], f"扩展变量 {i+1}")
            bal.append(
                [name, num(r["mean_vax"]), num(r["mean_unvax"]), num(r["smd_raw"], 4), num(r["smd_iptw"], 4)]
            )
        if bal:
            tab = tbl(["基线变量", "接种组", "参照组", "原始 SMD", "加权 SMD"], bal)
            tab += f'<p>本模型使用 {len(bal)} 项调整变量，入模值无缺失。加权后最大 |SMD| 为 {run["max_smd_post"]:.4f}。0.10 仅为本项目复核提示线。</p>'
            out.append(
                card(
                    "04",
                    "调整前后的基线平衡",
                    tab,
                    "前两列为原始均值或比例。SMD 为均值差除以两组方差均值的平方根，各列使用相应权重。",
                )
            )
        h = data["beta"]
        se = data["se"]
        cox = formula(f"β = {h:.6f}　SE = {se:.6f}　z = {h/se:.4f}　HR = exp(β) = {math.exp(h):.4f}")
        cox += formula(
            f"95% CI = exp(β ± 1.96 × SE) = [{math.exp(h-1.96*se):.4f}, {math.exp(h+1.96*se):.4f}]"
        )
        cox += "<p>以随访天数为时间尺度。按事件日构造风险集，Breslow 法处理并列事件，估计加权 Cox 模型。按个体计算稳健标准误，双侧 Wald 检验。权重按已知处理。</p>"
        ph = data["ph"]
        if ph["p"] is None:
            cox += "<p>" + esc(ph["reason"]) + "。未确认比例风险假设。</p>"
        else:
            decision = (
                "提示风险比随时间变化，须开展分时段分析"
                if ph["p"] < 0.05
                else "未见明确的对数时间趋势，仍需图形及分时段复核"
            )
            cox += f'<p>比例风险诊断采用暴露与 log(随访日) 的一自由度稳健得分检验，z = {ph["z"]:.3f}，P {esc(prob(ph["p"]) if ph["p"]<.001 else "= "+prob(ph["p"]))}。{decision}。</p>'
        out.append(
            card(
                "05",
                "主模型与比例风险诊断",
                cox,
                "参照起点依靠日期分配，可能存在选择偏倚。未模拟逐日目标试验。",
            )
        )
    else:
        x = data["window"]
        n = x["n"]
        nr = x["x"]
        nc = x["y"]
        if data["cases"] != n or nr + nc != n:
            raise ValueError("个体数与主窗口事件数不一致")
        line = '<div class="vp-window"><span>缓冲<br>−14 至 −1 天</span><strong>主风险<br>1–7 天</strong><span>次要<br>8–21 天</span><b>对照<br>22–63 天</b></div>'
        line += tbl(
            ["窗口", "天数 / 人", "事件数", "病例贡献人日"],
            [["主风险窗", 7, nr, nfmt(7 * n)], ["对照窗", 42, nc, nfmt(42 * n)]],
        )
        line += f"<p>主比较中 {n} 位病例每人提供完整的 7 天与 42 天。个人内比较无须另设未接种组。分母仅涉及这组病例，不能推算每十万剂风险。</p>"
        out.append(card("02", "个人内的风险窗与对照窗", line, "接种前缓冲窗及次要窗均不计入主比较。"))
        line = formula(f"RI = ({nr} ÷ {7*n}) ÷ ({nc} ÷ {42*n}) = {x['ratio']:.4f}")
        line += formula(f"零假设下 π₀ = 7 / (7 + 42) = 1/7　　X ~ Binomial({n}, 1/7)　　观察 X = {nr}")
        line += f'<p>给定每人一个主比较事件日，以包含观察值的两侧尾概率中较小者乘二，上限为 1，双侧 P = {x["p"]:.5g}。将 Clopper–Pearson 的概率上下界按 6π / (1−π) 转回 RI，95% CI 为 {x["ci"][0]:.4f}–{x["ci"][1]:.4f}。</p>'
        out.append(
            card(
                "03",
                "条件二项精确推断",
                line,
                "每位入选者均须完整观察相同的两段时间。两窗口内的基准发生强度假定可比。未按年龄、月份或季节分段建模。",
            )
        )
        note = "<p>对照窗缩短为第 22–49 天，保持主风险窗不变。"
        y = data["sensitivity"]
        if y:
            note += f'此时风险窗 {y["x"]} 例，对照窗 {y["y"]} 例，RI 为 {y["ratio"]:.3f}，95% CI 为 {y["ci"][0]:.3f}–{y["ci"][1]:.3f}。'
        else:
            note += "对照事件不足或存在差分披露风险，暂缓展示。"
        note += "</p><p>需检查既往疾病是否推迟接种、事件是否引起死亡或随访中断、同一次发病是否被重复记录。限制为完成随访者可能引入选择偏倚。</p>"
        if data.get("partial_history"):
            note += "<p>部分可见病史短于计划回溯期，不能据此确认首次发病。</p>"
        out.append(card("04", "时间窗敏感性与偏倚", note, "窗口相互重叠，不能视为独立验证。"))

    comp = []
    for mid, r in by_id.items():
        if mid not in METHODS or r.get("estimate") is None:
            continue
        ci = r.get("ci")
        comp.append(
            [
                METHODS[mid],
                num(r["estimate"]),
                ("–".join(num(x) for x in ci) if ci else "—"),
                prob(r.get("p_value")),
            ]
        )
    text = tbl(["分析方法", "估计值", "95% CI", "双侧 P"], comp)
    if "PSM_1TO1" in by_id:
        npair = run["reproducibility"]["intermediate_statistics"]["psm_matched_pairs"]
        text += f"<p>¹ 倾向评分 logit 标度上 1∶1 不放回匹配，卡钳取 0.2 个标准差与 0.05 中的较大值，共 {npair:,} 对。匹配估计未给出配对方差，仅作描述。</p>"
    count = len(cal.get("negative_controls", []))
    if co and cal.get("available"):
        nd = cal["null_distribution"]
        text += formula(
            f"探索性校准　μ = {nd['mu_sys']:.6f}　σ = {nd['sigma_sys']:.6f}　校准 HR = exp(β − μ) = {math.exp(data['beta']-nd['mu_sys']):.4f}"
        )
        text += "<p>校准方差按原估计方差加 σ² 计算，未计入经验零分布参数估计的不确定性。</p>"
    text += (
        f"<p>可估计的负对照结局共 {count} 项。"
        + (
            "负对照经验校准单列作敏感性分析，不替代预设主估计。仍需人工核实负对照的临床合理性。"
            if cal.get("available")
            else "未完成经验校准，不据此推定无系统误差。"
        )
        + "</p>"
    )
    out.append(
        card(
            "06" if co else "05",
            "估计结果与敏感性分析",
            text,
            "主分析双侧 α = 0.05。其他比较均为探索性，未校正多重检验。不同效应量不能直接合并。",
        )
    )
    if audience == "technical":
        refs = selected_rules(run["design_code"])
        out.append(
            card(
                "07" if co else "06",
                "教材与方法依据",
                tbl(
                    ["核查主题", "文献及定位", "核查内容"],
                    [[r["theme"], r["book"] + " · " + r["pages"], r["check"]] for r in refs],
                ),
                "页码按所提供 PDF 文件从 1 起算。教材用于核对设计与解释，项目阈值及扩展算法另行验证。",
            )
        )
    return '<div class="vp-trace">' + "".join(out) + "</div>"


def article(title, subtitle, author, heading, abstract, body, style):
    html = (ASSETS / "article.html").read_text("utf8")
    css = (
        (ASSETS / "academic.css").read_text("utf8")
        + "\n"
        + style
        + "\n"
        + (ASSETS / "report.css").read_text("utf8")
    )
    mapping = dict(
        VPASSTITLE=esc(title),
        VPASSSUBTITLE=esc(subtitle),
        VPASSAUTHOR=esc(author),
        VPASSSTYLE=css,
        VPASSHEAD=heading,
        VPASSABSTRACT=esc(abstract),
        VPASSBODY=body,
    )
    return re.sub(r"VPASS(?:TITLE|SUBTITLE|AUTHOR|STYLE|HEAD|ABSTRACT|BODY)", lambda m: mapping[m[0]], html)
