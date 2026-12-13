"""Exploratory epidemiology engine with content-addressed input and replay."""

from __future__ import annotations

import hashlib
import platform
import scipy
import uuid
import json
import math
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from scipy.optimize import minimize
from scipy.stats import chi2, norm

from vpass.stats.calibration_and_power import (
    compute_e_value,
    compute_power_and_mdrr,
    fit_legend_empirical_null,
    mask_small_cell,
)
from vpass.stats.safety_suite import (
    _binomial_llr,
    _fit_sccs_conditional_poisson_with_season,
    solve_exact_maxsprt_cv,
)
from vpass.stats.schema_profiler import profile_database_variables
from vpass.stats.semantic_translator import build_clinical_translation
from vpass.security.k_anonymity_guard import KAnonymityGuard
from vpass.data_engine.multi_cohort_harmonizer import synthesize_multisite_effects_ohdsi
from vpass.stats.tte_suite import (
    _weighted_breslow_cox_ph,
    _weighted_poisson_rr,
    _weighted_smd,
    _caliper_psm_1to1,
)


DEFAULT_RANDOM_SEED = 20261105

KNOWN_VACCINE_GROUPS: List[Dict[str, Any]] = [
    {
        "id": "VAX_FLU",
        "label": "流感裂解疫苗",
        "codes": ["210801", "210201"],
        "target_cohort_hint": "ELDERLY_FLU",
    },
    {
        "id": "VAX_HBV",
        "label": "重组乙型肝炎疫苗",
        "codes": ["020101", "020201"],
        "target_cohort_hint": "ADULT_HBV",
    },
    {
        "id": "VAX_ROTA",
        "label": "五价轮状病毒疫苗",
        "codes": ["240201", "240101"],
        "target_cohort_hint": "INFANT_ROTA",
    },
    {
        "id": "VAX_HPV",
        "label": "人乳头瘤病毒(HPV)疫苗",
        "codes": ["550301", "550101"],
        "target_cohort_hint": "YOUTH_HPV",
    },
]

KNOWN_DISEASE_OUTCOMES: List[Dict[str, Any]] = [
    {
        "id": "OUT_MACE",
        "label": "首发主要不良心脑血管事件 (MACE)",
        "short_label": "心脑MACE",
        "phecode": "411.2",
        "icd_prefixes": ["I21", "I63"],
        "default_design": "COHORT_TTE",
        "washout_days": 365,
        "followup_days": 365,
    },
    {
        "id": "OUT_FLU_CONF",
        "label": "流感诊断编码候选（未核验化验）",
        "short_label": "确诊流感",
        "phecode": "481.1",
        "icd_prefixes": ["J10", "J11"],
        "default_design": "COHORT_TTE",
        "washout_days": 180,
        "followup_days": 365,
    },
    {
        "id": "OUT_HCC",
        "label": "原发性肝细胞癌与失代偿期肝硬化",
        "short_label": "肝癌肝硬",
        "phecode": "155.1",
        "icd_prefixes": ["C22", "K74"],
        "default_design": "COHORT_TTE",
        "washout_days": 365,
        "followup_days": 1825,
    },
    {
        "id": "OUT_INTUSS",
        "label": "肠套叠编码候选（未核验 Brighton 等级）",
        "short_label": "肠套叠",
        "phecode": "560.1",
        "icd_prefixes": ["K56.1"],
        "default_design": "SCCS",
        "washout_days": 180,
        "followup_days": 63,
    },
    {
        "id": "OUT_FEBRILE_SZ",
        "label": "惊厥诊断编码候选",
        "short_label": "热性惊厥",
        "phecode": "345.3",
        "icd_prefixes": ["R56"],
        "default_design": "SCCS",
        "washout_days": 180,
        "followup_days": 63,
    },
    {
        "id": "OUT_CELLULITIS",
        "label": "蜂窝织炎诊断编码候选",
        "short_label": "蜂窝织炎",
        "phecode": "708.0",
        "icd_prefixes": ["L03"],
        "default_design": "SCCS",
        "washout_days": 180,
        "followup_days": 63,
    },
    {
        "id": "OUT_URI",
        "label": "急性上呼吸道感染 (就医倾向参照)",
        "short_label": "门诊上感",
        "phecode": "465.0",
        "icd_prefixes": ["J06"],
        "default_design": "COHORT_TTE",
        "washout_days": 90,
        "followup_days": 365,
    },
    {
        "id": "OUT_MS",
        "label": "多发性硬化与中枢脱髓鞘",
        "short_label": "多发硬化",
        "phecode": "335.0",
        "icd_prefixes": ["G35"],
        "default_design": "COHORT_TTE",
        "washout_days": 365,
        "followup_days": 365,
    },
]

NEGATIVE_CONTROL_PREFIXES: List[Tuple[str, str]] = [
    ("S93", "踝关节扭伤(阴性对照)"),
    ("S60", "手腕浅表挫伤(阴性对照)"),
    ("S80", "小腿浅表外伤(阴性对照)"),
    ("H25", "老年性白内障门诊(阴性对照)"),
    ("K30", "功能性消化不良(阴性对照)"),
    ("M54", "非特异性背痛(阴性对照)"),
    ("H52", "屈光不正验光(阴性对照)"),
    ("L60", "甲沟及指趾甲疾患(阴性对照)"),
]

DEFAULT_BASE_COVARIATES = [
    "derived.age_years",
    "person.gender_source_value",
    "person.domicile_type",
    "person.baseline_hypertension",
    "person.baseline_diabetes",
    "person.smoke_flag",
]


def now_local_timestamp() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def normalize_where_rules(filters: Optional[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], str, str]:
    """将旧版简单字段 (sex / age_group / date_start / date_end) 与新版通用任意多变量 `where_rules` 统一归一为标准 AST 列表。"""
    flt = dict(filters or {})
    rules: List[Dict[str, Any]] = []
    for r in flt.get("where_rules") or []:
        if isinstance(r, dict) and r.get("var_id"):
            rules.append(
                {
                    "var_id": str(r["var_id"]).strip(),
                    "op": str(r.get("op", "=")).upper().strip(),
                    "value": r.get("value"),
                    "label": r.get("label", ""),
                }
            )

    # 兼容简写参数（避免重复添加相同 var_id）
    existing_vids = {r["var_id"] for r in rules}
    sex_v = str(flt.get("sex", "ALL")).upper()
    if sex_v in ("1", "2") and "person.gender_source_value" not in existing_vids:
        rules.append(
            {
                "var_id": "person.gender_source_value",
                "op": "=",
                "value": sex_v,
                "label": "仅男性" if sex_v == "1" else "仅女性",
            }
        )

    age_v = str(flt.get("age_group", "ALL")).upper()
    if age_v != "ALL" and "derived.age_years" not in existing_vids:
        if age_v == "0-17":
            rules.append(
                {"var_id": "derived.age_years", "op": "<=", "value": 17.9, "label": "<18岁青少年儿童"}
            )
        elif age_v == "18-59":
            rules.append(
                {
                    "var_id": "derived.age_years",
                    "op": "BETWEEN",
                    "value": [18.0, 59.9],
                    "label": "18–59岁成年",
                }
            )
        elif age_v == "60+":
            rules.append({"var_id": "derived.age_years", "op": ">=", "value": 60.0, "label": "≥60岁老年"})

    dt_start = (flt.get("date_start") or "").strip()[:10]
    dt_end = (flt.get("date_end") or "").strip()[:10]
    for r in rules:
        if r["var_id"] == "temporal.study_window":
            val = r.get("value")
            if isinstance(val, list) and len(val) == 2:
                dt_start = dt_start or str(val[0])[:10]
                dt_end = dt_end or str(val[1])[:10]
            elif r["op"] == ">=":
                dt_start = dt_start or str(val)[:10]
            elif r["op"] == "<=":
                dt_end = dt_end or str(val)[:10]

    return rules, dt_start, dt_end


def format_filter_summary(
    filters: Optional[Dict[str, Any]], var_label_lookup: Optional[Dict[str, str]] = None
) -> str:
    rules, dt_start, dt_end = normalize_where_rules(filters)
    parts: List[str] = []
    vmap = var_label_lookup or {
        "person.gender_source_value": "性别",
        "derived.age_years": "年龄",
        "person.domicile_type": "户籍",
        "person.gbcode": "区划",
        "person.baseline_hypertension": "高血压",
        "person.baseline_diabetes": "糖尿病",
        "person.family_tumor_history": "肿瘤家族史",
        "person.smoke_flag": "吸烟史",
        "drug_exposure.dose_number": "接种剂次",
        "drug_exposure.inoc_free": "免费属性",
        "drug_exposure.corp_code": "疫苗厂商",
        "derived.concomitant_drug": "合并处方药",
        "derived.high_visit_utilization": "高频就医",
        "condition_occurrence.outcome_setting": "结局来源",
        "derived.lab_unl_abnormal": "检验超上限",
    }
    for r in rules:
        if r["var_id"] == "temporal.study_window":
            continue
        if r.get("label"):
            parts.append(str(r["label"]))
            continue
        vname = vmap.get(r["var_id"], r["var_id"].split(".")[-1])
        val = r["value"]
        if r["var_id"] == "person.gender_source_value" and r["op"] == "=":
            parts.append("仅男性" if str(val) == "1" else ("仅女性" if str(val) == "2" else f"性别={val}"))
        elif r["var_id"] == "condition_occurrence.outcome_setting" and str(val) == "SEVERE_ONLY":
            parts.append("仅住院/专病重症确诊")
        elif isinstance(val, list):
            parts.append(f"{vname}∈[{val[0]}~{val[1]}]")
        else:
            parts.append(f"{vname}{r['op']}{val}")

    if not parts:
        parts.append("全人群")

    if dt_start and dt_end:
        parts.append(f"{dt_start}~{dt_end}")
    elif dt_start:
        parts.append(f"{dt_start}起")
    elif dt_end:
        parts.append(f"截至{dt_end}")
    else:
        parts.append("全观察期")

    covs = (filters or {}).get("adjustment_covariates")
    if isinstance(covs, list) and len(covs) > len(DEFAULT_BASE_COVARIATES):
        parts.append(f"扩展协变量({len(covs)}项)")

    return " · ".join(parts)


def discover_database_catalog(
    db_path: Path,
    custom_items: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """实时扫描当前激活 OMOP 数据库：同时返回疫苗目录、疾病结局目录及全库多表动态变量画像 (`schema_variables`)。"""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    cur = conn.cursor()

    n_total = cur.execute("SELECT COUNT(*) FROM person").fetchone()[0]
    sex_rows = cur.execute(
        "SELECT gender_source_value, COUNT(*) FROM person GROUP BY gender_source_value"
    ).fetchall()
    sex_breakdown = {str(r[0]): int(r[1]) for r in sex_rows}

    dt_row = cur.execute(
        """
        SELECT MIN(d), MAX(d) FROM (
            SELECT MIN(exposure_start_date) AS d FROM drug_exposure WHERE exposure_start_date != ''
            UNION ALL
            SELECT MAX(exposure_start_date) AS d FROM drug_exposure WHERE exposure_start_date != ''
            UNION ALL
            SELECT MIN(condition_start_date) AS d FROM condition_occurrence WHERE condition_start_date != ''
            UNION ALL
            SELECT MAX(condition_start_date) AS d FROM condition_occurrence WHERE condition_start_date != ''
        ) WHERE d IS NOT NULL AND length(d) >= 10
        """
    ).fetchone()
    min_dt = (dt_row[0] or "2021-01-01")[:10]
    max_dt = (dt_row[1] or "2026-10-31")[:10]

    raw_vax = cur.execute(
        """
        SELECT standard_code, MAX(exposure_name), COUNT(DISTINCT person_id) AS n_p
        FROM drug_exposure
        WHERE COALESCE(exposure_class, 'VACCINE') = 'VACCINE' AND standard_code IS NOT NULL AND standard_code != ''
        GROUP BY standard_code
        ORDER BY n_p DESC
        """
    ).fetchall()
    code_to_cnt = {str(r[0]): (str(r[1] or r[0]), int(r[2])) for r in raw_vax}

    discovered_vaccines: List[Dict[str, Any]] = []
    covered_codes = set()
    for vg in KNOWN_VACCINE_GROUPS:
        present_codes = [c for c in vg["codes"] if c in code_to_cnt]
        if present_codes:
            ph = ",".join("?" for _ in present_codes)
            n_p = cur.execute(
                f"SELECT COUNT(DISTINCT person_id) FROM drug_exposure WHERE standard_code IN ({ph})",
                present_codes,
            ).fetchone()[0]
            discovered_vaccines.append(
                {
                    "id": vg["id"],
                    "label": vg["label"],
                    "codes": present_codes,
                    "n_exposed": int(n_p),
                    "target_cohort_hint": vg.get("target_cohort_hint", ""),
                    "in_db": True,
                }
            )
            covered_codes.update(present_codes)

    for vcode, (vname, n_p) in code_to_cnt.items():
        if vcode not in covered_codes:
            discovered_vaccines.append(
                {
                    "id": f"VAX_DB_{vcode}",
                    "label": f"{vname} ({vcode})",
                    "codes": [vcode],
                    "n_exposed": n_p,
                    "target_cohort_hint": "",
                    "in_db": True,
                }
            )

    discovered_outcomes: List[Dict[str, Any]] = []
    covered_prefixes = set()
    for oc in KNOWN_DISEASE_OUTCOMES:
        like_sql = " OR ".join(f"icd10_code LIKE '{p}%'" for p in oc["icd_prefixes"])
        cnt = cur.execute(
            f"SELECT COUNT(DISTINCT person_id) FROM condition_occurrence WHERE ({like_sql}) AND COALESCE(present_on_admission,'4')!='1'"
        ).fetchone()[0]
        discovered_outcomes.append(
            {
                **oc,
                "n_patients_raw": int(cnt),
                "n_patients_masked": mask_small_cell(int(cnt)),
                "in_db": int(cnt) > 0,
            }
        )
        for p in oc["icd_prefixes"]:
            covered_prefixes.add(p[:3].upper())

    extra_icds = cur.execute(
        """
        SELECT SUBSTR(icd10_code, 1, 3) AS pfx, MAX(condition_name), COUNT(DISTINCT person_id) AS cnt
        FROM condition_occurrence
        WHERE icd10_code IS NOT NULL AND LENGTH(icd10_code) >= 3
        GROUP BY pfx
        HAVING cnt >= 5
        ORDER BY cnt DESC
        LIMIT 10
        """
    ).fetchall()
    neg_pfx_set = {p[0][:3] for p in NEGATIVE_CONTROL_PREFIXES} | {"I25", "K21"}
    for pfx, cname, cnt in extra_icds:
        pfx_u = str(pfx).upper()
        if pfx_u not in covered_prefixes and pfx_u not in neg_pfx_set:
            clean_name = (cname or pfx_u).split("(")[0][:18]
            discovered_outcomes.append(
                {
                    "id": f"OUT_DB_{pfx_u}",
                    "label": f"{clean_name} ({pfx_u})",
                    "short_label": f"{clean_name[:5]}",
                    "phecode": pfx_u,
                    "icd_prefixes": [pfx_u],
                    "default_design": "COHORT_TTE",
                    "washout_days": 365,
                    "followup_days": 365,
                    "n_patients_raw": int(cnt),
                    "n_patients_masked": mask_small_cell(int(cnt)),
                    "in_db": True,
                }
            )
            covered_prefixes.add(pfx_u)

    for item in custom_items or []:
        if item.get("item_type") == "vaccine":
            vcodes = [c.strip() for c in str(item.get("codes_csv", "")).split(",") if c.strip()]
            if vcodes and not any(v["id"] == item["id"] for v in discovered_vaccines):
                ph = ",".join("?" for _ in vcodes)
                n_p = cur.execute(
                    f"SELECT COUNT(DISTINCT person_id) FROM drug_exposure WHERE standard_code IN ({ph})",
                    vcodes,
                ).fetchone()[0]
                discovered_vaccines.append(
                    {
                        "id": item["id"],
                        "label": item["label"],
                        "codes": vcodes,
                        "n_exposed": int(n_p),
                        "target_cohort_hint": "",
                        "in_db": int(n_p) > 0,
                        "is_custom": True,
                    }
                )
        elif item.get("item_type") == "outcome":
            pfxs = [c.strip().upper() for c in str(item.get("icd_prefixes_csv", "")).split(",") if c.strip()]
            if pfxs and not any(o["id"] == item["id"] for o in discovered_outcomes):
                like_sql = " OR ".join(f"icd10_code LIKE '{p}%'" for p in pfxs)
                cnt = cur.execute(
                    f"SELECT COUNT(DISTINCT person_id) FROM condition_occurrence WHERE ({like_sql})"
                ).fetchone()[0]
                discovered_outcomes.append(
                    {
                        "id": item["id"],
                        "label": item["label"],
                        "short_label": item.get("short_label") or item["label"][:6],
                        "phecode": item.get("phecode") or pfxs[0],
                        "icd_prefixes": pfxs,
                        "default_design": item.get("default_design", "COHORT_TTE"),
                        "washout_days": int(item.get("washout_days", 365)),
                        "followup_days": int(item.get("followup_days", 365)),
                        "n_patients_raw": int(cnt),
                        "n_patients_masked": mask_small_cell(int(cnt)),
                        "in_db": int(cnt) > 0,
                        "is_custom": True,
                    }
                )

    conn.close()
    var_profile = profile_database_variables(db_path)
    return {
        "total_persons": int(n_total),
        "sex_breakdown": {
            "ALL": int(n_total),
            "1": int(sex_breakdown.get("1", 0)),
            "2": int(sex_breakdown.get("2", 0)),
        },
        "date_bounds": {"min_date": min_dt, "max_date": max_dt},
        "vaccines": discovered_vaccines,
        "outcomes": discovered_outcomes,
        "schema_variables": var_profile,
    }


def _fit_l2_logistic_ps(
    X: np.ndarray, trt: np.ndarray, l2_reg: float = 1.5, diagnostics=None
) -> Tuple[np.ndarray, np.ndarray]:
    if diagnostics is None:
        diagnostics = {}
    if X.shape[1] == 0:
        p_m = float(np.clip(np.mean(trt), 0.05, 0.95))
        return np.full(len(trt), p_m), np.ones(len(trt))
    n, p = X.shape
    Xd = np.column_stack([np.ones(n), X])

    def nll_and_grad(theta):
        z = np.clip(Xd @ theta, -18.0, 18.0)
        prob = 1.0 / (1.0 + np.exp(-z))
        reg = 0.5 * l2_reg * float(np.sum(theta[1:] ** 2))
        loss = -float(np.sum(trt * np.log(prob + 1e-12) + (1.0 - trt) * np.log(1.0 - prob + 1e-12))) + reg
        grad = Xd.T @ (prob - trt)
        grad[1:] += l2_reg * theta[1:]
        return loss, grad

    opt = minimize(nll_and_grad, x0=np.zeros(p + 1), jac=True, method="BFGS")
    ps = 1.0 / (1.0 + np.exp(-np.clip(Xd @ opt.x, -12.0, 12.0)))
    grad = float(np.max(np.abs(opt.jac)))
    if not np.isfinite(opt.x).all() or not np.isfinite(grad) or grad > 1e-4:
        raise ValueError("倾向评分优化未达到梯度阈值，停止估计")
    diagnostics.update(
        l2=l2_reg, iterations=int(opt.nit), gradient=grad, clipped=int(np.sum((ps < 0.025) | (ps > 0.975)))
    )
    raw_ps = ps.copy()
    ps = np.clip(ps, 0.025, 0.975)
    p_marg = float(np.mean(trt))
    sw = np.where(trt == 1, p_marg / ps, (1.0 - p_marg) / (1.0 - ps))
    q01, q99 = np.quantile(sw, [0.01, 0.99])
    sw = np.clip(sw, q01, q99)
    diagnostics.update(prevalence=p_marg, q01=float(q01), q99=float(q99))
    return raw_ps, sw


def _stratified_weighted_breslow_cox_ph(
    time_arr: np.ndarray,
    event_arr: np.ndarray,
    trt_arr: np.ndarray,
    weights: np.ndarray,
    strata_arr: np.ndarray,
) -> Dict[str, Any]:
    """
    多中心按数据源分层的加权 Breslow Cox 比例风险回归 (Batch-Stratified Weighted Cox PH)：
    允许 A/B/C 每个来源项目拥有各自独立的基线风险函数 h_{0s}(t)，对各中心偏似然求梯度与海森矩阵之和：
    l(beta) = sum_{s in {A,B,C}} l_s(beta)，彻底消除不同医院/社区队列基线发病率差异引发的多中心辛普森悖论！
    """
    uniq_s = list(dict.fromkeys(strata_arr.tolist()))
    if len(uniq_s) <= 1:
        return _weighted_breslow_cox_ph(time_arr, event_arr, trt_arr, weights)

    beta = 0.0
    for _ in range(35):
        grad_tot = 0.0
        hess_tot = 0.0
        for s_val in uniq_s:
            m = strata_arr == s_val
            if (
                int(np.sum(event_arr[m])) < 2
                or int(np.sum(trt_arr[m] == 1)) < 2
                or int(np.sum(trt_arr[m] == 0)) < 2
            ):
                continue
            t_s, e_s, x_s, w_s = time_arr[m], event_arr[m], trt_arr[m], weights[m]
            order = np.argsort(-t_s)
            t_ord, e_ord, x_ord, w_ord = t_s[order], e_s[order], x_s[order], w_s[order]
            exp_bx = np.exp(np.clip(beta * x_ord, -15.0, 15.0))
            w_exp = w_ord * exp_bx
            s0 = np.cumsum(w_exp)
            s1 = np.cumsum(w_exp * x_ord)
            s2 = s1  # since x_ord in {0, 1}, x^2 == x
            # Handle tied event times via group end index
            ev_idx = np.where(e_ord == 1)[0]
            for idx_e in ev_idx:
                # find last index with same time
                tie_end = idx_e
                while tie_end + 1 < len(t_ord) and t_ord[tie_end + 1] == t_ord[idx_e]:
                    tie_end += 1
                denom = max(s0[tie_end], 1e-12)
                mean_x = s1[tie_end] / denom
                var_x = max(0.0, (s2[tie_end] / denom) - (mean_x**2))
                grad_tot += w_ord[idx_e] * (x_ord[idx_e] - mean_x)
                hess_tot += w_ord[idx_e] * var_x
        if hess_tot <= 1e-10:
            break
        step = np.clip(grad_tot / hess_tot, -1.0, 1.0)
        beta += float(step)
        if abs(step) < 1e-6:
            break

    se = math.sqrt(1.0 / max(hess_tot, 1e-6))
    hr = math.exp(beta)
    ci = [round(math.exp(beta - 1.96 * se), 3), round(math.exp(beta + 1.96 * se), 3)]
    p_val = float(2.0 * norm.sf(abs(beta / max(se, 1e-9))))
    return {
        "hr": round(hr, 3),
        "log_rr": round(beta, 6),
        "se_log_rr": round(se, 6),
        "ci": ci,
        "p_value": p_val,
    }


def _match_psm_1to1(
    ps: np.ndarray, trt: np.ndarray, seed: int = DEFAULT_RANDOM_SEED
) -> Tuple[np.ndarray, int]:
    logit_ps = np.log(ps / (1.0 - ps))
    mask = _caliper_psm_1to1(logit_ps, trt, seed=seed, min_caliper=0.05)
    return mask.astype(float), int(mask.sum() // 2)


def _parse_ymd_to_ord(s: str, default_ord: int) -> int:
    if not s or len(s) < 10:
        return default_ord
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").toordinal()
    except ValueError:
        return default_ord


def _eval_rule_on_feature(val: Any, op: str, target: Any) -> bool:
    if val is None:
        return False
    op_u = op.upper()
    if op_u in ("=", "=="):
        if isinstance(val, (int, float)) and str(target).replace(".", "", 1).replace("-", "", 1).isdigit():
            return float(val) == float(target)
        return str(val) == str(target)
    if op_u in ("!=", "<>"):
        return str(val) != str(target)
    if op_u == "IN":
        items = target if isinstance(target, list) else [x.strip() for x in str(target).split(",")]
        return str(val) in {str(x) for x in items}
    try:
        fv = float(val)
        if op_u == ">=":
            return fv >= float(target)
        if op_u == "<=":
            return fv <= float(target)
        if op_u == ">":
            return fv > float(target)
        if op_u == "<":
            return fv < float(target)
        if op_u == "BETWEEN" and isinstance(target, list) and len(target) == 2:
            return float(target[0]) <= fv <= float(target[1])
    except (ValueError, TypeError):
        sval = str(val)
        if op_u == ">=":
            return sval >= str(target)
        if op_u == "<=":
            return sval <= str(target)
    raise ValueError("不支持的比较符")


def _load_rich_person_feature_store(
    conn: sqlite3.Connection, ref_year_ord: int
) -> Tuple[Dict[int, Dict[str, Any]], List[str], Dict[str, Dict[int, List[int]]]]:
    """一次性加载全库多表关联特征字典 + 带时间戳的事件序列（供因果 DAG 索引日 T0 时间序守卫严格切分基线窗口）。"""
    cur = conn.cursor()
    tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}

    visit_ords_map: Dict[int, List[int]] = {}
    visit_cnt_map: Dict[int, int] = {}
    if "visit_occurrence" in tables:
        for pid_v, vdt in cur.execute("SELECT person_id, visit_start_date FROM visit_occurrence").fetchall():
            if pid_v is not None:
                pi = int(pid_v)
                visit_cnt_map[pi] = visit_cnt_map.get(pi, 0) + 1
                vo = _parse_ymd_to_ord(str(vdt or ""), 0)
                if vo > 0:
                    visit_ords_map.setdefault(pi, []).append(vo)

    drug_ords_map: Dict[int, List[int]] = {}
    concom_drug_set = set()
    if "drug_exposure" in tables:
        for pid_d, ddt in cur.execute(
            "SELECT person_id, exposure_start_date FROM drug_exposure WHERE exposure_class='DRUG'"
        ).fetchall():
            if pid_d is not None:
                pi = int(pid_d)
                concom_drug_set.add(pi)
                do = _parse_ymd_to_ord(str(ddt or ""), 0)
                if do > 0:
                    drug_ords_map.setdefault(pi, []).append(do)

    lab_ords_map: Dict[int, List[int]] = {}
    lab_abn_set = set()
    if "measurement" in tables:
        for pid_m, mdt in cur.execute(
            "SELECT person_id, measurement_date FROM measurement WHERE unl_ratio > 1.0"
        ).fetchall():
            if pid_m is not None:
                pi = int(pid_m)
                lab_abn_set.add(pi)
                mo = _parse_ymd_to_ord(str(mdt or ""), 0)
                if mo > 0:
                    lab_ords_map.setdefault(pi, []).append(mo)

    ext_cols: List[str] = []
    ext_map: Dict[int, Dict[str, Any]] = {}
    if "person_extended_attributes" in tables:
        cinfo = cur.execute("PRAGMA table_info(person_extended_attributes)").fetchall()
        ext_cols = [r[1] for r in cinfo if r[1] != "person_id"]
        if ext_cols:
            sel_e = (
                "SELECT person_id, "
                + ", ".join('"' + col.replace('"', '""') + '"' for col in ext_cols)
                + " FROM person_extended_attributes"
            )
            for erow in cur.execute(sel_e).fetchall():
                epid = int(erow[0])
                ext_map[epid] = {f"ext.{ext_cols[k]}": erow[k + 1] for k in range(len(ext_cols))}

    p_rows = cur.execute(
        """
        SELECT p.person_id, p.cohort_group, p.gender_source_value, p.birth_date,
               p.domicile_type, p.gbcode, p.baseline_hypertension, p.baseline_diabetes,
               p.smoke_status, p.family_tumor_history,
               op.observation_period_start_date, op.observation_period_end_date
        FROM person p
        JOIN observation_period op ON p.person_id = op.person_id
        """
    ).fetchall()

    store: Dict[int, Dict[str, Any]] = {}
    for r in p_rows:
        pid = int(r[0])
        if pid in store:
            raise ValueError("存在重复个体或多段观察期，请先按协议核定有效观察期")
        b_ord = _parse_ymd_to_ord(str(r[3] or ""), 0)
        age_yrs = round(max(0.1, (ref_year_ord - b_ord) / 365.25), 2)
        v_cnt = visit_cnt_map.get(pid, 0)
        feat = {
            "cohort_group": str(r[1] or ""),
            "person.gender_source_value": str(r[2]) if r[2] else None,
            "_birth_ord": b_ord,
            "derived.age_years": age_yrs if b_ord else None,
            "person.domicile_type": str(r[4]) if r[4] else None,
            "person.gbcode": str(r[5] or ""),
            "person.baseline_hypertension": int(r[6]) if r[6] not in (None, "") else None,
            "person.baseline_diabetes": int(r[7]) if r[7] not in (None, "") else None,
            "person.smoke_flag": int(str(r[8]) in ("1", "2")) if r[8] not in (None, "") else None,
            "person.family_tumor_history": int(r[9]) if r[9] not in (None, "") else None,
            "derived.concomitant_drug": 1 if pid in concom_drug_set else 0,
            "derived.high_visit_utilization": 1 if v_cnt >= 2 else 0,
            "derived.visit_count_raw": v_cnt,
            "derived.lab_unl_abnormal": 1 if pid in lab_abn_set else 0,
            "obs_start_ymd": str(r[10] or ""),
            "obs_end_ymd": str(r[11] or ""),
        }
        if pid in ext_map:
            feat.update(ext_map[pid])
        store[pid] = feat

    temporal_logs = {"visits": visit_ords_map, "drugs": drug_ords_map, "labs": lab_ords_map}
    return store, [f"ext.{c}" for c in ext_cols], temporal_logs


def _digest_json(obj):
    return hashlib.sha256(
        json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(
            "utf-8"
        )
    ).hexdigest()


def result_signature_sha256(result):
    """Cover the entire output other than the runtime identity and digest itself."""
    signed = {k: v for k, v in result.items() if k not in ("run_id", "computed_at")}
    signed["reproducibility"] = dict(result["reproducibility"])
    signed["reproducibility"].pop("result_signature_sha256", None)
    return _digest_json(signed)


def _hash_snapshot(conn):
    """Hash a pinned read transaction. Reject uncheckpointed WAL databases."""
    db = conn.execute("PRAGMA database_list").fetchone()[2]
    if not db:
        return hashlib.sha256(conn.serialize()).hexdigest()
    wal = Path(db + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError("需提供已完成检查点的独立只读数据库快照")
    h = hashlib.sha256()
    with open(db, "rb") as src:
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _build_repro_python_script(meta):
    # This optional arithmetic check alone does not establish reproducibility.
    return (
        f"import math\nlog_effect = {meta['raw_log_effect']!r}\n"
        f"rr_cal = math.exp(log_effect - {meta['mu_null'] or 0.0!r})\n"
    )


def _finalize(result, snapshot, vaccine, outcome):
    result["exploratory"] = True
    result["primary_calibrated"] = False
    cal = result["calibration"]
    result["calibration_available"] = bool(cal.get("available"))
    result["limitations"] = [
        "探索性关联，需独立复核，不能作因果或监管结论",
        (
            "固定窗口，未调整年龄或季节变化。既往病史仅在可观察的洗脱期内核查"
            if result["design_code"] == "SCCS"
            else "按接种日期分布分配参照索引日，未建立逐日序贯风险集"
        ),
    ]
    if result.get("omitted_covariates"):
        result["limitations"].append(
            "因缺失、无变异、编码不支持或共同支撑不足而未纳入的协变量："
            + "、".join(result["omitted_covariates"])
        )
    if not result["calibration_available"]:
        result["limitations"].append(cal.get("reason", "未执行经验校准"))
    trace = result.get("method_trace", {})
    stops = []
    if result.get("insufficient_power"):
        stops.append("当前样本、事件数或完整观察不足，不满足预设估计条件")
    elif "arms" in trace:
        if trace["overlap"] <= 0:
            stops.append("两组倾向评分无共同取值区间")
        if result.get("omitted_covariates"):
            stops.append("预设协变量未全部纳入，请修订方案后重新审核")
        if result.get("multi_batch_report"):
            stops.append("分中心诊断未按本次单中心协议核验")
        if trace["ph"]["p"] is None:
            result["limitations"].append(trace["ph"]["reason"])
        elif trace["ph"]["p"] < 0.05:
            result["limitations"].append("暴露与时间交互提示风险比可能变化，应重点核查分时段结果。")
        if result["max_smd_post"] >= 0.10:
            result["limitations"].append("存在加权后绝对标准化差异达到 0.10 的变量，需复核残余混杂。")
        if min(a["ess_ratio"] for a in trace["arms"]) < 0.5:
            result["limitations"].append("加权后至少一组有效样本量不足原人数的一半。")
    elif trace.get("partial_history", 0):
        result["limitations"].append("部分人员的可见病史不足完整回溯期，需核对研究适用范围。")
    result["review_blocks"] = stops
    if trace:
        result["observed_event_screen"] = result.get("mdrr")
        result.update(mdrr=None, e_value=None, e_value_ci=None)
        trace["cohort_hint"] = vaccine.get("target_cohort_hint", "")
    result["clinical_translation"] = build_clinical_translation(result, result["study_purpose"])
    rep = result["reproducibility"]
    rep["snapshot_sha256"] = snapshot
    rep["software"] = {
        "python": platform.python_version(),
        "numpy": np.__version__,
        "scipy": scipy.__version__,
        "sqlite": sqlite3.sqlite_version,
    }
    rep["source_sha256"] = {
        name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
        for name in (
            "reproducible_engine.py",
            "calibration_and_power.py",
            "safety_suite.py",
            "tte_suite.py",
            "semantic_translator.py",
            "protocol.py",
        )
    }
    params = {
        "dataset_id": result["dataset_id"],
        "dataset_name": result["dataset_name"],
        "vaccine_spec": vaccine,
        "outcome_spec": outcome,
        "filters": result["filters"],
        "random_seed": rep["random_seed"],
    }
    rep["replay_parameters"] = params
    rep["repro_python_script"] += (
        "# 在同一受控环境运行 python replay.py <只读数据库快照> <原结果摘要>\n"
        "if globals().get('__name__') == '__main__':\n"
        "    import json, sys\n"
        "    from pathlib import Path\n"
        "    from vpass.stats.reproducible_engine import run_reproducible_stratified_analysis\n"
        f"    params = json.loads({json.dumps(params, sort_keys=True, ensure_ascii=True)!r})\n"
        "    rep = run_reproducible_stratified_analysis(Path(sys.argv[1]), **params)['reproducibility']\n"
        f"    if rep['input_data_sha256'] != {rep['input_data_sha256']!r}: raise SystemExit('Input mismatch')\n"
        "    if rep['result_signature_sha256'] != sys.argv[2]: raise SystemExit('Result mismatch')\n"
        "    print('Verified', rep['result_signature_sha256'])\n"
    )
    rep["result_signature_sha256"] = result_signature_sha256(result)
    return result


def _primary(bundle, raw, metric):
    if bundle["available"]:
        return bundle["calibrated_targets"][0]
    value = raw[metric]
    ci = raw["ci"]
    ev = compute_e_value(value, ci[0] if value >= 1 else ci[1])
    # Legacy internal field names only. No calibrated row is returned.
    return {"rr_calibrated": value, "ci_calibrated": ci, "p_calibrated": raw["p_value"], **ev}


def run_reproducible_stratified_analysis(
    db_path: Path,
    dataset_id: str,
    dataset_name: str,
    vaccine_spec: Dict[str, Any],
    outcome_spec: Dict[str, Any],
    filters: Optional[Dict[str, Any]] = None,
    random_seed: int = DEFAULT_RANDOM_SEED,
    computed_at: Optional[str] = None,
    run_id_override: Optional[str] = None,
) -> Dict[str, Any]:
    """支持任意多表动态变量条件 (`where_rules`)、动态协变量集 (`adjustment_covariates`) 与全变量残余混杂诊断的可复现统计引擎。"""
    flt = dict(filters or {})
    where_rules, dt_start, dt_end = normalize_where_rules(flt)
    design_req = str(flt.get("design", "AUTO")).upper()
    design = outcome_spec.get("default_design", "COHORT_TTE") if design_req == "AUTO" else design_req
    if design not in ("SCCS", "COHORT_TTE"):
        raise ValueError("仅支持显式 COHORT_TTE 或 SCCS 设计")
    if (
        (dt_start and not _parse_ymd_to_ord(dt_start, 0))
        or (dt_end and not _parse_ymd_to_ord(dt_end, 0))
        or (dt_start and dt_end and dt_start > dt_end)
    ):
        raise ValueError("研究窗口无效")
    washout_days = int(flt.get("washout_days", outcome_spec.get("washout_days", 365)))
    followup_days = int(flt.get("followup_days", outcome_spec.get("followup_days", 365)))
    if washout_days < 0 or followup_days < 1:
        raise ValueError("无效的洗脱期或随访天数")
    selected_cov_ids: List[str] = (
        list(flt.get("adjustment_covariates") or DEFAULT_BASE_COVARIATES) if design == "COHORT_TTE" else []
    )

    ts_str = computed_at or now_local_timestamp()
    filter_summary = format_filter_summary(flt)

    conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
    conn.execute("BEGIN")
    conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
    snapshot = _hash_snapshot(conn)
    statements = []
    conn.set_trace_callback(statements.append)
    cur = conn.cursor()

    ref_year_ord = _parse_ymd_to_ord(dt_start or "2025-01-01", datetime(2025, 1, 1).toordinal())
    win_start_ord = (
        datetime.strptime(dt_start, "%Y-%m-%d").toordinal() if dt_start else datetime.min.toordinal()
    )
    win_end_ord = datetime.strptime(dt_end, "%Y-%m-%d").toordinal() if dt_end else datetime.max.toordinal()

    study_purpose = str(
        flt.get("study_purpose") or ("AEFI_SAFETY" if design == "SCCS" else "VE_EFFECTIVENESS")
    )
    k_anonymity = max(5, int(flt.get("k_anonymity", 5)))
    person_store, ext_var_ids, temporal_logs = _load_rich_person_feature_store(conn, ref_year_ord)
    n_db_total = len(person_store)

    # 若存在扩展列且用户未手动缩减协变量，自动将二分类/连续扩展列加入候选协变量集
    all_candidate_cov_meta: List[Tuple[str, str]] = [
        ("derived.age_years", "基线年龄 (岁)"),
        ("person.gender_source_value", "男性比例"),
        ("person.domicile_type", "常住户籍比例"),
        ("person.baseline_hypertension", "基线原发性高血压"),
        ("person.baseline_diabetes", "基线 2 型糖尿病"),
        ("person.smoke_flag", "吸烟暴露史"),
        ("person.family_tumor_history", "恶性肿瘤家族史"),
        ("derived.concomitant_drug", "合并慢性病处方用药"),
        ("derived.high_visit_utilization", "高频就医活跃度 (≥2次)"),
        ("derived.lab_unl_abnormal", "实验室检验超上限"),
    ]
    for ev_id in ext_var_ids:
        if ev_id != "ext.batch_source":
            all_candidate_cov_meta.append((ev_id, f"扩展特征: {ev_id.split('.', 1)[1]}"))

    # 判断是否有年龄条件规则
    has_explicit_age_rule = any(r["var_id"] == "derived.age_years" for r in where_rules)
    cohort_hint = vaccine_spec.get("target_cohort_hint", "")
    has_cohort_hint_in_db = bool(
        cohort_hint and any(f["cohort_group"] == cohort_hint for f in person_store.values())
    )

    # 分离作用于个体层、暴露层与结局层的动态规则
    person_level_rules = [
        r
        for r in where_rules
        if not r["var_id"].startswith(("drug_exposure.", "condition_occurrence.", "temporal."))
    ]
    exposure_level_rules = [r for r in where_rules if r["var_id"].startswith("drug_exposure.")]
    outcome_setting_rules = [r for r in where_rules if r["var_id"] == "condition_occurrence.outcome_setting"]

    # 读取目标疫苗暴露记录（含 dose_number, inoc_free, corp_code, batch_no 以支持暴露级动态筛选）
    vcodes = list(vaccine_spec.get("codes") or [])
    if not vcodes:
        raise ValueError("缺少疫苗编码")
    exposed_any = set()
    dose_days = {}
    vax_map: Dict[int, Tuple[int, str, Dict[str, str]]] = {}
    if vcodes:
        ph = ",".join("?" for _ in vcodes)
        v_sql = (
            f"SELECT person_id, exposure_start_date, COALESCE(dose_number,''), "
            f"COALESCE(inoc_free,''), COALESCE(corp_code,''), COALESCE(batch_no,'') "
            f"FROM drug_exposure WHERE exposure_class='VACCINE' AND standard_code IN ({ph}) ORDER BY exposure_start_date ASC"
        )
        for pid_v, vdt_s, dose_s, free_s, corp_s, batch_s in cur.execute(v_sql, vcodes).fetchall():
            if pid_v is None or not vdt_s or len(str(vdt_s)) < 10:
                continue
            v_ymd = str(vdt_s)[:10]
            exposed_any.add(int(pid_v))
            dose_days.setdefault(int(pid_v), set()).add(_parse_ymd_to_ord(v_ymd, 0))
            if dt_start and v_ymd < dt_start:
                continue
            if dt_end and v_ymd > dt_end:
                continue
            exp_attrs = {
                "drug_exposure.dose_number": str(dose_s),
                "drug_exposure.inoc_free": str(free_s),
                "drug_exposure.corp_code": str(corp_s),
                "drug_exposure.batch_no": str(batch_s),
            }
            if any(
                not _eval_rule_on_feature(exp_attrs.get(er["var_id"]), er["op"], er["value"])
                for er in exposure_level_rules
            ):
                continue
            pid_i = int(pid_v)
            v_ord = _parse_ymd_to_ord(v_ymd, 0)
            if v_ord > 0:
                # 若筛选高剂次（如 dose_number >= 2），保留满足该条件的暴露记录；否则取最早首剂
                if pid_i not in vax_map:
                    vax_map[pid_i] = (v_ord, v_ymd, exp_attrs)

    # 先基于疫苗全局暴露分布与个体确定性哈希确定每人索引日 T0，实施「因果 DAG 索引日前基线时间序守卫」
    vax_ords = np.sort(np.array([v[0] for v in vax_map.values()], dtype=int))
    median_vax_ord = int(np.median(vax_ords)) if len(vax_ords) > 0 else ((win_start_ord + win_end_ord) // 2)

    post_index_visits_blocked = 0
    post_index_drugs_blocked = 0
    post_index_labs_blocked = 0
    pre_index_visits_retained = 0
    person_t0_cache: Dict[int, Tuple[int, int, str]] = {}

    eligible_persons: Dict[int, Tuple[Dict[str, Any], int, int]] = {}
    for pid, raw_feat in person_store.items():
        if has_cohort_hint_in_db and raw_feat["cohort_group"] != cohort_hint:
            continue
        obs_s = _parse_ymd_to_ord(raw_feat["obs_start_ymd"], 0)
        obs_e = _parse_ymd_to_ord(raw_feat["obs_end_ymd"], 0)
        if not obs_s or not obs_e or obs_e < obs_s:
            raise ValueError("观察期缺失、无效或起止倒置，须先复核数据")
        eff_s = max(obs_s, win_start_ord)
        eff_e = min(obs_e, win_end_ord)
        if eff_e <= eff_s + 7:
            continue

        if pid not in vax_map and (pid in exposed_any or design == "SCCS"):
            continue
        if pid in vax_map:
            trt_p = 1
            idx_o, idx_s, _ = vax_map[pid]
        else:
            trt_p = 0
            if len(vax_ords) > 0:
                p_hash = ((int(random_seed) & 0xFFFFFFFF) ^ ((pid * 2654435761) & 0xFFFFFFFF)) & 0xFFFFFFFF
                p_hash = ((p_hash ^ (p_hash >> 16)) * 2246822507) & 0xFFFFFFFF
                p_hash = ((p_hash ^ (p_hash >> 13)) * 3266489909) & 0xFFFFFFFF
                p_hash = (p_hash ^ (p_hash >> 16)) & 0xFFFFFFFF
                idx_o = int(vax_ords[p_hash % len(vax_ords)])
            else:
                idx_o = median_vax_ord
            if idx_o < eff_s or idx_o >= eff_e:
                continue
            idx_s = datetime.fromordinal(idx_o).strftime("%Y-%m-%d")

        # 无日内时序时，排除索引日及其后记录。
        v_list = temporal_logs["visits"].get(pid, [])
        d_list = temporal_logs["drugs"].get(pid, [])
        m_list = temporal_logs["labs"].get(pid, [])
        v_pre = sum(1 for vo in v_list if obs_s <= vo < idx_o)
        v_post = len(v_list) - v_pre
        d_pre = sum(1 for do in d_list if obs_s <= do < idx_o)
        d_post = len(d_list) - d_pre
        m_pre = sum(1 for mo in m_list if obs_s <= mo < idx_o)
        m_post = len(m_list) - m_pre

        if design == "COHORT_TTE" and idx_o - obs_s < washout_days:
            continue
        if idx_o < obs_s or idx_o >= eff_e:
            continue
        feat = dict(raw_feat)
        if feat["_birth_ord"]:
            if idx_o < feat["_birth_ord"]:
                continue
            feat["derived.age_years"] = round((idx_o - feat["_birth_ord"]) / 365.25, 2)
        feat["derived.visit_count_raw"] = v_pre
        feat["derived.high_visit_utilization"] = 1 if v_pre >= 2 else 0
        feat["derived.concomitant_drug"] = 1 if d_pre >= 1 else 0
        feat["derived.lab_unl_abnormal"] = 1 if m_pre >= 1 else 0

        if any(
            not _eval_rule_on_feature(feat.get(pr["var_id"]), pr["op"], pr["value"])
            for pr in person_level_rules
        ):
            continue

        pre_index_visits_retained += v_pre
        post_index_visits_blocked += v_post
        post_index_drugs_blocked += d_post
        post_index_labs_blocked += m_post
        person_t0_cache[pid] = (trt_p, idx_o, idx_s)
        eligible_persons[pid] = (feat, eff_s, eff_e)

    n_eligible = len(eligible_persons)
    causal_dag_guard_summary = {
        "enabled": True,
        "temporal_rule": "baseline_event_date < T0 (exposure_or_pseudo_index_date)",
        "pre_index_visits_retained": pre_index_visits_retained,
        "post_index_visits_blocked": post_index_visits_blocked,
        "post_index_drugs_blocked": post_index_drugs_blocked,
        "post_index_labs_blocked": post_index_labs_blocked,
        "total_post_treatment_colliders_blocked": post_index_visits_blocked
        + post_index_drugs_blocked
        + post_index_labs_blocked,
    }

    # 读取目标疾病结局（支持结局来源纯度动态限定，如 SEVERE_ONLY 剔除普通门诊轻症）
    icds = list(outcome_spec.get("icd_prefixes") or [])
    if not icds or not all(re.fullmatch(r"[A-Za-z0-9.]+", x) for x in icds):
        raise ValueError("缺少有效的诊断编码")
    like_clause = " OR ".join(f"icd10_code LIKE '{p}%'" for p in icds)
    ev_sql = (
        f"SELECT person_id, condition_start_date, COALESCE(present_on_admission, '4'), COALESCE(source_domain, '') "
        f"FROM condition_occurrence WHERE ({like_clause})"
    )
    all_ev_by_pid: Dict[int, List[Tuple[int, str, str]]] = {}
    for pid_c, cdt_s, poa, sdom in cur.execute(ev_sql).fetchall():
        pid_i = int(pid_c)
        if pid_i not in eligible_persons or not cdt_s or len(str(cdt_s)) < 10:
            continue
        sdom_str = str(sdom)
        skip_dom = False
        for orule in outcome_setting_rules:
            tval = str(orule["value"])
            if tval == "SEVERE_ONLY" and sdom_str == "OUTPATIENT":
                skip_dom = True
            elif tval != "SEVERE_ONLY" and not _eval_rule_on_feature(sdom_str, orule["op"], tval):
                skip_dom = True
        if skip_dom:
            continue
        c_ord = _parse_ymd_to_ord(str(cdt_s), 0)
        if c_ord > 0:
            all_ev_by_pid.setdefault(pid_i, []).append((c_ord, str(cdt_s)[:10], str(poa)))

    nc_like = " OR ".join(f"icd10_code LIKE '{p[0]}%'" for p in NEGATIVE_CONTROL_PREFIXES)
    nc_rows = cur.execute(
        f"SELECT SUBSTR(icd10_code,1,3), person_id, condition_start_date FROM condition_occurrence WHERE ({nc_like})"
    ).fetchall()
    conn.close()

    # Actual queries. Python-side filters are bound in replay_parameters.
    executed_full_sql = ";\n".join(statements)

    clean_records = []
    n_excluded_washout = 0
    n_overlap = 0
    n_partial_history = 0
    for pid in sorted(eligible_persons.keys()):
        feat, eff_s, eff_e = eligible_persons[pid]
        trt, idx_ord, idx_ymd = person_t0_cache[pid]

        if idx_ord < win_start_ord or idx_ord > win_end_ord:
            continue

        evs = sorted(all_ev_by_pid.get(pid, []), key=lambda x: x[0])
        has_history = any(
            idx_ord - washout_days <= eo <= (idx_ord - 15 if design == "SCCS" else idx_ord)
            for eo, _, poa in evs
        )
        if has_history:
            n_excluded_washout += 1
            continue

        end_cap = min(eff_e, idx_ord + followup_days)
        if design == "SCCS" and (end_cap < idx_ord + 63 or eff_s > idx_ord - 14):
            continue  # fixed-duration reference requires complete observation
        if design == "SCCS" and any(-63 <= dt - idx_ord <= 63 and dt != idx_ord for dt in dose_days[pid]):
            n_overlap += 1
            continue
        if design == "SCCS" and idx_ord - _parse_ymd_to_ord(feat["obs_start_ymd"], 0) < washout_days:
            n_partial_history += 1
        if end_cap <= idx_ord:
            continue

        post_evs = [eo for eo, _, poa in evs if idx_ord < eo <= end_cap and poa != "1"]
        if post_evs:
            event_flag = 1
            fu_days = max(1, post_evs[0] - idx_ord)
        else:
            event_flag = 0
            fu_days = max(1, end_cap - idx_ord)

        sccs_offsets = [
            eo - idx_ord
            for eo, _, poa in evs
            if eff_s <= eo <= end_cap and -14 <= (eo - idx_ord) <= 63 and poa != "1"
        ]
        clean_records.append(
            (pid, trt, idx_ord, idx_ymd, event_flag, fu_days, feat, sorted(set(sccs_offsets)))
        )

    n_clean = len(clean_records)
    input_data_sha256 = hashlib.sha256(
        json.dumps(
            {
                "dataset_id": dataset_id,
                "snapshot_sha256": snapshot,
                "study_purpose": study_purpose,
                "k_anonymity": k_anonymity,
                "vaccine_spec": vaccine_spec,
                "outcome_spec": outcome_spec,
                "vaccine": vcodes,
                "outcome": icds,
                "where_rules": where_rules,
                "dt_start": dt_start,
                "dt_end": dt_end,
                "design": design,
                "covariates": sorted(selected_cov_ids),
                "washout_days": washout_days,
                "followup_days": followup_days,
                "n_db": n_db_total,
                "n_eligible": n_eligible,
                "n_clean": n_clean,
                "seed": random_seed,
            },
            sort_keys=True,
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()

    trt_arr = np.array([r[1] for r in clean_records], dtype=int) if clean_records else np.zeros(0, dtype=int)
    ev_arr = np.array([r[4] for r in clean_records], dtype=int) if clean_records else np.zeros(0, dtype=int)
    fu_arr = (
        np.array([r[5] for r in clean_records], dtype=float) if clean_records else np.zeros(0, dtype=float)
    )
    py_arr = fu_arr / 365.25

    n_vax = int(np.sum(trt_arr == 1))
    n_unvax = int(np.sum(trt_arr == 0))
    py_vax = float(np.sum(py_arr[trt_arr == 1]))
    py_unvax = float(np.sum(py_arr[trt_arr == 0]))

    attrition_steps = [
        {"step": 1, "label": "数据库在册总人数", "count": n_db_total, "excluded": 0},
        {
            "step": 2,
            "label": f"符合多维动态条件 ({filter_summary}) 与有效观察期",
            "count": n_eligible,
            "excluded": n_db_total - n_eligible,
        },
        {
            "step": 3,
            "label": f"核对既往史（最多回溯 {washout_days} 天）",
            "count": n_eligible - n_excluded_washout,
            "excluded": n_excluded_washout,
        },
        {
            "step": 4,
            "label": "固定窗口完整且无邻近剂次重叠" if design == "SCCS" else "进入随访的队列成员",
            "count": n_vax + n_unvax,
            "excluded": max(0, n_eligible - n_excluded_washout - (n_vax + n_unvax)),
        },
    ]

    if any(a["count"] - b["excluded"] != b["count"] for a, b in zip(attrition_steps, attrition_steps[1:])):
        raise ValueError("纳排人数无法对账")
    # Fit controls using the same risk sets and follow-up limits as the target.
    pid_to_trt = {
        r[0]: (r[1], r[2], min(eligible_persons[r[0]][2], r[2] + followup_days)) for r in clean_records
    }
    nc_by_pfx = {}
    for pfx, pid_n, cdt_n in nc_rows:
        pid_n = int(pid_n)
        if pid_n not in pid_to_trt:
            continue
        _, start, end = pid_to_trt[pid_n]
        day = _parse_ymd_to_ord(str(cdt_n), 0)
        if start < day <= end:
            times = nc_by_pfx.setdefault(str(pfx), {})
            times[pid_n] = min(times.get(pid_n, day), day)
    nc_estimates = []

    def fit_controls(weights=None):
        for pfx, name in NEGATIVE_CONTROL_PREFIXES:
            times = nc_by_pfx.get(pfx, {})
            if len(times) < 10 or any(icd.startswith(pfx) for icd in icds):
                continue
            if design == "SCCS":
                offsets = [day - pid_to_trt[pid][1] for pid, day in times.items()]
                c1 = sum(1 <= d <= 7 for d in offsets)
                c0 = sum(22 <= d <= 63 for d in offsets)
                if min(c1, c0) < 5:
                    continue
                lr = math.log(6 * c1 / c0)
                se = math.sqrt(1 / c1 + 1 / c0)
            else:
                y = np.array([int(r[0] in times) for r in clean_records])
                if min(y[trt_arr == arm].sum() for arm in (0, 1)) < 5:
                    continue
                ts = np.array(
                    [times.get(r[0], pid_to_trt[r[0]][2]) - r[2] for r in clean_records], dtype=float
                )
                try:
                    est = (
                        _stratified_weighted_breslow_cox_ph(ts, y, trt_arr, weights, batch_labels_arr)
                        if is_multi_batch
                        else _weighted_breslow_cox_ph(ts, y, trt_arr, weights)
                    )
                except (ArithmeticError, ValueError):
                    continue
                lr, se = est["log_rr"], est["se_log_rr"]
            nc_estimates.append(
                {"code": pfx, "name": name, "log_rr": lr, "se_log_rr": se, "rr": round(math.exp(lr), 3)}
            )

    run_id = run_id_override or f"RUN-{uuid.uuid4().hex[:16].upper()}"
    normalized_filters_out = {
        "study_purpose": study_purpose,
        "k_anonymity": k_anonymity,
        "where_rules": where_rules,
        "date_start": dt_start,
        "date_end": dt_end,
        "design": design,
        "adjustment_covariates": selected_cov_ids,
        "washout_days": washout_days,
        "followup_days": followup_days,
    }

    # ==================== 分支 A：自身对照病例系列设计 (SCCS) ====================
    if design == "SCCS":
        vax_records = [r for r in clean_records if r[1] == 1]
        informative = [sum(1 <= off <= 7 or 22 <= off <= 63 for off in r[7]) for r in vax_records]
        cases = sum(c > 0 for c in informative)
        recurrent = sum(c > 1 for c in informative)
        attrition_steps.append(
            dict(step=5, label="主风险窗或对照窗内有事件的个体", count=cases, excluded=n_vax - cases)
        )
        all_offsets, vax_months = [], []
        monthly_buckets: Dict[str, List[int]] = {}
        for r in vax_records:
            ym = datetime.fromordinal(r[2] + 63).strftime("%Y-%m")
            m_int = int(r[3][5:7]) if len(r[3]) >= 7 and r[3][5:7].isdigit() else 1
            for off in r[7]:
                all_offsets.append(off)
                vax_months.append(m_int)
                if 1 <= off <= 7 or 22 <= off <= 63:
                    b = monthly_buckets.setdefault(ym, [0, 0])
                    if 1 <= off <= 7:
                        b[0] += 1
                    b[1] += 1

        off_np = np.array(all_offsets, dtype=int) if all_offsets else np.zeros(0, dtype=int)
        vm_np = np.array(vax_months, dtype=int) if vax_months else np.zeros(0, dtype=int)
        n_r1 = int(((off_np >= 1) & (off_np <= 7)).sum())
        n_ctrl = int(((off_np >= 22) & (off_np <= 63)).sum())
        pwr = compute_power_and_mdrr(max(n_r1, 1.0), max(n_ctrl, 1.0), alpha=0.05, target_power=0.80)

        if recurrent:
            raise ValueError("主比较窗口内同一人有多个事件日，请先复核独立事件定义或更换分析设计")
        if min(n_r1, n_ctrl, cases) < k_anonymity:
            return _pack_insufficient_power_result(
                run_id,
                ts_str,
                dataset_id,
                dataset_name,
                vaccine_spec,
                outcome_spec,
                "自身对照病例系列分析 (SCCS)",
                "SCCS",
                filter_summary,
                normalized_filters_out,
                washout_days,
                followup_days,
                attrition_steps,
                executed_full_sql,
                input_data_sha256,
                random_seed,
                n_r1,
                n_ctrl,
                pwr,
                nc_estimates,
                snapshot,
            )

        fit_controls()
        sccs_fit = _fit_sccs_conditional_poisson_with_season(off_np, vm_np)
        p17 = sccs_fit["primary_1_7d"]
        p821 = sccs_fit["secondary_8_21d"]
        pbuf = sccs_fit["buffer_m14_m1d"]
        # Fixed, fully observed windows, one informative event day per person.
        from vpass.stats.protocol import exact_window

        exact = exact_window(n_r1, n_ctrl, 7, 42)
        p17.update(ci=exact["ci"], p_value=exact["p"], ri=exact["ratio"])

        n_scri_ctrl = int(((off_np >= 22) & (off_np <= 49)).sum())
        disclose_short = n_scri_ctrl >= k_anonymity and not 0 < n_ctrl - n_scri_ctrl < k_anonymity
        short = exact_window(n_r1, n_scri_ctrl, 7, 28) if disclose_short else None

        # A conditional binomial comparison requires one event day per contributing person.
        def single_day_comparison(start, end):
            return all(sum(start <= off <= end or 22 <= off <= 63 for off in r[7]) <= 1 for r in vax_records)

        cal_bundle = fit_legend_empirical_null(
            nc_estimates,
            [
                {
                    "id": outcome_spec["id"],
                    "name": outcome_spec["label"],
                    "log_rr": p17["log_rr"],
                    "se_log_rr": p17["se_log_rr"],
                }
            ],
        )
        # Calibration is a secondary sensitivity exercise, not the primary test.
        alt = _primary(cal_bundle, p17, "ri")
        cal0 = _primary({"available": False}, p17, "ri")
        nd = cal_bundle["null_distribution"]

        p0_binom = 7.0 / 49.0
        sorted_months = sorted(monthly_buckets.keys()) or [
            "2025-01",
            "2025-02",
            "2025-03",
            "2025-04",
            "2025-05",
            "2025-06",
        ]
        cum_tot_list, running_t = [], 0
        for m in sorted_months:
            running_t += monthly_buckets.get(m, [0, 0])[1]
            cum_tot_list.append(running_t)
        cv_exact = solve_exact_maxsprt_cv(cum_tot_list, p0=p0_binom, alpha=0.05, min_events=3)
        cum_r, cum_t = 0, 0
        seq_points = []
        first_alert_month = "未越界"
        for m in sorted_months:
            dr, dt_m = monthly_buckets.get(m, [0, 0])
            cum_r += dr
            cum_t += dt_m
            llr_val = _binomial_llr(cum_r, cum_t, p0_binom)
            crossed = cum_r >= 3 and llr_val >= cv_exact
            if crossed and first_alert_month == "未越界":
                first_alert_month = m
            seq_points.append(
                {
                    "month": m,
                    "cum_risk_events": mask_small_cell(cum_r),
                    "cum_total_events": mask_small_cell(cum_t),
                    "expected_risk_events": round(cum_t * p0_binom, 2),
                    "llr": llr_val,
                    "critical_value": cv_exact,
                    "alert": crossed,
                }
            )

        estimators_table = [
            {
                "method_id": "SCCS_BUFFER",
                "method_label": "接种前缓冲期 [-14, -1] 天（探索性比较）",
                "estimate": pbuf["ri"],
                "ci": pbuf["ci"],
                "se_log": pbuf["se_log_rr"],
                "p_value": pbuf["p_value"],
                "events_info": f"{pbuf['events']} 例 / 14d",
            },
            {
                "method_id": "SCCS_PRIMARY_1_7D",
                "method_label": "主分析 RI · 第 1–7 天（条件二项精确法）",
                "estimate": p17["ri"],
                "ci": p17["ci"],
                "se_log": p17["se_log_rr"],
                "p_value": p17["p_value"],
                "events_info": f"{p17['events']} 例 / 7d (对照窗 {mask_small_cell(n_ctrl)} 例 / 42d)",
            },
            {
                "method_id": "SCCS_SECONDARY_8_21D",
                "method_label": "条件二项精确法 · 次要观察窗 [8, 21] 天",
                "estimate": p821["ri"],
                "ci": p821["ci"],
                "se_log": p821["se_log_rr"],
                "p_value": p821["p_value"],
                "events_info": f"{p821['events']} 例 / 14d",
            },
            {
                "method_id": "SCRI_FIXED_28D",
                "method_label": "固定短对照区间 SCRI ([1, 7] 天 vs [22, 49] 天)",
                "estimate": short["ratio"] if short else None,
                "ci": short["ci"] if short else None,
                "se_log": math.sqrt(1 / n_r1 + 1 / n_scri_ctrl) if short else None,
                "p_value": short["p"] if short else None,
                "events_info": f"{mask_small_cell(n_r1)} vs {mask_small_cell(n_scri_ctrl)} 例",
            },
            {
                "method_id": "SCCS_EMPIRICAL_CALIBRATED",
                "method_label": "经验校准后 RI（敏感性分析）",
                "estimate": alt["rr_calibrated"],
                "ci": alt["ci_calibrated"],
                "se_log": round(math.sqrt(p17["se_log_rr"] ** 2 + (nd["sigma_sys"] or 0) ** 2), 4),
                "p_value": alt["p_calibrated"],
                "events_info": f"E-Value = {cal0['e_value_point']}",
            },
        ]

        if not cal_bundle["available"]:
            estimators_table.pop()
        if not p821["ri"] or p821["raw_n"] < k_anonymity or not single_day_comparison(8, 21):
            estimators_table = [e for e in estimators_table if e["method_id"] != "SCCS_SECONDARY_8_21D"]
        if not pbuf["ri"] or pbuf["raw_n"] < k_anonymity or not single_day_comparison(-14, -1):
            estimators_table = [e for e in estimators_table if e["method_id"] != "SCCS_BUFFER"]
        if short is None:
            estimators_table = [e for e in estimators_table if e["method_id"] != "SCRI_FIXED_28D"]
        grade, direction = _classify_epidemiological_evidence(
            cal0["rr_calibrated"], cal0["ci_calibrated"], cal0["p_calibrated"], cal0["e_value_point"]
        )
        repro_meta = {
            "run_id": run_id,
            "computed_at": ts_str,
            "input_data_sha256": input_data_sha256,
            "random_seed": random_seed,
            "raw_log_effect": p17["log_rr"],
            "raw_se": p17["se_log_rr"],
            "mu_null": nd["mu_sys"],
            "sigma_null": nd["sigma_sys"],
        }
        core_numbers = {
            "design_code": "SCCS",
            "n_clean": n_clean,
            "n_vax": n_vax,
            "primary_estimate": cal0["rr_calibrated"],
            "primary_ci": cal0["ci_calibrated"],
            "p_calibrated": cal0["p_calibrated"],
            "e_value": cal0["e_value_point"],
            "mdrr_harm": pwr["mdrr_harm_upper"],
        }
        result_sha256 = hashlib.sha256(json.dumps(core_numbers, sort_keys=True).encode()).hexdigest()

        for entry in estimators_table:
            if entry["method_id"] in ("SCCS_SECONDARY_8_21D", "SCCS_BUFFER"):
                item = p821 if entry["method_id"] == "SCCS_SECONDARY_8_21D" else pbuf
                aux = exact_window(item["raw_n"], n_ctrl, 14, 42)
                entry.update(estimate=aux["ratio"], ci=aux["ci"], p_value=aux["p"])
        sccs_out = {
            "method_trace": dict(
                window=exact,
                cohort=n_vax,
                cases=cases,
                partial_history=n_partial_history,
                overlap=n_overlap,
                unique_days=True,
                control_days=42,
                risk_days=7,
                sensitivity=short,
            ),
            "run_id": run_id,
            "study_purpose": study_purpose,
            "causal_dag_guard": causal_dag_guard_summary,
            "computed_at": ts_str,
            "dataset_id": dataset_id,
            "dataset_name": dataset_name,
            "vaccine": {"id": vaccine_spec["id"], "label": vaccine_spec["label"], "codes": vcodes},
            "outcome": {
                "id": outcome_spec["id"],
                "label": outcome_spec["label"],
                "phecode": outcome_spec.get("phecode", ""),
                "icd_prefixes": icds,
            },
            "design_code": "SCCS",
            "design_label": "自身对照病例系列分析 (SCCS 固定窗口)",
            "effect_metric_name": "RI",
            "filters": normalized_filters_out,
            "filter_summary": filter_summary,
            "insufficient_power": False,
            "primary_effect": cal0["rr_calibrated"],
            "primary_ci": cal0["ci_calibrated"],
            "primary_p": cal0["p_calibrated"],
            "raw_effect": p17["ri"],
            "raw_ci": p17["ci"],
            "e_value": cal0["e_value_point"],
            "e_value_ci": cal0["e_value_ci"],
            "ease": nd["ease"],
            "mdrr": pwr["mdrr_harm_upper"],
            "evidence_grade": grade,
            "direction": direction,
            "first_alert_month": first_alert_month,
            "headline": f"{vaccine_spec['label']} × {outcome_spec['label']}（{filter_summary}）：探索性未校准相对发生率 RI = {cal0['rr_calibrated']:.3f} (95% CI {cal0['ci_calibrated'][0]:.3f}–{cal0['ci_calibrated'][1]:.3f}, P = {cal0['p_calibrated']:.4g})",
            "estimators": estimators_table,
            "covariate_balance": [],
            "unadjusted_imbalanced_vars": [],
            "sequential_maxsprt": seq_points,
            "calibration": cal_bundle,
            "workflow_steps": _build_transparent_steps(
                vaccine_spec,
                outcome_spec,
                "自身对照病例系列分析 (SCCS)",
                filter_summary,
                washout_days,
                attrition_steps,
                f"核心风险窗 [1,7]d RI = {p17['ri']:.3f}，MaxSPRT 临界值 cv = {cv_exact}（首次越界：{first_alert_month}）",
                cal_bundle.get("reason")
                or f"系统误差 EASE = {nd['ease']:.4f}，校准 RI = {alt['rr_calibrated']:.3f}，E-Value = {cal0['e_value_point']}",
                result_sha256,
            ),
            "reproducibility": {
                "input_data_sha256": input_data_sha256,
                "result_signature_sha256": result_sha256,
                "random_seed": random_seed,
                "executed_sql": executed_full_sql,
                "attrition_steps": attrition_steps,
                "intermediate_statistics": {
                    "n_vaccinated_cohort": n_vax,
                    "window_buffer_m14_m1d_events": mask_small_cell(pbuf["raw_n"]),
                    "window_risk_1_7d_events": mask_small_cell(n_r1),
                    "window_risk_8_21d_events": mask_small_cell(p821["raw_n"]),
                    "window_control_22_63d_events": mask_small_cell(n_ctrl),
                    "raw_log_ri_1_7d": p17["log_rr"],
                    "raw_se_log_ri": p17["se_log_rr"],
                    "empirical_null_mu": nd["mu_sys"],
                    "empirical_null_sigma": nd["sigma_sys"],
                    "maxsprt_exact_cv": cv_exact,
                    "mdrr_80pct_power": pwr["mdrr_harm_upper"],
                },
                "repro_python_script": _build_repro_python_script(repro_meta),
            },
        }
        return _finalize(sccs_out, snapshot, vaccine_spec, outcome_spec)

    # ==================== 分支 B：动态多协变量目标试验模拟队列设计 (COHORT_TTE) ====================
    e1_raw = int(np.sum(ev_arr[trt_arr == 1]))
    e0_raw = int(np.sum(ev_arr[trt_arr == 0]))
    pwr = compute_power_and_mdrr(max(e1_raw, 1.0), max(e0_raw, 1.0), alpha=0.05, target_power=0.80)

    if min(e1_raw, e0_raw) < k_anonymity or pwr["mdrr_harm_upper"] > 4.5 or n_vax < 10 or n_unvax < 15:
        return _pack_insufficient_power_result(
            run_id,
            ts_str,
            dataset_id,
            dataset_name,
            vaccine_spec,
            outcome_spec,
            "探索性观察队列分析 (稳定化 IPTW 加权 Cox 比例风险模型)",
            "COHORT_TTE",
            filter_summary,
            normalized_filters_out,
            washout_days,
            followup_days,
            attrition_steps,
            executed_full_sql,
            input_data_sha256,
            random_seed,
            e1_raw,
            e0_raw,
            pwr,
            nc_estimates,
            snapshot,
        )

    # 提取全库候选协变量数值向量（同时包含已选入 PS 模型的协变量 + 尚未纳入模型的数据库潜在混杂变量）
    def _extract_numeric_vec(vid: str) -> Optional[np.ndarray]:
        vals = []
        for r in clean_records:
            ft = r[6]
            v = ft.get(vid)
            if v is None or v == "":
                missing_covariates.add(vid)
                return None
            if vid == "person.gender_source_value":
                vals.append(1.0 if str(v) in ("1", "M", "MALE") else 0.0)
            elif vid == "person.domicile_type":
                vals.append(1.0 if str(v) == "1" else 0.0)
            else:
                try:
                    vals.append(float(v) if v is not None else 0.0)
                except (ValueError, TypeError):
                    if str(v).upper() not in ("TRUE", "FALSE", "HIGH", "LOW", "YES", "NO"):
                        return None
                    vals.append(float(str(v).upper() in ("TRUE", "HIGH", "YES")))
        arr = np.array(vals, dtype=float)
        if not np.isfinite(arr).all() or float(np.std(arr)) < 1e-7:
            return None
        # Require every binary-by-exposure cell to meet the disclosure threshold.
        uniq = np.unique(arr)
        if len(uniq) <= 2 and set(uniq.tolist()).issubset({0.0, 1.0}):
            if min(int(np.sum((trt_arr == a) & (arr == b))) for a in (0, 1) for b in (0, 1)) < k_anonymity:
                return None
        return arr

    missing_covariates = set()
    active_X_cols: List[np.ndarray] = []
    all_vecs: List[Tuple[str, str, np.ndarray, bool]] = []
    selected_set = set(selected_cov_ids)
    dropped = {}
    missing = {vid: sum(r[6].get(vid) in (None, "") for r in clean_records) for vid in selected_set}
    for vid, vlabel in all_candidate_cov_meta:
        vec = _extract_numeric_vec(vid)
        if vec is None:
            if vid in selected_set:
                values = {str(r[6].get(vid)) for r in clean_records}
                dropped[vid] = (
                    "存在缺失"
                    if missing[vid]
                    else "组内固定或全体恒定" if len(values) == 1 else "取值不可用或组间支撑不足"
                )
            continue
        is_sel = vid in selected_set
        all_vecs.append((vid, vlabel, vec, is_sel))
        if is_sel:
            std_v = (vec - float(np.mean(vec))) / max(float(np.std(vec)), 1e-6)
            active_X_cols.append(std_v)

    # 检测当前数据集是否为 A+B+C 多项目合并数据集 (`ext.batch_source` 含 >=2 个来源批次)
    batch_labels_arr = np.array([str(r[6].get("ext.batch_source") or "SINGLE_SOURCE") for r in clean_records])
    uniq_batches = list(dict.fromkeys(batch_labels_arr.tolist()))
    is_multi_batch = len(uniq_batches) >= 2 and "SINGLE_SOURCE" not in uniq_batches

    # 若为多源合并数据集，自动在倾向评分模型中加入来源中心固定效应指标，防止跨中心招募比例差异造成混杂
    ps_cols_with_batch = list(active_X_cols)
    if is_multi_batch:
        for b_name in uniq_batches[1:]:
            b_ind = (batch_labels_arr == b_name).astype(float)
            if float(np.std(b_ind)) > 1e-6:
                ps_cols_with_batch.append((b_ind - float(np.mean(b_ind))) / float(np.std(b_ind)))

    X_ps = np.column_stack(ps_cols_with_batch) if ps_cols_with_batch else np.zeros((n_clean, 0))
    adaptive_l2 = (
        1.5 if len(ps_cols_with_batch) <= 20 else round(1.5 + 0.12 * (len(ps_cols_with_batch) - 20), 3)
    )
    fit_diag = {}
    ps, sw_iptw = _fit_l2_logistic_ps(X_ps, trt_arr, l2_reg=adaptive_l2, diagnostics=fit_diag)
    psm_weights, n_psm_pairs = _match_psm_1to1(ps, trt_arr, seed=random_seed)
    # 计算 OHDSI Walker 偏好评分 (Preference Score) 临床共同支撑域重叠率 [0.3, 0.7]
    p_prev = min(max(float(np.mean(trt_arr)), 0.01), 0.99)
    ps_clip = np.clip(ps, 0.001, 0.999)
    odds_ratio_pref = (ps_clip / (1.0 - ps_clip)) / (p_prev / (1.0 - p_prev))
    pref_score = odds_ratio_pref / (1.0 + odds_ratio_pref)
    equipoise_pct = round(float(np.mean((pref_score >= 0.30) & (pref_score <= 0.70))) * 100.0, 1)

    w_unif = np.ones(n_clean, dtype=float)
    cov_balance = []
    unadjusted_imbalanced = []
    for vid, vlabel, vec, is_sel in all_vecs:
        smd_raw = round(_weighted_smd(vec, trt_arr, w_unif), 4)
        smd_iptw = round(_weighted_smd(vec, trt_arr, sw_iptw), 4)
        smd_psm = round(_weighted_smd(vec, trt_arr, psm_weights), 4) if n_psm_pairs >= 10 else None
        item = {
            "covariate_id": vid,
            "label": vlabel + ("" if is_sel else " [未纳入模型]"),
            "included_in_model": is_sel,
            "mean_vax": round(float(np.mean(vec[trt_arr == 1])), 3),
            "mean_unvax": round(float(np.mean(vec[trt_arr == 0])), 3),
            "smd_raw": smd_raw,
            "smd_psm": smd_psm,
            "smd_iptw": smd_iptw,
        }
        cov_balance.append(item)
        if (not is_sel) and abs(smd_iptw) >= 0.04:
            unadjusted_imbalanced.append(item)

    fit_controls(sw_iptw)
    est_crude = _weighted_poisson_rr(ev_arr, py_arr, trt_arr, w_unif)
    est_iptw_pois = _weighted_poisson_rr(ev_arr, py_arr, trt_arr, sw_iptw)
    est_psm = (
        _weighted_poisson_rr(ev_arr, py_arr, trt_arr, psm_weights)
        if n_psm_pairs >= 10
        else dict.fromkeys(["rr", "ci", "se_log_rr", "p_value", "rd_per_1000py"])
    )
    if is_multi_batch:
        est_cox = _stratified_weighted_breslow_cox_ph(fu_arr, ev_arr, trt_arr, sw_iptw, batch_labels_arr)
    else:
        est_cox = _weighted_breslow_cox_ph(fu_arr, ev_arr, trt_arr, sw_iptw)

    # 若为 A+B+C 多项目合并库，同步运行 OHDSI/EvidenceSynthesis 各来源中心独立效应分解与随机效应/网格对数似然合成诊断
    multi_batch_report = None
    if is_multi_batch:
        per_site_ests = []
        for b_name in uniq_batches:
            bm = batch_labels_arr == b_name
            if (
                int(np.sum(ev_arr[bm])) >= 4
                and int(np.sum(trt_arr[bm] == 1)) >= 5
                and int(np.sum(trt_arr[bm] == 0)) >= 5
            ):
                s_cox = _weighted_breslow_cox_ph(fu_arr[bm], ev_arr[bm], trt_arr[bm], sw_iptw[bm])
                per_site_ests.append(
                    {
                        "dataset_id": b_name,
                        "dataset_name": b_name,
                        "n_persons": int(np.sum(bm)),
                        "events": int(np.sum(ev_arr[bm])),
                        "hr": s_cox["hr"],
                        "log_effect": s_cox["log_rr"],
                        "se_log": s_cox["se_log_rr"],
                        "ci": s_cox["ci"],
                        "p_value": s_cox["p_value"],
                    }
                )
        ohdsi_syn = synthesize_multisite_effects_ohdsi(per_site_ests)
        multi_batch_report = {
            "is_multi_batch": True,
            "batches_count": len(uniq_batches),
            "batches": uniq_batches,
            "naive_unadjusted_pooled_rr": est_crude["rr"],
            "naive_unadjusted_pooled_ci": est_crude["ci"],
            "batch_stratified_cox_hr": est_cox["hr"],
            "batch_stratified_cox_ci": est_cox["ci"],
            "per_batch_estimates": per_site_ests,
            "ohdsi_evidence_synthesis": ohdsi_syn,
        }

    cal_bundle = fit_legend_empirical_null(
        nc_estimates,
        [
            {
                "id": outcome_spec["id"],
                "name": outcome_spec["label"],
                "log_rr": est_cox["log_rr"],
                "se_log_rr": est_cox["se_log_rr"],
            }
        ],
    )
    alt = _primary(cal_bundle, est_cox, "hr")
    cal0 = _primary({"available": False}, est_cox, "hr")
    nd = cal_bundle["null_distribution"]

    estimators_table = [
        {
            "method_id": "CRUDE_IRR",
            "method_label": "未调整粗发生率比 (Crude Poisson IRR)",
            "estimate": est_crude["rr"],
            "ci": est_crude["ci"],
            "se_log": est_crude["se_log_rr"],
            "p_value": est_crude["p_value"],
            "events_info": f"接种 {est_crude['events_vax']} / 对照 {est_crude['events_unvax']} 例 (RD {est_crude['rd_per_1000py']}/千人年)",
        },
        {
            "method_id": "PSM_1TO1",
            "method_label": f"倾向评分 1:1 卡尺匹配 ({n_psm_pairs:,} 对 · {len(active_X_cols)}项协变量)",
            "estimate": est_psm["rr"],
            "ci": est_psm["ci"],
            "se_log": est_psm["se_log_rr"],
            "p_value": est_psm["p_value"],
            "events_info": f"RD {est_psm['rd_per_1000py']}/千人年",
        },
        {
            "method_id": "SIPTW_POISSON",
            "method_label": f"稳定化逆概率加权发生率模型 (sIPTW IRR · {len(active_X_cols)}项协变量)",
            "estimate": est_iptw_pois["rr"],
            "ci": est_iptw_pois["ci"],
            "se_log": est_iptw_pois["se_log_rr"],
            "p_value": est_iptw_pois["p_value"],
            "events_info": f"权重区间 [{float(np.min(sw_iptw)):.2f}, {float(np.max(sw_iptw)):.2f}]",
        },
        {
            "method_id": "SIPTW_BRESLOW_COX",
            "method_label": "稳定化逆概率加权 Cox 模型 (校准前 HR)",
            "estimate": est_cox["hr"],
            "ci": est_cox["ci"],
            "se_log": est_cox["se_log_rr"],
            "p_value": est_cox["p_value"],
            "events_info": "精确离散时间 Breslow 偏似然",
        },
        {
            "method_id": "CALIBRATED_PRIMARY",
            "method_label": "经验校准后 HR（敏感性分析）",
            "estimate": alt["rr_calibrated"],
            "ci": alt["ci_calibrated"],
            "se_log": round(math.sqrt(est_cox["se_log_rr"] ** 2 + (nd["sigma_sys"] or 0) ** 2), 4),
            "p_value": alt["p_calibrated"],
            "events_info": f"EASE = {nd['ease']} · E-Value = {cal0['e_value_point']}",
        },
    ]

    if not cal_bundle["available"]:
        estimators_table.pop()
    matched = psm_weights > 0
    if n_psm_pairs < 10 or any(
        int(np.sum(matched & (trt_arr == arm) & (ev_arr == event))) < k_anonymity
        for arm in (0, 1)
        for event in (0, 1)
    ):
        estimators_table = [e for e in estimators_table if e["method_id"] != "PSM_1TO1"]
    # The matched estimate is descriptive until paired uncertainty is available.
    for entry in estimators_table:
        if entry["method_id"] == "PSM_1TO1":
            entry.update(ci=None, p_value=None, se_log=None, method_label="匹配后粗 IRR（仅描述）")
    included_balance = [c for c in cov_balance if c["included_in_model"]]
    max_smd_post = round(max((abs(c["smd_iptw"]) for c in included_balance), default=0.0), 4)
    grade, direction = _classify_epidemiological_evidence(
        cal0["rr_calibrated"], cal0["ci_calibrated"], cal0["p_calibrated"], cal0["e_value_point"]
    )

    repro_meta = {
        "run_id": run_id,
        "computed_at": ts_str,
        "input_data_sha256": input_data_sha256,
        "random_seed": random_seed,
        "raw_log_effect": est_cox["log_rr"],
        "raw_se": est_cox["se_log_rr"],
        "mu_null": nd["mu_sys"],
        "sigma_null": nd["sigma_sys"],
    }
    core_numbers = {
        "design_code": "COHORT_TTE",
        "n_clean": n_clean,
        "n_vax": n_vax,
        "n_unvax": n_unvax,
        "n_covs": len(active_X_cols),
        "primary_estimate": cal0["rr_calibrated"],
        "primary_ci": cal0["ci_calibrated"],
        "p_calibrated": cal0["p_calibrated"],
        "e_value": cal0["e_value_point"],
        "max_smd_iptw": max_smd_post,
    }
    result_sha256 = hashlib.sha256(json.dumps(core_numbers, sort_keys=True).encode()).hexdigest()
    mdrr_show = pwr["mdrr_protective_lower"] if cal0["rr_calibrated"] < 1.0 else pwr["mdrr_harm_upper"]

    from vpass.stats.protocol import cohort_diagnostics

    diag = cohort_diagnostics(
        fu_arr, ev_arr, trt_arr, sw_iptw, ps, fit_diag, est_cox, followup_days, k_anonymity
    )
    diag.update(dropped=dropped, missing=missing)
    tte_out = {
        "method_trace": diag,
        "omitted_covariates": sorted(selected_set - {vid for vid, _, _, sel in all_vecs if sel}),
        "missing_covariates": sorted(missing_covariates),
        "run_id": run_id,
        "study_purpose": study_purpose,
        "causal_dag_guard": causal_dag_guard_summary,
        "ps_equipoise_pct": equipoise_pct,
        "multi_batch_report": multi_batch_report,
        "computed_at": ts_str,
        "dataset_id": dataset_id,
        "dataset_name": dataset_name,
        "vaccine": {"id": vaccine_spec["id"], "label": vaccine_spec["label"], "codes": vcodes},
        "outcome": {
            "id": outcome_spec["id"],
            "label": outcome_spec["label"],
            "phecode": outcome_spec.get("phecode", ""),
            "icd_prefixes": icds,
        },
        "design_code": "COHORT_TTE",
        "design_label": f"探索性观察队列研究 (sIPTW Cox PH · 动态控制 {len(active_X_cols)} 项协变量)",
        "effect_metric_name": "HR",
        "filters": normalized_filters_out,
        "filter_summary": filter_summary,
        "insufficient_power": False,
        "primary_effect": cal0["rr_calibrated"],
        "primary_ci": cal0["ci_calibrated"],
        "primary_p": cal0["p_calibrated"],
        "raw_effect": est_cox["hr"],
        "raw_ci": est_cox["ci"],
        "e_value": cal0["e_value_point"],
        "e_value_ci": cal0["e_value_ci"],
        "ease": nd["ease"],
        "mdrr": mdrr_show,
        "max_smd_post": max_smd_post,
        "evidence_grade": grade,
        "direction": direction,
        "headline": f"{vaccine_spec['label']} × {outcome_spec['label']}（{filter_summary}）：探索性未校准风险比 HR = {cal0['rr_calibrated']:.3f} (95% CI {cal0['ci_calibrated'][0]:.3f}–{cal0['ci_calibrated'][1]:.3f}, P = {cal0['p_calibrated']:.4g})",
        "estimators": estimators_table,
        "covariate_balance": cov_balance,
        "unadjusted_imbalanced_vars": unadjusted_imbalanced,
        "sequential_maxsprt": [],
        "calibration": cal_bundle,
        "workflow_steps": _build_transparent_steps(
            vaccine_spec,
            outcome_spec,
            f"探索性观察队列 (sIPTW Cox PH · {len(active_X_cols)}项协变量)",
            filter_summary,
            washout_days,
            attrition_steps,
            f"已调协变量最大 |SMD| = {max_smd_post:.4f}，原始 Cox HR = {est_cox['hr']:.3f} (SE = {est_cox['se_log_rr']:.4f})",
            cal_bundle.get("reason")
            or f"系统误差 EASE = {nd['ease']:.4f}，校准 HR = {alt['rr_calibrated']:.3f}，E-Value = {cal0['e_value_point']}",
            result_sha256,
        ),
        "reproducibility": {
            "input_data_sha256": input_data_sha256,
            "result_signature_sha256": result_sha256,
            "random_seed": random_seed,
            "executed_sql": executed_full_sql,
            "attrition_steps": attrition_steps,
            "intermediate_statistics": {
                "n_exposed": n_vax,
                "n_unexposed": n_unvax,
                "days_exposed": int(fu_arr[trt_arr == 1].sum()),
                "days_unexposed": int(fu_arr[trt_arr == 0].sum()),
                "person_years_exposed": py_vax,
                "person_years_unexposed": py_unvax,
                "events_exposed_masked": mask_small_cell(e1_raw),
                "events_unexposed_masked": mask_small_cell(e0_raw),
                "adjusted_covariates_count": len(active_X_cols),
                "psm_matched_pairs": n_psm_pairs,
                "max_abs_smd_post_iptw": max_smd_post,
                "iptw_weight_min": round(float(np.min(sw_iptw)), 4),
                "iptw_weight_max": round(float(np.max(sw_iptw)), 4),
                "cox_log_hr": est_cox["log_rr"],
                "cox_se_log_hr": est_cox["se_log_rr"],
                "empirical_null_mu": nd["mu_sys"],
                "empirical_null_sigma": nd["sigma_sys"],
                "mdrr_80pct_power": mdrr_show,
            },
            "repro_python_script": _build_repro_python_script(repro_meta),
        },
    }
    return _finalize(tte_out, snapshot, vaccine_spec, outcome_spec)


def scan_multivariable_interactions(
    db_path: Path,
    dataset_id: str,
    dataset_name: str,
    vaccine_spec: Dict[str, Any],
    outcome_spec: Dict[str, Any],
    base_filters: Optional[Dict[str, Any]] = None,
    random_seed: int = DEFAULT_RANDOM_SEED,
) -> Dict[str, Any]:
    """
    全数据库多变量效应修饰与亚组异质性自动扫描器：
    自动遍历数据库中发现的所有高覆盖候选修饰变量（人口学、慢病、家族史、就医活跃度、合并处方药、接种剂次/免费属性及任意用户扩展列），
    计算各分层效应量、Cochran's Q 异质性检验统计量、自由度、交互作用 P_interaction 与 I²。
    """
    prof = profile_database_variables(db_path)
    base_flt = dict(base_filters or {})
    base_rules, dt_s, dt_e = normalize_where_rules(base_flt)
    already_filtered_vids = {r["var_id"] for r in base_rules}

    modifier_results = []
    for var in prof["variables"]:
        vid = var["var_id"]
        if "modifier" not in var.get("roles", []) or vid in already_filtered_vids:
            continue

        strata_defs = []
        if var["var_type"] == "continuous" and var.get("stats"):
            med = var["stats"]["median"]
            strata_defs = [
                {
                    "sub_label": f"{var['label']} < {med}",
                    "rule": {"var_id": vid, "op": "<", "value": med, "label": f"{var['label']}<{med}"},
                },
                {
                    "sub_label": f"{var['label']} ≥ {med}",
                    "rule": {"var_id": vid, "op": ">=", "value": med, "label": f"{var['label']}≥{med}"},
                },
            ]
        elif var.get("options") and len(var["options"]) >= 2:
            for opt in var["options"][:3]:
                if opt["count"] >= 3:
                    strata_defs.append(
                        {
                            "sub_label": f"{var['label']}: {opt['label']}",
                            "rule": {
                                "var_id": vid,
                                "op": "=",
                                "value": opt["value"],
                                "label": f"{var['label']}={opt['label']}",
                            },
                        }
                    )

        if len(strata_defs) < 2:
            continue

        valid_subruns = []
        for sd in strata_defs:
            sub_flt = {
                **base_flt,
                "where_rules": [*base_rules, sd["rule"]],
                "date_start": dt_s,
                "date_end": dt_e,
            }
            sub_res = run_reproducible_stratified_analysis(
                db_path=db_path,
                dataset_id=dataset_id,
                dataset_name=dataset_name,
                vaccine_spec=vaccine_spec,
                outcome_spec=outcome_spec,
                filters=sub_flt,
                random_seed=random_seed,
            )
            if not sub_res["insufficient_power"] and sub_res["primary_effect"] and sub_res["estimators"]:
                if sub_res.get("review_blocks"):
                    continue
                primary_ids = ("SIPTW_BRESLOW_COX", "SCCS_PRIMARY_1_7D")
                last_e = next(e for e in sub_res["estimators"] if e["method_id"] in primary_ids)
                if not last_e.get("se_log") or last_e["se_log"] <= 0:
                    continue
                valid_subruns.append(
                    {
                        "sub_label": sd["sub_label"],
                        "rule": sd["rule"],
                        "n_cohort": sub_res["reproducibility"]["attrition_steps"][-1]["count"],
                        "effect": sub_res["primary_effect"],
                        "ci": sub_res["primary_ci"],
                        "log_effect": math.log(sub_res["primary_effect"]),
                        "se_log": float(last_e["se_log"]),
                        "p_value": sub_res["primary_p"],
                    }
                )

        if len(valid_subruns) >= 2:
            weights = np.array([1.0 / (s["se_log"] ** 2) for s in valid_subruns])
            betas = np.array([s["log_effect"] for s in valid_subruns])
            beta_bar = float(np.sum(weights * betas) / np.sum(weights))
            q_stat = float(np.sum(weights * ((betas - beta_bar) ** 2)))
            df_q = len(valid_subruns) - 1
            p_inter = round(float(1.0 - chi2.cdf(q_stat, df=df_q)), 4)
            i2 = round(max(0.0, (q_stat - df_q) / max(q_stat, 1e-6)) * 100.0, 1)
            modifier_results.append(
                {
                    "var_id": vid,
                    "var_label": var["label"],
                    "domain": var["domain"],
                    "cochran_q": round(q_stat, 3),
                    "p_interaction": p_inter,
                    "i2_pct": i2,
                    "heterogeneity_flag": p_inter < 0.10,
                    "strata": valid_subruns,
                }
            )

    k_val = max(5, int((base_filters or {}).get("k_anonymity", 5)))
    k_guard = KAnonymityGuard(k_val)
    modifier_results.sort(key=lambda x: x["p_interaction"])
    m_tot = len(modifier_results)
    for rank_idx, mod in enumerate(modifier_results, start=1):
        mod["strata"] = k_guard.protect_mutually_exclusive_strata(mod["strata"], count_key="n_cohort")
        mod["clinical_var_name"] = next(
            (
                v.get("clinical_name", mod["var_label"])
                for v in prof["variables"]
                if v["var_id"] == mod["var_id"]
            ),
            mod["var_label"],
        )
        raw_q = mod["p_interaction"] * m_tot / max(rank_idx, 1)
        mod["q_fdr"] = round(min(1.0, raw_q), 4)
    # 单调化 BH-FDR q 值
    for idx_rev in range(m_tot - 2, -1, -1):
        modifier_results[idx_rev]["q_fdr"] = min(
            modifier_results[idx_rev]["q_fdr"], modifier_results[idx_rev + 1]["q_fdr"]
        )

    return {
        "scanned_at": now_local_timestamp(),
        "k_anonymity_threshold": k_val,
        "total_variables_scanned": m_tot,
        "modifiers": modifier_results,
    }


def _classify_epidemiological_evidence(
    est: float, ci: List[float], p_cal: float, e_val: float
) -> Tuple[str, str]:
    if p_cal >= 0.05 or ci[0] <= 1 <= ci[1]:
        return "探索性分析，证据不足以排除无关联", "NULL"
    if est < 1:
        return "探索性负关联，需独立复核", "BENEFIT_MOD"
    return "探索性正关联，需独立复核", "RISK_MOD"


def _build_transparent_steps(
    vaccine_spec: Dict[str, Any],
    outcome_spec: Dict[str, Any],
    design_name: str,
    filter_summary: str,
    washout_days: int,
    attrition_steps: List[Dict[str, Any]],
    model_detail: str,
    cal_detail: str,
    result_sha256: str,
) -> List[Dict[str, str]]:
    return [
        {
            "step_no": "步骤 1",
            "title": "暴露、结局与研究设计定义",
            "status": "已完成",
            "detail": f"{design_name} · 暴露码 {','.join(vaccine_spec.get('codes', []))} · 结局 ICD-10 {','.join(outcome_spec.get('icd_prefixes', []))} · {washout_days}天洗脱期",
        },
        {
            "step_no": "步骤 2",
            "title": "多维动态纳排与样本把握度核查",
            "status": "已完成",
            "detail": f"{filter_summary} · 净纳入 {attrition_steps[-1]['count']:,} 人",
        },
        {
            "step_no": "步骤 3",
            "title": "动态协变量参数估计与残余混杂扫描",
            "status": "已完成",
            "detail": model_detail,
        },
        {
            "step_no": "步骤 4",
            "title": "阴性对照系统偏倚校准与敏感度分析",
            "status": "已完成",
            "detail": cal_detail,
        },
        {
            "step_no": "步骤 5",
            "title": "可复现计算档案封存",
            "status": "已归档",
            "detail": "完整结果摘要见复现档案",
        },
    ]


def _pack_insufficient_power_result(
    run_id: str,
    computed_at: str,
    dataset_id: str,
    dataset_name: str,
    vaccine_spec: Dict[str, Any],
    outcome_spec: Dict[str, Any],
    design: str,
    design_code: str,
    filter_summary: str,
    filters: Dict[str, Any],
    washout_days: int,
    followup_days: int,
    attrition_steps: List[Dict[str, Any]],
    executed_sql: str,
    input_data_sha256: str,
    random_seed: int,
    e1_raw: int,
    e0_raw: int,
    pwr: Dict[str, Any],
    nc_estimates: List[Dict[str, Any]],
    snapshot: str,
) -> Dict[str, Any]:
    core_numbers = {
        "design_code": design_code,
        "insufficient_power": True,
        "n_clean": attrition_steps[-1]["count"],
        "mdrr_harm": pwr["mdrr_harm_upper"],
    }
    result_sha256 = hashlib.sha256(json.dumps(core_numbers, sort_keys=True).encode()).hexdigest()
    ins_out = {
        "run_id": run_id,
        "study_purpose": str(filters.get("study_purpose", "VE_EFFECTIVENESS")),
        "computed_at": computed_at,
        "dataset_id": dataset_id,
        "dataset_name": dataset_name,
        "vaccine": {
            "id": vaccine_spec["id"],
            "label": vaccine_spec["label"],
            "codes": vaccine_spec.get("codes", []),
        },
        "outcome": {
            "id": outcome_spec["id"],
            "label": outcome_spec["label"],
            "phecode": outcome_spec.get("phecode", ""),
            "icd_prefixes": outcome_spec.get("icd_prefixes", []),
        },
        "design_code": design_code,
        "design_label": design,
        "effect_metric_name": "RI" if design_code == "SCCS" else "HR",
        "filters": filters,
        "filter_summary": filter_summary,
        "insufficient_power": True,
        "primary_effect": None,
        "primary_ci": None,
        "primary_p": None,
        "raw_effect": None,
        "raw_ci": None,
        "e_value": None,
        "ease": None,
        "mdrr": pwr["mdrr_harm_upper"],
        "evidence_grade": "样本、有效事件或完整观察期不足，未推断",
        "direction": "INSUFFICIENT_POWER",
        "headline": f"{vaccine_spec['label']} × {outcome_spec['label']}（{filter_summary}）：有效事件数 ({mask_small_cell(e1_raw)} vs {mask_small_cell(e0_raw)}) 未满足预设分析条件 (MDRR = {pwr['mdrr_harm_upper']})，判定为样本把握度不足",
        "estimators": [],
        "covariate_balance": [],
        "unadjusted_imbalanced_vars": [],
        "sequential_maxsprt": [],
        "calibration": fit_legend_empirical_null([], []),
        "workflow_steps": [
            {
                "step_no": "步骤 1",
                "title": "暴露、结局与研究设计定义",
                "status": "已完成",
                "detail": f"{design} · {washout_days}天洗脱期",
            },
            {
                "step_no": "步骤 2",
                "title": "多维动态纳排与样本把握度核查",
                "status": "把握度拦截",
                "detail": f"事件数 {mask_small_cell(e1_raw)} vs {mask_small_cell(e0_raw)}，MDRR 上限 = {pwr['mdrr_harm_upper']}",
            },
            {
                "step_no": "步骤 3",
                "title": "统计模型参数估计与均衡诊断",
                "status": "已跳过",
                "detail": "遵循预设生物统计规范，稀有低把握度样本不强行做显著性推断",
            },
            {
                "step_no": "步骤 4",
                "title": "可复现计算档案封存",
                "status": "已归档",
                "detail": "完整结果摘要见复现档案",
            },
        ],
        "reproducibility": {
            "input_data_sha256": input_data_sha256,
            "result_signature_sha256": result_sha256,
            "random_seed": random_seed,
            "executed_sql": executed_sql,
            "attrition_steps": attrition_steps,
            "intermediate_statistics": {
                "events_exposed_masked": mask_small_cell(e1_raw),
                "events_control_masked": mask_small_cell(e0_raw),
                "mdrr_harm_80pct_power": pwr["mdrr_harm_upper"],
                "mdrr_protective_80pct_power": pwr["mdrr_protective_lower"],
                "alpha_two_sided": 0.05,
                "target_power": 0.80,
            },
            "repro_python_script": "",
        },
    }
    return _finalize(ins_out, snapshot, vaccine_spec, outcome_spec)


def compute_dynamic_heatmap_matrix(
    db_path: Path,
    dataset_id: str,
    dataset_name: str,
    vaccines: List[Dict[str, Any]],
    outcomes: List[Dict[str, Any]],
    filters: Optional[Dict[str, Any]] = None,
    random_seed: int = DEFAULT_RANDOM_SEED,
) -> Dict[str, Any]:
    flt = dict(filters or {})
    ts = now_local_timestamp()
    cells: List[Dict[str, Any]] = []
    runs_map: Dict[str, Dict[str, Any]] = {}

    for v_idx, v_item in enumerate(vaccines):
        for o_idx, o_item in enumerate(outcomes):
            res = run_reproducible_stratified_analysis(
                db_path=db_path,
                dataset_id=dataset_id,
                dataset_name=dataset_name,
                vaccine_spec=v_item,
                outcome_spec=o_item,
                filters=flt,
                random_seed=random_seed,
                computed_at=ts,
            )
            pair_key = f"{v_item['id']}__{o_item['id']}"
            runs_map[pair_key] = res
            cells.append(
                {
                    "v_idx": v_idx,
                    "o_idx": o_idx,
                    "vaccine_id": v_item["id"],
                    "outcome_id": o_item["id"],
                    "pair_key": pair_key,
                    "run_id": res["run_id"],
                    "insufficient_power": res["insufficient_power"],
                    "effect": res["primary_effect"],
                    "ci": res["primary_ci"],
                    "p_value": res["primary_p"],
                    "metric": res["effect_metric_name"],
                    "mdrr": res["mdrr"],
                    "direction": res["direction"],
                    "grade": res["evidence_grade"],
                }
            )

    return {
        "computed_at": ts,
        "dataset_id": dataset_id,
        "dataset_name": dataset_name,
        "filter_summary": format_filter_summary(flt),
        "filters": flt,
        "vaccines": [{"id": v["id"], "label": v["label"], "codes": v["codes"]} for v in vaccines],
        "outcomes": [
            {
                "id": o["id"],
                "label": o["label"],
                "short_label": o.get("short_label") or o["label"][:6],
                "phecode": o.get("phecode", ""),
                "icd_prefixes": o.get("icd_prefixes", []),
            }
            for o in outcomes
        ],
        "cells": cells,
        "runs_by_pair": runs_map,
    }
