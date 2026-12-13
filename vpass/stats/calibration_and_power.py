"""
V-PASS Pro v2.0 经验校准、敏感性 E-Value 与统计把握度 / 最小可检出相对风险 (MDRR) 模块
实现：
1. OHDSI LEGEND 随机效应负对照经验零分布极大似然拟合 + 期望绝对系统误差 (EASE) (PMID:30082302)
2. VanderWeele & Ding 未测量混杂敏感性 E-value (PMID:28693043)
3. 观察性队列与自身对照 SCCS 样本量、统计功效曲线与 MDRR 先验/事后计算器
"""

import math
from typing import List, Dict
import numpy as np
from scipy.optimize import minimize
from scipy.stats import norm


def mask_small_cell(n: int, threshold: int = 5):
    if 0 < int(n) < threshold:
        return f"<{threshold}"
    return int(n)


def compute_e_value(rr: float, ci_bound_near_null: float) -> Dict[str, float]:
    if rr <= 0 or math.isnan(rr):
        return {"e_value_point": 1.0, "e_value_ci": 1.0}
    rr_star = rr if rr >= 1.0 else (1.0 / rr)
    ev_pt = rr_star + math.sqrt(max(0.0, rr_star * (rr_star - 1.0)))
    if (rr >= 1.0 and ci_bound_near_null <= 1.0) or (rr < 1.0 and ci_bound_near_null >= 1.0):
        ev_ci = 1.0
    else:
        b_star = ci_bound_near_null if ci_bound_near_null >= 1.0 else (1.0 / ci_bound_near_null)
        ev_ci = b_star + math.sqrt(max(0.0, b_star * (b_star - 1.0)))
    return {"e_value_point": round(ev_pt, 2), "e_value_ci": round(ev_ci, 2)}


def compute_ease(mu_sys: float, sigma_sys: float) -> float:
    """OHDSI EmpiricalCalibration 期望绝对系统误差 E[|beta_sys|], beta_sys ~ N(mu, sigma^2)"""
    if sigma_sys < 1e-6:
        return round(abs(mu_sys), 4)
    term1 = sigma_sys * math.sqrt(2.0 / math.pi) * math.exp(-(mu_sys**2) / (2.0 * (sigma_sys**2)))
    term2 = abs(mu_sys) * (1.0 - 2.0 * float(norm.cdf(-abs(mu_sys) / sigma_sys)))
    return round(term1 + term2, 4)


def fit_legend_empirical_null(nc_estimates: List[dict], target_estimates: List[dict]) -> dict:
    # Require several independently estimable controls. Never impute a null study.
    nc_estimates = [
        x
        for x in nc_estimates
        if np.isfinite(x["log_rr"]) and np.isfinite(x["se_log_rr"]) and x["se_log_rr"] > 0
    ]

    def unavailable(reason):
        return {
            "available": False,
            "reason": reason,
            "null_distribution": {
                "n_negative_controls": len(nc_estimates),
                "mu_sys": None,
                "sigma_sys": None,
                "ease": None,
            },
            "negative_controls": nc_estimates,
            "calibrated_targets": [],
        }

    if len(nc_estimates) < 3:
        return unavailable("不足三项可估计负对照，未执行经验校准")
    if not target_estimates:
        return unavailable("未提供可估计目标")
    betas = np.array([x["log_rr"] for x in nc_estimates], dtype=float)
    ses = np.array([x["se_log_rr"] for x in nc_estimates], dtype=float)

    def nll(params):
        mu, log_sig = params
        sig2 = np.exp(2.0 * log_sig)
        v = sig2 + ses**2
        return 0.5 * np.sum(np.log(2.0 * np.pi * v) + ((betas - mu) ** 2) / v)

    res = minimize(
        nll, x0=[float(np.mean(betas)), math.log(0.05)], method="L-BFGS-B", bounds=[(None, None), (-12, 3)]
    )
    if not res.success or not np.all(np.isfinite(res.x)):
        return unavailable("经验零分布拟合失败")
    mu_sys = float(res.x[0])
    sigma_sys = float(np.exp(res.x[1]))
    ease = compute_ease(mu_sys, sigma_sys)

    calibrated = []
    for item in target_estimates:
        b = float(item["log_rr"])
        se = float(item["se_log_rr"])
        z_raw = b / max(se, 1e-9)
        p_raw = float(2.0 * norm.sf(abs(z_raw)))

        se_cal = math.sqrt(se**2 + sigma_sys**2)
        b_cal = b - mu_sys
        z_cal = b_cal / max(se_cal, 1e-9)
        p_cal = float(2.0 * norm.sf(abs(z_cal)))
        rr_cal = math.exp(b_cal)
        ci_l = math.exp(b_cal - 1.96 * se_cal)
        ci_u = math.exp(b_cal + 1.96 * se_cal)
        near_bound = ci_l if rr_cal >= 1.0 else ci_u
        ev = compute_e_value(rr_cal, near_bound)

        row = dict(item)
        row.update(
            {
                "rr_raw": round(math.exp(b), 3),
                "ci_raw": [round(math.exp(b - 1.96 * se), 3), round(math.exp(b + 1.96 * se), 3)],
                "p_raw": p_raw,
                "rr_calibrated": round(rr_cal, 3),
                "ci_calibrated": [round(ci_l, 3), round(ci_u, 3)],
                "p_calibrated": p_cal,
                "e_value_point": ev["e_value_point"],
                "e_value_ci": ev["e_value_ci"],
            }
        )
        calibrated.append(row)

    return {
        "available": True,
        "null_distribution": {
            "n_negative_controls": len(nc_estimates),
            "mu_sys": mu_sys,
            "exp_mu_sys_bias_ratio": round(math.exp(mu_sys), 3),
            "sigma_sys": sigma_sys,
            "ease": ease,
            "ease_interpretation": (
                "极低系统误差 (<0.15)"
                if ease < 0.15
                else ("中度系统误差 (0.15-0.25)" if ease < 0.25 else "显著系统偏倚 (>0.25)")
            ),
        },
        "negative_controls": nc_estimates,
        "calibrated_targets": calibrated,
    }


def compute_power_and_mdrr(
    expected_events_exposed: float,
    expected_events_control: float,
    alpha: float = 0.05,
    target_power: float = 0.80,
) -> dict:
    """计算给定两组（或风险窗/对照窗）预期事件数下的最小可检出相对风险 (MDRR) 与完整功效曲线"""
    e1 = max(float(expected_events_exposed), 1.0)
    e0 = max(float(expected_events_control), 1.0)
    se_null = math.sqrt(1.0 / e1 + 1.0 / e0)
    z_alpha = float(norm.ppf(1.0 - alpha / 2.0))
    z_beta = float(norm.ppf(target_power))

    log_mdrr = (z_alpha + z_beta) * se_null
    mdrr_harm = math.exp(log_mdrr)
    mdrr_protective = math.exp(-log_mdrr)

    grid_rr = [0.35, 0.50, 0.65, 0.75, 0.85, 1.00, 1.25, 1.50, 2.00, 3.00, 4.00]
    power_curve = []
    for r in grid_rr:
        z_ncp = abs(math.log(r)) / se_null
        pwr = float(1.0 - norm.cdf(z_alpha - z_ncp) + norm.cdf(-z_alpha - z_ncp))
        power_curve.append({"true_rr": r, "power": round(min(1.0, pwr), 4)})

    return {
        "se_log_rr_under_null": round(se_null, 4),
        "alpha": alpha,
        "target_power": target_power,
        "mdrr_harm_upper": round(mdrr_harm, 3),
        "mdrr_protective_lower": round(mdrr_protective, 3),
        "power_curve": power_curve,
    }
