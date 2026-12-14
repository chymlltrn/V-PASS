"""Optional checklist adviser. The caller cannot supply prompts, URLs or tool calls."""

from dataclasses import dataclass, field
import hashlib
import json
import os
import re
from urllib.parse import urlsplit

from vpass.kb.evidence import selected_rules

OFFICIAL = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "responses": "https://api.openai.com/v1/responses",
    "deepseek": "https://api.deepseek.com/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/messages",
}
LOCAL = {"llamacpp": "/v1/chat/completions", "ollama": "/api/chat", "compatible": "/v1/chat/completions"}
AUDIENCES = {"all": "综合", "policy": "决策简报", "cdc": "疾控报告", "technical": "统计技术报告"}
PROMPT = (
    "Choose the single most important review check for this study design and audience. "
    "Return only a JSON object with one key priority containing an allowed rule ID. "
    "Do not generate results, new checks or tool calls."
)
MAX_RESPONSE = 65536


def plan_question(query: str) -> dict:
    from vpass.workflow.service import resolve_query

    return resolve_query(query)


def _object(pairs):
    if len(pairs) != len(dict(pairs)):
        raise ValueError("重复键")
    return dict(pairs)


def unpack(body):
    return json.loads(body, object_pairs_hook=_object)


@dataclass(frozen=True)
class Adviser:
    provider: str = "offline"
    model: str = ""
    endpoint: str = field(default="", repr=False)
    key: str = field(default="", repr=False)
    allow_remote_demo: bool = False
    transport: object = field(default=None, repr=False, compare=False)

    @classmethod
    def configured(cls):
        provider = os.getenv("VPASS_MODEL_PROVIDER", "offline").strip().lower()
        if provider == "offline":
            return cls()
        return cls(
            provider,
            os.getenv("VPASS_MODEL_NAME", ""),
            os.getenv("VPASS_MODEL_ENDPOINT", ""),
            os.getenv("VPASS_MODEL_KEY", ""),
            os.getenv("VPASS_ALLOW_REMOTE_DEMO") == "1",
        )

    def _target(self, mode):
        if mode not in ("demo", "research") or not re.fullmatch(
            r"[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,127}", self.model
        ):
            raise ValueError
        if self.key and not re.fullmatch(r"[!-~]{1,4096}", self.key):
            raise ValueError
        if self.provider in OFFICIAL:
            if mode != "demo" or not self.allow_remote_demo or not self.key or self.endpoint:
                raise PermissionError
            return OFFICIAL[self.provider]
        if self.provider not in LOCAL:
            raise ValueError
        if "cloud" in self.model.lower():
            raise PermissionError
        default = "http://127.0.0.1:11434" if self.provider == "ollama" else "http://127.0.0.1:8000"
        url = (self.endpoint or default).rstrip("/")
        if (
            not re.fullmatch(r"http://(?:127\.0\.0\.1|\[::1\]):[1-9][0-9]{0,4}", url)
            or not urlsplit(url).port
        ):
            raise PermissionError
        return url + LOCAL[self.provider]

    def status(self, mode):
        if self.provider == "offline":
            return "offline"
        try:
            self._target(mode)
            return "configured"
        except PermissionError:
            return "blocked"
        except (ValueError, TypeError):
            return "invalid_config"

    def _request(self, packet):
        msg = [{"role": "system", "content": PROMPT}, {"role": "user", "content": packet}]
        headers = {}
        payload = {"model": self.model, "messages": msg, "stream": False}
        if self.provider == "anthropic":
            headers = {"x-api-key": self.key, "anthropic-version": "2023-06-01"}
            payload.update(system=PROMPT, messages=msg[1:], max_tokens=256)
        else:
            if self.key:
                headers["Authorization"] = "Bearer " + self.key
            if self.provider == "responses":
                payload = dict(
                    model=self.model, instructions=PROMPT, input=packet, max_output_tokens=512, store=False
                )
            elif self.provider == "llamacpp":
                payload.update(
                    temperature=0,
                    seed=1214,
                    max_tokens=48,
                    response_format={
                        "type": "json_schema",
                        "json_schema": {
                            "name": "review",
                            "schema": {
                                "type": "object",
                                "properties": {
                                    "priority": {
                                        "type": "string",
                                        "enum": list(json.loads(packet)["allowed"]),
                                    }
                                },
                                "required": ["priority"],
                                "additionalProperties": False,
                            },
                        },
                    },
                )
            elif self.provider == "ollama":
                payload.update(format="json", options={"num_predict": 256})
            elif self.provider == "openai":
                payload.update(max_completion_tokens=512, store=False)
            else:
                payload["max_tokens"] = 512
        return headers, payload

    def _decode(self, value):
        if self.provider == "anthropic":
            if (
                value.get("stop_reason") != "end_turn"
                or len(value["content"]) != 1
                or value["content"][0]["type"] != "text"
            ):
                raise ValueError
            text = value["content"][0]["text"]
        elif self.provider == "responses":
            items = [v for v in value["output"] if v["type"] != "reasoning"]
            if value.get("status") != "completed" or len(items) != 1 or items[0]["type"] != "message":
                raise ValueError
            blocks = items[0]["content"]
            if len(blocks) != 1 or blocks[0]["type"] != "output_text":
                raise ValueError
            text = blocks[0]["text"]
        else:
            if self.provider == "ollama":
                if value.get("done") is not True or value.get("done_reason", "stop") != "stop":
                    raise ValueError
                item = value["message"]
            else:
                choices = value["choices"]
                if len(choices) != 1 or choices[0]["finish_reason"] != "stop":
                    raise ValueError
                item = choices[0]["message"]
            if item.get("tool_calls") or item.get("function_call") or item.get("refusal"):
                raise ValueError
            text = item["content"]
        parsed = unpack(text)
        if (
            not isinstance(parsed, dict)
            or set(parsed) != {"priority"}
            or not isinstance(parsed["priority"], str)
        ):
            raise ValueError
        return parsed["priority"]

    def advise(self, mode, design, audience, *, age=False, sex=False, dates=False):
        if (
            design not in ("SCCS", "COHORT_TTE")
            or audience not in AUDIENCES
            or any(type(v) is not bool for v in (age, sex, dates))
        ):
            raise ValueError("无效的复核条件")
        rules = {r["id"]: r["theme"] for r in selected_rules(design)}
        default = {
            "policy": "MS02",
            "cdc": "SCCS" if design == "SCCS" else "EP01",
            "technical": "SCCS" if design == "SCCS" else "IPTW",
        }.get(audience, next(iter(rules)))
        # This closed schema has no field for free text, study codes, exact filters, IDs or results.
        packet = json.dumps(
            dict(
                design=design,
                audience=audience,
                age_filter=age,
                sex_filter=sex,
                date_filter=dates,
                allowed=rules,
            ),
            ensure_ascii=False,
            sort_keys=True,
        )
        status = self.status(mode)
        provider = self.provider if self.provider in (*OFFICIAL, *LOCAL, "offline") else "unknown"
        result = dict(
            provider=provider,
            status=status,
            priority=default,
            request_sha256=hashlib.sha256((PROMPT + packet).encode()).hexdigest(),
        )
        if status != "configured":
            return result
        import httpx

        result["model_sha256"] = hashlib.sha256(self.model.encode()).hexdigest()
        try:
            headers, payload = self._request(packet)
            with httpx.Client(
                timeout=httpx.Timeout(10, connect=3),
                trust_env=False,
                follow_redirects=False,
                transport=self.transport,
            ) as client:
                with client.stream("POST", self._target(mode), headers=headers, json=payload) as response:
                    response.raise_for_status()
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        if len(body) + len(chunk) > MAX_RESPONSE:
                            raise ValueError
                        body.extend(chunk)
            priority = self._decode(unpack(bytes(body)))
            if priority not in rules:
                raise ValueError
            result.update(status="applied", priority=priority)
        except httpx.HTTPError:
            result["status"] = "unavailable"
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError, UnicodeError):
            result["status"] = "invalid_response"
        return result
