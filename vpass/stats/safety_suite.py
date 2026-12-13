"""Exploratory fixed-window self-controlled analyses and tree surveillance."""

from pathlib import Path
import math
import sqlite3
import numpy as np
import pandas as pd
from scipy.stats import norm, binom

from vpass.stats.calibration_and_power import (
    mask_small_cell,
    fit_legend_empirical_null,
    compute_power_and_mdrr,
)


def _binomial_llr(c_risk: int, n_tot: int, p0: float) -> float:
    if n_tot <= 0 or c_risk <= n_tot * p0:
        return 0.0
    ph = c_risk / n_tot
    t1 = c_risk * math.log(ph / p0) if c_risk > 0 else 0.0
    t2 = (n_tot - c_risk) * math.log((1.0 - ph) / (1.0 - p0)) if (n_tot - c_risk) > 0 else 0.0
    return float(t1 + t2)


def solve_exact_maxsprt_cv(
    look_totals: list[int],
    p0: float,
    alpha: float = 0.05,
    min_events: int = 4,
) -> float:
    """
    Kulldorff (2011) 二项序贯 MaxSPRT 精确马尔可夫链转移卷积求解临界值 cv：
    精确追踪各月新增事件数 Δn_k 下未越界状态的概率质量函数 P(C_k = c, 未在 1..k-1 越界)，
    二分搜索使全周期 K 次监看累积越界概率 P_H0(reject) == alpha 的精确平直界值 cv。
    """
    if not 0 < p0 < 1 or not 0 < alpha < 1 or min_events < 1:
        raise ValueError("Invalid MaxSPRT parameters")
    increments = []
    prev = 0
    for nt in look_totals:
        if int(nt) < prev:
            raise ValueError("Cumulative looks must be monotone")
        inc = int(nt) - prev
        increments.append(inc)
        prev = max(prev, int(nt))

    max_n = sum(increments)
    if max_n == 0:
        return 0.0

    # 预计算二项转移概率表
    trans = [binom.pmf(np.arange(inc + 1), inc, p0) if inc > 0 else np.array([1.0]) for inc in increments]

    def type1_error_for_cv(cv: float) -> float:
        pmf = np.array([1.0])  # C_0 = 0
        n_cum = 0
        cum_alpha = 0.0
        for inc, tr_pmf in zip(increments, trans):
            if inc > 0:
                pmf = np.convolve(pmf, tr_pmf)
                n_cum += inc
            if n_cum == 0:
                continue
            for c_val in range(len(pmf)):
                if pmf[c_val] <= 0.0:
                    continue
                if c_val >= min_events and _binomial_llr(c_val, n_cum, p0) >= cv:
                    cum_alpha += float(pmf[c_val])
                    pmf[c_val] = 0.0  # 吸收壁：越界即停止并消耗 α
        return cum_alpha

    # Discrete tails can jump across alpha. Take the conservative endpoint.
    lo, hi = 0.0, 8.5
    while type1_error_for_cv(hi) > alpha:
        hi *= 2
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        if type1_error_for_cv(mid) > alpha:
            lo = mid
        else:
            hi = mid
    return hi


def _fit_sccs_conditional_poisson_with_season(offsets: np.ndarray, vax_months: np.ndarray) -> dict:
    """Equal-duration complete windows only. Season is a descriptive sensitivity check."""
    n_buf = int(((offsets >= -14) & (offsets <= -1)).sum())
    n_r1 = int(((offsets >= 1) & (offsets <= 7)).sum())
    n_r2 = int(((offsets >= 8) & (offsets <= 21)).sum())
    n_ctrl = int(((offsets >= 22) & (offsets <= 63)).sum())

    d_buf, d_r1, d_r2, d_ctrl = 14.0, 7.0, 14.0, 42.0
    counts = np.array([n_buf, n_r1, n_r2, n_ctrl], dtype=float)
    durations = np.array([d_buf, d_r1, d_r2, d_ctrl], dtype=float)
    tot = float(np.sum(counts))

    # Equal observation windows give the closed-form conditional rate ratio.
    c_ctrl = n_ctrl

    def pack(n_k, d_k):

        if min(n_k, n_ctrl) < 5:
            return {
                "events": mask_small_cell(n_k),
                "raw_n": n_k,
                "days": int(d_k),
                "log_rr": None,
                "se_log_rr": None,
                "ri": None,
                "ci": None,
                "p_value": None,
                "insufficient_power": True,
            }
        ck = n_k
        b_val = math.log((n_k / d_k) / (n_ctrl / d_ctrl))
        se = math.sqrt(1.0 / ck + 1.0 / c_ctrl)
        p = float(2.0 * norm.sf(abs(b_val / se)))
        return {
            "events": mask_small_cell(n_k),
            "raw_n": n_k,
            "days": int(d_k),
            "log_rr": b_val,
            "se_log_rr": se,
            "ri": round(math.exp(b_val), 3),
            "ci": [round(math.exp(b_val - 1.96 * se), 3), round(math.exp(b_val + 1.96 * se), 3)],
            "p_value": p,
        }

    # 附加季节分层一致性诊断（Q1-Q2 春夏 vs Q3-Q4 秋冬）
    mask_aw = np.isin(vax_months, [9, 10, 11, 12, 1, 2])
    r1_aw = max(float(((offsets[mask_aw] >= 1) & (offsets[mask_aw] <= 7)).sum()), 0.5)
    ct_aw = max(float(((offsets[mask_aw] >= 22) & (offsets[mask_aw] <= 63)).sum()), 0.5)
    r1_ss = max(float(((offsets[~mask_aw] >= 1) & (offsets[~mask_aw] <= 7)).sum()), 0.5)
    ct_ss = max(float(((offsets[~mask_aw] >= 22) & (offsets[~mask_aw] <= 63)).sum()), 0.5)
    # Mantel-Haenszel 季节调整合并 RI
    ri_season_adj = (
        (r1_aw * ct_aw / (r1_aw + ct_aw) * (r1_aw / 7.0) / (ct_aw / 42.0))
        + (r1_ss * ct_ss / (r1_ss + ct_ss) * (r1_ss / 7.0) / (ct_ss / 42.0))
    ) / ((r1_aw * ct_aw / (r1_aw + ct_aw)) + (r1_ss * ct_ss / (r1_ss + ct_ss)))

    return {
        "control_22_63d": {"events": mask_small_cell(n_ctrl), "raw_n": n_ctrl, "days": 42},
        "buffer_m14_m1d": pack(n_buf, d_buf),
        "primary_1_7d": pack(n_r1, d_r1),
        "secondary_8_21d": pack(n_r2, d_r2),
        "season_adjusted_ri_1_7d": (
            round(float(ri_season_adj), 3) if min(r1_aw, ct_aw, r1_ss, ct_ss) >= 1 else None
        ),
        "total_sccs_cases": mask_small_cell(int(tot)),
    }


def _fit_scri_fixed_interval(offsets: np.ndarray) -> dict:
    """
    SCRI 自身对照风险间期设计：仅对比接种后紧邻核心风险间期 [1, 7] 天 (7d) 与短固定对照间期 [22, 49] 天 (28d)，
    彻底规避长观察窗下婴幼儿月龄增长引起的肠套叠基线自然发病率漂移。
    """
    c_r = int(((offsets >= 1) & (offsets <= 7)).sum())
    c_c = int(((offsets >= 22) & (offsets <= 49)).sum())
    if min(c_r, c_c) < 5:
        return {
            "method": "SCRI",
            "risk_events": mask_small_cell(c_r),
            "ctrl_events": mask_small_cell(c_c),
            "ri": None,
            "ci": None,
            "p_value": None,
            "insufficient_power": True,
        }
    ck, cc = c_r, c_c
    ri = (ck / 7.0) / (cc / 28.0)
    se = math.sqrt(1.0 / ck + 1.0 / cc)
    lri = math.log(ri)
    p = float(2.0 * norm.sf(abs(lri / se)))
    return {
        "method": "SCRI (7d Risk [1,7] vs 28d Post-Washout Control [22,49])",
        "risk_events": mask_small_cell(c_r),
        "ctrl_events": mask_small_cell(c_c),
        "ri": round(ri, 3),
        "ci": [round(math.exp(lri - 1.96 * se), 3), round(math.exp(lri + 1.96 * se), 3)],
        "p_value": p,
    }


def run_route_b_study(omop_db_path: Path, registry, seed: int = 202612) -> dict:
    conn = sqlite3.connect(str(omop_db_path))

    vax_b = pd.read_sql_query(
        """
        SELECT d.person_id, d.exposure_start_date, d.batch_no, p.birth_date
        FROM drug_exposure d
        JOIN person p ON d.person_id = p.person_id
        WHERE p.cohort_group = 'INFANT_ROTA' AND d.exposure_class = 'VACCINE' AND d.standard_code IN ('240201', '240101') ORDER BY d.exposure_start_date ASC
        """,
        conn,
    ).drop_duplicates(subset=["person_id"])
    vax_b["vax_dt"] = pd.to_datetime(vax_b["exposure_start_date"])
    vax_b["month"] = vax_b["vax_dt"].dt.month
    if conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='observation_period'"
    ).fetchone()[0]:
        obs = pd.read_sql_query(
            "SELECT person_id, observation_period_start_date, observation_period_end_date FROM observation_period",
            conn,
        )
        vax_b = vax_b.merge(obs, on="person_id")
        vax_b = vax_b[
            (pd.to_datetime(vax_b.observation_period_start_date) <= vax_b.vax_dt - pd.Timedelta(days=14))
            & (pd.to_datetime(vax_b.observation_period_end_date) >= vax_b.vax_dt + pd.Timedelta(days=63))
        ].drop_duplicates("person_id")
    vax_b["look"] = (vax_b.vax_dt + pd.Timedelta(days=63)).dt.strftime("%Y-%m")

    cond_b = pd.read_sql_query(
        """
        SELECT c.person_id, c.icd10_code, c.condition_name, c.condition_start_date,
               c.source_domain, c.present_on_admission
        FROM condition_occurrence c
        JOIN person p ON c.person_id = p.person_id
        WHERE p.cohort_group = 'INFANT_ROTA'
        """,
        conn,
    )
    cond_b["ev_dt"] = pd.to_datetime(cond_b["condition_start_date"])
    merged = cond_b.merge(vax_b[["person_id", "vax_dt", "month", "look"]], on="person_id", how="inner")
    merged["offset"] = (merged["ev_dt"] - merged["vax_dt"]).dt.days

    intus_df = merged[(merged["icd10_code"] == "K56.1") & (merged["present_on_admission"] != "1")]
    sccs_res = _fit_sccs_conditional_poisson_with_season(intus_df["offset"].values, intus_df["month"].values)
    scri_res = _fit_scri_fixed_interval(intus_df["offset"].values)

    # 精确马尔可夫动态规划求解多 α / M_min 配置下的 MaxSPRT 临界值网格（供前端交互式切换！）
    p0 = 7.0 / (7.0 + 42.0)
    monthly_counts = []
    look_totals = []
    for m in sorted(vax_b["look"].dropna().unique()):
        sub_m = intus_df[intus_df["look"] <= m]
        cr = int(((sub_m["offset"] >= 1) & (sub_m["offset"] <= 7)).sum())
        cc = int(((sub_m["offset"] >= 22) & (sub_m["offset"] <= 63)).sum())
        look_totals.append(cr + cc)
        monthly_counts.append((m, int((vax_b["look"] <= m).sum()), cr, cc))

    boundary_grid = {}
    for alpha_v in (0.05, 0.025, 0.01):
        for m_min in (3, 4, 5):
            key = f"a{alpha_v}_m{m_min}"
            boundary_grid[key] = solve_exact_maxsprt_cv(look_totals, p0=p0, alpha=alpha_v, min_events=m_min)

    default_cv = boundary_grid["a0.05_m4"]
    monthly_maxsprt = []
    first_sig_month = None
    for m, cum_v, cr, cc in monthly_counts:
        llr = _binomial_llr(cr, cr + cc, p0) if cr >= 4 else 0.0
        trig = llr >= default_cv and cr >= 4
        if trig and first_sig_month is None:
            first_sig_month = m
        monthly_maxsprt.append(
            {
                "month": m,
                "cum_vaccinated": cum_v,
                "cum_risk_events": mask_small_cell(cr),
                "cum_ctrl_events": mask_small_cell(cc),
                "llr": round(llr, 3),
                "critical_value": default_cv,
                "signal_triggered": trig,
            }
        )

    # 多层级自身对照 TreeScan (Level 1 器官章 -> Level 2 3位父节点 -> Level 3 叶节点 + 999次蒙特卡洛全树极值置换 p_TreeScan)
    infant_tree = [
        n
        for n in registry.phecode_tree
        if n["code"]
        in (
            "CHAP_DIGEST",
            "560",
            "560.1",
            "558.1",
            "573.2",
            "155.1",
            "CHAP_NEURO",
            "345",
            "345.3",
            "357.1",
            "CHAP_IMMUNE_SKIN",
            "287.3",
            "947.1",
            "708.0",
        )
    ]
    # Derive parents from exactly the leaves participating in MC simulation.
    leaf_prefixes = {}
    parents = {n["code"]: n["parent"] for n in infant_tree}
    for n in infant_tree:
        if n["level"] != 3:
            continue
        code = n["code"]
        while code in parents:
            leaf_prefixes.setdefault(code, set()).update(n["icd_prefixes"])
            code = parents[code]
    node_obs = []
    for nd in infant_tree:
        prefixes = tuple(sorted(leaf_prefixes[nd["code"]]))
        sub_nd = merged[merged["icd10_code"].str.startswith(prefixes)]
        cr = int(((sub_nd["offset"] >= 1) & (sub_nd["offset"] <= 7)).sum())
        cc = int(((sub_nd["offset"] >= 22) & (sub_nd["offset"] <= 63)).sum())
        ntot = cr + cc
        llr = _binomial_llr(cr, ntot, p0)
        ck, cctrl = max(cr, 0.5), max(cc, 0.5)
        ri = (ck / 7.0) / (cctrl / 42.0)
        se = math.sqrt(1.0 / ck + 1.0 / cctrl)
        p_raw = float(2.0 * norm.sf(abs(math.log(ri) / se)))
        node_obs.append(
            {
                "phecode": nd["code"],
                "parent": nd["parent"],
                "level": nd["level"],
                "name": nd["name"],
                "raw_cr": cr,
                "raw_ntot": ntot,
                "risk_events": mask_small_cell(cr),
                "ctrl_events": mask_small_cell(cc),
                "log_rr": round(math.log(ri), 4),
                "se_log_rr": se,
                "ri_1_7d": round(ri, 3),
                "ci_1_7d": [
                    round(math.exp(math.log(ri) - 1.96 * se), 3),
                    round(math.exp(math.log(ri) + 1.96 * se), 3),
                ],
                "llr_treescan": llr,
                "p_raw": p_raw if cr and cc else 1.0,
            }
        )

    # 999次蒙特卡洛树极值置换（精确尊重叶节点向父节点聚合的层级相关性！）
    mc_rng = np.random.default_rng(seed)
    B = 999
    leaf_nodes = [n for n in node_obs if n["level"] == 3]
    leaf_ntots = np.array([n["raw_ntot"] for n in leaf_nodes], dtype=int)
    # 构建父节点包含哪些叶节点的索引表
    anc_map = {}
    code_to_parent = {n["phecode"]: n["parent"] for n in node_obs}
    for l_idx, lf in enumerate(leaf_nodes):
        cur_c = lf["phecode"]
        while cur_c and cur_c != "ROOT":
            anc_map.setdefault(cur_c, []).append(l_idx)
            cur_c = code_to_parent.get(cur_c)

    max_llrs_null = np.zeros(B)
    for b_i in range(B):
        sim_leaf_c = mc_rng.binomial(leaf_ntots, p0)
        best_llr = 0.0
        for nd in node_obs:
            idxs = anc_map.get(nd["phecode"], [])
            c_sim = int(np.sum(sim_leaf_c[idxs]))
            n_sim = int(np.sum(leaf_ntots[idxs]))
            l_val = _binomial_llr(c_sim, n_sim, p0)
            if l_val > best_llr:
                best_llr = l_val
        max_llrs_null[b_i] = best_llr

    node_obs.sort(key=lambda x: x["llr_treescan"], reverse=True)
    m_nodes = len(node_obs)
    by_p = sorted(node_obs, key=lambda x: x["p_raw"])
    q = 1.0
    for rank in range(m_nodes, 0, -1):
        r = by_p[rank - 1]
        q = min(q, r["p_raw"] * m_nodes / rank)
        r["p_fdr"] = q
        r["p_treescan_fwer"] = float((1 + np.sum(max_llrs_null >= r["llr_treescan"])) / (B + 1))
        cr = r.pop("raw_cr")
        cc = r.pop("raw_ntot") - cr
        r["insufficient_power"] = min(cr, cc) < 5
        r["treescan_significant"] = not r["insufficient_power"] and r["p_treescan_fwer"] < 0.05
        if r["insufficient_power"]:
            for key in ("ri_1_7d", "ci_1_7d", "log_rr", "se_log_rr", "p_raw", "p_fdr"):
                r[key] = None

    # 对 Level 3 叶节点运行 6 项意外伤害负对照经验校准
    nc_sccs = []
    for nc in registry.negative_controls["outcomes"][:6]:
        sub_nc = merged[merged["icd10_code"] == nc["icd10"]]
        cr = max(int(((sub_nc["offset"] >= 1) & (sub_nc["offset"] <= 7)).sum()), 0.5)
        cc = max(int(((sub_nc["offset"] >= 22) & (sub_nc["offset"] <= 63)).sum()), 0.5)
        if min(cr, cc) < 5:
            continue
        ri = (cr / 7.0) / (cc / 42.0)
        se = math.sqrt(1.0 / cr + 1.0 / cc)
        nc_sccs.append(
            {
                "nc_id": nc["nc_id"],
                "icd10": nc["icd10"],
                "name": nc["name"],
                "log_rr": round(math.log(ri), 4),
                "se_log_rr": se,
                "rr_raw": round(ri, 3),
            }
        )

    leaves_for_cal = [dict(n) for n in node_obs if n["level"] == 3 and not n["insufficient_power"]]
    sccs_cal = fit_legend_empirical_null(nc_sccs, leaves_for_cal)

    # 主动捕获 vs 公卫被动 AEFI (CV05.01.032) 漏报核对
    passive_cnt = dict(
        conn.execute(
            "SELECT code, COUNT(*) FROM observation_and_death WHERE record_type='PASSIVE_AEFI' GROUP BY code"
        ).fetchall()
    )
    act_intus = sccs_res["primary_1_7d"]["raw_n"]
    pas_intus = int(passive_cnt.get("1499", 0))
    act_fs = int(
        merged[(merged["icd10_code"] == "R56.0") & (merged["offset"] >= 1) & (merged["offset"] <= 7)].shape[0]
    )
    pas_fs = int(passive_cnt.get("02", 0))

    passive_crossref = [
        {
            "aesi_name": "肠套叠 (1–7天核心窗)",
            "cv_code": "1499",
            "active_captured": mask_small_cell(act_intus),
            "passive_reported": mask_small_cell(pas_intus),
            "capture_gain_pct": round(100.0 * (act_intus - pas_intus) / max(act_intus, 1), 1),
        },
        {
            "aesi_name": "热性惊厥 (1–7天核心窗)",
            "cv_code": "02",
            "active_captured": mask_small_cell(act_fs),
            "passive_reported": mask_small_cell(pas_fs),
            "capture_gain_pct": round(100.0 * (act_fs - pas_fs) / max(act_fs, 1), 1),
        },
    ]

    power_sccs = compute_power_and_mdrr(
        expected_events_exposed=max(float(act_intus), 1.0),
        expected_events_control=max(float(sccs_res["control_22_63d"]["raw_n"]), 1.0),
    )

    conn.close()
    for window in sccs_res.values():
        if isinstance(window, dict):
            window.pop("raw_n", None)
    return {
        "exploratory": True,
        "limitations": [
            "固定风险窗树扫描，未联合优化时间窗",
            "序贯观察按接种后63日完成随访月份汇总",
            "等长窗口汇总模型，未经临床确证",
        ],
        "study_key": "STUDY_ROTA_SAFETY",
        "n_infant_vaccinated": len(vax_b),
        "sccs_intussusception": sccs_res,
        "scri_intussusception": scri_res,
        "maxsprt_boundary_grid": boundary_grid,
        "monthly_maxsprt": monthly_maxsprt,
        "first_signal_month": first_sig_month or "未越界",
        "hierarchical_treescan_nodes": node_obs,
        "leaf_empirical_calibration": sccs_cal,
        "passive_aefi_crossref": passive_crossref,
        "power_and_mdrr": power_sccs,
    }
