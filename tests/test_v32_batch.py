"""Adversarial protocol states, missing estimates, and a synthetic restart."""

import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from statsmodels.stats.multitest import multipletests
from vpass.workflow.service import Conflict, StudyService, SYNTHETIC
from vpass.workflow.batches import BatchRunner, holm, check_adjustment


class FamilyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.TemporaryDirectory(dir=".")
        cls.s = StudyService(cls.root.name)
        cls.did = SYNTHETIC[0]
        cls.sha = cls.s.catalog(cls.did)["source_sha"]

    @classmethod
    def tearDownClass(cls):
        cls.root.cleanup()

    def setUp(self):
        self.runner = BatchRunner(self.s)

    def create(self, vaccines=("VAX_FLU",), outcomes=("OUT_MACE", "OUT_INTUSS"), **params):
        return self.runner.create("analyst", self.did, self.sha, list(vaccines), list(outcomes), params)

    def read(self, bid):
        return next(b for b in self.runner.list("reviewer", self.did) if b["id"] == bid)

    def test_independent_holm(self):
        for values in ([0.001, None, 0.07, 0.02, 0.02, 1], [None, 0.00005, 0.58], [0, 0.45, 1], [None, None]):
            ref = multipletests([p if p is not None else 1 for p in values], method="holm")[1]
            for i, p in enumerate(holm(values)):
                if values[i] is None:
                    self.assertIsNone(p)
                else:
                    self.assertAlmostEqual(ref[i], p, places=13)
        for value in (np.nan, -0.1, 1.004):
            with self.assertRaises(Conflict):
                holm([value])

    def test_unsupported_and_duplicates(self):
        for options in (
            {"vaccines": []},
            {"outcomes": ["OUT_MS"]},
            {"vaccines": ["VAX_HPV"]},
            {"outcomes": ["OUT_URI", "OUT_URI"]},
            {"design": "SCCS"},
        ):
            with self.assertRaises(ValueError):
                self.create(**options)

    def test_transaction_rollback(self):
        n = len(self.s.history(self.did))
        with self.assertRaises(ValueError):
            self.create(outcomes=["OUT_INTUSS", "OUT_MACE"], adjustment_covariates=[])
        self.assertEqual(len(self.s.history(self.did)), n)
        with self.assertRaises(Conflict):
            self.runner.create("analyst", self.did, "0" * 64, ["VAX_FLU"], ["OUT_MACE"], {})

    def test_full_cartesian_protocol(self):
        b = self.read(self.create(["VAX_ROTA", "VAX_FLU"], ["OUT_URI", "OUT_INTUSS"]))
        self.assertEqual(len(b["rows"]), 4)
        self.assertEqual([r["method"] for r in b["rows"]], ["COHORT_TTE", "SCCS"] * 2)
        self.assertEqual(len({r["protocol_sha256"] for r in b["rows"]}), 4)
        self.assertTrue(all(r["stage"] == "PROTOCOL_REVIEW" and "p" not in r for r in b["rows"]))
        self.assertEqual(b["source"], self.sha)

    def test_no_gate_bypass(self):
        b = self.read(self.create())
        r = b["rows"][0]
        with self.assertRaises(Conflict):
            self.s.decide("reviewer", r["id"], r["stage"], True, r["protocol_sha256"])
        with self.assertRaises(PermissionError):
            self.runner.gate("analyst", b["id"], "approve", b["binding"])
        with self.assertRaises(PermissionError):
            self.runner.create("signer", self.did, self.sha, ["VAX_FLU"], ["OUT_MACE"], {})
        with self.assertRaises(Conflict):
            self.runner.gate("reviewer", b["id"], "approve", "1" * 64)
        self.runner.gate("reviewer", b["id"], "reject", b["binding"])
        self.assertTrue(all(r["stage"] == "REJECTED" for r in self.read(b["id"])["rows"]))
        with self.assertRaises(Conflict):
            self.runner.gate("reviewer", b["id"], "approve", b["binding"])

    def test_restart_and_recompute(self):
        bid = self.create()
        with patch.object(self.s, "compute", side_effect=Conflict("synthetic interruption")):
            with self.assertRaises(Conflict):
                self.runner.gate("reviewer", bid, "approve", self.read(bid)["binding"], background=False)
        self.assertTrue(all(r["stage"] == "QUEUED" for r in self.read(bid)["rows"]))
        self.runner = BatchRunner(StudyService(self.root.name))
        self.runner.gate("reviewer", bid, "resume", self.read(bid)["binding"], background=False)
        b = self.read(bid)
        a, blocked = b["rows"]
        self.assertEqual(blocked["stage"], "BLOCKED")
        self.assertNotIn("estimate", blocked)
        self.assertEqual(a["adjusted"], min(1.0, a["p"] * 2))
        with self.assertRaises(PermissionError):
            self.s.report("signer", a["id"])
        self.runner.gate("signer", bid, "sign", b["binding"])
        self.assertIn("Holm", self.s.report("analyst", a["id"]))
        self.assertTrue(self.s.verify("analyst", a["id"])["verified"])
        with self.s.txn() as db:
            j = self.s.read(db, a["id"])
            j["multiplicity"]["adjusted"] = 0.455
            with self.assertRaises(Conflict):
                check_adjustment(self.s, db, j)
        self.assertTrue(self.s.integrity()["intact"])
