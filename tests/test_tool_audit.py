"""No credentials, project or outside services. Modern and legacy MCP over one local stdio."""

import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from vpass.mcp.client_host import ExternalMCPClientHost
from vpass.mcp.server import INFO, VPassMCPServer, MAX_BYTES, MODERN, PREFIX, TOOLS
from vpass.skills_library.loader import SkillCatalog
from vpass.skills_library.registry import list_skills, route_study


def req(method, params=None, rid=1):
    return dict(jsonrpc="2.0", id=rid, method=method, params={} if params is None else params)


def modern(method, **params):
    return req(
        method, dict(_meta={PREFIX + "clientCapabilities": {}, PREFIX + "protocolVersion": MODERN}, **params)
    )


class Transport(unittest.TestCase):
    def setUp(self):
        self.server = VPassMCPServer()

    def send(self, payload):
        return self.server.handle_jsonrpc(payload)

    def test_legacy_lifecycle(self):
        for version in ("2024-11-05", "2025-06-18", "2025-11-25", "unknown"):
            with self.subTest(version=version):
                self.server = VPassMCPServer()
                params = dict(
                    protocolVersion=version, capabilities={}, clientInfo=dict(name="local", version="1")
                )
                self.assertIn("error", self.send(req("tools/list")))
                start = self.send(req("initialize", params))
                self.assertEqual(
                    start["result"]["protocolVersion"], "2025-11-25" if version == "unknown" else version
                )
                self.assertIn("error", self.send(req("tools/list")))
                self.assertIsNone(self.send(dict(jsonrpc="2.0", method="notifications/initialized")))
                self.assertEqual(len(self.send(req("tools/list"))["result"]["tools"]), 6)
                self.assertIn("error", self.send(req("initialize", params)))
                self.assertEqual(self.send(req("bogus"))["error"]["code"], -32601)
                self.assertIsNone(self.send(dict(jsonrpc="2.0", method="notifications/cancelled")))

    def test_modern_discovery(self):
        result = self.send(modern("server/discover"))["result"]
        self.assertEqual(result["resultType"], "complete")
        self.assertIn(MODERN, result["supportedVersions"])
        self.assertEqual(result["capabilities"], {"tools": {}})
        self.assertIn(PREFIX + "serverInfo", result["_meta"])
        request = modern("tools/list")
        request["params"]["_meta"][PREFIX + "protocolVersion"] = "2099-01-01"
        self.assertEqual(self.send(request)["error"]["code"], -32022)
        request = modern("tools/list")
        del request["params"]["_meta"][PREFIX + "clientCapabilities"]
        self.assertEqual(self.send(request)["error"]["code"], -32602)
        self.assertIn("error", self.send(req("tools/list")))

    def test_protocol_errors_and_tool_errors(self):
        for obj in (
            None,
            [],
            {"method": "ping", "id": 1},
            req("ping", rid=None),
            req("tools/list", rid=True),
        ):
            self.assertEqual(self.send(obj)["error"]["code"], -32600)
        self.assertIn("error", self.send(req("initialize", {})))
        self.assertEqual(self.send(modern("unregistered"))["error"]["code"], -32601)
        self.assertEqual(self.send(modern("tools/call", name="sign"))["error"]["code"], -32602)
        for name, args in [
            ("draft_question", {"query": "流感疫苗和心脑血管事件", "approve": True}),
            ("draft_question", {"query": "暴露原文" * 50}),
            ("suggest_method", {"query": 5}),
            ("list_definitions", {"patient": "暴露原文"}),
            ("route_study", {"vaccine_id": "VAX_FLU", "outcome_id": "OUT_UNKNOWN"}),
            ("route_study", {"vaccine_id": "VAX_FLU"}),
            ("locate_method", {"query": "\n\n"}),
        ]:
            r = self.send(modern("tools/call", name=name, arguments=args))
            self.assertTrue(r["result"]["isError"])
            self.assertNotIn("暴露原文", str(r))

    def test_utf8_stdio_recovery_and_frame_limit(self):
        requests = [
            b"{",
            b"\xff",
            b"[" * (MAX_BYTES + 2),
            b'{"jsonrpc":"2.0","id":1,"method":"ping","method":"tools/list"}',
            b'{"jsonrpc":"2.0","method":"notifications/initialized"}',
            json.dumps(
                modern("tools/call", name="suggest_method", arguments={"query": "病例对照"}),
                ensure_ascii=False,
            ).encode(),
        ]
        raw = io.TextIOWrapper(io.BytesIO(b"\n".join(requests) + b"\n"), encoding="utf8")
        with patch("sys.stdin", raw), patch("sys.stdout", new_callable=io.StringIO) as stream:
            self.server.serve_stdio()
            responses = [json.loads(line) for line in stream.getvalue().splitlines()]
        self.assertEqual(len(responses), 5)
        self.assertTrue(all(r["error"]["code"] == -32700 for r in responses[:4]))
        self.assertIn("OR", str(responses[-1]))

    def test_no_private_kb_or_untrusted_instructions(self):
        with patch("vpass.library.search.search", side_effect=AssertionError("private search attempted")):
            r = self.send(modern("tools/call", name="locate_method", arguments={"query": "病例对照"}))
        text = json.loads(r["result"]["content"][0]["text"])
        self.assertGreater(len(text), 0)
        self.assertEqual(set(text[0]), {"design", "doc", "page"})
        r = self.send(
            modern("tools/call", name="draft_question", arguments={"query": "流感疫苗和心脑血管事件"})
        )
        self.assertTrue(json.loads(r["result"]["content"][0]["text"])["route"]["review_required"])
        listing = self.send(modern("tools/list"))["result"]["tools"]
        self.assertEqual(set(x["name"] for x in listing), set(TOOLS))
        listing[0]["name"] = "altered"
        self.assertNotIn("altered", str(self.send(modern("tools/list"))))

    def test_real_host_routes_without_shell(self):
        host = ExternalMCPClientHost()
        result = host.call_tool("route_study", dict(vaccine_id="VAX_ROTA", outcome_id="OUT_INTUSS"))
        self.assertEqual(result, route_study("VAX_ROTA", "OUT_INTUSS"))
        with patch("subprocess.run") as spawn:
            with self.assertRaises(PermissionError):
                host.call_tool("approval", {})
            with self.assertRaises(PermissionError):
                host.probe_server_tools("http", "https://example.invalid")
            with self.assertRaises(ValueError):
                host.call_tool("list_skills", {"include_private": True})
            spawn.assert_not_called()

    def test_stubbed_unexpected_response_rejected(self):
        host = ExternalMCPClientHost()
        with patch("subprocess.run") as spawn:
            forged = {
                "jsonrpc": "2.0",
                "id": 1,
                "result": {"resultType": "complete", "_meta": {PREFIX + "serverInfo": INFO}},
            }
            spawn.return_value.stdout = (json.dumps(forged) + "\n") * 2
            with self.assertRaises(ValueError):
                host.probe_server_tools()
            self.assertNotIn("VPASS_TOKEN", spawn.call_args.kwargs["env"])
            self.assertFalse(spawn.call_args.kwargs.get("shell", False))


class Catalog(unittest.TestCase):
    def test_supported_vs_reference(self):
        skills = list_skills()
        self.assertNotIn("markdown_full", str(skills))
        self.assertEqual(len(skills), 10)
        refs = {e["name"] for e in skills if e["capability"] == "reference"}
        self.assertIn("maxsprt-treescan-mining", refs)
        for vid, oid, effect, method in [
            ("VAX_ROTA", "OUT_INTUSS", "RI", "window_plan"),
            ("VAX_FLU", "OUT_MACE", "HR", "cohort_plan"),
        ]:
            p = route_study(vid, oid)
            self.assertTrue(p["review_required"])
            self.assertEqual((p["effect"], p["status"]), (effect, "DRAFT"))
            self.assertEqual([s["capability"] for s in p["skills"]], ["codes", "plan", method, "report_plan"])
            self.assertTrue(all(len(s["sha256"]) == 64 for s in p["skills"]))
        with self.assertRaises(ValueError):
            route_study("unknown", "OUT_MACE")
        with patch("vpass.skills_library.registry.list_skills", return_value=[]):
            with self.assertRaises(ValueError):
                route_study("VAX_FLU", "OUT_MACE")

    def test_all_registered_pairs_have_only_reviewable_plans(self):
        from vpass.workflow.service import VACCINES, OUTCOMES

        for vid in VACCINES:
            for oid, outcome in OUTCOMES.items():
                with self.subTest(vaccine=vid, outcome=oid):
                    result = route_study(vid, oid)
                    self.assertEqual(
                        (result["design"], result["status"]), (outcome["default_design"], "DRAFT")
                    )
                    self.assertTrue(result["review_required"])
                    self.assertTrue(all(skill["read_only"] for skill in result["skills"]))

    def test_matching_and_mutation(self):
        cat = SkillCatalog()
        self.assertEqual(cat.match_skills_for_query(""), [])
        self.assertEqual(cat.match_skills_for_query("无关查询甲乙丙丁"), [])
        name = "sccs-scri-surveillance"
        self.assertEqual(cat.match_skills_for_query("SCRI", "stats")[0]["name"], name)
        cat.toggle_skill(name, False)
        self.assertNotIn(name, [r["name"] for r in cat.for_agent("stats")])
        with self.assertRaises(ValueError):
            cat.toggle_skill(name, "false")
        with self.assertRaises(ValueError):
            cat.save_or_update_skill({"name": name, "instructions_body": "custom"})

    def test_custom_document_isolation(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            cat = SkillCatalog(custom_root=p)
            with self.assertRaises(ValueError):
                cat.save_or_update_skill(
                    {"name": "custom", "markdown_full": "---\nname: ../personal\n---\ntext"}
                )
            self.assertEqual(list(p.iterdir()), [])
            row = cat.save_or_update_skill({"name": "custom", "instructions_body": "样例"})
            self.assertFalse(row["is_builtin"])
            self.assertNotIn("custom", [v["name"] for v in list_skills()])
            self.assertEqual(SkillCatalog(custom_root=p).skills["custom"]["sha256"], row["sha256"])
            folder = p / "custom" / "references"
            folder.mkdir()
            (folder / "test.md").write_text("参考说明", encoding="utf8")
            self.assertNotEqual(SkillCatalog(custom_root=p).skills["custom"]["sha256"], row["sha256"])
            (folder / "test.md").write_text("SELECT * FROM person", encoding="utf8")
            with self.assertRaises(ValueError):
                SkillCatalog(custom_root=p)
