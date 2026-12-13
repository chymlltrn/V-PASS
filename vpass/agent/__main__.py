"""Local read-only discovery and protocol checks. No implicit signing or automatic data export."""

import json, argparse, sys
from pathlib import Path
from .plan import load, profile, candidates, plan, FORMATS, routes
from vpass.library.search import status, search, dictionary
from vpass.workflow.service import canonical, digest


def cli():
    ap = argparse.ArgumentParser(description="V-PASS 本地方法助手")
    sub = ap.add_subparsers(dest="action", required=True)
    sub.add_parser("status")
    sub.add_parser("methods")
    for key in ["find", "field", "suggest"]:
        z = sub.add_parser(key)
        z.add_argument("term")
        z.add_argument("--scope", default="")
    for key in ["profile", "preflight"]:
        z = sub.add_parser(key)
        z.add_argument("table", type=Path)
        if key == "preflight":
            z.add_argument("protocol", type=Path)
    a = ap.parse_args()
    if a.action == "status":
        result = status()
    elif a.action == "methods":
        result = routes()
    elif a.action == "find":
        result = [{k: v for k, v in h.items() if k != "snippet"} for h in search(a.term, a.scope)]
    elif a.action == "field":
        result = dictionary(a.term, a.scope)
    elif a.action == "suggest":
        result = [routes()[k] for k in candidates(a.term)]
    else:
        fmt = a.table.suffix.lstrip(".").lower()
        if fmt not in FORMATS or a.table.stat().st_size > 96 * 1024**2:
            raise ValueError("请先在域内投影成支持的最小化分析表")
        payload = a.table.read_bytes()
        if a.action == "profile":
            result = profile(load(payload, fmt))
        else:
            p = plan(payload, fmt, json.loads(a.protocol.read_text("utf-8-sig")))
            result = dict(plan=p, sha256=digest(p))
    print(json.dumps(json.loads(canonical(result)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        cli()
    except (ValueError, OSError) as err:
        sys.exit(str(err) if isinstance(err, ValueError) else "请检查本机文件及权限")
