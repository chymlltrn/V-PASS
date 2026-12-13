"""Local Edge integration check using disposable data and a random port."""

from pathlib import Path
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def check(root):
    from team.store import Drive
    from team.library import Library
    from team.site import site

    for name in ("share", "project", "index"):
        (root / name).mkdir()
    os.environ["VPASS_LIBRARY"] = str(root / "index")
    kb = Library(Drive(root / "share", True), root / "index")
    kb.refresh()
    app = site(root / "project", kb, "https://drive.google.com/drive/folders/SYNTHETIC1234")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False, proxy_headers=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            subprocess.run(
                ["node", "tools/check_team.cjs", f"http://127.0.0.1:{port}/"],
                cwd=ROOT,
                check=True,
                env={**os.environ, "VPASS_SETUP": app.state.accounts.setup},
                timeout=100,
            )
        finally:
            server.should_exit = True
            thread.join(10)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        check(Path(d))
