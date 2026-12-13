"""Run with python -B -m team. One process per dedicated development workspace."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import webbrowser
from .store import ROOT, Drive, DriveError, MARKER, cards, outside
from .library import Library


def main():
    parser = argparse.ArgumentParser(description="V-PASS 开发者网站")
    parser.add_argument("--share", type=Path, help="机构资料库专用目录")
    parser.add_argument("--project", type=Path, help="独立的开发运行目录")
    parser.add_argument("--base", type=Path, help="可选的已获授权本地只读知识库目录")
    parser.add_argument("--init", action="store_true")
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--check-catalog", action="store_true")
    parser.add_argument("--port", type=int, default=8775)
    parser.add_argument("--hostname", default="127.0.0.1")
    parser.add_argument("--cert", type=Path)
    parser.add_argument("--key", type=Path)
    args = parser.parse_args()
    if args.check_catalog:
        print("Validated catalog entries", len(cards()))
        return
    from .site import site, development_folder, transfer_url
    import uvicorn
    import pypdf  # Check the optional reader before opening a workspace.

    config = ROOT.parent / ".vpass-team.local.json"
    settings = json.loads(config.read_text("utf-8-sig")) if config.is_file() else {}
    transfer = transfer_url(settings.get("transfer", ""))
    remote = args.hostname != "127.0.0.1"
    args.hostname = args.hostname.lower()
    if not 1 <= args.port <= 65535 or not re.fullmatch("[a-z0-9.-]+", args.hostname):
        parser.error("请核对主机名和端口。")
    if remote and not (args.cert and args.key):
        parser.error("机构内网访问须配置 --cert 与 --key。")
    if not args.share:
        from tkinter import Tk, filedialog, messagebox

        win = Tk()
        win.withdraw()
        selected = filedialog.askdirectory(
            title="选择机构资料库专用空目录或已初始化的资料库（不选云盘同步目录）", mustexist=True
        )
        if not selected:
            return
        args.share = Path(selected)
        if not (args.share / MARKER).exists():
            if not messagebox.askyesno(
                "初始化 V-PASS 团队资料库",
                "在此专用空目录初始化资料库？请选择获授权的机构目录，云盘仅作手动中转。",
            ):
                return
            args.init = True
        win.destroy()
    drive = Drive(args.share, args.init)
    key = hashlib.sha256(os.path.normcase(str(drive.root)).encode()).hexdigest()
    project = args.project or Path.home() / ".vpass-team" / key[:16]
    project.mkdir(mode=0o700, parents=True, exist_ok=True)
    project = development_folder(project, drive)
    binding = project / "drive.id"
    if binding.exists() and binding.read_text("ascii") != key:
        raise DriveError("此开发项目已绑定其他资料盘。")
    if not binding.exists():
        binding.write_text(key, "ascii")
    base = outside(args.base) if args.base else None
    if base and (
        base.is_relative_to(drive.root)
        or not any((base / n).is_file() for n in ("books.sqlite", "fields.sqlite"))
    ):
        raise DriveError("请使用受信任的独立本机知识库。")
    if remote and not (project / "accounts.sqlite").is_file():
        parser.error("请先在本机启动并设置站点管理员。")
    with tempfile.TemporaryDirectory(dir=project, prefix="private-index-") as temp:
        os.environ["VPASS_LIBRARY"] = temp
        kb = Library(drive, Path(temp), base)
        kb.refresh()
        app = site(project, kb, transfer, args.hostname, remote)
        if app.state.accounts.setup:
            if remote:
                parser.error("需要先在本机完成初始化。")
            print("首次设置管理员，在本机网页输入一次性初始化码", app.state.accounts.setup, flush=True)
        url = f"{'https' if remote else 'http'}://{args.hostname}:{args.port}/team"
        print("开发验证专用", url, flush=True)
        cfg = uvicorn.Config(
            app,
            host=args.hostname,
            port=args.port,
            proxy_headers=False,
            access_log=False,
            ssl_certfile=str(args.cert) if remote else None,
            ssl_keyfile=str(args.key) if remote else None,
        )
        server = uvicorn.Server(cfg)
        if args.open:

            def launch():
                for _ in range(100):
                    if server.started:
                        webbrowser.open(url)
                        return
                    threading.Event().wait(0.1)

            threading.Thread(target=launch, daemon=True).start()
        server.run()


if __name__ == "__main__":
    try:
        main()
    except DriveError as e:
        sys.exit(str(e))
    except ModuleNotFoundError:
        sys.exit("请按 TEAM.md 安装 requirements-team.txt 中的依赖。")
    except (OSError, ValueError):
        sys.exit("启动失败。请检查资料盘、配置文件、项目目录和访问权限。")
