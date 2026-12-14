"""Two separate estimands. Daily ordering is L(t), initiation A(t), then Y(t)."""

import io
import warnings
import pandas as pd
import numpy as np
from scipy.optimize import minimize
from scipy.special import expit
from scipy.stats import norm
import statsmodels.api as sm

FIELDS = "pid date birth_date vaccinated event".split()
TRIAL = "sequential"
SERIES = "sccs"
HORIZON = 14
STEP = 7
AGE_BAND = 90
Z = norm.ppf(0.975)


def need(ok, message):
    if not ok:
        raise ValueError(message)


def panel(data, design):
    need(design in (TRIAL, SERIES), "请指定纵向设计")
    columns = FIELDS + (["risk"] if design == TRIAL else [])
    need(0 < len(data) <= 96 * 1024**2 and b"\0" not in data, "纵向文件为空或过大")
    try:
        df = pd.read_csv(
            io.BytesIO(data),
            dtype=str,
            keep_default_na=False,
            encoding="utf-8-sig",
            index_col=None,
            nrows=1000001,
            on_bad_lines="error",
        )
    except (ValueError, UnicodeError, pd.errors.ParserError) as exc:
        raise ValueError("请检查每日 CSV 格式") from exc
    need(
        isinstance(df.index, pd.RangeIndex) and set(columns) == set(df) and 0 < len(df) <= 1000000,
        "字段或行数不符，限一百万行最小化日表",
    )
    need(df.pid.str.fullmatch("[A-Za-z0-9_-]{1,48}").all(), "请使用无身份含义的项目内编码")
    for k in ("event", "vaccinated"):
        need(df[k].isin(["0", "1"]).all(), "接种与事件只能填 0 或 1")
        df[k] = df[k].astype(int)
    for k in ("date", "birth_date"):
        need(df[k].str.fullmatch(r"\d{4}-\d\d-\d\d").all(), "日期须为年-月-日")
        df[k] = pd.to_datetime(df[k], format="%Y-%m-%d", errors="coerce")
        need(df[k].between("1800-01-01", "2100-12-31").all(), "日期无效")
    df = df.sort_values(["pid", "date"]).reset_index(drop=True)
    g = df.groupby("pid", sort=False)
    need(
        g.birth_date.nunique().eq(1).all() and g.vaccinated.sum().le(1).all(),
        "出生日期冲突或存在多剂，本方案仅限单次接种",
    )
    need(g.date.diff().dropna().eq(pd.Timedelta(days=1)).all(), "同人日期重复或中断")
    df["age"] = (df.date - df.birth_date).dt.days
    need(df.age.between(0, 44196).all(), "年龄超出范围")
    need(df.pid.nunique() >= 30, "至少需要 30 个独立个体")
    if design == TRIAL:
        df["risk"] = pd.to_numeric(df.risk, errors="coerce")
        need(np.isfinite(df.risk).all(), "风险指标必须是完整的暴露前数值")
        need(
            g.date.min().nunique() == g.date.max().nunique() == 1 and g.size().min() >= HORIZON + STEP,
            "需要共同日历起止且全程可追踪，禁止通过删除失访者补齐",
        )
        need(g.event.sum().le(1).all(), "队列仅计首次事件")
    else:
        need(g.vaccinated.sum().eq(1).all(), "自身对照方案要求每人一次接种")
    return df


def sccs(df):
    # Conditional on the total number of events for each individual, with one day per row.
    df = df[df.groupby("pid").event.transform("sum") > 0].copy()
    n = df.pid.nunique()
    need(n >= 30, "有效病例不足")
    t0 = df.date.where(df.vaccinated.eq(1)).groupby(df.pid).transform("max")
    d = (df.date - t0).dt.days.to_numpy()
    windows = np.select(
        [(d >= 1) & (d <= 7), (d >= -14) & (d <= -1), d == 0, (d >= 8) & (d <= 21)], [1, 2, 3, 4], default=0
    )
    need(np.bincount(windows, minlength=5).min() > 0, "观察期未覆盖预设时窗")
    y = df.event.to_numpy(float)
    group = pd.factorize(df.pid)[0]
    counts = np.bincount(group, weights=y)
    for w in range(5):
        need(len(np.unique(group[(windows == w) & (y == 1)])) >= 5, "某时窗事件人数不足，暂缓估计")
    age = df.age.to_numpy() // AGE_BAND
    month = df.date.dt.month.to_numpy()
    need(len(np.unique(age)) >= 2 and len(np.unique(month)) >= 2, "年龄或季节无变化")
    need(len(np.unique(age)) <= 50, "年龄分层过多，请限定人群")
    need(len(y) * (len(np.unique(age)) + len(np.unique(month)) + 2) <= 12000000, "设计矩阵超限")
    parts = [pd.get_dummies(arr, drop_first=True, dtype=float).values for arr in (windows, age, month)]
    need(
        sum(a.shape[1] for a in parts) <= 64 and len(y) * sum(a.shape[1] for a in parts) <= 12000000,
        "年龄跨度过大或设计矩阵超限，请预先限定目标人群",
    )
    x = np.column_stack(parts)

    def fit(b, info=False):
        z = x @ b
        maximum = np.full(n, -np.inf)
        np.maximum.at(maximum, group, z)
        u = np.exp(z - maximum[group])
        den = np.bincount(group, weights=u)
        mu = counts[group] * u / den[group]
        if info:
            sx = np.array([np.bincount(group, weights=mu * col) for col in x.T]).T
            return (x.T * mu) @ x - (sx.T / counts) @ sx
        return counts @ (np.log(den) + maximum) - y @ z, x.T @ (mu - y)

    opt = minimize(fit, np.zeros(x.shape[1]), method="BFGS", jac=True, options={"gtol": 1e-7, "maxiter": 180})
    b = opt.x
    info = fit(b, True)
    need(
        np.max(np.abs(opt.jac)) < 1e-4
        and np.isfinite(b).all()
        and np.max(np.abs(b)) < 12
        and np.linalg.eigvalsh(info).min() > 1e-5,
        "条件泊松模型不可识别或未收敛",
    )
    se = np.sqrt(np.linalg.inv(info)[0, 0])
    return dict(
        design=SERIES,
        metric="RI",
        effect=float(np.exp(b[0])),
        ci=np.exp(b[0] + np.array([-1, 1]) * Z * se).tolist(),
        se_log=float(se),
        people=n,
        events=int(y.sum()),
        person_days=len(y),
        age_bands=len(np.unique(age)),
        months=len(np.unique(month)),
        parameters=len(b),
        risk_days=int((windows == 1).sum()),
        risk_events=int(y[windows == 1].sum()),
        baseline_days=int((windows == 0).sum()),
        baseline_events=int(y[windows == 0].sum()),
        max_score=float(np.max(abs(opt.jac))),
        warnings=["事件不得改变后续接种或观察期。假设重复事件条件独立。"],
    )


def sequential(df):
    # Daily initiation hazard among all still eligible, including non-start days.
    n = df.pid.nunique()
    m = len(df) // n

    def matrix(name):
        return df[name].to_numpy(float).reshape(n, m)

    a, y, l, age = map(matrix, ("vaccinated", "event", "risk", "age"))
    day = np.broadcast_to(np.arange(m), a.shape)
    eligible = (np.cumsum(a, 1) == a) & (np.cumsum(y, 1) == y)
    need(a[eligible].sum() >= 30 and (1 - a[eligible]).sum() >= 30, "接种决策样本不足")
    x = np.stack([np.ones_like(a), age / 365.25, l, day / 7], axis=-1)[eligible]
    x[:, 1:] -= x[:, 1:].mean(axis=0)
    need(np.linalg.matrix_rank(x) == 4, "暴露模型设计矩阵秩不足")
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        try:
            fit = sm.GLM(a[eligible], x, family=sm.families.Binomial()).fit(maxiter=100, tol=1e-10)
        except (RuntimeWarning, ValueError, np.linalg.LinAlgError) as exc:
            raise ValueError("接种概率估计不稳定") from exc
    p = np.zeros_like(a)
    p[eligible] = expit(x @ fit.params)
    need(fit.converged and np.all((p[eligible] > 1e-5) & (p[eligible] < 0.995)), "接种概率缺乏重叠或未收敛")
    # At each time zero both arms use the same eligibility rule and start follow-up immediately.
    shape = (2, HORIZON, n)
    risk = np.zeros(shape)
    events = np.zeros(shape)
    entries = [0, 0]
    cross = 0
    starts = list(range(0, m - HORIZON + 1, STEP))
    for t in starts:
        for arm in (0, 1):
            live = eligible[:, t] & (a[:, t] == arm)
            need(live.sum() >= 5, "某个时间零点缺少可比组")
            entries[arm] += int(live.sum())
            wt = np.zeros(n)
            wt[live] = 1 / (p[live, t] if arm else 1 - p[live, t])
            for j in range(HORIZON):
                k = t + j
                if j and not arm:
                    cross += int((live & (a[:, k] == 1)).sum())
                    live &= a[:, k] == 0
                    wt[live] /= 1 - p[live, k]
                risk[arm, j, live] += wt[live]
                events[arm, j, live] += wt[live] * y[live, k]
                live &= y[:, k] == 0
    denom = risk.sum(axis=2)
    need(
        (denom > 0).all() and ((events.sum(axis=1) > 0).sum(axis=1) >= 5).all(),
        "随访末端风险集或事件人数不足",
    )
    hazard = events.sum(axis=2) / denom
    need((hazard < 1).all(), "风险集退化")
    survival = (1 - hazard).prod(axis=1)
    cum = 1 - survival
    # IID clusters are people, not person-trials. Fixed estimated weights for the sandwich.
    influence = survival[:, None] * (
        (events - hazard[:, :, None] * risk) / ((1 - hazard) * denom)[:, :, None]
    ).sum(axis=1)
    se = np.linalg.norm(influence[1] / cum[1] - influence[0] / cum[0])
    rr = cum[1] / cum[0]
    ess = denom**2 / (risk**2).sum(axis=2)
    need(ess.min() >= 10 and 0 < se < 5, "独立有效人数不足或标准误不稳定")
    return dict(
        design=TRIAL,
        metric="RR",
        effect=float(rr),
        ci=(rr * np.exp(np.array([-1, 1]) * Z * se)).tolist(),
        se_log=float(se),
        people=n,
        starts=len(starts),
        vaccinated_entries=entries[1],
        control_entries=entries[0],
        crossovers=cross,
        treated_risk=float(cum[1]),
        control_risk=float(cum[0]),
        difference=float(cum[1] - cum[0]),
        minimum_ess=float(ess.min()),
        probability_range=[float(p[eligible].min()), float(p[eligible].max())],
        warnings=[
            "同一人可进入多个试验，按人聚类。区间按估计权重固定计算，未传播倾向模型的不确定性。",
            "限无失访、单次接种、可交换且正值性成立的日表。需复核时间变化混杂是否已由所选指标充分控制。",
        ],
    )


def estimate(data, design):
    df = panel(data, design)
    return sequential(df) if design == TRIAL else sccs(df)
