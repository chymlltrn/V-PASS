"""Offline stdio MCP. Deliberately has no study data or approval capabilities."""

import json, sys
from vpass import __version__
from vpass.agent.plan import candidates, routes
from vpass.library.search import search
from vpass.workflow.service import resolve_query, VACCINES, OUTCOMES


class VPassMCPServer:
    def __init__(self, data_dir=None):
        self._tools = [
            {
                "name": name,
                "description": description,
                "inputSchema": {
                    "type": "object",
                    "required": ["query"],
                    "properties": {"query": {"type": "string", "minLength": 2, "maxLength": 80}},
                    "additionalProperties": False,
                },
            }
            for name, description in [
                ("suggest_method", "推荐统计设计和效应量，须人工审核"),
                ("locate_method", "定位本地统计教材，只返回出处和页码"),
            ]
        ] + [
            {
                "name": "list_definitions",
                "description": "列出预设的暴露与结局编码",
                "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            },
            {
                "name": "draft_question",
                "description": "仅从研究问题提取候选组合，不执行分析",
                "inputSchema": {
                    "type": "object",
                    "required": ["query"],
                    "properties": {"query": {"type": "string"}},
                    "additionalProperties": False,
                },
            },
        ]

    def handle_jsonrpc(self, req):
        if not isinstance(req, dict) or "id" not in req:
            return None
        out = {"jsonrpc": "2.0", "id": req["id"]}
        method = req.get("method")
        try:
            if method == "initialize":
                r = {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "v-pass-local", "version": __version__},
                }
            elif method == "ping":
                r = {}
            elif method == "tools/list":
                r = {"tools": self._tools}
            elif method == "tools/call":
                p = req["params"]
                if p["name"] in ("suggest_method", "locate_method"):
                    q = p["arguments"]["query"]
                    if not isinstance(q, str) or not 2 <= len(q) <= 80:
                        raise ValueError()
                    if p["name"] == "suggest_method":
                        data = [routes()[k] for k in candidates(q)]
                    else:
                        data = [
                            {k: h[k] for k in ("name", "page", "sha", "mode")} for h in search(q, "core", 5)
                        ]
                elif p["name"] == "list_definitions":
                    data = {"vaccines": VACCINES, "outcomes": OUTCOMES}
                elif p["name"] == "draft_question":
                    data = resolve_query(p["arguments"]["query"])
                else:
                    raise ValueError()
                r = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}]}
            else:
                raise ValueError()
            out["result"] = r
        except (ValueError, KeyError, TypeError, AttributeError):
            out["error"] = {"code": -32602, "message": "无法识别或未授权的操作"}
        return out

    def serve_stdio(self):
        for line in sys.stdin:
            try:
                resp = self.handle_jsonrpc(json.loads(line))
            except ValueError:
                resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid JSON"}}
            if resp is not None:
                print(json.dumps(resp), flush=True)
