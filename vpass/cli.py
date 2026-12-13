"""V-PASS V3.2. Local CLI, no implicit approval or model credential discovery."""

import argparse, csv, json, os, sys, threading, webbrowser
from pathlib import Path
from vpass import __version__
from vpass.workflow.service import StudyService, init_auth, resolve_query, environment
from vpass.data_engine.directory import build_dictionary, search, project_parquet


def cli():
    parser = argparse.ArgumentParser(description="V-PASS V3.2 本地分析工作台")
    parser.add_argument(
        "command",
        choices=(
            "serve",
            "init-project",
            "doctor",
            "mcp-stdio",
            "run",
            "verify",
            "index",
            "search",
            "project",
            "baseline",
            "datasets",
        ),
    )
    parser.add_argument("--mode", choices=("demo", "research"), default="demo")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--port", type=int, default=8773)
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--batch", action="store_true", help="在交叉分析页启动")
    parser.add_argument("--query", "-q")
    parser.add_argument("--dataset")
    parser.add_argument("--id")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--events", type=Path)
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--columns")
    a = parser.parse_args()
    base = (a.data_dir or Path.home() / ".vpass-v3.2" / a.mode).resolve()
    command = a.command
    if command == "mcp-stdio":
        from vpass.mcp.server import VPassMCPServer

        VPassMCPServer().serve_stdio()
        return
    if command == "init-project":
        if a.mode != "research":
            parser.error("初始化研究项目请使用 --mode research")
        if (base / "mode").exists():
            parser.error("需要新的研究目录")
        tokens = init_auth(base)
        print("仅显示一次。请分别交给三位工作人员，不要复制到代码、共享日志或研究报告。")
        for r, k in tokens.items():
            print(r, k)
        return
    if command == "project":
        if not a.input or not a.output or not a.columns:
            parser.error("需要 --input --output --columns")
        print("投影行数", project_parquet(a.input, a.columns.split(","), a.output))
        return
    if command == "serve":
        from vpass.server.app import create_app
        import uvicorn

        app = create_app(base, a.mode)
        url = f"http://127.0.0.1:{a.port}/" + ("batch" if a.batch else "")
        print(f"V-PASS V3.2  {a.mode}  {url}", flush=True)
        if a.open:
            threading.Timer(1, webbrowser.open, args=[url]).start()
        uvicorn.run(app, host="127.0.0.1", port=a.port, access_log=False, proxy_headers=False)
        return
    service = StudyService(base, a.mode)
    if command == "doctor":
        print(
            json.dumps(
                dict(environment=environment(), integrity=service.integrity(), mode=a.mode),
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    role = service.role("analyst" if a.mode == "demo" else os.environ.get("VPASS_TOKEN", ""))
    if command == "datasets":
        r = service.datasets()
    if command == "run":
        if not a.query or not a.dataset:
            parser.error("请提供 --query 和 --dataset")
        p = resolve_query(a.query)
        r = service.propose(role, a.dataset, p["vaccine_id"], p["outcome_id"], p["filters"])
    if command == "verify":
        if not a.id:
            parser.error("请提供 --id")
        r = service.verify(role, a.id)
        if not r["verified"]:
            raise SystemExit("复核失败")
    if command == "baseline":
        from vpass.data_engine.baseline import stage_baseline

        if role != "analyst" or a.mode != "research" or not all((a.input, a.output, a.events, a.plan)):
            parser.error("研究分析员须提供 --input --events --plan --output")
        r = stage_baseline(
            base / "fields.sqlite", a.input, a.events, json.loads(a.plan.read_text("utf-8-sig")), a.output
        )
    if command == "index":
        if not a.input or role != "analyst":
            parser.error("请由分析员指定 --input 字段目录 CSV")
        with a.input.open(encoding="utf-8-sig", newline="") as fp:
            r = {"indexed": build_dictionary(base / "fields.sqlite", csv.DictReader(fp))}
    if command == "search":
        r = search(base / "fields.sqlite", a.query or "")
    print(json.dumps(r, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        cli()
    except (PermissionError, ValueError, FileNotFoundError) as exc:
        print("未执行。", exc, file=sys.stderr)
        sys.exit(2)
