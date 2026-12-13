"""Independent small-sample checks using explicit risk sets and weight perturbations."""

import unittest
import numpy as np
from scipy.optimize import brentq
from scipy.stats import norm
from vpass.stats.tte_suite import _weighted_breslow_cox_ph


class ScoreTests(unittest.TestCase):
    def setUp(self):
        self.t = np.array([1, 2, 2, 3, 4, 4, 5, 5, 5, 6, 7, 8, 8, 8], float)
        self.y = np.array([1, 0, 1, 0, 1, 1, 1, 0, 0, 1, 1, 0, 1, 0])
        self.z = np.array([0, 0, 1, 1, 1, 0, 1, 0, 1, 0, 1, 1, 0, 0])
        self.w = np.linspace(0.6, 1.4, len(self.t))

    def independent(self, w):
        def score(beta):
            s = 0.0
            for i in np.flatnonzero(self.y):
                at_risk = self.t >= self.t[i]
                weights = w[at_risk] * np.exp(beta * self.z[at_risk])
                s += w[i] * (self.z[i] - np.average(self.z[at_risk], weights=weights))
            return s

        return brentq(score, -15, 15, xtol=1.0e-13)

    def test_weighted_cox_and_individual_se(self):
        h = 1.0e-4
        b = self.independent(self.w)
        influence = [
            (self.independent(self.w * np.exp(h * i)) - self.independent(self.w * np.exp(-h * i))) / (2 * h)
            for i in np.eye(len(self.t))
        ]
        se = float(np.linalg.norm(influence))
        x = _weighted_breslow_cox_ph(self.t, self.y, self.z, self.w)
        self.assertAlmostEqual(x["log_rr"], b, places=10)
        self.assertAlmostEqual(x["se_log_rr"], se, places=7)
        np.testing.assert_allclose(x["ci"], np.exp([b - 1.96 * se, b + 1.96 * se]), rtol=1e-7)
        self.assertAlmostEqual(x["p_value"], 2 * norm.sf(abs(b / se)), places=7)

    def test_scale_and_order(self):
        a = _weighted_breslow_cox_ph(self.t, self.y, self.z, self.w)
        b = _weighted_breslow_cox_ph(self.t[::-1], self.y[::-1], self.z[::-1], self.w[::-1] * 5)
        self.assertAlmostEqual(a["se_log_rr"], b["se_log_rr"], places=11)

    def test_no_contrast(self):
        with self.assertRaises(ValueError):
            _weighted_breslow_cox_ph(self.t, self.y, np.ones_like(self.z), self.w)
