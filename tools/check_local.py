"""Exercise the research API and headless browser on temporary synthetic projects."""

import sys, json, tempfile, socket, threading, subprocess, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fastapi.testclient import TestClient
from vpass.server.app import create_app
from vpass.workflow.service import init_auth, environment
from tests.test_v2_workflow import synthetic
import uvicorn


def api_check(path):
    roles = init_auth(path)

    def headers(role):
        return {"Authorization": "Bearer " + roles[role]}

    with TestClient(create_app(path, "research")) as c:
        assert c.get("/api/bootstrap").status_code == 403
        c.headers.update(headers("analyst"))
        b = c.get("/api/bootstrap")
        assert b.json()["datasets"] == [] and b.headers["cache-control"] == "no-store"
        assert (
            c.post(
                "/api/plan",
                json={"query": "流感疫苗与心脑血管事件"},
                headers={"origin": "https://example.invalid"},
            ).status_code
            == 403
        )
        url = "/api/datasets/import"
        b = synthetic().to_csv(index=False).encode()
        assert (
            c.post(url, content=b, headers={**headers("reviewer"), "X-File-Type": "csv"}).status_code == 403
        )
        imported = c.post(url, content=b, headers={"X-File-Type": "csv"}).json()
        did = imported["dataset_id"]
        cat = c.get("/api/phenome/catalog", params={"dataset_id": did}).json()
        assert cat["allowed"] and imported["excluded"] == 2
        data = dict(dataset_id=did, vaccine_id="VAX_FLU", outcome_id="OUT_MACE", source_sha=cat["source_sha"])
        assert c.post("/api/workflow/run", json={**data, "auto_approve": True}).status_code == 422
        j = c.post("/api/workflow/run", json=data).json()
        assert "summary" not in j
        report = "/api/reports/" + j["id"] + "/cdc"
        for role, field in (("reviewer", "protocol_sha256"), ("signer", "result_sha256")):
            vote = dict(run_id=j["id"], stage=j["stage"], approve=True, binding=j[field])
            assert c.get("/api/board").json() == []
            assert c.get(report).status_code == 403
            assert c.post("/api/workflow/gate", json=vote).status_code == 403
            j = c.post("/api/workflow/gate", json=vote, headers=headers(role)).json()
        assert j["stage"] == "SIGNED" and not j["summary"]["redacted"]
        assert c.post("/api/history/verify/" + j["id"]).json()["verified"]
        assert c.get("/api/board", headers={"Authorization": "Bearer invalid"}).status_code == 403
        for role in ("analyst", "reviewer", "signer"):
            b = c.get("/api/board", headers=headers(role))
            assert b.status_code == 200 and b.headers["cache-control"] == "no-store"
            assert len(b.json()) == 1 and b.json()[0]["hash"] == j["result_sha256"]
            assert "虚构姓名" not in b.text and "protocol" not in b.text and "method_html" not in b.text
        r = c.get(report)
        assert r.content == c.get("/api/reports/" + j["id"]).content
        assert all(r.text.count(f'id="{a}"') == 1 for a in ("decision", "cdc", "technical"))
        assert "filename*=UTF-8" in r.headers["content-disposition"]
        assert (
            "已审核签发" in r.text
            and "虚构姓名" not in r.text
            and "attachment" in r.headers["content-disposition"]
        )
        out = dict(
            synthetic=True,
            environment=environment(),
            checks="research identity, upload, origin, approval, unsigned export, replay, signed report OK",
        )
        (ROOT / "validation/api.json").write_text(
            json.dumps(out, ensure_ascii=False, indent=2), encoding="utf8"
        )
        print("API OK", flush=True)


def browser_check(path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        app = create_app(path, "demo")
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False, proxy_headers=False))
        t = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        t.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            subprocess.run(
                [
                    "node",
                    (
                        "tools/check_batch.cjs"
                        if "--batch" in sys.argv
                        else "tools/check_lab.cjs" if "--lab" in sys.argv else "tools/check_browser.cjs"
                    ),
                    f"http://127.0.0.1:{port}/",
                ],
                cwd=ROOT,
                check=True,
                timeout=130,
            )
        finally:
            server.should_exit = True
            t.join(10)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=ROOT) as td:
        api_check(Path(td) / "research")
        if "--browser" in sys.argv:
            browser_check(Path(td) / "demo")
