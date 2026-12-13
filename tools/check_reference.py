"""Refit the synthetic cohort from the design matrix using a second algorithm.
Reuses eligibility and feature extraction. Never reads an external project.
"""

import json, math, sys, tempfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.special import expit
from scipy.stats import binomtest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vpass.stats import reproducible_engine as engine, protocol
from vpass.workflow.service import StudyService, SYNTHETIC, environment


def refit(x, t, y, z):
    # IRLS with the intercept excluded from the penalty.
    x = np.column_stack((np.ones(len(x)), x))
    penalty = np.diag([0] + [1.5] * (x.shape[1] - 1))
    theta = np.zeros(x.shape[1])
    for _ in range(60):
        p = expit(x @ theta)
        h = x.T @ ((p * (1 - p))[:, None] * x) + penalty
        delta = np.linalg.solve(h, x.T @ (z - p) - penalty @ theta)
        theta += delta
        if max(abs(delta)) < 1e-12:
            break
    else:
        raise ArithmeticError("IRLS")
    p = expit(x @ theta)
    e = np.clip(p, 0.025, 0.975)
    frac = z.mean()
    w = z * frac / e + (1 - z) * (1 - frac) / (1 - e)
    w = np.clip(w, *np.percentile(w, [1, 99]))

    # Direct event-day loops and Newton iteration, without cumulative arrays.
    # For the sandwich variance, differentiate the weighted event-day score
    # with respect to each individual's log weight in the explicit risk set.
    def evaluate(b):
        scores = np.zeros(len(t))
        information = 0.0
        for day in np.unique(t[y == 1]):
            died = (t == day) & (y == 1)
            at_risk = t >= day
            d = w[died].sum()
            r = w[at_risk] * np.exp(b * z[at_risk])
            exposure = z[at_risk]
            mu = np.average(exposure, weights=r)
            scores[died] += w[died] * (z[died] - mu)
            scores[at_risk] -= (d / r.sum()) * r * (exposure - mu)
            information += d * mu * (1 - mu)
        return scores, information

    b = 0.0
    for _ in range(25):
        scores, information = evaluate(b)
        if abs(scores.sum()) < 1e-10:
            break
        b += scores.sum() / information
    else:
        raise ArithmeticError("Cox")
    se = np.linalg.norm(scores) / information
    return p, w, float(b), float(se)


def main():
    with tempfile.TemporaryDirectory(dir=ROOT) as td:
        s = StudyService(td)
        j = s.propose("analyst", SYNTHETIC[0], "VAX_FLU", "OUT_MACE")
        with patch.object(engine, "_fit_l2_logistic_ps", wraps=engine._fit_l2_logistic_ps) as f, patch.object(
            protocol, "cohort_diagnostics", wraps=protocol.cohort_diagnostics
        ) as g:
            j = s.decide("reviewer", j["id"], j["stage"], True, j["protocol_sha256"])
        x = f.call_args.args[0]
        t, y, z, weights, ps, fit, cox = g.call_args.args[:7]
        assert x.shape == (7996, 6) and fit["l2"] == 1.5
        p, w, b, se = refit(x, t, y, z)
        errs = dict(
            max_ps=float(max(abs(p - ps))),
            max_weight=float(max(abs(w - weights))),
            beta=abs(b - cox["log_rr"]),
            se=abs(se - cox["se_log_rr"]),
        )
        assert max(errs.values()) < 1e-7, errs
        result = dict(
            synthetic=True,
            environment=environment(),
            rows=len(x),
            adjusted=x.shape[1],
            refit=dict(beta=b, se=se, hr=math.exp(b), ci=np.exp([b - 1.96 * se, b + 1.96 * se]).tolist()),
            absolute_errors=errs,
        )
    rec = json.loads((ROOT / "validation/demo.json").read_text("utf8"))
    assert rec["environment"] == result["environment"]
    flu, rota, hpv = [r["summary"] for r in rec["verified"][:3]]
    np.testing.assert_allclose(
        [flu["primary_effect"], *flu["primary_ci"]], [math.exp(b), *result["refit"]["ci"]], rtol=1e-7
    )
    out = []
    for a, cx, cy in [(rota, 18, 13), (hpv, 15, 7)]:
        n = cx + cy
        mass = [math.comb(n, i) * 6 ** (n - i) for i in range(n + 1)]
        tail = min(1.0, 2 * min(sum(mass[: cx + 1]), sum(mass[cx:])) / 7**n)
        ref = binomtest(cx, n).proportion_ci(0.95, method="exact")
        ci = [6 * q / (1 - q) for q in ref]
        np.testing.assert_allclose(
            [a["primary_effect"], *a["primary_ci"], a["primary_p"]],
            [6 * cx / cy, *ci, tail],
            rtol=1e-9,
            atol=0,
        )
        out.append(dict(x=cx, y=cy, ri=6 * cx / cy, ci=ci, two_sided_p=tail))
    result["fixed_windows"] = out
    (ROOT / "validation/reference.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    print("Independent refits OK", errs)


if __name__ == "__main__":
    main()
