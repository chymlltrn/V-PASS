"""Counterexamples and numerical reference calculations for the audit trail."""

import math
import unittest
import numpy as np
from scipy.stats import binomtest
from tests import test_v2_statistics as fixture
from vpass.stats.protocol import exact_window, ph_diagnostic, protected_flow
from vpass.stats.tte_suite import _weighted_breslow_cox_ph
from vpass.workflow.service import safe_result
from vpass.reporting.trace import trace_html
from vpass.kb.evidence import study_plan


class MethodChecks(unittest.TestCase):
    def fixture(self):
        trial = fixture.NumericalRegressions("test_no_synthetic_calibration")
        trial.setUp()
        self.addCleanup(trial.doCleanups)
        return trial

    def test_exact_ri_against_inverted_binomial_and_tail_sum(self):
        for x, y, a, b in [(18, 13, 7, 42), (15, 7, 7, 42), (6, 12, 7, 28), (5, 30, 7, 42), (5, 49, 14, 42)]:
            actual = exact_window(x, y, a, b)
            n = x + y
            limits = binomtest(x, n).proportion_ci(0.95, method="exact")
            np.testing.assert_allclose(actual["ci"], [v / (1 - v) * b / a for v in limits], rtol=1e-9)
            mass = [math.comb(n, i) * a**i * b ** (n - i) for i in range(n + 1)]
            ref = min(1.0, 2 * min(sum(mass[: x + 1]), sum(mass[x:])) / sum(mass))
            self.assertTrue(math.isclose(actual["p"], ref, rel_tol=1e-11))
            self.assertAlmostEqual(actual["ratio"], x * b / (y * a))

    def test_duplicate_same_day_is_one_contributor(self):
        trial = self.fixture()
        trial.con.execute(
            "INSERT INTO condition_occurrence SELECT * FROM condition_occurrence WHERE person_id=0"
        )
        trial.con.commit()
        x = trial.run_cell()
        self.assertEqual(x["method_trace"]["window"]["x"], 6)
        self.assertEqual(x["method_trace"]["cases"], 18)
        self.assertIn("条件二项精确推断", trace_html(x))
        self.assertIsNone(x["mdrr"])
        self.assertIn("事前样本量", x["clinical_translation"]["power_clinical_text"])

    def test_multiple_primary_days_hold(self):
        trial = self.fixture()
        trial.con.execute(
            "INSERT INTO condition_occurrence VALUES(0,'2025-01-05','4','INPATIENT','I21','test')"
        )
        trial.con.commit()
        with self.assertRaisesRegex(ValueError, "多个事件日"):
            trial.run_cell()

    def test_multiple_secondary_days_do_not_change_main_inference(self):
        trial = self.fixture()
        trial.con.execute(
            "INSERT INTO condition_occurrence SELECT person_id,'2025-01-11','4','INPATIENT','I21','test' FROM person WHERE person_id BETWEEN 6 AND 12"
        )
        trial.con.commit()
        r = trial.run_cell()
        self.assertEqual(r["primary_effect"], 3.0)
        self.assertNotIn("SCCS_SECONDARY_8_21D", [e["method_id"] for e in r["estimators"]])

    def test_overlapping_dose_excluded(self):
        trial = self.fixture()
        trial.con.execute("INSERT INTO drug_exposure VALUES(0,'2025-01-10','2','','','','210801','VACCINE')")
        trial.con.commit()
        d = trial.run_cell()["method_trace"]
        self.assertEqual((d["window"]["x"], d["cases"], d["overlap"]), (5, 17, 1))

    def test_short_window_small_difference_suppressed(self):
        trial = self.fixture()
        trial.con.execute(
            "UPDATE condition_occurrence SET condition_start_date='2025-02-25' WHERE person_id=9"
        )
        trial.con.commit()
        r = trial.run_cell()
        self.assertIsNone(r["method_trace"]["sensitivity"])
        self.assertNotIn("SCRI_FIXED_28D", [e["method_id"] for e in safe_result(r)["estimates"]])

    def test_ph_changing_effect_and_single_time(self):
        t = np.r_[np.tile(np.arange(1, 11), 12), np.tile(np.arange(51, 61), 12), np.full(240, 90)]
        z = np.tile(np.repeat([1, 0], 120), 2)
        y = (t < 90).astype(int)
        w = np.ones(len(t))
        fit = _weighted_breslow_cox_ph(t, y, z, w)
        d = ph_diagnostic(t, y, z, w, fit["log_rr"])
        self.assertLess(d["p"], 0.001)
        self.assertIsNone(ph_diagnostic(np.ones(len(t)), y, z, w, 0.0)["p"])

    def test_flow_does_not_expose_small_differences(self):
        for counts in [
            [17000, 8000, 7996, 7996],
            [50, 48, 46, 46],
            [80, 75, 65, 63, 31],
            [120, 75, 70, 60, 2],
        ]:
            visible = protected_flow([dict(step=i + 1, count=n) for i, n in enumerate(counts)], 5)
            self.assertTrue(all(r["count"] >= 5 for r in visible))
            if counts[-1] >= 5:
                self.assertEqual(visible[-1]["count"], counts[-1])
            for r in visible:
                self.assertFalse(0 < (r["excluded"] or 0) < 5)

    def test_incomplete_protocol_never_authorized(self):
        with self.assertRaisesRegex(ValueError, "63"):
            study_plan({"design": "SCCS", "followup_days": 62})
        trial = self.fixture()
        r = trial.run_cell()
        r["review_blocks"] = ["协议复核中"]
        safe = safe_result(r)
        self.assertTrue(safe["redacted"])
        self.assertNotIn("primary_effect", safe)
        self.assertEqual(trace_html(r), "")
