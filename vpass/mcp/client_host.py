"""Local diagnostic only. Preserve Windows executable paths as argument arrays."""

import json, subprocess, sys


class ExternalMCPClientHost:
    def __init__(self, timeout_sec=30.0):
        self.timeout_sec = timeout_sec

    def probe_server_tools(self, transport="stdio", endpoint_or_cmd=None):
        cmd = [sys.executable, "-m", "vpass.cli", "mcp-stdio"]
        if transport != "stdio" or endpoint_or_cmd not in (None, cmd, " ".join(cmd)):
            raise PermissionError("只允许内置 MCP 子进程")
        lines = [
            json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": {}})
            for i, method in enumerate(("initialize", "tools/list"), 1)
        ]
        p = subprocess.run(
            cmd,
            input="\n".join(lines) + "\n",
            text=True,
            capture_output=True,
            encoding="utf-8",
            timeout=self.timeout_sec,
            check=True,
        )
        tools = json.loads(p.stdout.splitlines()[-1])["result"]["tools"]
        return dict(ok=True, tools=tools, tools_count=len(tools))
