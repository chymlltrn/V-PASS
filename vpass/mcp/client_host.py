"""A closed client for the bundled V-PASS stdio server. No arbitrary processes or endpoints."""

import json
import os
from pathlib import Path
import subprocess
import sys
from .server import INFO, MODERN, PREFIX, TOOLS, reject_constant, unique_object, valid_arguments


def _decode(text):
    return json.loads(text, object_pairs_hook=unique_object, parse_constant=reject_constant)


def _request(rid, method, **fields):
    meta = {
        PREFIX + "protocolVersion": MODERN,
        PREFIX + "clientInfo": dict(INFO),
        PREFIX + "clientCapabilities": {},
    }
    return dict(jsonrpc="2.0", id=rid, method=method, params=dict(_meta=meta, **fields))


class ExternalMCPClientHost:
    def __init__(self, timeout_sec=30.0):
        if type(timeout_sec) not in (int, float) or not 0 < timeout_sec <= 300:
            raise ValueError("无效超时")
        self.timeout_sec = timeout_sec

    def _run(self, tool=None, arguments=None):
        # Independent modern requests, framed separately. The child has no study token.
        reqs = [_request(1, "server/discover"), _request(2, "tools/list")]
        if tool is not None:
            reqs.append(_request(3, "tools/call", name=tool, arguments=arguments))
        root = Path(__file__).resolve().parents[2]
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in (
                "SYSTEMROOT",
                "WINDIR",
                "COMSPEC",
                "PATH",
                "PATHEXT",
                "HOME",
                "USERPROFILE",
                "LOCALAPPDATA",
                "APPDATA",
                "TEMP",
                "TMP",
                "TMPDIR",
                "VIRTUAL_ENV",
                "CONDA_PREFIX",
                "LANG",
                "LC_ALL",
            )
        }
        if (root / "vendor").is_dir():
            env["PYTHONPATH"] = str(root / "vendor")
        env.update(PYTHONUTF8="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
        try:
            proc = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", "-m", "vpass.cli", "mcp-stdio"],
                cwd=root,
                env=env,
                input="".join(json.dumps(r) + "\n" for r in reqs),
                text=True,
                encoding="utf-8",
                capture_output=True,
                timeout=self.timeout_sec,
                check=True,
            )
            lines = proc.stdout.splitlines()
            if len(lines) != len(reqs):
                raise ValueError()
            results = {}
            for line in lines:
                response = _decode(line)
                rid = response["id"]
                if (
                    type(rid) is not int
                    or rid in results
                    or response.get("jsonrpc") != "2.0"
                    or "error" in response
                ):
                    raise ValueError()
                result = response["result"]
                if (
                    result.get("resultType") != "complete"
                    or result.get("_meta", {}).get(PREFIX + "serverInfo") != INFO
                ):
                    raise ValueError()
                results[rid] = result
            if MODERN not in results[1]["supportedVersions"] or "tools" not in results[1]["capabilities"]:
                raise ValueError()
            tools = results[2]["tools"]
            if len(tools) != len(TOOLS) or {t["name"]: t for t in tools} != TOOLS:
                raise ValueError()
            if tool is None:
                return dict(ok=True, tools=tools, tools_count=len(tools), protocolVersion=MODERN)
            result = results[3]
            if (
                result["isError"] is not False
                or len(result["content"]) != 1
                or result["content"][0]["type"] != "text"
            ):
                raise ValueError()
            value = _decode(result["content"][0]["text"])
            if tool in ("suggest_method", "locate_method", "list_skills"):
                if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
                    raise ValueError()
            elif not isinstance(value, dict):
                raise ValueError()
            return value
        except (
            ValueError,
            AttributeError,
            IndexError,
            KeyError,
            RecursionError,
            TypeError,
            subprocess.SubprocessError,
            OSError,
        ):
            raise ValueError("内置 MCP 工具未能完成。请检查参数、安装或超时设置。") from None

    def probe_server_tools(self, transport="stdio", endpoint_or_cmd=None):
        cmd = [sys.executable, "-m", "vpass.cli", "mcp-stdio"]
        if transport != "stdio" or endpoint_or_cmd not in (None, cmd, " ".join(cmd)):
            raise PermissionError("只允许内置 MCP 子进程")
        return self._run()

    def call_tool(self, name, arguments=None):
        if not isinstance(name, str) or name not in TOOLS:
            raise PermissionError("未注册的 MCP 工具")
        args = {} if arguments is None else arguments
        if not valid_arguments(name, args):
            raise ValueError("MCP 工具参数无效")
        return self._run(name, args)
