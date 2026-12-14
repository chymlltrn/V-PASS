"""Synthetic-only acceptance, including refusal paths and the independent referee."""

from pathlib import Path
import io, os, tempfile, unittest
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
import pandas as pd
import httpx
from fastapi.testclient import TestClient
from vpass.longitudinal.engine import TRIAL, SERIES, estimate, panel
from vpass.longitudinal.workflow import Registry, PAIRS
from vpass.longitudinal.sample import sample
from vpass.agents.referee import MethodMemory, inspect
from vpass.server.app import create_app
from vpass.llm.gateway import Adviser
from vpass.workflow.service import StudyService, Conflict, init_auth
from vpass.runtime.intent import parse
from tools.plan_eval import evaluate


class Panels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.daily = sample(TRIAL)

    def test_reject_time_errors(self):
        df = pd.read_csv(io.BytesIO(self.daily))
        for x in (
            df.iloc[1:],
            df.drop(100),
            pd.concat([df, df.iloc[:1]]),
            df.assign(extra="phi"),
            df.assign(vaccinated=1),
            df.assign(event=2),
            df.assign(risk="NA"),
        ):
            with self.assertRaises(ValueError):
                panel(x.to_csv(index=False).encode(), TRIAL)

    def test_subject_order_and_late_confounder(self):
        a = estimate(self.daily, TRIAL)
        d = pd.read_csv(io.BytesIO(self.daily))
        b = estimate(d.sample(frac=1, random_state=1).to_csv(index=False).encode(), TRIAL)
        self.assertAlmostEqual(a["effect"], b["effect"], places=9)
        self.assertGreater(a["crossovers"], 0)
        self.assertEqual(a["starts"], 5)
        # Values measured after an event or initiation may not influence the risk model.
        late = (d.vaccinated + d.event).groupby(d.pid).cumsum() > d.vaccinated + d.event
        d.loc[late, "risk"] = 400
        self.assertAlmostEqual(
            estimate(d.to_csv(index=False).encode(), TRIAL)["effect"], a["effect"], places=9
        )

    def test_conditional_likelihood(self):
        result = estimate(sample(SERIES), SERIES)
        self.assertEqual(result["months"], 12)
        self.assertGreater(result["age_bands"], 1)
        self.assertLess(result["max_score"], 0.0001)
        self.assertEqual(result["risk_days"], 7 * result["people"])
        self.assertAlmostEqual(result["effect"], 1.154308, places=5)
        with self.assertRaises(ValueError):
            x = pd.read_csv(io.BytesIO(self.daily)).drop(columns="risk")
            estimate(x.to_csv(index=False).encode(), SERIES)

    def test_inspector_finds_incoherent_estimate(self):
        run = estimate(self.daily, TRIAL)
        self.assertFalse(inspect(TRIAL, run)["blocks"])
        for edit in [
            dict(metric="HR"),
            dict(ci=[0.1, 0.2]),
            dict(effect=float("nan")),
            dict(control_risk=0),
            dict(difference=7),
        ]:
            self.assertIn("METRIC", inspect(TRIAL, {**run, **edit})["blocks"])
        self.assertIn("SPARSE", inspect("SCCS", dict(design_code="SCCS", effect_metric_name="RI"))["blocks"])


class Boundaries(unittest.TestCase):
    def test_scoped_memory(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
            os.environ, VPASS_LESSONS_DIR=str(Path(folder).resolve())
        ):
            a = MethodMemory(SimpleNamespace(mode="research"))
            b = MethodMemory(SimpleNamespace(mode="research"))
            with self.assertRaises(PermissionError):
                a.remember("analyst", ["SPARSE"])
            with self.assertRaises(ValueError):
                a.remember("reviewer", ["patient text"])
            a.remember("reviewer", ["BALANCE"])
            self.assertEqual(b.recall("COHORT_TTE")[0]["code"], "BALANCE")
            self.assertEqual(b.recall("SCCS"), [])
            self.assertFalse(MethodMemory(SimpleNamespace(mode="demo")).recall("COHORT_TTE"))
            a.remember("reviewer", ["BALANCE"], remove=True)
            self.assertFalse(b.recall("COHORT_TTE"))

    def test_cannot_overwrite_verified_input(self):
        with tempfile.TemporaryDirectory(dir=".") as folder:
            init_auth(Path(folder))
            s = StudyService(folder, "research")
            reg = Registry(s, MethodMemory(s))
            j = reg.propose("analyst", TRIAL, *PAIRS[TRIAL], sample(TRIAL))
            with self.assertRaises(PermissionError):
                reg.verified(j["id"])
            vote = (j["id"], j["stage"], j["plan_hash"], True)
            with self.assertRaises(PermissionError):
                reg.gate("analyst", *vote)
            with s.txn() as db:
                db.execute("UPDATE daily_data SET data=?", (b"tampered",))
            with self.assertRaises(Conflict):
                reg.gate("reviewer", *vote)
            with s.txn() as db:
                db.execute("UPDATE daily_log SET body='{}'")
            with self.assertRaises(Conflict):
                reg.gate("reviewer", *vote)

    def test_daily_http_roundtrip(self):
        with tempfile.TemporaryDirectory(dir=".") as folder, TestClient(create_app(folder)) as c:
            path = "/api/longitudinal"
            self.assertEqual(c.get(path).status_code, 403)
            c.headers["authorization"] = "Bearer analyst"
            url = path + "/propose?design=sequential&vaccine=VAX_FLU&outcome=OUT_MACE"
            self.assertEqual(c.post(url, content=b"users").status_code, 403)
            j = c.post(url).json()
            link = "/api/reports/daily/" + j["id"] + "/combined"
            self.assertEqual(c.get(link).status_code, 403)
            for role, key in (("reviewer", "plan_hash"), ("signer", "result_hash")):
                v = dict(jid=j["id"], stage=j["stage"], binding=j[key], approve=True)
                self.assertEqual(c.post(path + "/gate", json=v).status_code, 403)
                c.headers["authorization"] = "Bearer " + role
                j = c.post(path + "/gate", json=v).json()
            self.assertEqual(j["stage"], "SIGNED")
            row = c.get("/api/board").json()[0]
            self.assertTrue(row["daily"])
            self.assertEqual(row["hash"], j["result_hash"])
            report = c.get(link)
            self.assertIn("attachment", report.headers["content-disposition"])
            self.assertIn("统计技术报告", report.text)
            self.assertIn(j["result_hash"], report.text)

    def test_rule_bank(self):
        self.assertEqual(evaluate()["exact"], 448)
        with self.assertRaisesRegex(ValueError, "纵向"):
            parse("请用序贯目标试验分析流感疫苗和上感")

    def test_local_format_guard(self):
        def reply(req):
            import json

            schema = json.loads(req.content)["response_format"]["json_schema"]["schema"]
            self.assertFalse(schema["additionalProperties"])
            self.assertNotIn("IPTW", schema["properties"]["priority"]["enum"])
            return httpx.Response(
                200,
                json=dict(choices=[dict(finish_reason="stop", message=dict(content='{"priority":"IPTW"}'))]),
            )

        model = Adviser("llamacpp", "demo", transport=httpx.MockTransport(reply))
        self.assertEqual(model.advise("research", "SCCS", "cdc")["status"], "invalid_response")
