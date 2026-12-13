"""
V-PASS v4.0 全库多表动态变量画像与大数据特征发现引擎 (`vpass/stats/schema_profiler.py`)
参考 OHDSI FeatureExtraction、WrenAI Semantic Layer 与 Stanford Biomni 架构：
自动扫描当前激活 OMOP 数据库全部 8 张核心表及 `person_extended_attributes` 用户宽表扩展特征表，
动态输出可用于：
1) 多维人群纳排与任意条件组合筛选 (`filter`)
2) 倾向评分 / 多变量回归动态混杂控制 (`covariate`)
3) 全变量效应修饰与亚组交互异质性自动扫描 (`modifier`)
的完整变量目录、分布画像、取值枚举与连续分位数。
"""

from __future__ import annotations

import sqlite3
import statistics
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List
from vpass.security.k_anonymity_guard import KAnonymityGuard
from vpass.stats.semantic_translator import enrich_variable_with_clinical_semantics


def profile_database_variables(db_path: Path, k_anonymity: int = 5) -> Dict[str, Any]:
    """实时扫描指定 SQLite OMOP 数据库，动态发现所有可筛选、可调混杂、可做交互亚组分析的多域大数据变量。"""
    conn = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
    cur = conn.cursor()

    tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    n_persons = int(cur.execute("SELECT COUNT(*) FROM person").fetchone()[0]) if "person" in tables else 0

    variables: List[Dict[str, Any]] = []

    def _cat_dist(sql: str, label_map: Dict[str, str] = None) -> List[Dict[str, Any]]:
        rows = cur.execute(sql).fetchall()
        out = []
        for val, cnt in rows:
            if val is None or str(val).strip() == "":
                continue
            sval = str(val).strip()
            lbl = (label_map or {}).get(sval, sval)
            out.append({"value": sval, "label": lbl, "count": int(cnt)})
        return out

    # 1. 人口学与地理环境维 (person)
    sex_opts = _cat_dist(
        "SELECT gender_source_value, COUNT(*) FROM person GROUP BY gender_source_value ORDER BY COUNT(*) DESC",
        {"1": "男性 (1)", "2": "女性 (2)", "M": "男性 (M)", "F": "女性 (F)"},
    )
    if len(sex_opts) >= 1:
        variables.append(
            {
                "var_id": "person.gender_source_value",
                "label": "生理性别",
                "domain": "人口学与地理特征",
                "source_table": "person",
                "var_type": "categorical",
                "roles": ["filter", "covariate", "modifier"] if len(sex_opts) >= 2 else ["filter"],
                "operators": ["=", "!="],
                "options": sex_opts,
                "non_null_pct": 100.0,
                "default_covariate": True,
            }
        )

    # 基线年龄（由 birth_date 动态推导连续变量与分位数）
    ages = [
        v
        for (v,) in cur.execute(
            """SELECT (julianday(observation_period_end_date)-julianday(birth_date))/365.25
          FROM person JOIN observation_period USING(person_id)"""
        )
        if v is not None and v >= 0
    ]
    if ages:
        ages_sorted = sorted(ages)
        a_min = round(ages_sorted[0], 1)
        a_med = round(statistics.median(ages_sorted), 1)
        a_max = round(ages_sorted[-1], 1)
        variables.append(
            {
                "var_id": "derived.age_years",
                "label": "年龄（画像为观察期末年龄）",
                "domain": "人口学与地理特征",
                "source_table": "person",
                "var_type": "continuous",
                "roles": ["filter", "covariate", "modifier"],
                "operators": [">=", "<=", "BETWEEN"],
                "stats": {"min": a_min, "median": a_med, "max": a_max} if len(ages) >= k_anonymity else {},
                "non_null_pct": round(100 * len(ages) / max(n_persons, 1), 1),
                "default_covariate": True,
            }
        )

    dom_opts = _cat_dist(
        "SELECT domicile_type, COUNT(*) FROM person GROUP BY domicile_type ORDER BY COUNT(*) DESC",
        {"1": "本地常住户籍 (1)", "2": "流动非户籍 (2)"},
    )
    if dom_opts:
        variables.append(
            {
                "var_id": "person.domicile_type",
                "label": "常住/流动户籍属性",
                "domain": "人口学与地理特征",
                "source_table": "person",
                "var_type": "categorical",
                "roles": ["filter", "covariate", "modifier"] if len(dom_opts) >= 2 else ["filter"],
                "operators": ["=", "!="],
                "options": dom_opts,
                "non_null_pct": 100.0,
                "default_covariate": True,
            }
        )

    gb_opts = _cat_dist("SELECT gbcode, COUNT(*) FROM person GROUP BY gbcode ORDER BY COUNT(*) DESC LIMIT 8")
    if len(gb_opts) >= 2:
        variables.append(
            {
                "var_id": "person.gbcode",
                "label": "行政区划/街道编码",
                "domain": "人口学与地理特征",
                "source_table": "person",
                "var_type": "categorical",
                "roles": ["filter", "modifier"],
                "operators": ["=", "!=", "IN"],
                "options": gb_opts,
                "non_null_pct": 100.0,
                "default_covariate": False,
            }
        )

    # 2. 慢病合并症、行为危险因素与遗传家族史维
    for col, lbl, default_cov in [
        ("baseline_hypertension", "基线原发性高血压", True),
        ("baseline_diabetes", "基线 2 型糖尿病", True),
        ("family_tumor_history", "恶性肿瘤一级亲属家族史", False),
    ]:
        opts = _cat_dist(
            f"SELECT {col}, COUNT(*) FROM person GROUP BY {col} ORDER BY {col} DESC",
            {"1": "是 / 阳性 (1)", "0": "否 / 阴性 (0)"},
        )
        if opts:
            variables.append(
                {
                    "var_id": f"person.{col}",
                    "label": lbl,
                    "domain": "合并症与家族危险因素",
                    "source_table": "person",
                    "var_type": "binary",
                    "roles": ["filter", "covariate", "modifier"] if len(opts) >= 2 else ["filter"],
                    "operators": ["="],
                    "options": opts,
                    "non_null_pct": 100.0,
                    "default_covariate": default_cov,
                }
            )

    smk_opts = _cat_dist(
        "SELECT CASE WHEN smoke_status IN ('1','2') THEN '1' WHEN smoke_status='0' THEN '0' END AS smk, COUNT(*) FROM person GROUP BY smk",
        {"1": "当前或既往吸烟 (1)", "0": "从不吸烟 (0)"},
    )
    if smk_opts:
        variables.append(
            {
                "var_id": "person.smoke_flag",
                "label": "吸烟暴露史",
                "domain": "合并症与家族危险因素",
                "source_table": "person",
                "var_type": "binary",
                "roles": ["filter", "covariate", "modifier"] if len(smk_opts) >= 2 else ["filter"],
                "operators": ["="],
                "options": smk_opts,
                "non_null_pct": 100.0,
                "default_covariate": True,
            }
        )

    # 3. 免疫接种剂次、免疫规划属性、生产厂商与合并处方药维 (drug_exposure)
    if "drug_exposure" in tables:
        dose_opts = _cat_dist(
            "SELECT dose_number, COUNT(DISTINCT person_id) FROM drug_exposure WHERE COALESCE(exposure_class,'VACCINE')='VACCINE' GROUP BY dose_number ORDER BY dose_number ASC",
            {"1": "第 1 剂次", "2": "第 2 剂次", "3": "第 3 剂次及以上"},
        )
        if dose_opts:
            variables.append(
                {
                    "var_id": "drug_exposure.dose_number",
                    "label": "疫苗接种剂次",
                    "domain": "疫苗暴露与免疫程序",
                    "source_table": "drug_exposure",
                    "var_type": "categorical",
                    "roles": ["filter", "modifier"] if len(dose_opts) >= 2 else ["filter"],
                    "operators": ["=", ">="],
                    "options": dose_opts,
                    "non_null_pct": 100.0,
                    "default_covariate": False,
                }
            )

        free_opts = _cat_dist(
            "SELECT inoc_free, COUNT(DISTINCT person_id) FROM drug_exposure WHERE COALESCE(exposure_class,'VACCINE')='VACCINE' AND inoc_free!='' GROUP BY inoc_free",
            {"1": "国家免疫规划免费苗 (1)", "0": "非免疫规划自费苗 (0)"},
        )
        if free_opts:
            variables.append(
                {
                    "var_id": "drug_exposure.inoc_free",
                    "label": "免费/自费接种属性",
                    "domain": "疫苗暴露与免疫程序",
                    "source_table": "drug_exposure",
                    "var_type": "categorical",
                    "roles": ["filter", "modifier"] if len(free_opts) >= 2 else ["filter"],
                    "operators": ["="],
                    "options": free_opts,
                    "non_null_pct": 95.0,
                    "default_covariate": False,
                }
            )

        corp_opts = _cat_dist(
            "SELECT corp_code, COUNT(DISTINCT person_id) FROM drug_exposure WHERE COALESCE(exposure_class,'VACCINE')='VACCINE' AND corp_code!='' GROUP BY corp_code ORDER BY COUNT(*) DESC LIMIT 6"
        )
        if len(corp_opts) >= 2:
            variables.append(
                {
                    "var_id": "drug_exposure.corp_code",
                    "label": "疫苗生产企业代码",
                    "domain": "疫苗暴露与免疫程序",
                    "source_table": "drug_exposure",
                    "var_type": "categorical",
                    "roles": ["filter", "modifier"],
                    "operators": ["=", "!="],
                    "options": corp_opts,
                    "non_null_pct": 95.0,
                    "default_covariate": False,
                }
            )

        n_concom_drugs = cur.execute(
            "SELECT COUNT(DISTINCT person_id) FROM drug_exposure WHERE exposure_class='DRUG'"
        ).fetchone()[0]
        if n_concom_drugs > 0:
            variables.append(
                {
                    "var_id": "derived.concomitant_drug",
                    "label": "合并慢性病处方用药 (他汀/PPI/降压药等)",
                    "domain": "医疗利用与合并用药",
                    "source_table": "drug_exposure",
                    "var_type": "binary",
                    "roles": ["filter", "covariate", "modifier"],
                    "operators": ["="],
                    "options": [
                        {"value": "1", "label": "存在合并处方用药 (1)", "count": int(n_concom_drugs)},
                        {
                            "value": "0",
                            "label": "无合并处方记录 (0)",
                            "count": max(0, n_persons - int(n_concom_drugs)),
                        },
                    ],
                    "non_null_pct": 100.0,
                    "default_covariate": False,
                }
            )

    # 4. 医疗资源利用频次 (就医活跃度混杂项) 与结局临床严重度分级 (visit_occurrence)
    if "visit_occurrence" in tables:
        v_tot = cur.execute("SELECT COUNT(*) FROM visit_occurrence").fetchone()[0]
        if v_tot > 0:
            high_vis = cur.execute(
                "SELECT COUNT(*) FROM (SELECT person_id, COUNT(*) AS c FROM visit_occurrence GROUP BY person_id HAVING c >= 2)"
            ).fetchone()[0]
            variables.append(
                {
                    "var_id": "derived.high_visit_utilization",
                    "label": "高频就医活跃度 (年均就诊 ≥2 次)",
                    "domain": "医疗利用与合并用药",
                    "source_table": "visit_occurrence",
                    "var_type": "binary",
                    "roles": ["filter", "covariate", "modifier"],
                    "operators": ["="],
                    "options": [
                        {"value": "1", "label": "高频就医人群 ≥2次 (1)", "count": int(high_vis)},
                        {
                            "value": "0",
                            "label": "低频/常规就医 <2次 (0)",
                            "count": max(0, n_persons - int(high_vis)),
                        },
                    ],
                    "non_null_pct": 100.0,
                    "default_covariate": False,
                }
            )

    if "condition_occurrence" in tables:
        dom_c_opts = _cat_dist(
            "SELECT source_domain, COUNT(DISTINCT person_id) FROM condition_occurrence WHERE source_domain!='' GROUP BY source_domain ORDER BY COUNT(*) DESC",
            {
                "INPATIENT": "住院病案首页确诊 (INPATIENT)",
                "OUTPATIENT": "门急诊常规诊疗 (OUTPATIENT)",
                "STROKE_REG": "脑卒中专病登记 (STROKE_REG)",
                "CHD_REG": "冠心病专病登记 (CHD_REG)",
                "TUMOR_REG": "恶性肿瘤专病登记 (TUMOR_REG)",
                "INFECTIOUS_CARD": "法定传染病报卡 (INFECTIOUS_CARD)",
            },
        )
        if len(dom_c_opts) >= 2:
            variables.append(
                {
                    "var_id": "condition_occurrence.outcome_setting",
                    "label": "结局诊断来源纯度限定",
                    "domain": "结局表型与严重度",
                    "source_table": "condition_occurrence",
                    "var_type": "categorical",
                    "roles": ["filter"],
                    "operators": ["=", "!="],
                    "options": [
                        {
                            "value": "SEVERE_ONLY",
                            "label": "仅住院或专病登记确诊 (剔除普通门诊)",
                            "count": cur.execute(
                                "SELECT COUNT(DISTINCT person_id) FROM condition_occurrence WHERE source_domain IN ('INPATIENT','STROKE_REG','CHD_REG','TUMOR_REG')"
                            ).fetchone()[0],
                        },
                        *dom_c_opts,
                    ],
                    "non_null_pct": 100.0,
                    "default_covariate": False,
                }
            )

    # 5. 实验室检验生物标志物维 (measurement)
    if "measurement" in tables:
        m_cnt = cur.execute("SELECT COUNT(*) FROM measurement").fetchone()[0]
        if m_cnt > 0:
            abn_cnt = cur.execute(
                "SELECT COUNT(DISTINCT person_id) FROM measurement WHERE unl_ratio > 1.0"
            ).fetchone()[0]
            variables.append(
                {
                    "var_id": "derived.lab_unl_abnormal",
                    "label": "实验室检验超参考上限 (UNL_RATIO > 1.0)",
                    "domain": "实验室生物标志物",
                    "source_table": "measurement",
                    "var_type": "binary",
                    "roles": ["filter", "covariate", "modifier"] if abn_cnt >= 5 else ["filter", "covariate"],
                    "operators": ["="],
                    "options": [
                        {"value": "1", "label": "检验指标超上限异常 (1)", "count": int(abn_cnt)},
                        {
                            "value": "0",
                            "label": "正常或未检出超限 (0)",
                            "count": max(0, n_persons - int(abn_cnt)),
                        },
                    ],
                    "non_null_pct": round(100.0 * min(1.0, m_cnt / max(n_persons, 1)), 1),
                    "default_covariate": False,
                }
            )

    # 6. 时间观察窗口维
    variables.append(
        {
            "var_id": "temporal.study_window",
            "label": "研究观察起止日期范围",
            "domain": "时间与随访窗口",
            "source_table": "observation_period",
            "var_type": "date_range",
            "roles": ["filter"],
            "operators": ["BETWEEN", ">=", "<="],
            "non_null_pct": 100.0,
            "default_covariate": False,
        }
    )

    # 7. 动态发现用户上传宽表中的任意扩展大数据变量 (`person_extended_attributes`)
    dictionary = (
        dict(cur.execute("SELECT physical_name,source_name FROM person_extended_dictionary"))
        if "person_extended_dictionary" in tables
        else {}
    )
    if "person_extended_attributes" in tables:
        ext_cols = cur.execute("PRAGMA table_info(person_extended_attributes)").fetchall()
        ext_total = max(1, cur.execute("SELECT COUNT(*) FROM person_extended_attributes").fetchone()[0])
        for cid, cname, ctype, *_ in ext_cols:
            if cname == "person_id":
                continue
            nn = cur.execute(
                f"SELECT COUNT(*) FROM person_extended_attributes WHERE {cname} IS NOT NULL AND CAST({cname} AS TEXT) != ''"
            ).fetchone()[0]
            nn_pct = round(100.0 * nn / ext_total, 1)
            ndist = cur.execute(
                f"SELECT COUNT(DISTINCT {cname}) FROM person_extended_attributes WHERE {cname} IS NOT NULL"
            ).fetchone()[0]

            if str(ctype).upper() in ("REAL", "INTEGER", "NUMERIC", "FLOAT") and ndist > 5:
                st_row = cur.execute(
                    f"""SELECT MIN({cname}),NULL,MAX({cname}) FROM person_extended_attributes WHERE {cname} IS NOT NULL"""
                ).fetchone()
                mid = cur.execute(
                    f"""SELECT AVG(x) FROM (SELECT {cname} AS x FROM person_extended_attributes
                                    WHERE {cname} IS NOT NULL ORDER BY {cname} LIMIT ? OFFSET ?)""",
                    (2 - nn % 2, (nn - 1) // 2),
                ).fetchone()[0]
                variables.append(
                    {
                        "var_id": f"ext.{cname}",
                        "label": dictionary.get(cname, cname),
                        "domain": "用户导入扩展大数据特征",
                        "source_table": "person_extended_attributes",
                        "var_type": "continuous",
                        "roles": ["filter", "covariate", "modifier"],
                        "operators": [">=", "<=", "BETWEEN"],
                        "stats": {
                            "min": round(float(st_row[0] or 0), 2),
                            "median": round(float(mid), 2),
                            "max": round(float(st_row[2] or 0), 2),
                        },
                        "non_null_pct": nn_pct,
                        "default_covariate": False,
                    }
                )
            else:
                opts = _cat_dist(
                    f"SELECT {cname}, COUNT(*) FROM person_extended_attributes WHERE {cname} IS NOT NULL GROUP BY {cname} ORDER BY COUNT(*) DESC LIMIT 12"
                )
                vtype = "binary" if len(opts) <= 2 else "categorical"
                roles = ["filter", "covariate", "modifier"] if 2 <= len(opts) <= 6 else ["filter", "modifier"]
                variables.append(
                    {
                        "var_id": f"ext.{cname}",
                        "label": dictionary.get(cname, cname),
                        "domain": "用户导入扩展大数据特征",
                        "source_table": "person_extended_attributes",
                        "var_type": vtype,
                        "roles": roles,
                        "operators": ["=", "!="],
                        "options": opts,
                        "non_null_pct": nn_pct,
                        "default_covariate": False,
                    }
                )

    conn.close()
    k_guard = KAnonymityGuard(k_anonymity)
    enriched_vars = []
    domains = []
    clinical_groups = []
    for v in variables:
        ev = enrich_variable_with_clinical_semantics(v)
        if v["var_id"].startswith("ext."):
            ev["source_column"] = v["label"]
            if v["label"] != v["var_id"][4:]:
                ev["clinical_name"] = v["label"]
            if v["non_null_pct"] * n_persons / 100 < k_guard.k:
                ev.pop("stats", None)
        if ev.get("options"):
            masked_opts = []
            if v["source_table"] == "person" and v["var_id"] != "person.gbcode":
                ev["non_null_pct"] = round(
                    100 * sum(o["count"] for o in ev["options"]) / max(1, n_persons), 1
                )
            sensitive = any(0 < int(o["count"]) < k_guard.k for o in ev["options"])
            for opt in ev["options"]:
                c_raw = int(opt.get("count", 0))
                if sensitive:
                    continue
                masked_opts.append(
                    {
                        **opt,
                        "count": c_raw,
                        "count_display": str(k_guard.mask_count(c_raw)),
                    }
                )
            ev["options"] = masked_opts
        enriched_vars.append(ev)
        if ev["domain"] not in domains:
            domains.append(ev["domain"])
        if ev["clinical_group"] not in clinical_groups:
            clinical_groups.append(ev["clinical_group"])

    return {
        "total_persons": n_persons,
        "total_persons_display": str(k_guard.mask_count(n_persons)),
        "k_anonymity_threshold": k_guard.k,
        "total_discovered_variables": len(enriched_vars),
        "domains": domains,
        "clinical_groups": clinical_groups,
        "variables": enriched_vars,
    }
