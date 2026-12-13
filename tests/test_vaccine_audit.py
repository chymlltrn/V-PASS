"""Synthetic vaccine protocol checks. No live data or model calls."""

from datetime import date, timedelta
import unittest

import numpy as np
from scipy.optimize import brentq
from scipy.stats import binomtest

from tests import test_v2_statistics as samples
from vpass.stats import reproducible_engine as engine


class VaccineAudit(unittest.TestCase):
    def setUp(self):
        fixture = samples.NumericalRegressions()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.db = fixture.con
        self.path = fixture.path

    def analyze(self, design="SCCS", **options):
        self.db.commit()
        return engine.run_reproducible_stratified_analysis(
            self.path,
            "audit",
            "synthetic",
            engine.KNOWN_VACCINE_GROUPS[0],
            engine.KNOWN_DISEASE_OUTCOMES[0],
            filters={"design": design, "followup_days": 63, **options},
        )

    def test_window_endpoints_and_exact_interval(self):
        # Controls on days 22, 49, 50 and 63. The first two enter the short window.
        days = [1, 7] * 3 + [22, 49, 50, 63] * 3 + [8, 21] * 3 + [-14, -1, 0, 64]
        self.db.execute("DELETE FROM condition_occurrence")
        self.db.executemany(
            "INSERT INTO condition_occurrence VALUES(?,?,'4','INPATIENT','I21','synthetic')",
            [(i, (date(2025, 1, 1) + timedelta(days=d)).isoformat()) for i, d in enumerate(days)],
        )
        result = self.analyze(followup_days=90)
        self.assertEqual(result["primary_effect"], 3)
        self.assertEqual(result["method_trace"]["sensitivity"]["ratio"], 4)
        ci = binomtest(6, 18).proportion_ci(method="exact")
        np.testing.assert_allclose(result["primary_ci"], [6 * p / (1 - p) for p in ci])
        secondary = {e["method_id"]: e["estimate"] for e in result["estimators"]}
        self.assertEqual(secondary["SCCS_SECONDARY_8_21D"], 1.5)
        self.assertNotIn("SCCS_BUFFER", secondary)

    def test_scri_history_only_while_observed(self):
        self.db.execute("UPDATE observation_period SET observation_period_start_date='2024-12-18'")
        self.db.execute(
            "INSERT INTO condition_occurrence VALUES(0,'2024-11-01','4','INPATIENT','I21','test')"
        )
        result = self.analyze()
        self.assertEqual(result["primary_effect"], 3)
        self.assertEqual(result["method_trace"]["partial_history"], 30)

    def test_invalid_exposure_date_stops_misclassification(self):
        self.db.execute("UPDATE drug_exposure SET exposure_start_date=NULL WHERE person_id=0")
        with self.assertRaisesRegex(ValueError, "接种日期"):
            self.analyze("COHORT_TTE")

    def test_invalid_outcome_date_stops_estimation(self):
        self.db.execute("UPDATE condition_occurrence SET condition_start_date='2025-02-31' WHERE person_id=0")
        with self.assertRaisesRegex(ValueError, "结局日期"):
            self.analyze()

    def test_short_complete_cohort_and_calendar_age(self):
        self.db.execute("UPDATE drug_exposure SET standard_code='OTHER' WHERE person_id % 2 = 1")
        self.db.execute(
            "UPDATE condition_occurrence SET condition_start_date='2025-01-08' WHERE person_id>=6"
        )
        self.db.execute("UPDATE person SET birth_date='1965-01-02'")
        options = dict(date_start="2025-01-01", date_end="2025-01-08", followup_days=7)
        res = self.analyze("COHORT_TTE", age_group="18-59", **options)
        self.assertAlmostEqual(res["primary_effect"], 1)
        for arm in res["method_trace"]["arms"]:
            self.assertEqual((arm["n"], arm["events"], arm["days"]), (15, 9, 93))
        self.assertIsNone(self.analyze("COHORT_TTE", age_group="60+", **options)["primary_effect"])

    def test_sparse_month_is_not_revealed_by_cumulative_statistics(self):
        self.db.execute("UPDATE drug_exposure SET exposure_start_date='2025-02-01' WHERE person_id=0")
        self.db.execute("UPDATE condition_occurrence SET condition_start_date='2025-02-04' WHERE person_id=0")
        result = self.analyze()
        self.assertEqual(result["primary_effect"], 3)
        self.assertEqual(result["sequential_maxsprt"], [])
        self.assertIsNone(result["first_alert_month"])
        self.assertIsNone(result["reproducibility"]["intermediate_statistics"]["maxsprt_exact_cv"])

    def test_sparse_suppression_respects_selected_threshold(self):
        res = self.analyze(k_anonymity=8)
        self.assertIsNone(res["primary_effect"])
        self.assertIsNone(res["mdrr"])
        inter = res["reproducibility"]["intermediate_statistics"]
        self.assertEqual(inter["events_exposed_masked"], "<8")
        self.assertNotIn("MDRR", res["headline"])


class RateAudit(unittest.TestCase):
    def test_rate_variance_drops_unmatched_and_respects_weight_scale(self):
        y = np.array([1, 0, 1, 1, 0, 1])
        time = np.array([1.0, 2.0, 8.0, 2.0, 1.0, 7.0])
        z = np.array([1, 1, 1, 0, 0, 0])
        w = np.array([1.0, 1.0, 0.0, 2.0, 1.0, 0.0])
        result = engine._weighted_poisson_rr(y, time, z, w)
        self.assertEqual(result["events_vax"], "<5")
        self.assertEqual(result["py_unvax"], 3)
        self.assertAlmostEqual(result["rr"], (1 / 3) / (2 / 5))
        self.assertAlmostEqual(result["se_log_rr"], np.sqrt(2 * ((2 / 3) ** 2 + (1 / 5) ** 2)))
        tiny = engine._weighted_poisson_rr(y, time, z, w * 0.001)
        np.testing.assert_allclose(tiny["ci"], result["ci"])
        y[0] = 0
        sparse = engine._weighted_poisson_rr(y, time, z, w)
        self.assertIsNone(sparse["rr"])
        self.assertIsNone(sparse["p_value"])


class StratifiedBreslowAudit(unittest.TestCase):
    def test_small_strata_and_person_sandwich(self):
        # The first two strata each have one event. The last has tied failures.
        t = np.array([1, 2, 2, 2, 4, 3, 4, 4, 4, 6, 7], float)
        y = np.array([1, 0, 0, 1, 0, 0, 1, 1, 0, 1, 0])
        z = np.array([0, 1, 1, 1, 0, 1, 0, 1, 0, 1, 0])
        s = np.array(list("AAABBBCCCCC"))
        w = np.linspace(0.6, 1.4, len(t))

        def reference(weights):
            def score(beta):
                total = 0.0
                for i in np.flatnonzero(y):
                    risk = (t >= t[i]) & (s == s[i])
                    r = weights[risk] * np.exp(beta * z[risk])
                    total += weights[i] * (z[i] - np.average(z[risk], weights=r))
                return total

            return brentq(score, -15, 15, xtol=1e-13)

        delta = 1e-4
        influence = [
            (reference(w * np.exp(d)) - reference(w * np.exp(-d))) / (2 * delta)
            for d in delta * np.eye(len(t))
        ]
        result = engine._stratified_weighted_breslow_cox_ph(t, y, z, w, s)
        self.assertAlmostEqual(result["log_rr"], reference(w), places=10)
        self.assertAlmostEqual(result["se_log_rr"], np.linalg.norm(influence), places=7)
        reverse = engine._stratified_weighted_breslow_cox_ph(t[::-1], y[::-1], z[::-1], 7 * w[::-1], s[::-1])
        np.testing.assert_allclose(result["ci"], reverse["ci"], rtol=1e-10)
        with self.assertRaises(ValueError):
            engine._stratified_weighted_breslow_cox_ph(t, y, z, w, z)
