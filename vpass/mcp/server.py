"""Read-only local MCP over UTF-8 stdio. No project, approval, shell or network tools."""

import json
import sys
from copy import deepcopy
from vpass import __version__
from vpass.agent.plan import candidates, routes, ROUTES
from vpass.skills_library.registry import list_skills, route_study
from vpass.workflow.service import resolve_query, VACCINES, OUTCOMES

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2024-11-05")
PREFIX = "io.modelcontextprotocol/"
INFO = {"name": "v-pass-local", "version": __version__}
MAX_BYTES = 65536


def tool(name, description, **props):
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "required": list(props),
            "properties": props,
            "additionalProperties": False,
        },
    }


def query(limit):
    return {"type": "string", "minLength": 2, "maxLength": limit}


TOOLS = {
    t["name"]: t
    for t in (
        tool("list_definitions", "查看内置疫苗与结局编码"),
        tool("draft_question", "解析无个案信息的单项疫苗问题，返回供审核的草稿", query=query(180)),
        tool("suggest_method", "按研究设计返回候选方法，未能判定时返回空列表", query=query(80)),
        tool("locate_method", "在内置审定索引中定位方法，限公开的文档编号和参考页码", query=query(80)),
        tool("list_skills", "内置技能版本、指纹和已绑定的只读能力"),
        tool(
            "route_study",
            "按预设编码规划单项疫苗研究，无项目访问或审核能力",
            vaccine_id={"type": "string", "enum": sorted(VACCINES)},
            outcome_id={"type": "string", "enum": sorted(OUTCOMES)},
        ),
    )
}


def valid_arguments(name, arguments):
    props = TOOLS[name]["inputSchema"]["properties"]
    if not isinstance(arguments, dict) or arguments.keys() != props.keys():
        return False
    for k, v in arguments.items():
        spec = props[k]
        if not isinstance(v, str) or not v.isprintable():
            return False
        if "enum" in spec:
            if v not in spec["enum"]:
                return False
        elif not (spec["minLength"] <= len(v.strip()) and len(v) <= spec["maxLength"]):
            return False
    return True


def invoke(name, args):
    """Closed dispatch over validated inputs. Never echo free text or local filenames."""
    if name == "list_definitions":
        return {"vaccines": VACCINES, "outcomes": OUTCOMES}
    if name == "list_skills":
        return list_skills()
    if name == "route_study":
        return route_study(**args)
    if name == "draft_question":
        plan = resolve_query(args["query"])
        route = route_study(plan["vaccine_id"], plan["outcome_id"])
        return dict(plan, route=route)
    ids = candidates(args["query"])
    if name == "suggest_method":
        return [dict(routes()[k], design=k) for k in ids]
    if name == "locate_method":
        q = args["query"].lower()
        # Use curated, distributable pointers only. Private books, hits and metadata stay in /lab.
        keys = [k for k, v in routes().items() if k in ids or q in (k, v["metric"].lower()) or v["term"] in q]
        return [{"design": k, "doc": ROUTES[k][5], "page": ROUTES[k][6]} for k in keys]
    raise ValueError("工具未注册")


def error(rid, code, message, **data):
    e = {"code": code, "message": message}
    if data:
        e["data"] = data
    return {"jsonrpc": "2.0", "id": rid, "error": e}


def valid_info(info):
    return isinstance(info, dict) and all(
        isinstance(info.get(k), str) and 0 < len(info[k]) <= 256 for k in ("name", "version")
    )


def call(p):
    name = p.get("name")
    if set(p) - {"arguments", "name"} or not isinstance(name, str) or name not in TOOLS:
        raise ValueError("未知工具或无效参数")
    args = p.get("arguments", {})
    if not isinstance(args, dict):
        raise ValueError("工具参数必须为对象")
    if not valid_arguments(name, args):
        return {
            "content": [{"type": "text", "text": "请按工具声明提供全部必需参数，不得附加其他字段。"}],
            "isError": True,
        }
    try:
        value = invoke(name, args)
    except ValueError:
        return {
            "content": [{"type": "text", "text": "无法形成可用方案，请核对预设编码、研究条件和技能状态。"}],
            "isError": True,
        }
    return {
        "content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False, allow_nan=False)}],
        "isError": False,
    }


def unique_object(items):
    out = dict(items)
    if len(items) != len(out):
        raise ValueError()
    return out


def reject_constant(value):
    raise ValueError()


class VPassMCPServer:
    def __init__(self, data_dir=None):
        self.version = None
        self.ready = False

    def handle_jsonrpc(self, req):
        if (
            not isinstance(req, dict)
            or req.get("jsonrpc") != "2.0"
            or not isinstance(req.get("method"), str)
            or not req["method"]
            or set(req) - {"jsonrpc", "id", "method", "params"}
        ):
            return error(None, -32600, "Invalid Request")
        method = req["method"]
        p = req.get("params", {})
        if "id" not in req:
            if (
                method == "notifications/initialized"
                and self.version
                and isinstance(p, dict)
                and not set(p) - {"_meta"}
                and isinstance(p.get("_meta", {}), dict)
            ):
                self.ready = True
            return None
        rid = req["id"]
        if type(rid) not in (str, int):
            return error(None, -32600, "Invalid Request")
        if not isinstance(p, dict) or not isinstance(p.get("_meta", {}), dict):
            return error(rid, -32602, "Invalid params")
        p = dict(p)
        meta = p.pop("_meta", {})
        modern = PREFIX + "protocolVersion" in meta
        try:
            if modern:
                ver = meta[PREFIX + "protocolVersion"]
                if not isinstance(ver, str) or not ver or len(ver) > 32:
                    raise ValueError()
                if ver != MODERN:
                    return error(
                        rid,
                        -32022,
                        "Unsupported protocol version",
                        requested=ver,
                        supported=[MODERN, *LEGACY],
                    )
                if not isinstance(meta.get(PREFIX + "clientCapabilities"), dict) or (
                    PREFIX + "clientInfo" in meta and not valid_info(meta[PREFIX + "clientInfo"])
                ):
                    raise ValueError()
            elif method == "initialize":
                if (
                    self.version is not None
                    or set(p) != {"protocolVersion", "clientInfo", "capabilities"}
                    or not valid_info(p["clientInfo"])
                    or not isinstance(p["capabilities"], dict)
                ):
                    raise ValueError()
                ver = p["protocolVersion"]
                if not isinstance(ver, str) or not ver or len(ver) > 32:
                    raise ValueError()
                self.version = ver if ver in LEGACY else LEGACY[0]
                return {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": {
                        "protocolVersion": self.version,
                        "capabilities": {"tools": {}},
                        "serverInfo": dict(INFO),
                    },
                }
            elif method == "server/discover" or any(k.startswith(PREFIX + "client") for k in meta):
                raise ValueError()
            elif not self.ready and method != "ping":
                return error(rid, -32602, "Initialize the session or supply protocol metadata")
            if method == "server/discover" and modern:
                if p:
                    raise ValueError()
                result = {"supportedVersions": [MODERN, *LEGACY], "capabilities": {"tools": {}}}
            elif method == "ping":
                if p:
                    raise ValueError()
                result = {}
            elif method == "tools/list":
                if p:
                    raise ValueError()
                result = {"tools": deepcopy(list(TOOLS.values()))}
            elif method == "tools/call":
                result = call(p)
            else:
                return error(rid, -32601, "Method not found")
            if modern:
                result.update(resultType="complete", _meta={PREFIX + "serverInfo": dict(INFO)})
            return {"jsonrpc": "2.0", "id": rid, "result": result}
        except ValueError:
            return error(rid, -32602, "Invalid params")
        except Exception:
            return error(rid, -32603, "Internal error")

    def serve_stdio(self):
        inp = getattr(sys.stdin, "buffer", sys.stdin)
        while line := inp.readline(MAX_BYTES + 1):
            try:
                if len(line) > MAX_BYTES:
                    while line and not line.endswith(b"\n" if isinstance(line, bytes) else "\n"):
                        line = inp.readline(MAX_BYTES + 1)
                    raise ValueError()
                if isinstance(line, bytes):
                    line = line.decode("utf8")
                req = json.loads(line, object_pairs_hook=unique_object, parse_constant=reject_constant)
                resp = self.handle_jsonrpc(req)
            except (ValueError, RecursionError):
                resp = error(None, -32700, "Parse error")
            if resp is not None:
                print(json.dumps(resp, ensure_ascii=True, allow_nan=False), flush=True)
