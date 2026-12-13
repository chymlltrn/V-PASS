"""Synthetic numerical regressions. No external data, credentials, or network."""

import copy
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
from scipy.stats import binom
import yaml

from vpass.stats import reproducible_engine as engine
from vpass.stats.calibration_and_power import fit_legend_empirical_null
from vpass.stats.safety_suite import (
    _binomial_llr,
    _fit_scri_fixed_interval,
    run_route_b_study,
    solve_exact_maxsprt_cv,
)
from vpass.stats.tte_suite import _clone_censor_weight_tte, _caliper_psm_1to1


class NumericalRegressions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "trial.db"
        con = sqlite3.connect(self.path)
        self.addCleanup(con.close)
        self.con = con
        con.executescript(
            """
            CREATE TABLE person(person_id,cohort_group,gender_source_value,birth_date,domicile_type,
                gbcode,baseline_hypertension,baseline_diabetes,smoke_status,family_tumor_history);
            CREATE TABLE observation_period(person_id,observation_period_start_date,observation_period_end_date);
            CREATE TABLE drug_exposure(person_id,exposure_start_date,dose_number,inoc_free,corp_code,
                batch_no,standard_code,exposure_class);
            CREATE TABLE condition_occurrence(person_id,condition_start_date,present_on_admission,
                source_domain,icd10_code,condition_name);
            CREATE TABLE observation_and_death(code,record_type);
        """
        )
        for i in range(30):
            con.execute("INSERT INTO person VALUES(?,'ELDERLY_FLU','1','1950-05-01','1',0,0,0,'0',0)", (i,))
            con.execute("INSERT INTO observation_period VALUES(?,'2022-01-01','2025-12-31')", (i,))
            con.execute(
                "INSERT INTO drug_exposure VALUES(?,'2025-01-01','1','','','','210801','VACCINE')", (i,)
            )
            if i < 18:
                con.execute(
                    "INSERT INTO condition_occurrence VALUES(?,?,'4','INPATIENT','I21','test')",
                    (i, "2025-01-04" if i < 6 else "2025-01-26"),
                )
        con.commit()

    def run_cell(self, design="SCCS", days=63):
        return engine.run_reproducible_stratified_analysis(
            self.path,
            "test",
            "test",
            engine.KNOWN_VACCINE_GROUPS[0],
            engine.KNOWN_DISEASE_OUTCOMES[0],
            filters={"design": design, "followup_days": days},
        )

    def test_no_implicit_design_switch(self):
        r = self.run_cell("COHORT_TTE", 10)
        self.assertEqual(r["design_code"], "COHORT_TTE")
        self.assertTrue(r["insufficient_power"])
        self.assertIsNone(r["primary_effect"])
        with self.assertRaises(ValueError):
            self.run_cell("INVALID")

    def test_incomplete_windows_are_not_counted(self):
        self.assertTrue(self.run_cell(days=10)["insufficient_power"])
        self.con.execute("UPDATE observation_period SET observation_period_end_date='2025-01-10'")
        self.con.commit()
        self.assertTrue(self.run_cell()["insufficient_power"])

    def test_no_synthetic_calibration(self):
        r = self.run_cell()
        self.assertEqual(r["primary_effect"], 3.0)
        self.assertFalse(r["calibration_available"])
        self.assertEqual(r["calibration"]["calibrated_targets"], [])
        self.assertIsNone(r["ease"])
        self.assertFalse(fit_legend_empirical_null([], [])["available"])

    def test_change_same_counts_changes_input_signature(self):
        a = self.run_cell()
        a2 = self.run_cell()
        self.assertNotEqual(a["run_id"], a2["run_id"])
        self.assertEqual(engine.result_signature_sha256(a), engine.result_signature_sha256(a2))
        tampered = copy.deepcopy(a)
        tampered["headline"] += "x"
        self.assertNotEqual(engine.result_signature_sha256(tampered), engine.result_signature_sha256(a))
        self.con.execute(
            "UPDATE condition_occurrence SET condition_start_date='2025-01-04' WHERE person_id < 12"
        )
        self.con.commit()
        b = self.run_cell()
        self.assertEqual(b["primary_effect"], 12.0)
        self.assertNotEqual(
            a["reproducibility"]["input_data_sha256"], b["reproducibility"]["input_data_sha256"]
        )

    def test_replay_script_from_snapshot(self):
        import sys

        rep = self.run_cell()["reproducibility"]
        with patch.object(sys, "argv", ["replay.py", str(self.path), rep["result_signature_sha256"]]):
            exec(rep["repro_python_script"], {"__name__": "__main__"})

    def test_maxsprt_controls_discrete_tail(self):
        cv = solve_exact_maxsprt_cv([17], 1 / 7, 0.05, 3)
        self.assertLess(_binomial_llr(5, 17, 1 / 7), cv)
        threshold = next(c for c in range(3, 18) if _binomial_llr(c, 17, 1 / 7) >= cv)
        self.assertLessEqual(binom.sf(threshold - 1, 17, 1 / 7), 0.05)

    def test_tree_one_event_not_significant(self):
        registry = SimpleNamespace(
            **yaml.safe_load(
                (Path(__file__).resolve().parents[1] / "vpass/kb/track1_rules.yaml").read_text(
                    encoding="utf-8"
                )
            )
        )
        self.con.executescript(
            """
            UPDATE person SET cohort_group='INFANT_ROTA';
            UPDATE drug_exposure SET standard_code='240201';
            DELETE FROM condition_occurrence;
            INSERT INTO condition_occurrence VALUES(1,'2025-01-04','4','INPATIENT','K56.1','test');
        """
        )
        r = run_route_b_study(self.path, registry)
        top = r["hierarchical_treescan_nodes"][0]
        self.assertFalse(top["treescan_significant"])
        self.assertAlmostEqual(top["p_treescan_fwer"], 1 / 7, delta=0.05)
        self.assertNotIn("raw_cr", top)
        self.assertIsNone(_fit_scri_fixed_interval(np.array([]))["ri"])

    def test_clones_keep_events_before_censoring(self):
        n = 10
        r = _clone_censor_weight_tte(
            pd.Timestamp("2025-01-01"),
            pd.Series([pd.NaT] * n),
            np.full(n, 5),
            np.full(n, 365),
            np.ones((n, 1)),
            30,
        )
        self.assertEqual(r["events_vax"], n)
        self.assertEqual(r["events_unvax"], n)
        self.assertAlmostEqual(r["rr"], 1)

    def test_nearest_neighbour_can_be_to_the_right(self):
        match = _caliper_psm_1to1(np.array([0.0, -0.15, 0.001, 10.0]), np.array([1, 0, 0, 0]))
        self.assertEqual(match.tolist(), [True, False, True, False])

    def test_other_vaccine_is_reference_and_no_psm_substitution(self):
        self.con.execute("UPDATE drug_exposure SET standard_code='OTHER' WHERE person_id % 2 = 1")
        self.con.commit()
        with patch.object(engine, "_match_psm_1to1", return_value=(np.zeros(30), 0)):
            r = self.run_cell("COHORT_TTE", 365)
        stats = r["reproducibility"]["intermediate_statistics"]
        self.assertEqual(
            [
                stats[k]
                for k in ("n_exposed", "n_unexposed", "events_exposed_masked", "events_unexposed_masked")
            ],
            [15, 15, 9, 9],
        )
        self.assertNotIn("PSM_1TO1", [e["method_id"] for e in r["estimators"]])

    def test_tiny_probability_not_rounded_to_zero(self):
        self.con.execute(
            "UPDATE condition_occurrence SET condition_start_date='2025-01-04' WHERE person_id < 13"
        )
        self.con.commit()
        p = self.run_cell()["primary_p"]
        self.assertGreater(p, 0.0)
        self.assertLess(p, 0.001)
