"""Audit-facing epidemiology diagnostics. No data leaves the local process."""

import math
import numpy as np
from scipy.stats import beta, binom, norm


def exact_window(x, y, a, b):
    """Invert equal-tailed conditional binomial bounds for the incidence ratio."""
    if min(x, y, a, b) <= 0:
        raise ValueError("时间窗中缺少有效计数或观察日")
    n = x + y
    p0 = a / (a + b)
    lo = beta.ppf(0.025, x, y + 1)
    hi = beta.ppf(0.975, x + 1, y)

    def rate(p):
        return float((b / a) * p / (1 - p))

    return dict(
        x=x,
        y=y,
        n=n,
        risk_length=a,
        control_length=b,
        null=p0,
        ratio=x * b / (a * y),
        ci=[rate(lo), rate(hi)],
        p=float(min(1, 2 * min(binom.cdf(x, n, p0), binom.sf(x - 1, n, p0)))),
    )


def ph_diagnostic(t, y, z, w, beta_hat):
    """Robust one-df score for exposure x log(time), conditional on fixed weights.
    Project log(time) off the main coefficient using Breslow information.
    """
    t, y, z, w = (np.asarray(a, float) for a in (t, y, z, w))
    times, ix = np.unique(t, return_inverse=True)

    def agg(x):
        return np.bincount(ix, weights=x)

    def risk(x):
        return np.cumsum(agg(x)[::-1])[::-1]

    d = agg(w * y)
    if np.count_nonzero(d) < 3:
        return {"p": None, "reason": "有效事件日少于 3 个，无法评估随时间变化的效应"}
    exp = np.exp(beta_hat * z)
    denom = risk(w * exp)
    m = risk(w * exp * z) / denom
    info = d * m * (1 - m)
    if info.sum() <= 1e-10:
        return {"p": None, "reason": "风险集重叠不足"}
    g = np.log(times)
    h = g - np.average(g, weights=info)
    dl = h * d / denom
    u = w * (y * h[ix] * (z - m[ix]) - exp * (z * np.cumsum(dl)[ix] - np.cumsum(m * dl)[ix]))
    variance = float(u @ u)
    if variance <= 1e-10:
        return {"p": None, "reason": "时间交互项不可估计"}
    statistic = float(u.sum() / math.sqrt(variance))
    return {"z": statistic, "p": float(2 * norm.sf(abs(statistic)))}


def cohort_diagnostics(t, y, z, w, ps, fit, cox, cutoff, k):
    """Censoring, denominators, and support, independent of narrative generation."""
    arms = []
    for a in (1, 0):
        ix = z == a
        tt, yy, ww = t[ix], y[ix], w[ix]
        n = int(ix.sum())
        events = int(yy.sum())
        days = int(tt.sum())
        if days <= 0:
            raise ValueError("缺少有效人时")
        early = int(np.sum((tt < cutoff) & (yy == 0)))
        complete = n - events - early
        if complete < 0:
            raise ValueError("事件与删失分解不一致")
        ess = float(ww.sum() ** 2 / (ww @ ww))
        arms.append(
            dict(
                n=n,
                events=events,
                early=early,
                complete=complete,
                days=days,
                years=days / 365.25,
                rate=events * 3652500 / days,
                ess=ess,
                ess_ratio=ess / n,
                weighted_events=float(ww @ yy),
                weighted_years=float((ww @ tt) / 365.25),
                weight_sum=float(ww.sum()),
                ps=np.quantile(ps[ix], [0.05, 0.5, 0.95]).tolist(),
            )
        )
    overlap = [max(ps[z == a].min() for a in (0, 1)), min(ps[z == a].max() for a in (0, 1))]
    common = float(np.mean((ps >= overlap[0]) & (ps <= overlap[1])))
    ph = ph_diagnostic(t, y, z, w, cox["log_rr"])
    return dict(
        arms=arms,
        overlap=common,
        ph=ph,
        fit=fit,
        beta=cox["log_rr"],
        se=cox["se_log_rr"],
        weights=np.quantile(w, [0, 0.25, 0.5, 0.75, 1]).tolist(),
        crude=arms[0]["rate"] / arms[1]["rate"],
        rate_difference=arms[0]["rate"] - arms[1]["rate"],
    )


def protected_flow(rows, k):
    """Do not disclose either end of a small transition. Pool adjacent drops."""
    if not rows or rows[-1]["count"] < k:
        return []
    first = rows[0]["count"]
    last = rows[-1]["count"]
    if 0 < first - last < k:
        return [dict(step=rows[-1]["step"], count=last, excluded=None)]
    result = [dict(step=1, count=first, excluded=None)]
    for idx, row in enumerate(rows[1:], 1):
        n = row["count"]
        diff = result[-1]["count"] - n
        if diff < 0:
            raise ValueError("纳排流程不单调")
        if 0 < diff < k or 0 < n - last < k:
            continue
        if idx < len(rows) - 1 and 0 < n - rows[idx + 1]["count"] < k:
            continue
        result.append(dict(step=row["step"], count=n, excluded=diff))
    return result
