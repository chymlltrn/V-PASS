"""Synthetic end-to-end checks of authority, provenance and privacy boundaries."""

import io, json, sqlite3, tempfile, unittest
from contextlib import closing
from pathlib import Path
import numpy as np
import pandas as pd
from vpass.workflow.service import (
    StudyService,
    Conflict,
    init_auth,
    resolve_query,
    validated_filters,
    OUTCOMES,
    SYNTHETIC,
)
from vpass.data_engine.directory import build_dictionary, search, project_parquet
from vpass.mcp.client_host import ExternalMCPClientHost


def synthetic(n=1400):
    rng = np.random.default_rng(42)
    tr = rng.random(n) < 0.48
    ev = rng.random(n) < 0.10
    return pd.DataFrame(
        dict(
            pid=np.arange(n),
            sex=rng.integers(1, 3, n),
            birth_date=np.char.add(rng.integers(1940, 1959, n).astype(str), "-05-23"),
            bmi=rng.normal(23, 2, n).round(2),
            姓名="虚构姓名",
            phone="13800000000",
            vaccine_code=np.where(tr, "210801", ""),
            exposure_date=np.where(tr, "2025-01-01", ""),
            dose=1,
            IF_EFFEC=1,
            icd10_code=np.where(ev, "I21", ""),
            condition_date=np.where(ev, "2025-04-12", ""),
            obs_start="2023-01-01",
            obs_end="2026-10-01",
        )
    )


class WorkTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(t.cleanup)
        self.p = Path(t.name).resolve()
        self.keys = init_auth(self.p)
        self.s = StudyService(self.p, "research")

    def ingest(self):
        b = synthetic().to_csv(index=False).encode()
        r = self.s.ingest("analyst", "example.csv", b)
        self.assertEqual(r["excluded"], 2)
        self.did = r["dataset_id"]
        return self.did

    def propose(self):
        return self.s.propose(
            "analyst",
            self.ingest(),
            "VAX_FLU",
            "OUT_MACE",
            {"adjustment_covariates": ["derived.age_years", "person.gender_source_value", "ext.bmi"]},
        )

    def vote(self, j, role="reviewer", decision=True):
        return self.s.decide(
            role, j["id"], j["stage"], decision, j.get("result_sha256", j["protocol_sha256"])
        )

    def test_rule_match(self):
        self.assertEqual(
            resolve_query("65岁及以上女性流感疫苗与心脑血管事件")["filters"], {"min_age": 65, "sex": "2"}
        )
        for q in [
            "带状疱疹疫苗与急性肾损伤",
            "流感疫苗与肝癌和肠套叠",
            "排除流感疫苗与心脑血管事件",
            "HPV疫苗和乙肝疫苗与流感诊断",
        ]:
            with self.assertRaises(ValueError):
                resolve_query(q)

    def test_invalid_filters(self):
        for f in (
            {"unknown": 10},
            {"design": "SCCS"},
            {"date_start": "2019-08-01"},
            {"min_age": 80, "max_age": 20},
            {"min_age": float("nan")},
            {"sex": 0},
            {"adjustment_covariates": ["absent"]},
        ):
            with self.assertRaises(ValueError):
                validated_filters(f, OUTCOMES["OUT_MACE"], ["derived.age_years"])

    def test_roles_and_projects(self):
        self.assertEqual(self.s.datasets(), [])
        self.assertFalse(list(self.s.sources.glob("*.db")))
        for r, t in self.keys.items():
            self.assertEqual(self.s.role(t), r)
        with self.assertRaises(PermissionError):
            self.s.role("analyst")
        with self.assertRaises(PermissionError):
            self.s.ingest("reviewer", "x.csv", b"")
        with self.assertRaises(PermissionError):
            StudyService(self.p, "demo")
        with self.assertRaises(ValueError):
            self.s.catalog(SYNTHETIC[0])

    def test_missing_dataset_concepts(self):
        did = self.ingest()
        for v, o in (("VAX_ROTA", "OUT_MACE"), ("VAX_FLU", "OUT_HCC")):
            with self.assertRaises(ValueError):
                self.s.propose("analyst", did, v, o)
        with self.assertRaises(Conflict):
            self.s.propose("analyst", did, "VAX_FLU", "OUT_MACE", source_sha="0" * 64)
        self.assertFalse(self.s.history(did))

    def test_reject_conflicts(self):
        j = self.propose()
        with self.assertRaises(PermissionError):
            self.vote(j, "analyst")
        with self.assertRaises(PermissionError):
            self.vote(j, "signer")
        with self.assertRaises(Conflict):
            self.s.decide("reviewer", j["id"], j["stage"], True, "0" * 64)
        with self.assertRaises(PermissionError):
            self.s.report("reviewer", j["id"], "technical")
        self.assertEqual(self.vote(j, decision=False)["stage"], "REJECTED")
        with self.assertRaises(Conflict):
            self.vote(j)

    def test_sign_and_replay(self):
        j = self.vote(self.propose())
        self.assertEqual(j["stage"], "RESULT_REVIEW")
        self.assertFalse(j["summary"]["redacted"])
        self.assertNotIn("run", j)
        self.assertNotIn("sql", str(j["summary"]))
        with self.assertRaises(PermissionError):
            self.vote(j)
        with self.assertRaises(PermissionError):
            self.s.report("signer", j["id"], "cdc")
        j = self.vote(j, "signer")
        self.assertEqual(j["stage"], "SIGNED")
        self.s = StudyService(self.p, "research")
        self.assertTrue(self.s.verify("analyst", j["id"])["verified"])
        for aud in ("technical", "policy", "cdc"):
            html = self.s.report("reviewer", j["id"], aud)
            self.assertIn(j["result_sha256"], html)
            self.assertIn("已审核签发", html)
            self.assertNotIn("虚构姓名", html)
            self.assertNotIn("13800000000", html)
            self.assertNotIn("模拟数据", html)
        self.assertTrue(self.s.integrity()["intact"])
        with self.s.snapshot(j["protocol"]).open("ab") as fp:
            fp.write(b"changed")
        with self.assertRaises(Conflict):
            self.s.verify("reviewer", j["id"])

    def test_mapping_changed(self):
        j = self.propose()
        registry = self.s.manager._read_reg()
        registry["datasets"][0]["source_mapping"] = {}
        self.s.manager._write_reg(registry)
        with self.assertRaises(Conflict):
            self.vote(j)

    def test_source_changed(self):
        j = self.propose()
        with self.s.source(self.did)[0].open("ab") as fp:
            fp.write(b"changed")
        with self.assertRaises(Conflict):
            self.vote(j)
        self.assertEqual(self.s.history(self.did)[0]["stage"], "PROTOCOL_REVIEW")

    def test_policy_required(self):
        (self.s.sources / "security_policy.json").write_text("{}", encoding="utf8")
        with self.assertRaises(PermissionError):
            self.s.datasets()
        (self.s.sources / "security_policy.json").unlink()
        with self.assertRaises(PermissionError):
            StudyService(self.p, "research")

    def test_ledger_changed(self):
        j = self.propose()
        with closing(sqlite3.connect(self.s.db)) as db:
            db.execute("UPDATE events SET mac='damaged' WHERE seq=1")
            db.commit()
        with self.assertRaises(Conflict):
            self.s.integrity()
        with self.assertRaises(Conflict):
            self.vote(j)

    def test_dictionary_and_projection(self):
        index = self.p / "fields.sqlite"
        self.assertEqual(
            build_dictionary(index, [dict(field_id="sbp", label="收缩压", source="体检", aliases="SBP")]), 1
        )
        self.assertEqual(search(index, "SBP 体检")[0]["label"], "收缩压")
        self.assertFalse(search(index, "舒张压"))
        src, dst = self.p / "synthetic.parquet", self.p / "minimal.parquet"
        synthetic(50).to_parquet(src, index=False)
        self.assertEqual(project_parquet(src, ["pid", "bmi"], dst), 50)
        self.assertEqual(list(pd.read_parquet(dst)), ["pid", "bmi"])
        with self.assertRaises(FileExistsError):
            project_parquet(src, ["pid"], dst)

    def test_stdio(self):
        r = ExternalMCPClientHost().probe_server_tools()
        self.assertEqual(
            {t["name"] for t in r["tools"]},
            {"draft_question", "list_definitions", "suggest_method", "locate_method", "list_skills", "route_study"},
        )
