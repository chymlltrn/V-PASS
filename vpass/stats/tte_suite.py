"""Fixed benchmark cohorts. Estimates are exploratory, not confirmatory TTE."""

from pathlib import Path
import math
import sqlite3
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.stats import norm

from vpass.stats.calibration_and_power import (
    mask_small_cell,
    fit_legend_empirical_null,
    compute_power_and_mdrr,
)


def _weighted_smd(x: np.ndarray, trt: np.ndarray, w: np.ndarray) -> float:
    w1, w0 = w[trt == 1], w[trt == 0]
    x1, x0 = x[trt == 1], x[trt == 0]
    if len(x1) == 0 or len(x0) == 0:
        return 0.0
    m1 = np.average(x1, weights=w1)
    m0 = np.average(x0, weights=w0)
    v1 = np.average((x1 - m1) ** 2, weights=w1)
    v0 = np.average((x0 - m0) ** 2, weights=w0)
    return float((m1 - m0) / math.sqrt(0.5 * (v1 + v0) + 1e-9))


def _weighted_poisson_rr(y: np.ndarray, py: np.ndarray, trt: np.ndarray, w: np.ndarray) -> dict:
    """Two weighted rates with one independent record per person.

    Fixed-weight sandwich variance uses derivatives of the fitted rates
    with respect to log individual weights. Matched and cloned contrasts
    must suppress these uncertainty estimates, since rows are dependent.
    """
    y, py, trt, w = (np.asarray(a, float) for a in (y, py, trt, w))
    if (
        y.ndim != 1
        or any(a.shape != y.shape or not np.isfinite(a).all() for a in (y, py, trt, w))
        or (w < 0).any()
        or (py <= 0).any()
        or (y < 0).any()
        or not np.isin(trt, [0, 1]).all()
    ):
        raise ValueError("发生率模型需要有效的非负事件、正人时、二分类暴露与非负权重")
    w1, w0 = w * (trt == 1), w * (trt == 0)
    ev1, ev0 = float(w1 @ y), float(w0 @ y)
    py1, py0 = float(w1 @ py), float(w0 @ py)
    if min(py1, py0) <= 0:
        raise ValueError("两组均须有正观察人时")
    r1, r0 = ev1 / py1, ev0 / py0
    rd = (r1 - r0) * 1000.0
    out = dict(
        log_rr=None,
        se_log_rr=None,
        rr=None,
        ci=None,
        p_value=None,
        rd_per_1000py=rd,
        rd_ci=None,
        events_vax=mask_small_cell(int(y[w1 > 0].sum())),
        events_unvax=mask_small_cell(int(y[w0 > 0].sum())),
        py_vax=round(float(py[w1 > 0].sum()), 1),
        py_unvax=round(float(py[w0 > 0].sum()), 1),
    )
    if min(ev1, ev0) <= 0:
        return out
    log_rr = math.log(r1 / r0)
    out.update(log_rr=log_rr, rr=r1 / r0)
    var1 = float(np.sum((w1 * (y - r1 * py) / ev1) ** 2))
    var0 = float(np.sum((w0 * (y - r0 * py) / ev0) ** 2))
    se = math.sqrt(var1 + var0)
    if se <= 1e-12 or not math.isfinite(se) or abs(log_rr) + 1.96 * se > 700:
        return out
    se_rd = math.sqrt((r1**2) * var1 + (r0**2) * var0) * 1000.0
    out.update(
        se_log_rr=se,
        ci=[math.exp(log_rr - 1.96 * se), math.exp(log_rr + 1.96 * se)],
        p_value=float(2 * norm.sf(abs(log_rr / se))),
        rd_ci=[rd - 1.96 * se_rd, rd + 1.96 * se_rd],
    )
    return out


def _weighted_breslow_cox_ph(time_days, event, trt, w, *, strata=None):
    """One record per person, binary exposure, fixed positive case weights.

    Solve the Breslow score. Individual influence functions are derivatives
    with respect to log case weights, including the risk-set contribution.
    Does not propagate estimated propensity-score uncertainty.
    """
    from scipy.optimize import brentq

    t, y, z, w = [np.asarray(a, dtype=float) for a in (time_days, event, trt, w)]
    if (
        t.ndim != 1
        or not len(t)
        or any(a.shape != t.shape or not np.isfinite(a).all() for a in (t, y, z, w))
        or (t <= 0).any()
        or (w <= 0).any()
        or not np.isin(y, [0, 1]).all()
        or not np.isin(z, [0, 1]).all()
    ):
        raise ValueError("Cox 输入必须包含正随访、正权重和有效的二分类暴露与事件")
    if strata is None:
        groups = [slice(None)]
    else:
        labels = np.asarray(strata, dtype=object)
        if labels.shape != t.shape or any(
            value is None or str(value).strip().lower() in ("", "nan", "<na>") for value in labels
        ):
            raise ValueError("每人必须有一个有效分层标签")
        order = np.argsort(labels.astype(str), kind="stable")
        ordered = labels[order].astype(str)
        groups = np.split(order, np.flatnonzero(ordered[1:] != ordered[:-1]) + 1)

    def prepare(t, y, z, w):
        # Compute risk sets strictly within a stratum, including censorings
        # on the failure day. One failure with both arms at risk contributes.
        _, idx = np.unique(t, return_inverse=True)

        def summed(a):
            return np.bincount(idx, weights=a)

        def risk(a):
            return np.cumsum(summed(a)[::-1])[::-1]

        r0, r1 = risk(w * (1 - z)), risk(w * z)
        d, d1 = summed(w * y), summed(w * y * z)

        def terms(beta, variance=False):
            hr = math.exp(beta)
            denom = r0 + hr * r1
            m = hr * r1 / denom
            if not variance:
                return float(np.sum(d1 - d * m))
            information = float(np.sum(d * m * (1 - m)))
            dh = d / denom
            comp = z * np.cumsum(dh)[idx] - np.cumsum(m * dh)[idx]
            u = w * (y * (z - m[idx]) - np.exp(beta * z) * comp)
            return information, float(np.dot(u, u))

        return terms

    parts = [prepare(t[g], y[g], z[g], w[g]) for g in groups if y[g].any() and z[g].min() != z[g].max()]

    def score(beta):
        return math.fsum(terms(beta) for terms in parts)

    if not score(-24) > 0 > score(24):
        raise ValueError("风险集缺乏重叠或效应不可估计，停止计算")
    beta = brentq(score, -24, 24, xtol=1e-13)
    hr = math.exp(beta)
    info, meat = map(math.fsum, zip(*(terms(beta, True) for terms in parts)))
    if not info > 1e-10:
        raise ValueError("风险集信息不足")
    se = math.sqrt(meat) / info
    if not math.isfinite(se) or se <= 0 or abs(beta) + 1.96 * se > 700:
        raise ValueError("无法估计稳定的个体稳健方差")
    return dict(
        log_rr=beta,
        se_log_rr=se,
        hr=hr,
        ci=[math.exp(beta - 1.96 * se), math.exp(beta + 1.96 * se)],
        p_value=float(2 * norm.sf(abs(beta / se))),
    )


def _caliper_psm_1to1(logit_ps, trt, caliper_mult=0.20, *, seed=None, min_caliper=0.0):
    """Greedy no-replacement matching with path compression on both neighbours."""
    caliper = max(min_caliper, caliper_mult * float(np.std(logit_ps)))
    treated = np.flatnonzero(trt == 1)
    if seed is not None:
        treated = np.random.default_rng(seed).permutation(treated)
    controls = np.flatnonzero(trt == 0)
    controls = controls[np.argsort(logit_ps[controls], kind="stable")]
    values = logit_ps[controls]
    n = len(controls)
    left = list(range(n + 1))
    right = list(range(n + 1))
    mask = np.zeros(len(trt), dtype=bool)

    def find(parents, i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    for t in treated:
        v = logit_ps[t]
        k = int(np.searchsorted(values, v))
        lo = find(left, k) - 1
        hi = find(right, k)
        dl = abs(values[lo] - v) if lo >= 0 else math.inf
        dr = abs(values[hi] - v) if hi < n else math.inf
        if min(dl, dr) > caliper:
            continue
        j = lo if dl <= dr else hi
        mask[t] = mask[controls[j]] = True
        left[j + 1] = find(left, j)
        right[j] = find(right, j + 1)
    return mask


def _clone_censor_weight_tte(
    index_dt: pd.Timestamp,
    vax_dates: pd.Series,
    ev_days_from_index: np.ndarray,
    fup_from_index: np.ndarray,
    X_design: np.ndarray,
    grace_days: int = 30,
) -> dict:
    """
    Hernán / Maringe 克隆-删失-加权 (Clone-Censor-Weight, CCW) 纵向目标试验模拟：
    - 在 t0 = index_dt 为每位受试者创建两份克隆：
      * 克隆臂 1（宽限期接种策略）：要求在 [0, grace_days] 内完成接种；若至 grace_days 仍未接种（且未在宽限期内发病/失访），在 grace_days 人工删失；
      * 克隆臂 0（不接种策略）：要求在宽限期及随访期内不接种；一旦在 d_vax 接种，立即在 d_vax 当日人工删失。
    - 对两臂分别拟合未发生人工删失的条件概率 P(C_arm = 0 | X) 构建稳定化逆删失概率权重 (IPCW)，估计无不死时间偏倚的边际策略效应。
    """
    # A terminal event ends observed risk time before any later artificial censor.
    ev_days_from_index = np.asarray(ev_days_from_index)
    observed = (ev_days_from_index > 0) & (ev_days_from_index <= fup_from_index)
    ev_days_from_index = np.where(observed, ev_days_from_index, 0)
    fup_from_index = np.where(observed, ev_days_from_index, fup_from_index)
    n = len(fup_from_index)
    has_vax = vax_dates.notna().values
    d_vax = np.where(has_vax, (pd.to_datetime(vax_dates.fillna(index_dt)) - index_dt).dt.days.values, 999999)

    # -------- 克隆臂 1：宽限期 [0, grace_days] 内接种策略 --------
    vax_in_grace = has_vax & (d_vax >= 0) & (d_vax <= grace_days)
    # 若在宽限期内先发生了结局或失访（早于 grace_days），属于遵循策略期间发生的真实结局，不人工删失！
    early_end_1 = fup_from_index <= grace_days
    art_cens_1 = (~vax_in_grace) & (~early_end_1)
    t_arm1 = np.where(art_cens_1, grace_days, fup_from_index)
    y_arm1 = np.where(art_cens_1, 0.0, (ev_days_from_index > 0).astype(float))

    # 拟合臂1 未删失概率 P(Uncensored_1 | X)
    unc1 = (~art_cens_1).astype(float)
    b1 = minimize(
        lambda b: -np.sum(
            unc1 * np.log(1 / (1 + np.exp(-np.clip(X_design @ b, -15, 15))) + 1e-12)
            + (1 - unc1) * np.log(1 - 1 / (1 + np.exp(-np.clip(X_design @ b, -15, 15))) + 1e-12)
        )
        + np.sum(b[1:] ** 2),
        np.zeros(X_design.shape[1]),
        method="BFGS",
    ).x
    p_unc1 = np.clip(1.0 / (1.0 + np.exp(-np.clip(X_design @ b1, -15, 15))), 0.08, 0.98)
    ipcw1 = np.where(art_cens_1, 1.0, float(np.mean(unc1)) / p_unc1)

    # -------- 克隆臂 0：不接种策略 --------
    # 若在随访结束前接种了疫苗 (d_vax < fup_from_index)，则在 d_vax 人工删失
    art_cens_0 = has_vax & (d_vax < fup_from_index)
    t_arm0 = np.maximum(1.0, np.where(art_cens_0, d_vax, fup_from_index))
    y_arm0 = np.where(art_cens_0, 0.0, (ev_days_from_index > 0).astype(float))

    unc0 = (~art_cens_0).astype(float)
    b0 = minimize(
        lambda b: -np.sum(
            unc0 * np.log(1 / (1 + np.exp(-np.clip(X_design @ b, -15, 15))) + 1e-12)
            + (1 - unc0) * np.log(1 - 1 / (1 + np.exp(-np.clip(X_design @ b, -15, 15))) + 1e-12)
        )
        + np.sum(b[1:] ** 2),
        np.zeros(X_design.shape[1]),
        method="BFGS",
    ).x
    p_unc0 = np.clip(1.0 / (1.0 + np.exp(-np.clip(X_design @ b0, -15, 15))), 0.08, 0.98)
    ipcw0 = np.where(art_cens_0, 1.0, float(np.mean(unc0)) / p_unc0)

    # Exploratory baseline-weighted contrast only. Clones share participants.
    y_stack = np.concatenate([y_arm1, y_arm0])
    py_stack = np.concatenate([t_arm1, t_arm0]) / 365.25
    trt_stack = np.concatenate([np.ones(n), np.zeros(n)])
    w_stack = np.concatenate([ipcw1, ipcw0])
    est = _weighted_poisson_rr(y_stack, py_stack, trt_stack, w_stack)
    est["exploratory"] = True
    est["limitations"] = "基线删失权重，未估计时变权重和克隆聚类方差，不作显著性判断"
    est.update(ci=None, p_value=None, se_log_rr=None, rd_ci=None)
    est["grace_period_days"] = grace_days
    est["cloned_person_trials"] = 2 * n
    return est


def run_route_a_study(omop_db_path: Path, study_key: str, registry) -> dict:
    """对 STUDY_FLU_MACE 或 STUDY_HBV_HCC 运行完整 5 种因果推断估计器 + 12 负对照经验校准 + 累积发病曲线"""
    conn = sqlite3.connect(str(omop_db_path))
    st_cfg = registry.studies[study_key]
    if study_key not in {"STUDY_FLU_MACE", "STUDY_HBV_HCC"}:
        raise ValueError("Unsupported benchmark study")
    is_flu = study_key == "STUDY_FLU_MACE"

    cgroup = "ELDERLY_FLU" if is_flu else "ADULT_HBV"
    index_str = "2025-10-01" if is_flu else "2021-01-01"
    max_fup = int(st_cfg["followup_days"])
    grace_days = int(st_cfg["grace_period_days"])
    vax_codes = tuple(st_cfg["vacc_codes"])

    df_p = pd.read_sql_query(
        f"""
        SELECT p.person_id, p.gender_source_value, p.birth_date, p.domicile_type,
               p.baseline_hypertension, p.baseline_diabetes, p.smoke_status, p.family_tumor_history,
               o.observation_period_start_date, o.observation_period_end_date, o.censor_reason
        FROM person p
        JOIN observation_period o ON p.person_id = o.person_id
        WHERE p.cohort_group = '{cgroup}'
        """,
        conn,
    )
    raw_n = len(df_p)
    index_dt = pd.to_datetime(index_str)
    df_p["age_years"] = (index_dt - pd.to_datetime(df_p["birth_date"])).dt.days / 365.25

    # The washout must be assessed relative to each participant’s index.
    df = df_p.copy()

    prior_start = "2024-10-01" if is_flu else "2020-01-01"
    prior_v = dict(
        conn.execute(
            f"SELECT person_id, COUNT(*) FROM visit_occurrence WHERE visit_start_date >= '{prior_start}' AND visit_start_date < '{index_str}' GROUP BY person_id"
        ).fetchall()
    )
    df["prior_visits"] = df["person_id"].map(prior_v).fillna(0.0)

    placeholders = ",".join("?" for _ in vax_codes)
    vax_df = pd.read_sql_query(
        f"SELECT person_id, standard_code, exposure_start_date, inoc_free FROM drug_exposure WHERE exposure_class='VACCINE' AND standard_code IN ({placeholders}) ORDER BY exposure_start_date ASC",
        conn,
        params=vax_codes,
    ).drop_duplicates(subset=["person_id"])
    df = df.merge(vax_df, on="person_id", how="left")
    df["trt"] = df["standard_code"].notna().astype(int)
    default_t0 = "2025-10-15" if is_flu else "2021-01-20"
    df["t0"] = pd.to_datetime(df["exposure_start_date"].fillna(default_t0))
    df["obs_end"] = pd.to_datetime(df["observation_period_end_date"])
    df = df[
        (df["t0"] >= index_dt)
        & (df["obs_end"] > df["t0"])
        & (pd.to_datetime(df["observation_period_start_date"]) <= df["t0"])
    ].copy()
    prior = pd.read_sql_query(
        "SELECT person_id, icd10_code, condition_start_date FROM condition_occurrence", conn
    )
    prefixes = ("I21", "I63", "I24") if is_flu else ("C22", "K74")
    prior = prior[prior.icd10_code.str.startswith(prefixes, na=False)]
    days = (
        prior.person_id.map(df.set_index("person_id")["t0"]) - pd.to_datetime(prior.condition_start_date)
    ).dt.days
    wash_pids = prior.loc[days.between(0, int(st_cfg["washout_days"])), "person_id"]
    df = df[~df.person_id.isin(wash_pids)].reset_index(drop=True)
    if df.trt.nunique() < 2:
        raise ValueError("接种组或对照组不足，停止分析")
    df["fup_days"] = np.minimum((df["obs_end"] - df["t0"]).dt.days.values, max_fup)

    ppi_pids = {
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT person_id FROM drug_exposure WHERE standard_code='YPID_A02BC01' AND exposure_start_date < ?",
            (index_str,),
        ).fetchall()
    }
    df["proxy_z_ppi"] = df["person_id"].isin(ppi_pids).astype(float)
    df["male"] = (df["gender_source_value"] == "1").astype(float)
    df["local_domicile"] = (df["domicile_type"] == "1").astype(float)
    df["smoke_bin"] = (df["smoke_status"] == "1").astype(float)

    if is_flu:
        cov_cols = [
            "age_years",
            "male",
            "local_domicile",
            "baseline_hypertension",
            "baseline_diabetes",
            "smoke_bin",
            "prior_visits",
        ]
        cov_labels = {
            "age_years": "年龄（岁）",
            "male": "男性比例",
            "local_domicile": "本地户籍常住",
            "baseline_hypertension": "基线高血压史",
            "baseline_diabetes": "基线2型糖尿病史",
            "smoke_bin": "当前/既往吸烟",
            "prior_visits": "前365天有效门急诊频次",
        }
    else:
        cov_cols = [
            "age_years",
            "male",
            "local_domicile",
            "family_tumor_history",
            "baseline_diabetes",
            "smoke_bin",
            "prior_visits",
        ]
        cov_labels = {
            "age_years": "年龄（岁）",
            "male": "男性比例",
            "local_domicile": "本地户籍常住",
            "family_tumor_history": "恶性肿瘤家族史",
            "baseline_diabetes": "基线糖尿病史",
            "smoke_bin": "当前/既往吸烟",
            "prior_visits": "前365天有效体检/门诊频次",
        }

    X_raw = df[cov_cols].values.astype(float)
    X_std = (X_raw - X_raw.mean(axis=0)) / (X_raw.std(axis=0) + 1e-9)
    X_design = np.column_stack([np.ones(len(df)), X_std])
    trt = df["trt"].values

    def ps_nll(beta):
        lg = np.clip(X_design @ beta, -20, 20)
        p = 1.0 / (1.0 + np.exp(-lg))
        return -np.sum(trt * np.log(p + 1e-12) + (1 - trt) * np.log(1 - p + 1e-12)) + np.sum(beta[1:] ** 2)

    beta_ps = minimize(ps_nll, np.zeros(X_design.shape[1]), method="BFGS").x
    logit_ps = np.clip(X_design @ beta_ps, -12, 12)
    ps = 1.0 / (1.0 + np.exp(-logit_ps))
    p_marg = float(np.mean(trt))
    sw = np.where(trt == 1, p_marg / np.clip(ps, 0.05, 0.95), (1.0 - p_marg) / np.clip(1.0 - ps, 0.05, 0.95))

    # 1:1 卡尺倾向评分匹配掩码
    psm_mask = _caliper_psm_1to1(logit_ps, trt, caliper_mult=0.20)
    w_unif = np.ones(len(df))

    smd_table = []
    for i_c, col in enumerate(cov_cols):
        s_raw = _weighted_smd(X_raw[:, i_c], trt, w_unif)
        s_psm = _weighted_smd(X_raw[psm_mask, i_c], trt[psm_mask], np.ones(int(psm_mask.sum())))
        s_iptw = _weighted_smd(X_raw[:, i_c], trt, sw)
        smd_table.append(
            {
                "covariate": col,
                "label": cov_labels[col],
                "smd_unweighted": round(s_raw, 4),
                "smd_psm": round(s_psm, 4),
                "smd_iptw": round(s_iptw, 4),
                "balanced": abs(s_iptw) < 0.10 and abs(s_psm) < 0.10,
            }
        )

    cond_df = pd.read_sql_query(
        f"""
        SELECT c.person_id, c.icd10_code, c.condition_start_date, c.source_domain,
               c.present_on_admission, c.is_first_onset, c.diag_confirm_type
        FROM condition_occurrence c
        JOIN person p ON c.person_id = p.person_id
        WHERE p.cohort_group = '{cgroup}' AND c.condition_start_date >= '{index_str}'
        """,
        conn,
    )
    cond_df["ev_dt"] = pd.to_datetime(cond_df["condition_start_date"])
    t0_map = df.set_index("person_id")["t0"].to_dict()
    end_map = (
        df.set_index("person_id")["t0"] + pd.to_timedelta(df.set_index("person_id")["fup_days"], unit="D")
    ).to_dict()

    def extract_survival_arrays(filter_fn, horizon_days: int = max_fup, anchor_to_index: bool = False):
        sub = cond_df[filter_fn(cond_df)].copy()
        anchor_series = pd.Series(index_dt, index=df["person_id"]).to_dict() if anchor_to_index else t0_map
        if sub.empty:
            t_arr = np.minimum(df["fup_days"].values, horizon_days).astype(float)
            return np.zeros(len(df)), t_arr, t_arr / 365.25
        sub["anc"] = sub["person_id"].map(anchor_series)
        sub["tmax"] = sub["person_id"].map(end_map)
        sub["delta"] = (sub["ev_dt"] - sub["anc"]).dt.days
        sub = sub[(sub["delta"] >= 1) & (sub["delta"] <= horizon_days) & (sub["ev_dt"] <= sub["tmax"])]
        first_ev = sub.groupby("person_id")["delta"].min().to_dict()
        y_arr = np.array([1.0 if pid in first_ev else 0.0 for pid in df["person_id"]])
        t_arr = np.array(
            [
                float(min(first_ev.get(pid, int(fd)), horizon_days, int(fd)))
                for pid, fd in zip(df["person_id"], df["fup_days"])
            ]
        )
        return y_arr, t_arr, t_arr / 365.25

    if is_flu:
        primary_filter = lambda d: (
            d["icd10_code"].str.startswith(("I21", "I63", "I24"))
            & (
                ((d["source_domain"] == "INPATIENT") & (d["present_on_admission"] != "1"))
                | ((d["source_domain"].isin(["STROKE_REG", "CHD_REG"])) & (d["is_first_onset"] == "1"))
            )
        )
    else:
        primary_filter = lambda d: (
            d["icd10_code"].str.startswith(("C22", "K74"))
            & ((d["source_domain"].isin(["TUMOR_REG", "INPATIENT"])) & (d["present_on_admission"] != "1"))
        )

    y_prim, t_prim, py_prim = extract_survival_arrays(primary_filter)

    # ============== 同台运行 5 种因果推断估计器 ==============
    # 1) Crude Unadjusted Poisson
    est_crude = _weighted_poisson_rr(y_prim, py_prim, trt, w_unif)
    # 2) ACNU 1:1 Caliper PSM
    if psm_mask.sum() < 20:
        raise ValueError("匹配不足10对，固定比较套件停止")
    est_psm = _weighted_poisson_rr(
        y_prim[psm_mask], py_prim[psm_mask], trt[psm_mask], np.ones(int(psm_mask.sum()))
    )
    est_psm["matched_pairs"] = int(psm_mask.sum() // 2)
    # 3) Sequential TTE + Stabilized IPTW (Weighted Poisson & Exact Breslow Cox PH)
    est_iptw_poisson = _weighted_poisson_rr(y_prim, py_prim, trt, sw)
    est_iptw_cox = _weighted_breslow_cox_ph(t_prim, y_prim, trt, sw)
    # 4) Clone-Censor-Weight (CCW + IPCW)
    fup_from_idx = np.minimum((df["obs_end"] - index_dt).dt.days.values, max_fup).astype(float)
    first_idx_event = cond_df[primary_filter(cond_df)].groupby("person_id").ev_dt.min()
    ev_from_idx = (df.person_id.map(first_idx_event) - index_dt).dt.days.fillna(0).values
    est_ccw = _clone_censor_weight_tte(
        index_dt, df["exposure_start_date"], ev_from_idx, fup_from_idx, X_design, grace_days=grace_days
    )
    # 5) Double-Negative-Control Proximal Causal Inference (GERD/PPI × Cataract H25.9 Bridge)
    y_cat, _, _ = extract_survival_arrays(lambda d: d["icd10_code"] == "H25.9")
    Z_mat = np.column_stack([X_design, df["proxy_z_ppi"].values])
    w_hat = Z_mat @ np.linalg.lstsq(Z_mat, y_cat, rcond=None)[0]
    X_prox = np.column_stack([X_design, (w_hat - w_hat.mean()) / (w_hat.std() + 1e-9)])
    b_prox = minimize(
        lambda b: -np.sum(
            trt * np.log(1 / (1 + np.exp(-np.clip(X_prox @ b, -15, 15))) + 1e-12)
            + (1 - trt) * np.log(1 - 1 / (1 + np.exp(-np.clip(X_prox @ b, -15, 15))) + 1e-12)
        )
        + np.sum(b[1:] ** 2),
        np.zeros(X_prox.shape[1]),
        method="BFGS",
    ).x
    ps_prox = np.clip(1.0 / (1.0 + np.exp(-np.clip(X_prox @ b_prox, -15, 15))), 0.05, 0.95)
    sw_prox = np.where(trt == 1, p_marg / ps_prox, (1.0 - p_marg) / (1.0 - ps_prox))
    est_pci = _weighted_poisson_rr(y_prim, py_prim, trt, sw_prox)

    estimator_comparison = [
        {
            "method_id": "CRUDE_POISSON",
            "method_label": "1. 未调整粗发生率比 (Crude IRR)",
            "rr": est_crude["rr"],
            "ci": est_crude["ci"],
            "p_value": est_crude["p_value"],
            "rd_per_1000py": est_crude["rd_per_1000py"],
            "note": "受年龄、慢病与就医倾向混杂影响",
        },
        {
            "method_id": "ACNU_PSM_1TO1",
            "method_label": f"2. 倾向评分1:1卡尺匹配 (PSM, {est_psm['matched_pairs']}对)",
            "rr": est_psm["rr"],
            "ci": est_psm["ci"],
            "p_value": est_psm["p_value"],
            "rd_per_1000py": est_psm["rd_per_1000py"],
            "note": "0.2×SD 对数几率卡尺估计 ATT",
        },
        {
            "method_id": "SEQUENTIAL_TTE_IPTW_COX",
            "method_label": "3. 固定队列 IPTW Breslow Cox PH（探索性）",
            "rr": est_iptw_cox["hr"],
            "ci": est_iptw_cox["ci"],
            "p_value": est_iptw_cox["p_value"],
            "rd_per_1000py": est_iptw_poisson["rd_per_1000py"],
            "note": "精确偏似然估计全人群边际HR",
        },
        {
            "method_id": "CLONE_CENSOR_WEIGHT_IPCW",
            "method_label": f"4. 克隆-删失-加权纵向TTE (CCW+IPCW, {grace_days}d宽限期)",
            "rr": est_ccw["rr"],
            "ci": est_ccw["ci"],
            "p_value": est_ccw["p_value"],
            "rd_per_1000py": est_ccw["rd_per_1000py"],
            "note": "仅作宽限期敏感性分析，未估计时变权重与聚类方差",
        },
        {
            "method_id": "PROXIMAL_CAUSAL_BRIDGE",
            "method_label": "5. 代理变量加权探索 (PPI×白内障)",
            "rr": est_pci["rr"],
            "ci": est_pci["ci"],
            "p_value": est_pci["p_value"],
            "rd_per_1000py": est_pci["rd_per_1000py"],
            "note": "代理变量加权敏感性分析，未验证识别条件",
        },
    ]

    # 计算 12 个等分时间点的 IPTW 加权累积发病率曲线 (Cumulative Incidence per 1,000)
    n_grid = 12
    step_d = max_fup / n_grid
    cum_inc_curve = []
    w1_tot = float(np.sum(sw[trt == 1]))
    w0_tot = float(np.sum(sw[trt == 0]))
    for k in range(0, n_grid + 1):
        day_cut = int(round(k * step_d))
        ci1 = 1000.0 * float(np.sum(sw[(trt == 1) & (y_prim == 1) & (t_prim <= day_cut)])) / max(w1_tot, 1.0)
        ci0 = 1000.0 * float(np.sum(sw[(trt == 0) & (y_prim == 1) & (t_prim <= day_cut)])) / max(w0_tot, 1.0)
        lbl = f"第{k}月" if is_flu else f"第{round(day_cut/365.0, 1)}年"
        cum_inc_curve.append(
            {
                "step": k,
                "label": lbl,
                "days": day_cut,
                "cum_inc_vax_per_1000": round(ci1, 2),
                "cum_inc_unvax_per_1000": round(ci0, 2),
            }
        )

    # 运行 12 项负对照与扩展结局执行 LEGEND 经验校准
    nc_list = []
    for nc in registry.negative_controls["outcomes"]:
        y_nc, _, py_nc = extract_survival_arrays(lambda d, code=nc["icd10"]: d["icd10_code"] == code)
        if min(y_nc[trt == 1].sum(), y_nc[trt == 0].sum()) < 5:
            continue
        e_nc = _weighted_poisson_rr(y_nc, py_nc, trt, sw)
        if e_nc["se_log_rr"] is None:
            continue
        nc_list.append(
            {
                "nc_id": nc["nc_id"],
                "icd10": nc["icd10"],
                "name": nc["name"],
                "source": nc["source"],
                "log_rr": e_nc["log_rr"],
                "se_log_rr": e_nc["se_log_rr"],
                "rr_raw": e_nc["rr"],
            }
        )

    if is_flu:
        y_flu, _, py_flu = extract_survival_arrays(
            lambda d: d["icd10_code"].str.startswith(("J10", "J11")) & (d["diag_confirm_type"] == "3")
        )
        y_pneu, _, py_pneu = extract_survival_arrays(
            lambda d: d["icd10_code"].str.startswith(("J12", "J15", "J18"))
            & (d["present_on_admission"] != "1")
        )
        y_uri, _, py_uri = extract_survival_arrays(lambda d: d["icd10_code"].str.startswith(("J06", "J00")))
        y_ali, _, py_ali = extract_survival_arrays(lambda d: d["icd10_code"].str.startswith(("K71", "K72")))
        targets = [
            {
                "key": "MACE_INCIDENT",
                "phecode": "411.2",
                "name": "首发主要不良心脑血管事件 (MACE)",
                **_weighted_poisson_rr(y_prim, py_prim, trt, sw),
            },
            {
                "key": "INFLUENZA_LAB_CONFIRMED",
                "phecode": "481.1",
                "name": "实验室确诊流行性感冒（靶疾病阳性对照）",
                **_weighted_poisson_rr(y_flu, py_flu, trt, sw),
            },
            {
                "key": "CAP_PNEUMONIA",
                "phecode": "482.1",
                "name": "社区获得性肺炎住院（非特异性呼吸结局）",
                **_weighted_poisson_rr(y_pneu, py_pneu, trt, sw),
            },
            {
                "key": "ROUTINE_URI_OUTPATIENT",
                "phecode": "465.0",
                "name": "常规急性上呼吸道感染门诊（就医倾向敏感项）",
                **_weighted_poisson_rr(y_uri, py_uri, trt, sw),
            },
            {
                "key": "ACUTE_LIVER_INJURY",
                "phecode": "573.2",
                "name": "急性肝损伤编码候选（未核验化验）",
                **_weighted_poisson_rr(y_ali, py_ali, trt, sw),
            },
        ]
    else:
        targets = [
            {
                "key": "HCC_ESLD_INCIDENT",
                "phecode": "155.1",
                "name": "原发性肝细胞癌与失代偿肝硬化首发 (HCC/ESLD)",
                **_weighted_poisson_rr(y_prim, py_prim, trt, sw),
            },
        ]

    calibration = fit_legend_empirical_null(nc_list, targets)
    power_info = compute_power_and_mdrr(
        expected_events_exposed=max(float(np.sum(y_prim[trt == 1])), 1.0),
        expected_events_control=max(float(np.sum(y_prim[trt == 0])), 1.0),
    )

    poa_blocked = conn.execute(
        "SELECT COUNT(*) FROM condition_occurrence WHERE source_domain='INPATIENT' AND present_on_admission='1' AND icd10_code LIKE 'I63%'"
    ).fetchone()[0]
    conn.close()
    return {
        "exploratory": True,
        "limitations": [
            "固定参照日，未逐日重建资格风险集",
            "代理变量及克隆分析仅作探索",
            "累积曲线为原始加权比例，未作删失校正",
        ],
        "study_key": study_key,
        "title": st_cfg["title"],
        "attrition": {
            "raw_eligible": raw_n,
            "excluded_washout": raw_n - len(df),
            "poa_admissions_rejected": poa_blocked if is_flu else 0,
            "right_censored_migration": int((df["censor_reason"] == "MIGRATED_OUT_INOUTMARK_2").sum()),
            "final_cohort": len(df),
            "n_vaccinated": int(trt.sum()),
            "n_unvaccinated": int((1 - trt).sum()),
            "psm_matched_pairs": est_psm["matched_pairs"],
        },
        "covariate_balance": smd_table,
        "estimator_comparison": estimator_comparison,
        "cumulative_incidence_curve": cum_inc_curve,
        "calibration_bundle": calibration,
        "power_and_mdrr": power_info,
    }
