"""V-PASS V2 医学变量注释与观察性分析结果转译。"""

from __future__ import annotations

import math
from typing import Any, Dict, Optional


CLINICAL_DIMENSION_META: Dict[str, Dict[str, str]] = {
    "人口学与地理特征": {"clinical_group": "基本人口与辖区", "icon": "users", "order": "1"},
    "合并症与家族危险因素": {"clinical_group": "既往基础慢病与风险史", "icon": "heart-pulse", "order": "2"},
    "疫苗暴露与免疫程序": {"clinical_group": "疫苗剂次与接种属性", "icon": "syringe", "order": "3"},
    "医疗利用与合并用药": {"clinical_group": "日常就医习惯与合并用药", "icon": "hospital", "order": "4"},
    "结局表型与严重度": {"clinical_group": "确诊来源与重症分级", "icon": "clipboard-check", "order": "5"},
    "实验室生物标志物": {"clinical_group": "既往化验异常指标", "icon": "flask-conical", "order": "4"},
    "时间与随访窗口": {"clinical_group": "观察时间窗口", "icon": "calendar", "order": "6"},
    "用户宽表扩展大数据特征": {
        "clinical_group": "自定义扩展临床/环境指标",
        "icon": "sliders-horizontal",
        "order": "6",
    },
}

CLINICAL_FRIENDLY_VAR_LABELS: Dict[str, Dict[str, str]] = {
    "person.gender_source_value": {
        "friendly_name": "生理性别",
        "clinical_why": "平衡男女基线发病率差异",
    },
    "derived.age_years": {
        "friendly_name": "研究对象年龄",
        "clinical_why": "年龄是心脑血管及重症感染最核心的基础风险因子",
    },
    "person.domicile_type": {
        "friendly_name": "常住/流动居民身份",
        "clinical_why": "消除流动人口随访失访与异地就诊导致的漏报偏差",
    },
    "person.gbcode": {
        "friendly_name": "居住区县编码",
        "clinical_why": "控制不同辖区医疗可及性与基层接种覆盖率差异",
    },
    "person.baseline_hypertension": {
        "friendly_name": "既往原发性高血压",
        "clinical_why": "心脑血管高危基础慢病，直接影响接种意愿与结局发生率",
    },
    "person.baseline_diabetes": {
        "friendly_name": "既往 2 型糖尿病",
        "clinical_why": "代谢与免疫脆弱基础病，需在两组间严格拉平",
    },
    "person.family_tumor_history": {
        "friendly_name": "恶性肿瘤家族史",
        "clinical_why": "控制遗传易感性与家庭主动体检筛查倾向",
    },
    "person.smoke_flag": {
        "friendly_name": "吸烟史",
        "clinical_why": "平衡生活方式危险因素与慢性呼吸道/血管基础损伤",
    },
    "drug_exposure.dose_number": {
        "friendly_name": "疫苗接种剂次",
        "clinical_why": "区分首剂初免与多剂加强免疫的剂量效应关系",
    },
    "drug_exposure.inoc_free": {
        "friendly_name": "免疫规划免费/自费属性",
        "clinical_why": "自费接种人群往往社会经济与健康管理意识更高",
    },
    "drug_exposure.corp_code": {
        "friendly_name": "疫苗生产企业",
        "clinical_why": "排查特定工艺或不同厂家产品间的安全性/有效性一致性",
    },
    "derived.concomitant_drug": {
        "friendly_name": "合并慢病长期处方药",
        "clinical_why": "平衡接种前他汀、降压药等规范治疗带来的保护干扰",
    },
    "derived.high_visit_utilization": {
        "friendly_name": "日常高频门诊就医习惯",
        "clinical_why": "关键纠偏项：常去医院的人群更易打疫苗也更易被查出轻症（健康就医活跃度偏差）",
    },
    "condition_occurrence.outcome_setting": {
        "friendly_name": "确诊临床严重度来源",
        "clinical_why": "限定住院或专病重症确诊可剥离普通门诊轻症的就医意愿干扰",
    },
    "derived.lab_unl_abnormal": {
        "friendly_name": "接种前化验指标超上限",
        "clinical_why": "排除接种前即存在肝肾功能或炎症指标异常的基础亚健康差异",
    },
}

EXT_COL_COMMON_ALIASES: Dict[str, str] = {
    "bmi": "体重指数 (BMI)",
    "income_tier": "家庭收入分层",
    "pm25_ug": "环境 PM2.5 暴露浓度",
    "egfr": "肾小球滤过率 (eGFR)",
    "hba1c": "糖化血红蛋白 (HbA1c)",
    "frailty_score": "老年衰弱评分",
    "education": "受教育程度",
}


def enrich_variable_with_clinical_semantics(var_item: Dict[str, Any]) -> Dict[str, Any]:
    vid = var_item.get("var_id", "")
    dom = var_item.get("domain", "用户宽表扩展大数据特征")
    dmeta = CLINICAL_DIMENSION_META.get(dom, CLINICAL_DIMENSION_META["用户宽表扩展大数据特征"])
    vmeta = CLINICAL_FRIENDLY_VAR_LABELS.get(vid, {})

    if vid.startswith("ext."):
        raw_c = vid.split(".", 1)[1].lower()
        friendly = EXT_COL_COMMON_ALIASES.get(raw_c, f"扩展指标：{vid.split('.', 1)[1]}")
        why = "用户数据集自动识别的扩展基线特征，可按需用于人群筛选或基线平衡校正"
    else:
        friendly = vmeta.get("friendly_name") or var_item.get("label", vid)
        why = vmeta.get("clinical_why", "用于平衡接种组与对照组的基线特征差异")

    clean_opts = []
    for opt in var_item.get("options") or []:
        lbl = str(opt.get("label", ""))
        # 去掉末尾括号里的底层代码如 "(1)" / "(INPATIENT)"，让临床界面更清爽
        clean_lbl = lbl.split(" (")[0].strip() if " (" in lbl else lbl
        clean_opts.append({**opt, "clinical_label": clean_lbl})

    return {
        **var_item,
        "clinical_group": dmeta["clinical_group"],
        "clinical_name": friendly,
        "clinical_why": why,
        "options": clean_opts if clean_opts else var_item.get("options"),
    }


# Only use curated labels in portable output. Source labels, filter summaries,
# SQL, comments and uploaded filenames can contain identifying free text.
VACCINES = {
    "VAX_FLU": "流感疫苗",
    "VAX_HBV": "乙肝疫苗",
    "VAX_HPV": "HPV 疫苗",
    "VAX_ROTA": "轮状病毒疫苗",
}
OUTCOMES = {
    "OUT_MACE": "心肌梗死或脑梗死编码",
    "OUT_FLU_CONF": "流感诊断编码",
    "OUT_HCC": "肝脏恶性肿瘤或肝硬化编码",
    "OUT_INTUSS": "肠套叠编码",
    "OUT_FEBRILE_SZ": "惊厥编码",
    "OUT_CELLULITIS": "蜂窝织炎编码",
    "OUT_URI": "急性上呼吸道感染编码",
    "OUT_MS": "多发性硬化编码",
}
METRICS = {"COHORT_TTE": "HR", "SCCS": "RI"}
COUNT_KEYS = {
    "HR": ("n_exposed", "n_unexposed", "events_exposed_masked", "events_unexposed_masked"),
    "RI": ("n_vaccinated_cohort", "window_risk_1_7d_events", "window_control_22_63d_events"),
}


def _number(value: Any) -> Optional[float]:
    # Never treat a missing value or a suppressed cell such as "<5" as a number.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None


def _stats(run: dict) -> dict:
    return (run.get("reproducibility") or {}).get("intermediate_statistics") or {}


def _threshold(run: dict) -> Optional[int]:
    bounds = [(run.get("release") or {}).get("k", 5), (run.get("filters") or {}).get("k_anonymity", 5)]
    if not all(type(v) is int and v >= 1 for v in bounds):
        return None
    return max(5, *bounds)


def report_counts(run: dict) -> dict:
    """Only use designated primary counts, with no totals enabling subtraction."""
    threshold = _threshold(run)
    metric = METRICS.get(run.get("design_code"))
    if threshold is None or metric is None or run.get("insufficient_power") is not False:
        return {}
    stats = _stats(run)
    out = {}
    for key in COUNT_KEYS[metric]:
        value = _number(stats.get(key))
        if value is None or not value.is_integer() or value < threshold:
            return {}
        out[key] = int(value)
    if metric == "HR":
        # These cohorts use first events. Guard both events and their complements.
        for group in ("exposed", "unexposed"):
            if out["n_" + group] - out["events_" + group + "_masked"] < threshold:
                return {}
    return out


def _crude_difference(run: dict) -> Optional[float]:
    """Descriptive event rate per 10,000 person-years, exposed minus reference."""
    counts = report_counts(run)
    stats = _stats(run)
    if not counts or run.get("design_code") != "COHORT_TTE":
        return None
    years = [_number(stats.get("person_years_" + group)) for group in ("exposed", "unexposed")]
    if any(value is None or value <= 0 for value in years):
        return None
    difference = 10000 * (
        counts["events_exposed_masked"] / years[0] - counts["events_unexposed_masked"] / years[1]
    )
    return round(difference, 2) if math.isfinite(difference) else None


def _calibration_text(run: dict) -> str:
    cal = run.get("calibration") or {}
    null = cal.get("null_distribution") or {}
    if cal.get("available") is False:
        return "未进行负对照经验校准。主结果为未经该校准的模型估计。"
    if (
        cal.get("calibrated_targets")
        and _number(null.get("mu_sys")) is not None
        and _number(null.get("sigma_sys")) is not None
        and null["sigma_sys"] >= 0
    ):
        if run.get("primary_calibrated") is False:
            return "主结果未校准。负对照校准仅用于敏感性分析，适用性待核实。"
        return "已进行负对照经验校准。仍需复核负对照的适用性和残余偏倚。"
    return "经验校准状态待核实。"


def _evidence(run: dict, metric: str) -> tuple:
    """Check interval, test and engine direction together, even for historic runs."""
    if run.get("insufficient_power") is True:
        return "LOW_POWER", "统计把握度不足", "事件信息不足，暂缓方向判定。"
    est = _number(run.get("primary_effect"))
    ci = run.get("primary_ci")
    p = _number(run.get("primary_p"))
    if (
        not metric
        or run.get("effect_metric_name", metric) != metric
        or est is None
        or est <= 0
        or not isinstance(ci, (list, tuple))
        or len(ci) != 2
        or any(_number(x) is None for x in ci)
        or not 0 < ci[0] <= est <= ci[1]
        or p is None
        or not 0 <= p <= 1
    ):
        return "INCOMPLETE", "结果待核查", "效应量、区间、指标或 P 值缺失或异常，暂缓判读。"
    lower, upper = ci
    side = "BENEFIT" if upper < 1 else "RISK" if lower > 1 else "NULL"
    direction = run.get("direction")
    if (side != "NULL") != (p < 0.05) or (
        direction is not None and direction not in (side, side + "_STRONG", side + "_MOD")
    ):
        return "INCONSISTENT", "结果待核查", "置信区间、P 值与方向标记未能相互印证。请核对未舍入结果。"
    noun = "瞬时发生风险" if metric == "HR" else "事件发生率"
    ref = "接种组相对参照组" if metric == "HR" else "风险窗相对对照窗"
    if side == "NULL":
        return side, "方向未确定", "置信区间包含 1，现有结果不能排除风险上升或下降。"
    change = "较低" if side == "BENEFIT" else "较高"
    return side, f"{noun}{change}", f"{ref}的{noun}{change}。这项观察性关联仍需验证。"


def build_clinical_translation(
    run_result: Dict[str, Any],
    study_purpose: str = "VE_EFFECTIVENESS",
) -> Dict[str, Any]:
    """Summarize association and uncertainty. Never infer causation or missing denominators."""
    run = run_result
    metric = METRICS.get(run.get("design_code"), "")
    vaccine = VACCINES.get((run.get("vaccine") or {}).get("id"), "方案指定疫苗")
    outcome = OUTCOMES.get((run.get("outcome") or {}).get("id"), "方案指定结局")
    design = {"HR": "队列随访比较 · Cox 模型", "RI": "自身对照 · 接种后第 1–7 天与第 22–63 天比较"}.get(
        metric, "设计待核实"
    )
    status, badge, finding = _evidence(run, metric)
    if run.get("review_blocks") and not run.get("insufficient_power"):
        status, badge, finding = "INCOMPLETE", "需重新审核", "协议或模型诊断未通过，暂缓解释。"
    counts = report_counts(run)
    if (
        status in ("RISK", "BENEFIT", "NULL")
        and not counts
        and any(key in _stats(run) for key in COUNT_KEYS.get(metric, ()))
    ):
        status, badge, finding = "SUPPRESSED", "汇总受限", "主分析计数未通过披露检查，暂不展示估计。"
    valid = status in ("BENEFIT", "RISK", "NULL")
    display = "暂不展示"
    detail = finding
    p_text = None
    crude = None
    power = "未提供可解释的最小可检出相对风险。"
    robustness = "需在授权环境复核原始分析和统计诊断。"
    absolute = "不估算绝对影响。"
    if valid:
        est, p = run["primary_effect"], run["primary_p"]
        lo, hi = run["primary_ci"]
        p_text = "P < 0.001" if p < 0.001 else f"P = {p:.6g}"
        display = f"{metric} = {est:.5g}"
        detail = f"95% CI {lo:.5g}–{hi:.5g}，{p_text}"
        mdrr = _number(run.get("mdrr"))
        if mdrr is not None and mdrr > 0 and mdrr != 1:
            direction = "升高" if mdrr > 1 else "下降"
            power = f"估算的最小可检出相对风险为 {mdrr:.4g}（{direction}方向）。更小的变化可能无法识别。"
        ev = _number(run.get("e_value"))
        robustness = _calibration_text(run)
        if run.get("method_trace"):
            power = "事件数仅用于可估计性筛查，未完成独立的事前样本量设计。"
        if not run.get("method_trace") and ev is not None and ev >= 1:
            robustness += f" E 值为 {ev:.4g}，仅作未测量混杂的敏感性参考。"
        if metric == "HR":
            crude = _crude_difference(run)
            absolute = "缺少同一随访时点的标准化累计风险，暂不报告绝对风险差或预防一例所需接种人数。"
            if crude is not None:
                absolute = f"两组粗发生率差为每万人年 {crude:+.2f} 例（接种组减参照组，未调整）。" + absolute
        else:
            absolute = "未核定接种剂次数及其对应的事件归因，暂不报告每十万剂超额事件数。"
    if not valid:
        action = "请核对病例定义、可用观察期和披露条件，完成复核后再解释结果。"
    elif metric == "RI":
        action = "复核风险窗和对照窗的可观察性、接种日期、事件时间及病例定义，评估年龄和季节因素。"
    else:
        action = "核对两组时间零点、基线可比性、权重分布与失访，开展预设的敏感性分析。"
    brief = f"{vaccine}与{outcome}。{finding}" + (f"{display}（{detail}）。" if valid else "")
    # Retain legacy keys, leaving estimands unsupported by this engine undefined.
    return {
        "study_purpose": study_purpose,
        "metric_name": metric,
        "evidence_status": status,
        "reportable": bool(valid and counts),
        "traffic_light": {"BENEFIT": "GREEN_BENEFIT", "RISK": "RED_RISK", "NULL": "GRAY_NULL"}.get(
            status, "AMBER_LOW_POWER"
        ),
        "badge_text": badge,
        "primary_headline_metric": display,
        "primary_headline_sub": detail,
        "ve_pct": None,
        "ve_ci": None,
        "ard_per_10k_py": None,
        "nnv": None,
        "ar_per_100k_doses": None,
        "crude_rate_difference_per_10k_py": crude,
        "p_text": p_text,
        "absolute_impact_text": absolute,
        "one_sentence_brief": brief,
        "power_clinical_text": power,
        "robustness_clinical_text": robustness,
        "design_plain_zh": design,
        "report_sections": {
            "vaccine": vaccine,
            "outcome": outcome,
            "finding": finding,
            "uncertainty": robustness,
            "next_step": action,
            "policy": "按预设方案继续监测，单次观察结果不足以支持调整接种策略。",
            "cdc": "在授权域内核查时间顺序和病案。记录复核意见，按既定流程评估是否需要专项调查。",
            "technical": "核对协议、数据与结果指纹。复算主模型，确认置信区间、P 值与方向一致。",
        },
    }


def build_version_delta_banner(prev_run: Optional[dict], curr_run: dict) -> Optional[dict]:
    """Compare only compatible analyses without labeling a change as an improvement."""
    if not prev_run or prev_run.get("run_id") == curr_run.get("run_id"):
        return None
    if any(
        prev_run.get(key) != curr_run.get(key) for key in ("dataset_id", "design_code", "effect_metric_name")
    ):
        return None
    for field in ("vaccine", "outcome"):
        if (prev_run.get(field) or {}).get("id") != (curr_run.get(field) or {}).get("id"):
            return None
    prev, curr = (build_clinical_translation(run) for run in (prev_run, curr_run))
    comparable = prev["reportable"] and curr["reportable"]
    msg = "已按新方案完成重算。"
    if comparable:
        msg += f"上次 {prev['primary_headline_metric']}，本次 {curr['primary_headline_metric']}。分析条件变化可能影响比较。"
    else:
        msg += "暂不比较两次结果。"
    return {
        "prev_run_id": prev_run.get("run_id"),
        "prev_filter_summary": prev_run.get("filter_summary"),
        "curr_filter_summary": curr_run.get("filter_summary"),
        "prev_effect": prev_run.get("primary_effect") if comparable else None,
        "curr_effect": curr_run.get("primary_effect") if comparable else None,
        "prev_unadjusted_count": len(prev_run.get("unadjusted_imbalanced_vars") or []),
        "curr_unadjusted_count": len(curr_run.get("unadjusted_imbalanced_vars") or []),
        "summary_banner_zh": msg,
    }
