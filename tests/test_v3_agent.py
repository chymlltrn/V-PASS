import unittest, io, json, tempfile, hashlib, copy
from pathlib import Path
from fastapi.testclient import TestClient
import numpy as np
from scipy.stats import norm, binomtest
from vpass.agent.plan import load, profile, plan, candidates, FORMATS, ROUTES
from vpass.agent.estimate import compute
from vpass.agent.demo import sample
from vpass.agent.workflow import Lab
from vpass.agent.report import report
from vpass.workflow.service import init_auth, StudyService, Conflict, digest
from vpass.server.app import create_app
from vpass.library.search import BASE, status, search, dictionary
from vpass.mcp.server import VPassMCPServer


def raw(df):
    return df.to_csv(index=False).encode()


def estimate(d):
    b, s = sample(d)
    return compute(b, plan(b, "csv", s))


class Methods(unittest.TestCase):
    def test_all_formats_same_rr(self):
        estimates = []
        for fmt in FORMATS:
            b, s = sample("cohort", fmt)
            p = plan(b, fmt, s)
            estimates.append(compute(b, p)["estimate"])
        np.testing.assert_allclose(estimates, 84 / 68, rtol=1e-9)

    def test_all_effects(self):
        for d, route in ROUTES.items():
            with self.subTest(d=d):
                b, s = sample(d)
                p = plan(b, "csv", s)
                r = compute(b, p)
                self.assertEqual(r["metric"], route[2])
                self.assertTrue(r["ci"][0] < r["estimate"] < r["ci"][1])
                self.assertEqual(digest(r), digest(compute(b, p)))
                if not d.startswith("paired"):
                    s["adjust"] = ["age"]
                    self.assertTrue(np.isfinite(compute(b, plan(b, "csv", s))["p"]))

    def test_same_binary_different_design(self):
        a, b, c = [estimate(d) for d in ("cohort", "cross", "case_control")]
        self.assertAlmostEqual(a["estimate"], 84 / 68)
        self.assertAlmostEqual(b["estimate"], 84 / 68)
        self.assertAlmostEqual(c["estimate"], (84 / 156) / (68 / 172))
        self.assertAlmostEqual(c["se"], (1 / 84 + 1 / 156 + 1 / 68 + 1 / 172) ** 0.5)
        self.assertAlmostEqual(a["se"], (1 / 84 + 1 / 68 - 2 / 240) ** 0.5)

    def test_paired_binomial(self):
        a = estimate("paired_binary")
        x, y = [g[1] for g in a["groups"]]
        self.assertAlmostEqual(a["p"], binomtest(x, x + y, 0.5).pvalue)
        self.assertAlmostEqual(a["estimate"], x / y)

    def test_direct_rate_and_panel(self):
        b, s = sample("rate")
        df = load(b, "csv").astype(float)
        rate = df.groupby("x").y.sum() / df.groupby("x").offset.sum()
        self.assertAlmostEqual(estimate("rate")["estimate"], rate[1] / rate[0])
        b, s = sample("panel")
        df = load(b, "csv").astype(float)
        slopes = [np.polyfit(z.wave, z.y, 1)[0] for _, z in df.groupby("x")]
        self.assertAlmostEqual(estimate("panel")["estimate"], slopes[1] - slopes[0])

    def test_protocol_holds(self):
        b, s = sample("cohort")
        for change in [
            dict(sampling="survey"),
            dict(independent=False),
            dict(confirmed=False),
            dict(complete_followup=False),
            dict(design="competing"),
            dict(adjust=["x"]),
            dict(adjust=["id"]),
            dict(design="matched"),
        ]:
            with self.assertRaises(ValueError):
                plan(b, "csv", dict(s, **change))
        for d, col, v in [
            ("cohort", "id", 1),
            ("cross", "y", 2),
            ("rate", "offset", 0),
            ("survival", "time", -1),
            ("rate", "y", 0.1),
            ("paired", "wave", 1),
            ("panel", "x", 1),
        ]:
            b, s = sample(d)
            df = load(b, "csv")
            df.at[0, col] = str(v)
            with self.assertRaises(ValueError):
                compute(raw(df), plan(raw(df), "csv", s))

    def test_missing_code(self):
        b, s = sample("continuous")
        df = load(b, "csv")
        df.loc[5, "age"] = "-9"
        s.update(adjust=["age"], special_codes={"age": [-9]})
        with self.assertRaises(ValueError):
            plan(raw(df), "csv", s)
        s["missing"] = "complete"
        self.assertEqual(plan(raw(df), "csv", s)["flow"]["removed"], 1)

    def test_ambiguous(self):
        self.assertEqual(candidates("研究关联"), [])
        self.assertEqual(candidates("匹配病例对照"), [])
        self.assertEqual(candidates("非匹配病例对照"), ["case_control"])
        self.assertEqual(candidates("复杂抽样横断面"), [])
        self.assertEqual(candidates("比较两组人时发生率比"), ["rate"])
        self.assertEqual(candidates("固定队列生存分析"), ["survival"])
        self.assertEqual(candidates("配对前后"), ["paired", "paired_binary"])

    def test_bad_schema(self):
        for data in (b"a,b,b\n1,1,2", b"a,b\n1,2,3", b" a ,a\n1,2"):
            with self.assertRaises(ValueError):
                load(data, "csv")

    def test_partial_support_and_separation(self):
        b, s = sample("case_control")
        df = load(b, "csv")
        df["separated"] = df.y
        s["adjust"] = ["separated"]
        with self.assertRaises(ValueError):
            compute(raw(df), plan(raw(df), "csv", s))

    def test_fixture_tamper(self):
        b, s = sample("survival")
        with self.assertRaises(ValueError):
            compute(b + b"\n", plan(b, "csv", s))

    def test_no_snippet_in_mcp(self):
        server = VPassMCPServer()
        server.handle_jsonrpc(dict(jsonrpc="2.0", id=0, method="initialize", params={
            "protocolVersion":"2025-11-25", "clientInfo":{"name":"test","version":"1"}, "capabilities":{}
        }))
        server.handle_jsonrpc(dict(jsonrpc="2.0", method="notifications/initialized"))
        x = server.handle_jsonrpc(
            dict(
                jsonrpc="2.0", id=1, method="tools/call",
                params=dict(name="suggest_method", arguments={"query": "病例对照"})
            )
        )
        self.assertIn("OR", str(x))
        self.assertNotIn("snippet", str(x))


class Boundaries(unittest.TestCase):
    def test_research(self):
        with tempfile.TemporaryDirectory() as td:
            keys = init_auth(Path(td))
            with TestClient(create_app(Path(td), "research")) as c:

                def req(url, payload, role="analyst"):
                    return c.post(
                        "/api/lab/" + url, json=payload, headers={"Authorization": "Bearer " + keys[role]}
                    )

                self.assertEqual(c.post("/api/lab/status", json={}).status_code, 403)
                self.assertEqual(req("demo", {"q": "cohort"}).status_code, 403)
                b, s = sample("cohort")
                df = load(b, "csv")
                df["PRIVATE_HEADER"] = "TEST_PRIVATE_VALUE"
                res = c.post(
                    "/api/lab/file",
                    content=raw(df),
                    headers={"Authorization": "Bearer " + keys["analyst"], "X-File-Type": "csv"},
                )
                self.assertEqual(res.status_code, 200)
                self.assertNotIn("TEST_PRIVATE_VALUE", res.text)
                j = req("propose", dict(sha=res.json()["sha"], fmt="csv", spec=s)).json()
                for role, key in [("reviewer", "plan_hash"), ("signer", "result_hash")]:
                    self.assertEqual(req("report", dict(jid=j["id"])).status_code, 403)
                    vote = dict(jid=j["id"], stage=j["stage"], binding=j[key])
                    self.assertEqual(req("gate", vote).status_code, 403)
                    self.assertEqual(req("gate", dict(vote, binding="bad"), role).status_code, 409)
                    j = req("gate", vote, role).json()
                self.assertEqual(j["stage"], "SIGNED")
                self.assertEqual(req("verify", dict(jid=j["id"])).status_code, 200)
                for action in ["report", "brief", "numbers"]:
                    res = req(action, dict(jid=j["id"]))
                    self.assertEqual(res.status_code, 200)
                    self.assertNotIn("PRIVATE_HEADER", res.text)
                    self.assertNotIn("TEST_PRIVATE_VALUE", res.text)
                with c.app.state.service.txn() as con:
                    con.execute("update lab_input set data=x'0000'")
                self.assertEqual(req("verify", dict(jid=j["id"])).status_code, 409)

    def test_history_mac(self):
        with tempfile.TemporaryDirectory() as td:
            init_auth(Path(td))
            s = StudyService(td, "research")
            lab = Lab(s)
            b, spec = sample("cross")
            f = lab.add("analyst", b, "csv")
            j = lab.propose("analyst", f["sha"], "csv", spec)
            with s.txn() as c:
                c.execute("update lab_events set body='{}'")
            with self.assertRaises(Conflict):
                lab.history()


class MultiStudy(unittest.TestCase):
    def test_cross_database_comparison(self):
        from vpass.agent.report import comparison

        with tempfile.TemporaryDirectory() as td:
            init_auth(Path(td))
            lab = Lab(StudyService(td, "research"))
            records = []
            for ix, db in enumerate(["mimic", "eicu"]):
                b, s = sample("cohort")
                s["source"] = db
                df = load(b, "csv")
                if ix:
                    df.loc[0, "y"] = str(1 - int(df.loc[0, "y"]))
                f = lab.add("analyst", raw(df), "csv")
                j = lab.propose("analyst", f["sha"], "csv", s)
                for role, binding in [("reviewer", "plan_hash"), ("signer", "result_hash")]:
                    j = lab.gate(role, j["id"], j["stage"], j[binding])
                records.append(lab.verified(j["id"]))
            page = comparison(records)
            self.assertIn("MIMIC", page)
            self.assertIn("EICU", page)
            self.assertNotIn("PRIVATE_HEADER", page)
            with self.assertRaises(ValueError):
                comparison([records[0], records[0]])
            records[0]["plan"]["spec"]["unit"] = "人天"
            with self.assertRaises(ValueError):
                comparison(records)

    def test_question_mismatch(self):
        b, s = sample("cohort")
        for q in ["病例对照研究", "纵向二分类资料", "复杂抽样调查"]:
            with self.assertRaises(ValueError):
                plan(b, "csv", dict(s, question=q))
