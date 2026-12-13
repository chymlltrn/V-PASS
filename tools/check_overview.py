"""Check that the offline dashboard, study drill-down and downloads match signed samples."""

import hashlib
import json
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from vpass.workflow.service import digest, environment
from vpass.workflow.overview import vaccine_row


def records(page, marker):
    return json.JSONDecoder().raw_decode(page.split(marker, 1)[1])[0]


def check_file(body, path, result_hash):
    assert body == path.read_text("utf8")
    assert result_hash in body and "合成数据" in body and "<script" not in body
    for k in ["decision", "cdc", "technical"]:
        assert body.count(f'id="{k}"') == 1 and body.count(f'href="#{k}"') == 1


def check():
    page = (root / "dashboard.html").read_bytes()
    for name in ["index.html", "batch.html", "docs/batch.html", "docs/index.html", "docs/dashboard.html"]:
        assert (root / name).read_bytes() == page
    demo = json.loads((root / "validation/demo.json").read_text("utf8"))
    assert hashlib.sha256(page).hexdigest() == demo["html_sha256"]
    assert environment()["code"] == demo["environment"]["code"]
    text = page.decode("utf8")
    jobs = records(text, "const DEMO = ")
    methods = records(text, "const METHOD_ROWS = ")
    assert len(jobs) == 11 and len(methods) == 9
    ids = set()
    for j in jobs:
        assert j["protocol"]["mode"] == "demo" and j["stage"] == "SIGNED"
        assert digest(j["protocol"]) == j["protocol_sha256"]
        assert j["protocol"]["environment"] == demo["environment"]
        assert j["overview"] == vaccine_row(j) and list(j["files"]) == ["combined"]
        check_file(j["files"]["combined"], root / "examples" / (j["file_id"] + ".html"), j["result_sha256"])
        ids.add(j["id"])
    for row in methods:
        f = root / "examples/methods" / row["dataset"]
        item = json.loads(f.with_suffix(".json").read_text("utf8"))
        assert digest(item["result"]) == row["hash"] and item["reviewed"]
        assert item["overview"] == {k: v for k, v in row.items() if k != "file"}
        check_file(row["file"], f.with_name(f.name + "_report.html"), row["hash"])
        ids.add(row["id"])
    assert len(ids) == 20
    fixture = records(text, "const FIXTURE = ")
    assert fixture == json.loads((root / "validation/batch.json").read_text("utf8"))
    rows = fixture["batch"]["rows"]
    assert len(rows) == len({(r["vid"], r["oid"]) for r in rows}) == 21
    assert sum(r["stage"] == "SIGNED" for r in rows) == 5
    for r in rows:
        if r["stage"] == "BLOCKED":
            assert "estimate" not in r and "p" not in r
        else:
            j = next(j for j in jobs if j["id"] == r["id"])
            assert j["multiplicity"]["adjusted"] == r["adjusted"] and "Holm" in j["files"]["combined"]
    print("20 unique synthetic runs, 20 matching reports and 60 chapter anchors verified.")


if __name__ == "__main__":
    check()
