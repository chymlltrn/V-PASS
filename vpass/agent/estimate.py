"""Allow-listed, local statistical estimators. No OCR text is executed."""

import math, warnings
import numpy as np
from scipy import stats
import statsmodels.api as sm
from statsmodels.duration.hazard_regression import PHReg
from vpass.stats.protocol import exact_window, ph_diagnostic
from vpass.stats.tte_suite import _weighted_breslow_cox_ph
from .plan import source_hash, load, selection, env, rule_for


def need(ok, why):
    if not ok:
        raise ValueError(why)


def interval(b, se, ratio=True, df=None):
    need(np.isfinite(b) and np.isfinite(se) and se > 1e-12, "效应不可估计或标准误退化")
    law = stats.norm if df is None else stats.t(df)
    c = law.ppf(0.975)
    need(not ratio or abs(b) + c * se < 40, "效应或方差不稳定，请核对分离和稀疏数据")
    fn = math.exp if ratio else float
    return dict(
        estimate=fn(b),
        ci=[fn(b - c * se), fn(b + c * se)],
        p=float(2 * law.sf(abs(b / se))),
        beta=float(b),
        se=float(se),
        df=float(df) if df else None,
    )


def describe(v):
    return f"均值 {v.mean():.5g}，标准差 {v.std(ddof=1):.5g}，中位数 {np.median(v):.5g}"


def matrix(a, cols):
    space = [a.x.to_numpy()]
    for col in cols:
        v = a[col].to_numpy()
        need(np.std(v) > 1e-10, "调整项为常量")
        if len(np.unique(v)) == 2:
            # A person with many visits still counts once within a cell.
            support = a.groupby(["x", col]).id.nunique()
            need(len(support) == 4 and support.min() >= 5, "二值调整项存在稀疏组合或无共同支撑")
        else:
            left, right = v[a.x == 0], v[a.x == 1]
            need(
                left.size and right.size and min(left.max(), right.max()) >= max(left.min(), right.min()),
                "调整项在两组中取值范围完全不重叠，停止外推",
            )
        space.append((v - v.mean()) / v.std())
    X = np.column_stack([np.ones(len(a)), *space])
    need(np.linalg.matrix_rank(X) == X.shape[1] and np.linalg.cond(X) < 1e6, "调整矩阵奇异或共线性过强")
    need(len(a) >= 10 * X.shape[1], "估计参数相对于样本过多")
    return X


def crude_variance(design, a, groups):
    """Independent scalar check for log-ratios from a two-group HC0 GLM."""
    if design == "case_control":
        return sum(1 / events + 1 / (total - events) for events, total in groups)
    if design == "rate":
        # Fixed offset: influence for log(rate_g) is (y_i - rate_g * t_i) / events_g.
        variance = 0.0
        for k, (events, person_time) in zip((1, 0), groups):
            subset = a[a.x == k]
            residual = subset.y.to_numpy() - events / person_time * subset.offset.to_numpy()
            variance += np.square(residual / events).sum()
        return variance
    return sum(1 / events - 1 / total for events, total in groups)


def compute(payload, p):
    need(
        source_hash(payload) == p["source_sha"] and env() == p["environment"],
        "数据、软件或模板已变化，请重建协议",
    )
    s = p["spec"]
    d = s["design"]
    rule = p["rule"]
    a, flow = selection(load(payload, p["format"]), s)
    need(rule == rule_for(s), "协议的研究设计、模型或效应尺度不一致")
    need(flow == p["flow"], "纳排结果不一致")
    cols = [c for c in a if c.startswith("z")]
    y = a.y.to_numpy()
    steps = []
    checks = []
    warnings_out = []
    groups = []
    extra = []
    ratio = d not in ("continuous", "panel", "paired")
    if flow["removed"]:
        warnings_out.append("采用完整病例，缺失机制可能导致选择偏倚，需独立比较缺失模式。")
    if p["notice"]:
        warnings_out.append("检测到疑似抽样设计字段。若涉及抽样权重、分层或聚类，不得按独立样本解释。")
    if s.get("source", "local") != "local":
        warnings_out.append("来源标签由分析员指定，需核验数据版本、提取清单、抽样设计、原始编码和分析单位。")
    if d.startswith("paired"):
        pairs = a.pivot(index="id", columns="wave", values="y")
        b = pairs[0].to_numpy()
        f = pairs[1].to_numpy()
        n = len(b)
        if d == "paired":
            diff = f - b
            se = diff.std(ddof=1) / math.sqrt(n)
            out = interval(diff.mean(), se, False, n - 1)
            groups = [["前", n, describe(b)], ["后", n, describe(f)]]
            steps += [f"个体内差值为后减前。{describe(diff)}。", f"SE = SD(差值) / √{n}，自由度 {n-1}。"]
            ref = stats.ttest_rel(f, b)
            need(np.isclose(ref.pvalue, out["p"], rtol=1e-7, atol=1e-13), "配对检验复核不一致")
            checks.append("使用逐对差值和配对 t 检验复核。")
        else:
            up = int(((b == 0) & (f == 1)).sum())
            down = int(((b == 1) & (f == 0)).sum())
            need(min(up, down) >= 5 and not 0 < n - up - down < 5, "不一致对或其补集低于披露门槛")
            r = exact_window(up, down, 1, 1)
            out = dict(estimate=r["ratio"], ci=r["ci"], p=r["p"], beta=math.log(r["ratio"]), se=None, df=None)
            groups = [["0 → 1", up, "转阳"], ["1 → 0", down, "转阴"]]
            steps += [
                f"共 {n} 对，配对 OR = {up} / {down}。零假设下转阳数服从 Binomial({up+down}, 0.5)。",
                "用等尾二项区间转换为优势比。双侧取较小尾概率的两倍，上限为 1。",
            ]
            checks.append("仅使用不一致对，个体未当作两个独立样本。")
    else:
        z = a.x.to_numpy()
        X = matrix(a, cols)
        need(set(z) == {0.0, 1.0}, "须有两个可比较组")
        event_groups = []
        for k in (1, 0):
            sub = a[a.x == k]
            n = len(sub)
            v = sub.y.to_numpy()
            need(n >= 10, "组内样本不足")
            if d in ("cohort", "cross", "case_control", "survival"):
                hits = int(v.sum())
                need(min(hits, n - hits) >= 5, "四格表或事件补集存在小单元")
                event_groups.append((hits, n))
                text = f"事件 {hits}，无事件 {n-hits}"
                if d in ("cohort", "cross"):
                    text += f"，比例 {hits/n:.2%}"
                if d == "survival":
                    text += f"，总随访 {sub.time.sum():.6g}"
            elif d == "rate":
                need((v > 0).sum() >= 5, "组内事件贡献者过少")
                event_groups.append((v.sum(), sub.offset.sum()))
                text = f"事件 {v.sum():.0f}，人时 {sub.offset.sum():.6g}，每千单位人时 {1000*v.sum()/sub.offset.sum():.5g}"
            elif d == "panel":
                n = sub.id.nunique()
                text = f"共 {len(sub)} 次记录，{describe(v)}"
            else:
                text = describe(v)
            groups.append(["暴露 1" if k else "参照 0", n, text])
        if d in ("cohort", "cross", "case_control", "survival"):
            need(min(y.sum(), len(y) - y.sum()) >= 10 * (X.shape[1] - 1), "有效事件或非事件相对于参数过少")
        if d == "continuous" and not cols:
            b = y[z == 1]
            c = y[z == 0]
            v = b.var(ddof=1) / len(b)
            w = c.var(ddof=1) / len(c)
            need(v + w > 0, "两组均无变异")
            df = (v + w) ** 2 / (v * v / (len(b) - 1) + w * w / (len(c) - 1))
            out = interval(b.mean() - c.mean(), math.sqrt(v + w), False, df)
            ref = stats.ttest_ind(b, c, equal_var=False)
            need(np.isclose(ref.pvalue, out["p"], rtol=1e-7, atol=1e-13), "Welch 检验复核不一致")
            checks.append("按异方差公式和 SciPy 双重计算。")
            steps += [
                f"MD = {b.mean():.6g} − {c.mean():.6g}。SE = √({v:.6g} + {w:.6g})。",
                f"Welch–Satterthwaite 自由度为 {df:.5g}。",
            ]
        elif d == "survival":
            t = a.time.to_numpy()
            raw = _weighted_breslow_cox_ph(t, y, z, np.ones(len(t)))
            ph = ph_diagnostic(t, y, z, np.ones(len(t)), raw["log_rr"])
            if cols:
                fit = PHReg(t, X[:, 1:], status=y, ties="breslow").fit(disp=False)
                b = float(fit.params[0])
                se = float(fit.bse[0])
                need(max(abs(fit.model.score(fit.params))) < 1e-4, "Cox 得分未收敛")
                warnings_out.append(
                    "调整模型使用模型信息矩阵标准误。下述时间趋势仅检验未调整暴露，调整后假设尚待逐变量复核。"
                )
            else:
                b = raw["log_rr"]
                se = raw["se_log_rr"]
                ref = PHReg(t, X[:, 1:], status=y, ties="breslow").fit(disp=False)
                need(abs(ref.params[0] - b) < 1e-5, "两个 Cox 求解结果不一致")
                checks.append("Cox 系数与 PHReg 独立求解一致。按个体采用稳健标准误。")
            out = interval(b, se)
            steps += ["构建每个事件日的风险集，以 Breslow 处理并列事件。指数化暴露系数得到 HR。"]
            if ph["p"] is None:
                warnings_out.append(ph["reason"])
            else:
                checks.append(
                    f"未调整暴露与 log 时间交互的稳健得分检验 P = {ph['p']:.5g}。仍需图形和分时段复核。"
                )
                if ph["p"] < 0.05:
                    warnings_out.append("发现时间趋势，整体 HR 可能掩盖时变关联。")
        elif d == "panel":
            t = a.wave.to_numpy()
            tc = t - t.mean()
            G = np.column_stack((X, tc, z * tc))
            need(np.linalg.matrix_rank(G) == G.shape[1] and np.linalg.cond(G) < 1e6, "时间交互不可识别")
            fit = sm.GEE(
                y,
                G,
                groups=a.id.to_numpy(),
                family=sm.families.Gaussian(),
                cov_struct=sm.cov_struct.Exchangeable(),
            ).fit(cov_type="robust")
            need(fit.converged, "GEE 未收敛")
            out = interval(fit.params[-1], fit.bse[-1], False)
            steps += ["以时间作中心化，拟合组别、时间和组别×时间，交互系数表示两组每单位时间均值变化量之差。"]
            checks.append(
                f"按 {a.id.nunique()} 个独立个体聚类，工作相关系数 {float(fit.cov_struct.dep_params):.4g}，采用稳健方差。"
            )
        elif d == "continuous":
            fit = sm.OLS(y, X).fit(cov_type="HC3", use_t=True)
            out = interval(fit.params[1], fit.bse[1], False, fit.df_resid)
            steps.append("按协变量调整的组间均值差，采用 HC3 异方差稳健标准误。")
            checks.append(
                f"调整后 R² 为 {fit.rsquared_adj:.4g}，最大杠杆值为 {fit.get_influence().hat_matrix_diag.max():.4g}。需复核异常点和线性假设。"
            )
        else:
            logit = d == "case_control"
            offset = np.log(a.offset.to_numpy()) if d == "rate" else None
            from statsmodels.tools.sm_exceptions import PerfectSeparationWarning, PerfectSeparationError

            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("error", PerfectSeparationWarning)
                    fit = sm.GLM(
                        y, X, family=sm.families.Binomial() if logit else sm.families.Poisson(), offset=offset
                    ).fit(cov_type="HC0", maxiter=150)
            except (PerfectSeparationWarning, PerfectSeparationError, np.linalg.LinAlgError) as ex:
                raise ValueError("可能存在完全分离或奇异方差，暂停估计") from ex
            need(
                fit.converged and np.all(np.isfinite(fit.bse)) and np.max(abs(fit.params)) < 25,
                "模型未收敛或疑似完全分离",
            )
            out = interval(fit.params[1], fit.bse[1])
            (u, m), (v, n) = event_groups
            crude = (u / (m - u)) / (v / (n - v)) if logit else (u / m) / (v / n)
            steps += [
                (
                    f"未调整 OR = ({u}/{m-u}) ÷ ({v}/{n-v})"
                    if logit
                    else f"未调整比值 = ({u:g}/{m:g}) ÷ ({v:g}/{n:g})"
                )
                + f" = {crude:.6g}。"
            ]
            if not cols:
                need(np.isclose(out["estimate"], crude, rtol=1e-6), "原始分母与模型不一致")
                var = crude_variance(d, a, event_groups)
                need(np.isclose(out["se"] ** 2, var, rtol=1e-6, atol=1e-15), "分组方差与 HC0 模型不一致")
                formula = {
                    "case_control": "四格计数倒数之和",
                    "rate": "逐组计算 Σ(事件数ᵢ − 组内率 × 人时ᵢ)² / 组内事件总数²，再合计",
                }.get(d, "逐组计算 1 / 事件数 − 1 / 人数，再合计")
                steps.append(f"独立复核 log 效应的 HC0 方差为 {var:.7g}。{formula}。")
                checks.append("未调整比值及其对数方差均与分组公式一致。")
            if d in ("cohort", "cross"):
                extra.append(f"未调整比例差为 {100*(u/m-v/n):+.3f} 个百分点。")
                if fit.fittedvalues.max() > 1 + 1e-7:
                    warnings_out.append("部分拟合均值超过 1。请重审均值模型，禁止用作个体概率。")
            if d == "rate":
                dispersion = fit.pearson_chi2 / fit.df_resid
                checks.append(f"Pearson χ² / 残差自由度 = {dispersion:.4g}。已加入 log 人时偏置项。")
                if dispersion > 1.5:
                    warnings_out.append("存在过度离散提示，建议负二项模型复核。")
            steps.append("指数化暴露系数。使用 HC0 稳健标准误和双侧 Wald 检验。")
            checks.append(f"模型已收敛。设计矩阵秩为 {np.linalg.matrix_rank(X)}。")
    need(
        np.isfinite([out["p"], out["estimate"], *out["ci"]]).all()
        and 0 <= out["p"] <= 1
        and out["ci"][0] <= out["estimate"] <= out["ci"][1],
        "区间或 P 值无效",
    )
    null = 1 if ratio else 0
    if out["se"]:
        steps.append(
            f"β = {out['beta']:.7g}，SE = {out['se']:.7g}，检验统计量 = {out['beta']/out['se']:.6g}。95% CI 按"
            + (" exp(β ± 临界值 × SE) " if ratio else " β ± 临界值 × SE ")
            + "计算。"
        )
    if cols:
        checks.append(
            f"纳入 {len(cols)} 个预设调整变量，均以数值线性项建模。不得直接将多分类编号当作连续变量。"
        )
    direction = (
        "区间跨越或触及无效值，资料不足以确认方向。"
        if out["ci"][0] <= null <= out["ci"][1]
        else "区间在无效值之上。" if out["ci"][0] > null else "区间在无效值之下。"
    )
    return dict(
        **out,
        metric=rule["metric"],
        null=null,
        groups=groups,
        steps=steps,
        checks=checks,
        flags=warnings_out,
        extras=extra,
        direction=direction,
    )
