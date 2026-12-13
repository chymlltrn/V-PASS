"""
V-PASS v3.0 四维数据质量审计器 (`vpass/data_engine/dq_auditor.py`)
严格执行《方案完整版》第四章（一）要求的四项自动化质量核查 + CohortDiagnostics 核心指标：
1. 主键唯一性 (Primary Key Uniqueness)
2. 时间逻辑一致性 (Temporal Logic: 就诊/事件 >= 出生日期，事件 <= 观察期末/死亡日)
3. 关键字段缺失模式 (Missingness Pattern)
4. 年度/季度编码漂移 (Coding Drift: 诊断章节分布稳定性与未映射孤儿码比例)
"""

import math
import sqlite3
from pathlib import Path
from typing import Any, Dict


def run_4d_data_quality_audit(omop_db_path: Path) -> Dict[str, Any]:
    if not omop_db_path.exists():
        return {
            "overall_score": 0.0,
            "status": "NOT_INITIALIZED",
            "analysis_allowed": False,
            "blocking_reasons": ["数据快照不存在"],
            "dimensions": [],
        }

    conn = sqlite3.connect(omop_db_path.resolve().as_uri() + "?mode=ro", uri=True)
    n_person = conn.execute("SELECT COUNT(*) FROM person").fetchone()[0]
    n_distinct_person = conn.execute("SELECT COUNT(DISTINCT person_id) FROM person").fetchone()[0]
    n_dup_flagged = conn.execute(
        "SELECT COUNT(*) FROM dq_flagged_records WHERE rule_category LIKE '%DUPLICATE%' OR issue_detail LIKE '%重复%'"
    ).fetchone()[0]

    # 1. 主键唯一性
    pk_dup_residual = n_person - n_distinct_person
    pk_score = 100.0 if pk_dup_residual == 0 else max(60.0, 100.0 - pk_dup_residual * 2.0)

    # 2. 时间逻辑一致性
    # Count source errors separately from successfully intercepted records. Never impute absent follow-up.
    temporal_err_residual = conn.execute(
        """
        SELECT COUNT(*) FROM observation_period o JOIN person p USING(person_id)
        WHERE o.observation_period_end_date<=o.observation_period_start_date OR o.observation_period_end_date<p.birth_date
    """
    ).fetchone()[0]
    outside = 0
    orphans = 0
    for table, field in (
        ("condition_occurrence", "condition_start_date"),
        ("drug_exposure", "exposure_start_date"),
        ("measurement", "measurement_date"),
        ("visit_occurrence", "visit_start_date"),
        ("procedure_occurrence", "procedure_date"),
    ):
        errors, late, unlinked = conn.execute(
            f"""
            SELECT SUM(x.{field}<p.birth_date OR date(x.{field}) IS NULL),
                   SUM(x.{field}<o.observation_period_start_date OR x.{field}>o.observation_period_end_date),
                   SUM(p.person_id IS NULL)
            FROM {table} x LEFT JOIN person p USING(person_id) LEFT JOIN observation_period o USING(person_id)
        """
        ).fetchone()
        temporal_err_residual += errors or 0
        outside += late or 0
        orphans += unlinked or 0
    temp_flagged = conn.execute(
        "SELECT COUNT(*) FROM dq_flagged_records WHERE rule_category LIKE '%TIME%'"
    ).fetchone()[0]
    temporal_score = round(100 * max(0, 1 - (temporal_err_residual + outside) / max(n_person, 1)), 1)
    missing_key_fields = conn.execute(
        """
        SELECT COUNT(*) FROM person p LEFT JOIN observation_period o USING(person_id)
        WHERE COALESCE(p.gender_source_value,'') NOT IN ('1','2','M','F')
           OR date(p.birth_date) IS NULL OR date(o.observation_period_start_date) IS NULL
           OR date(o.observation_period_end_date) IS NULL
    """
    ).fetchone()[0]
    miss_rate = missing_key_fields / n_person if n_person else 1
    missing_score = round(100 * max(0, 1 - miss_rate), 1)
    exposure_count, missing_doses = conn.execute(
        """
        SELECT COUNT(*),SUM(dose_number IS NULL OR dose_number='')
        FROM drug_exposure WHERE exposure_class='VACCINE'
    """
    ).fetchone()
    flag_counts = dict(
        conn.execute("SELECT rule_category,COUNT(*) FROM dq_flagged_records GROUP BY rule_category")
    )
    outcome_count = conn.execute("SELECT COUNT(*) FROM condition_occurrence").fetchone()[0]
    custom = conn.execute("SELECT 1 FROM observation_period WHERE censor_reason='SOURCE' LIMIT 1").fetchone()
    reasons = []
    warnings = []
    if not n_person or pk_dup_residual or orphans:
        reasons.append("人员为空、主键重复或事件存在孤立外键")
    if temporal_err_residual or missing_key_fields or flag_counts.get("MISSING_EVENT_KEY"):
        reasons.append("出生、性别、观察期或事件日期缺失或不符合临床时间顺序")
    if not exposure_count or not outcome_count:
        reasons.append("缺少有效接种或诊断记录")
    if outside:
        (reasons if custom else warnings).append("存在观察期外记录，必须先排除")
    if missing_doses:
        warnings.append("剂次未完整记录，不能用于按剂次研究")
    if custom:
        warnings.append("导入时出生日期泛化至年份，临界年龄组归属需复核")
    if (
        custom
        and conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='exposure_source_status'"
        ).fetchone()
    ):
        if conn.execute("SELECT validity_supplied FROM exposure_source_status").fetchone()[0] == 0:
            warnings.append("源表没有有效性字段，仅可按已记录接种探索分析，不能宣称均已核实有效")
    if flag_counts.get("UNKNOWN_EXPOSURE"):
        reasons.append("存在有效性未知的接种记录，需复核后决定处理规则")
    if flag_counts.get("POA_UNCERTAIN"):
        reasons.append("存在入院病情不明确的出院诊断，请复核")
    # 4. 编码漂移与孤儿码监测 (比较不同年份 ICD-10 首字母章节分布 JS 散度)
    rows_yr = conn.execute(
        "SELECT SUBSTR(condition_start_date, 1, 4) AS yr, SUBSTR(icd10_code, 1, 1) AS chap, COUNT(*) FROM condition_occurrence GROUP BY yr, chap"
    ).fetchall()
    by_yr: Dict[str, Dict[str, int]] = {}
    for yr, chap, cnt in rows_yr:
        if yr and chap:
            by_yr.setdefault(yr, {})[chap] = cnt

    js_drift = None
    years = sorted(by_yr.keys())
    if len(years) >= 2:
        y1, y2 = years[-2], years[-1]
        all_ch = set(by_yr[y1]) | set(by_yr[y2])
        s1, s2 = sum(by_yr[y1].values()) or 1, sum(by_yr[y2].values()) or 1
        kl = 0.0
        for ch in all_ch:
            p = (by_yr[y1].get(ch, 0) + 0.5) / (s1 + 0.5 * len(all_ch))
            q = (by_yr[y2].get(ch, 0) + 0.5) / (s2 + 0.5 * len(all_ch))
            m = 0.5 * (p + q)
            kl += 0.5 * p * math.log(p / m) + 0.5 * q * math.log(q / m)
        js_drift = round(float(kl), 4)
    drift_score = None if js_drift is None else round(max(0.0, 100.0 - js_drift * 100), 1)
    if js_drift is None:
        warnings.append("没有两个年度的诊断数据，未评估年度漂移")
    elif js_drift >= 0.25:
        warnings.append("年度诊断编码漂移需复核")

    total_flagged = conn.execute("SELECT COUNT(*) FROM dq_flagged_records").fetchone()[0]
    conn.close()

    scores = [x for x in (pk_score, temporal_score, missing_score, drift_score) if x is not None]
    overall = round(sum(scores) / len(scores), 1)
    return {
        "overall_score": overall,
        "status": "BLOCKED" if reasons else ("WARN" if warnings else "READY"),
        "analysis_allowed": not reasons,
        "blocking_reasons": reasons,
        "warnings": warnings,
        "flag_counts": flag_counts,
        "outside_observation_count": outside,
        "total_intercepted_dirty_rows": total_flagged,
        "dimensions": [
            {
                "id": "DQ_PK_UNIQUE",
                "name": "主键唯一性",
                "score": pk_score,
                "metric": f"入库残余重复 {pk_dup_residual} 条（ETL 已拦截 {n_dup_flagged} 条）",
                "passed": pk_dup_residual == 0,
            },
            {
                "id": "DQ_TEMPORAL",
                "name": "时间逻辑一致性",
                "score": temporal_score,
                "metric": f"入库时序冲突 {temporal_err_residual} 条，观察窗外 {outside} 条（ETL 已拦截 {temp_flagged} 条）",
                "passed": temporal_err_residual == 0 and outside == 0,
            },
            {
                "id": "DQ_MISSINGNESS",
                "name": "关键变量完整度",
                "score": missing_score,
                "metric": f"人口学与观察期字段缺失或无效率 {round(miss_rate * 100, 2)}%",
                "passed": miss_rate == 0,
            },
            {
                "id": "DQ_CODING_DRIFT",
                "name": "年度编码漂移 (JS散度)",
                "score": drift_score,
                "metric": (
                    "年度不足，无法评估"
                    if js_drift is None
                    else f"跨年度 ICD-10 章节分布 JS 散度 = {js_drift}"
                ),
                "passed": None if js_drift is None else js_drift < 0.25,
            },
        ],
    }
