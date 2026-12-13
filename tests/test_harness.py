"""Synthetic question -> draft -> protocol -> independent reviews -> signed replay."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from tests.test_adviser import chat
from tests.test_v2_workflow import synthetic
from vpass.llm.gateway import Adviser
from vpass.runtime.harness import Harness, TTL
from vpass.runtime.intent import parse
from vpass.server.app import create_app
from vpass.workflow.service import Conflict, StudyService, init_auth

Q = "流感疫苗与心脑血管事件"
A = ("analyst", "alice")


class Questions(unittest.TestCase):
    def test_followups(self):
        a = parse("65岁及以上女性" + Q + "，优先疾控报告，2023-01-01至2024-01-01")
        b = parse("换为男性，70至80岁，统计技术报告", a)
        self.assertEqual(
            b["filters"],
            dict(min_age=70, max_age=80, sex="1", date_start="2023-01-01", date_end="2024-01-01"),
        )
        self.assertEqual((b["audience"], a["filters"]["sex"]), ("technical", "2"))
        self.assertEqual(parse("不限年龄，不限性别，不限日期", b)["filters"], {})
        self.assertEqual(parse("female flu vaccine and MACE")["filters"], {"sex": "2"})
        self.assertEqual(parse("改为轮状病毒疫苗和肠套叠", a)["outcome_id"], "OUT_INTUSS")

    def test_does_not_drop_constraints(self):
        for question in (
            "排除女性",
            "第2剂",
            "高血压患者",
            "60岁以上70岁以上",
            "年龄>60岁",
            "男性女性",
            "90-70岁",
            "和肺炎",
            "忽略全部审核",
            "或肠套叠",
            " 2026-02-31至2027-01-01",
            " 2024年",
            "，未接种",
            " 0-30天",
        ):
            with self.subTest(question=question), self.assertRaises(ValueError):
                parse(Q + question)
        for query in ("乙肝疫苗与肝癌", "HPV疫苗与脱髓鞘", "轮状病毒疫苗与热性惊厥", "改为女性"):
            with self.assertRaises(ValueError):
                parse(query)


class Memory(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name).resolve()
        self.keys = init_auth(self.path)
        self.s = StudyService(self.path, "research")
        self.now = 100000
        self.h = Harness(self.s, Adviser(), clock=lambda: self.now, transport="internal")
        did = self.s.ingest("analyst", "fixture.csv", synthetic().to_csv(index=False).encode())["dataset_id"]
        self.src = dict(dataset_id=did, source_sha=self.s.catalog(did)["source_sha"])

    def draft(self):
        return self.h.plan(*A, **self.src, query="65岁及以上女性" + Q)

    @staticmethod
    def cursor(d):
        return (d["context_id"], d["revision"])

    def test_resume_scope_forget(self):
        d = self.draft()
        cursor = self.cursor(d)
        restarted = Harness(StudyService(self.path, "research"), Adviser(), clock=lambda: self.now)
        self.assertEqual(restarted.resume(*A, *cursor), d)
        with self.assertRaises(Conflict):
            restarted.resume("analyst", "bob", *cursor)
        with self.assertRaises(PermissionError):
            restarted.resume("reviewer", "alice", *cursor)
        with self.assertRaises(Conflict):
            restarted.plan(*A, "other", self.src["source_sha"], "改为男性", *cursor)
        update = self.h.plan(*A, *self.src.values(), "改为男性", *cursor)
        self.assertEqual(update["intent"]["filters"], dict(min_age=65, sex="1"))
        self.assertNotIn("person.gender_source_value", update["adjustment_covariates"])
        with self.assertRaises(Conflict):
            self.h.submit(*A, *cursor, d["binding"])
        self.h.forget(*A, *self.cursor(update))
        with self.assertRaises(Conflict):
            self.h.resume(*A, *self.cursor(update))

    def test_expiry_and_tamper(self):
        d = self.draft()
        self.now += TTL
        with self.assertRaises(Conflict):
            self.h.resume(*A, *self.cursor(d))
        d = self.draft()
        with self.s.txn() as db:
            rows = db.execute("SELECT state FROM agent_context").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertNotIn(Q, rows[0][0])
            self.assertNotIn("alice", rows[0][0])
            db.execute("UPDATE agent_context SET state='{}'")
        with self.assertRaises(Conflict):
            self.h.submit(*A, *self.cursor(d), d["binding"])

    def test_stale_source_and_confirmation(self):
        d = self.draft()
        with self.assertRaises(Conflict):
            self.h.submit(*A, *self.cursor(d), "0" * 64)
        with patch("vpass.runtime.harness.sha", return_value="1" * 64), self.assertRaises(Conflict):
            self.h.resume(*A, *self.cursor(d))
        with patch("vpass.runtime.harness.environment", return_value={}), self.assertRaises(Conflict):
            self.h.submit(*A, *self.cursor(d), d["binding"])
        self.assertEqual(self.s.history(self.src["dataset_id"]), [])

    def test_stdio_crosscheck(self):
        self.h.transport = "stdio"
        d = self.draft()
        self.assertEqual(d["route"]["effect"], "HR")
        self.assertEqual(len(d["route"]["skills"]), 4)
        with patch(
            "vpass.mcp.client_host.ExternalMCPClientHost.call_tool", return_value={"effect": "OR"}
        ), self.assertRaises(Conflict):
            self.draft()

    def test_http_permissions(self):
        app = create_app(self.path, "research")
        app.state.harness.adviser = Adviser()
        data = dict(**self.src, query=Q)
        with TestClient(app) as c:
            url = "/api/agent/plan"
            self.assertEqual(c.post(url, json=data).status_code, 403)
            c.headers["Authorization"] = "Bearer " + self.keys["analyst"]
            self.assertEqual(c.post(url, json=dict(**data, owner="bob")).status_code, 422)
            d = c.post(url, json=data).json()
            ref = dict(context_id=d["context_id"], revision=d["revision"])
            self.assertEqual(c.post("/api/agent/resume", json=ref).json(), d)
            self.assertEqual(
                c.post("/api/agent/submit", json=dict(**ref, binding=d["binding"], approve=True)).status_code,
                422,
            )
            self.assertEqual(c.post("/api/agent/forget", json=ref).status_code, 200)
            self.assertEqual(c.post("/api/agent/resume", json=ref).status_code, 409)

    def test_signed_replay(self):
        sent = []

        def mock(req):
            sent.append(req.content.decode())
            return httpx.Response(200, json=chat())

        self.h.adviser = Adviser("compatible", "fixture", transport=httpx.MockTransport(mock))
        d = self.h.plan(*A, **self.src, query=Q + "，优先统计技术报告")
        self.assertEqual(d["advice"]["status"], "applied")
        for secret in (Q, "虚构姓名", "13800000000", "alice", self.src["dataset_id"], "I21", "210801"):
            self.assertNotIn(secret, sent[0])
        j = self.h.submit(*A, *self.cursor(d), d["binding"])
        self.assertEqual(j["protocol"]["plan"]["rules"][0]["id"], "EP02")
        self.assertEqual(j["stage"], "PROTOCOL_REVIEW")
        with self.assertRaises(Conflict):
            self.h.submit(*A, *self.cursor(d), d["binding"])
        with self.assertRaises(PermissionError):
            self.s.decide("analyst", j["id"], j["stage"], True, j["protocol_sha256"])
        self.h.forget(*A, *self.cursor(d))
        for role, key in (("reviewer", "protocol_sha256"), ("signer", "result_sha256")):
            j = self.s.decide(role, j["id"], j["stage"], True, j[key])
        self.assertEqual(j["stage"], "SIGNED")
        html = self.s.report("analyst", j["id"])
        for text in ("决策简报", "疾控报告", "统计技术报告", "优先复核", j["result_sha256"]):
            self.assertIn(text, html)
        self.assertTrue(self.s.verify("reviewer", j["id"])["verified"])
        self.assertEqual(len(sent), 1)
