"""Regression tests for the import contract, using only synthetic files."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import pandas as pd
from vpass.data_engine.connector import PluggableDatasetManager
from vpass.data_engine.schema_mapper import ingest_custom_tabular_to_omop_sqlite
from vpass.etl.omop_builder import build_omop_cdm_db
from vpass.etl.regional_generator import generate_regional_3studies_db
from vpass.stats.schema_profiler import profile_database_variables


class IngestV2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        cls.m = PluggableDatasetManager(cls.root)

    def load(self, csv):
        return self.m.import_custom_dataset_bytes("example", "example.csv", csv.encode())

    def test_standard(self):
        s = "pid,VACC_CODE,VACC_DATE,VACC_NUBS,IF_EFFEC,收缩压,舒张压,test_score\n"
        s += "".join(
            f"{i},020101,20250101120000,2,{i%3},130,80,{x}\n" for i, x in enumerate([1, 2, 3, 4, 5, 99])
        )
        data = self.load(s)
        self.assertFalse(data["dq_audit"]["analysis_allowed"])
        path = self.m.get_active_db_path()
        with closing(sqlite3.connect(path)) as c:
            self.assertEqual(
                c.execute(
                    "SELECT standard_code,exposure_start_date,dose_number FROM drug_exposure"
                ).fetchall(),
                [("020101", "2025-01-01", "2")] * 2,
            )
            self.assertEqual(
                c.execute("SELECT COUNT(observation_period_start_date) FROM observation_period").fetchone()[
                    0
                ],
                0,
            )
        variables = {i["label"]: i for i in profile_database_variables(path)["variables"]}
        self.assertNotEqual(variables["收缩压"]["var_id"], variables["舒张压"]["var_id"])
        self.assertEqual(variables["test_score"]["stats"]["median"], 3.5)
        self.assertNotEqual(
            data["active_dataset"]["dataset_id"], self.load(s)["active_dataset"]["dataset_id"]
        )

    def test_invalid(self):
        for s in (
            "pid,sex\n,1\n",
            "pid,sex\n1,1\n1,2\n",
            "pid,vacc_code,vacc_date\n1,020101,20250230\n",
            "pid,vacc_code\n1,020101\n",
            "pid,MD_DIS_CODE,M_DIS_CODE\n1,I21,I22\n",
        ):
            with self.assertRaises(ValueError):
                self.load(s)
        with self.assertRaises(ValueError):
            self.m.register_external_dsn("demo", "postgresql", "postgresql://example.invalid")
        with self.assertRaises(ValueError):
            self.m.import_custom_dataset_bytes("test", "test.db", b"SQLite format 3")
        with self.assertRaisesRegex(ValueError, "扩展列数"):
            ingest_custom_tabular_to_omop_sqlite(
                {"person": pd.DataFrame([[1] * 2001], columns=["pid"] + ["x" + str(n) for n in range(2000)])},
                self.root / "too_wide.db",
                {},
            )

    def test_regional_validity(self):
        raw = self.root / "source.db"
        target = self.root / "converted.db"
        generate_regional_3studies_db(raw)
        with closing(sqlite3.connect(raw)) as c:
            row = list(c.execute("SELECT * FROM VACCINATIONRECORD WHERE IF_EFFEC='1' LIMIT 1").fetchone())
            for v in ("0", "1", "2"):
                row[0] = "TEST" + v
                row[15] = v
                c.execute("INSERT INTO VACCINATIONRECORD VALUES(" + ",".join("?" * len(row)) + ")", row)
            c.commit()
        build_omop_cdm_db(raw, target)
        with closing(sqlite3.connect(target)) as c:
            self.assertEqual(
                c.execute(
                    "SELECT drug_exposure_id FROM drug_exposure WHERE drug_exposure_id LIKE 'TEST%'"
                ).fetchall(),
                [("TEST1",)],
            )
            self.assertEqual(c.execute("SELECT COUNT(*) FROM procedure_occurrence").fetchone()[0], 0)
