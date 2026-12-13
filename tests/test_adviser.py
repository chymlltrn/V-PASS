"""Contract fixtures, never live AI providers."""

import json
import unittest

import httpx

from vpass.llm.gateway import Adviser, MAX_RESPONSE

OK = '{"priority":"EP02"}'


def chat(text=OK, **extra):
    return {"choices": [{"finish_reason": "stop", "message": dict(content=text, **extra)}]}


def answer(provider):
    if provider == "ollama":
        return dict(message=dict(content=OK), done=True)
    if provider == "responses":
        return dict(
            status="completed", output=[dict(type="message", content=[dict(type="output_text", text=OK)])]
        )
    if provider == "anthropic":
        return dict(stop_reason="end_turn", content=[dict(type="text", text=OK)])
    return chat()


class Contracts(unittest.TestCase):
    def test_providers(self):
        for provider, endpoint in {
            "openai": "https://api.openai.com/v1/chat/completions",
            "responses": "https://api.openai.com/v1/responses",
            "anthropic": "https://api.anthropic.com/v1/messages",
            "deepseek": "https://api.deepseek.com/chat/completions",
            "ollama": "http://127.0.0.1:11434/api/chat",
            "compatible": "http://127.0.0.1:8000/v1/chat/completions",
        }.items():
            with self.subTest(provider=provider):

                def reply(req):
                    self.assertEqual(str(req.url), endpoint)
                    body = json.loads(req.content)
                    self.assertNotIn("FAKE_TOKEN", req.content.decode())
                    if provider == "anthropic":
                        self.assertEqual(req.headers["x-api-key"], "FAKE_TOKEN")
                        self.assertIn("system", body)
                    if provider in ("openai", "responses"):
                        self.assertIs(body["store"], False)
                    packet = json.loads(
                        body["input"] if provider == "responses" else body["messages"][-1]["content"]
                    )
                    self.assertEqual(
                        set(packet),
                        {"design", "audience", "age_filter", "sex_filter", "date_filter", "allowed"},
                    )
                    self.assertIs(packet["age_filter"], True)
                    return httpx.Response(200, json=answer(provider))

                a = Adviser(
                    provider,
                    "fixture",
                    key="FAKE_TOKEN",
                    allow_remote_demo=True,
                    transport=httpx.MockTransport(reply),
                )
                result = a.advise("demo", "COHORT_TTE", "technical", age=True)
                self.assertEqual((result["status"], result["priority"]), ("applied", "EP02"))
                self.assertNotIn("FAKE_TOKEN", str(result) + repr(a))

    def test_no_untrusted_network(self):
        transport = httpx.MockTransport(lambda r: self.fail("outbound request"))
        for provider in ("deepseek", "openai", "anthropic", "responses"):
            for mode, opt_in in (("demo", False), ("research", True)):
                a = Adviser(provider, "fixture", key="token", allow_remote_demo=opt_in, transport=transport)
                self.assertEqual(a.advise(mode, "SCCS", "all")["status"], "blocked")
        for url in (
            "http://localhost:1",
            "https://evil.invalid",
            "http://127.0.0.1:3000@evil.invalid",
            "http://127.0.0.1:99999",
            "http://127.0.0.1:3000/path",
        ):
            a = Adviser("compatible", "fixture", url, transport=transport)
            self.assertIn(a.advise("research", "SCCS", "all")["status"], ("blocked", "invalid_config"))
        with self.assertRaises(ValueError):
            Adviser().advise("demo", "SCCS", "all", age="patient")

    def test_rejects_unsafe_completion(self):
        for body in [
            chat('{"priority":"EP02","hr":0.2}'),
            chat('{"priority":"MS02","priority":"EP02"}'),
            chat('{"priority":"IPTW"}'),
            chat(tool_calls=[{"name": "approve"}]),
            chat("签发"),
            {},
            None,
            chat("x" * MAX_RESPONSE),
        ]:
            a = Adviser(
                "compatible",
                "fixture",
                transport=httpx.MockTransport(lambda req: httpx.Response(200, json=body)),
            )
            result = a.advise("research", "SCCS", "technical")
            self.assertEqual((result["status"], result["priority"]), ("invalid_response", "SCCS"))

    def test_unavailable_fallback(self):
        for handler in (
            lambda req: httpx.Response(302, headers={"location": "https://example.invalid"}),
            lambda req: httpx.Response(503),
            self.timeout,
        ):
            a = Adviser("ollama", "fixture", transport=httpx.MockTransport(handler))
            result = a.advise("research", "COHORT_TTE", "technical")
            self.assertEqual((result["status"], result["priority"]), ("unavailable", "IPTW"))

    @staticmethod
    def timeout(req):
        raise httpx.ReadTimeout("fixture")
