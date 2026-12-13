from pathlib import Path
import json, tempfile, unittest
import pandas as pd
from tests.test_v2_workflow import synthetic
from vpass.data_engine.directory import build_dictionary
from vpass.data_engine.baseline import stage_baseline
from vpass.workflow.service import StudyService, init_auth, Conflict


class SparseAndSafety(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(t.cleanup)
        self.p = Path(t.name).resolve()
        self.dic = self.p / "fields.sqlite"
        build_dictionary(
            self.dic,
            [dict(field_id="sbp", label="收缩压", source="体检", timing="基线", role="协变量", unit="mmHg")],
        )
        self.spec = {
            "anchor": "2025-01-01",
            "lookback_days": 365,
            "fields": [{"field_id": "sbp", "source": "体检", "unit": "mmHg", "as": "sys_bp"}],
        }
        self.frame = synthetic(90).replace({"exposure_date": {"": None}})
        self.events = pd.DataFrame(
            dict(
                pid=[1] * 5,
                field_id="sbp",
                source="体检",
                unit="mmHg",
                event_date=["2023-12-01", "2024-03-01", "2024-11-30", "2025-01-01", "2025-02-01"],
                value=[80, 99, 128, 167, 171],
            )
        )

    def stage(self):
        ppl, ev, out = [self.p / (x + ".parquet") for x in ("persons", "events", "out")]
        self.frame.to_parquet(ppl, index=False)
        self.events.to_parquet(ev, index=False)
        stage_baseline(self.dic, ppl, ev, self.spec, out)
        return pd.read_parquet(out)

    def test_latest_strictly_before(self):
        b = self.stage()
        self.assertEqual(b.loc[1, "sys_bp"], 128)
        self.assertEqual(b.sys_bp.notna().sum(), 1)
        self.assertTrue((self.p / "out.parquet.manifest.json").is_file())

    def test_ambiguous_same_day(self):
        self.events.loc[1, "event_date"] = "2024-11-30"
        with self.assertRaises(ValueError):
            self.stage()

    def test_conflicting_unit(self):
        self.events.loc[2, "unit"] = "kPa"
        with self.assertRaises(ValueError):
            self.stage()

    def test_early_exposure(self):
        self.frame.loc[3, "exposure_date"] = "2024-06-12"
        with self.assertRaises(ValueError):
            self.stage()

    def test_unestimable_cannot_sign(self):
        init_auth(self.p)
        s = StudyService(self.p, "research")
        data = synthetic(500)
        data["vaccine_code"] = "210801"
        data["exposure_date"] = "2025-01-01"
        did = s.ingest("analyst", "x.csv", data.to_csv(index=False).encode())["dataset_id"]
        j = s.propose("analyst", did, "VAX_FLU", "OUT_MACE")
        j = s.decide("reviewer", j["id"], j["stage"], True, j["protocol_sha256"])
        self.assertTrue(j["summary"]["redacted"])
        self.assertNotIn("primary_effect", j["summary"])
        with self.assertRaises(Conflict):
            s.decide("signer", j["id"], j["stage"], True, j["result_sha256"])
