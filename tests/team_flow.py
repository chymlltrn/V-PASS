"""Use a fresh process so that VPASS_LIBRARY is bound before imports."""

import os
import tempfile
import json
import secrets
import hashlib
from pathlib import Path
from urllib.parse import quote


def exercise():
    from team.site import site
    from team.store import Drive
    from team.library import Library
    from tests.test_v2_workflow import synthetic
    from fastapi.testclient import TestClient
    from vpass.workflow.service import environment

    drive = Drive(base / "share", True)
    library = Library(drive, base / "cache")
    library.refresh()
    app = site(base / "runtime", library)
    url = "http://127.0.0.1"
    headers = {"origin": url, "x-vpass": "team"}
    password = secrets.token_urlsafe(18)
    code = app.state.accounts.setup
    with TestClient(app, base_url=url, headers=headers) as a, TestClient(
        app, base_url=url, headers=headers
    ) as b:
        assert a.get("/team/me").json()["setup"]
        assert a.get("/team/list").status_code == 401
        assert a.get("/api/bootstrap", headers={"authorization": "Bearer analyst"}).status_code == 401
        assert a.post("/team/login", json={"name": "owner", "password": password}).status_code == 403
        assert (
            a.post("/team/login", json={"name": "owner", "password": password, "code": code}).status_code
            == 200
        )
        assert not app.state.accounts.setup
        assert a.get("/team/accounts").json()["members"] == [["owner", 1, 1]]
        assert a.get("/lab").status_code == a.get("/").status_code == 200
        assert a.post("/team/index", json={}, headers={"origin": "https://wrong.invalid"}).status_code == 403
        assert a.post("/team/index", json={}, headers={"x-vpass": "wrong"}).status_code == 403
        credentials = dict(name="developer", password=secrets.token_urlsafe(17))
        assert a.post("/team/accounts", json=dict(**credentials, op="create")).status_code == 200
        assert b.post("/team/login", json=credentials).status_code == 200
        assert b.get("/team/accounts").status_code == 403
        assert b.post("/team/accounts", json=dict(**credentials, op="disable")).status_code == 403

        def put(code, fmt, raw, sha="", version=0):
            return b.put(
                "/team/publish",
                content=raw,
                headers={
                    "x-id": code,
                    "x-format": fmt,
                    "x-title": quote("合成条目"),
                    "x-version": str(version),
                    "x-sha256": sha,
                },
            )

        raw = "队列偏倚与混杂因素".encode()
        assert put("KB-0001", "md", raw, "0" * 64).status_code == 409
        assert put("KB-0001", "md", raw, hashlib.sha256(raw).hexdigest()).status_code == 200
        assert put("KB-0001", "md", raw).status_code == 409
        assert a.get("/team/card/KB-0001").json() == {"id": "KB-0001", "revision": 1, "format": "md"}
        assert a.get("/team/list").json()["items"][0]["indexed"]
        assert a.get("/team/text/KB-0001/1").json()["text"] == raw.decode()
        assert a.get("/team/text/DS-0001/1").status_code == 403
        assert a.get("/team/history/KB-0001").json()[0]["relative"] == "knowledge/KB-0001/v000001/content.md"

        def role(r):
            b.headers["authorization"] = "Bearer " + r

        role("analyst")
        hits = b.post("/api/lab/books", json={"q": "混杂因素"})
        assert hits.status_code == 200 and "队列" in hits.json()[0]["snippet"], hits.status_code
        content = synthetic().drop(columns=["姓名", "phone"]).to_csv(index=False).encode()
        assert put("DS-0001", "csv", content).status_code == 200
        r = b.get("/team/history/DS-0001").json()[0]
        request = dict(id=r["id"], revision=1, sha256=r["sha256"])
        assert b.post("/team/import", json=dict(**request, target="lab")).json()["sha"] == r["sha256"]
        assert b.post("/team/import", json=dict(request, target="lab", sha256="0" * 64)).status_code == 409
        res = b.post("/team/import", json=dict(**request, target="vaccine"))
        assert res.status_code == 200, res.status_code
        did = res.json()["dataset_id"]
        cat = b.get("/api/phenome/catalog", params={"dataset_id": did}).json()
        assert cat["allowed"]
        p = dict(dataset_id=did, vaccine_id="VAX_FLU", outcome_id="OUT_MACE", source_sha=cat["source_sha"])
        job = b.post("/api/workflow/run", json=p).json()
        for r, key in (("reviewer", "protocol_sha256"), ("signer", "result_sha256")):
            data = dict(run_id=job["id"], stage=job["stage"], approve=True, binding=job[key])
            assert b.post("/api/workflow/gate", json=data).status_code == 403
            role(r)
            job = b.post("/api/workflow/gate", json=data).json()
        assert job["stage"] == "SIGNED"
        body = b.get("/api/reports/" + job["id"])
        assert "不作正式签发" in body.text and "attachment" in body.headers["content-disposition"]
        assert b.post("/api/history/verify/" + job["id"]).json()["verified"]
        assert a.post("/team/accounts", json={"name": "developer", "op": "disable"}).status_code == 200
        assert b.get("/team/list").status_code == 401
        assert b.post("/team/login", json=credentials).status_code == 403
        assert a.post("/team/accounts", json=dict(**credentials, op="reset")).status_code == 200
        assert b.post("/team/login", json=credentials).status_code == 200
        assert b.post("/team/logout", json={}).status_code == 200
        assert b.get("/team/list").status_code == 401
        assert a.post("/team/accounts", json={"name": "owner", "op": "disable"}).status_code == 403
        assert password not in (base / "runtime" / "accounts.sqlite").read_bytes().decode("latin1")
        if Path("validation/demo.json").is_file():
            assert (
                environment()["code"]
                == json.loads(Path("validation/demo.json").read_text("utf8"))["environment"]["code"]
            )
        print("Team access, release, ingestion, simulated review and replay OK")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        for key in ("cache", "share", "runtime"):
            (base / key).mkdir()
        os.environ["VPASS_LIBRARY"] = str(base / "cache")
        exercise()
