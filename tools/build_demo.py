"""Generate a public, immutable example from transient synthetic data only."""

import json, tempfile, sys, hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vpass.workflow.service import StudyService, SYNTHETIC, environment


def build():
    from build_lab import build as build_methods
    from vpass.workflow.service import DEFAULT_BASE_COVARIATES
    from vpass.workflow.overview import vaccine_row

    build_methods()
    base = [k for k in DEFAULT_BASE_COVARIATES if k != "person.gender_source_value"]
    cases = [
        (0, "VAX_FLU", "OUT_MACE", "all", {}),
        (0, "VAX_ROTA", "OUT_INTUSS", "all", {}),
        (1, "VAX_HPV", "OUT_CELLULITIS", "all", {}),
        (0, "VAX_FLU", "OUT_FLU_CONF", "all", {}),
        (0, "VAX_FLU", "OUT_URI", "all", {}),
        (0, "VAX_ROTA", "OUT_FEBRILE_SZ", "all", {}),
        (0, "VAX_FLU", "OUT_MACE", "male", dict(sex="1", adjustment_covariates=base)),
        (0, "VAX_FLU", "OUT_MACE", "female", dict(sex="2", adjustment_covariates=base)),
        (0, "VAX_FLU", "OUT_MACE", "older", dict(min_age=70)),
        (
            0,
            "VAX_FLU",
            "OUT_MACE",
            "age_sex",
            dict(adjustment_covariates=["derived.age_years", "person.gender_source_value"]),
        ),
    ]
    from vpass.workflow.batches import BatchRunner

    cases.append(
        (
            0,
            "VAX_HBV",
            "OUT_HCC",
            "scenario",
            dict(
                adjustment_covariates=[
                    "derived.age_years",
                    "person.gender_source_value",
                    "person.domicile_type",
                ]
            ),
        )
    )
    records = []
    with tempfile.TemporaryDirectory(dir=ROOT) as td:
        s = StudyService(td)
        batch = BatchRunner(s)
        did = SYNTHETIC[0]
        cat = s.catalog(did)
        available = [x for x in cat["outcomes"] if x["present"]]
        bid = batch.create(
            "analyst",
            did,
            cat["source_sha"],
            [x["id"] for x in cat["vaccines"]],
            [x["id"] for x in available],
            {},
        )

        def current():
            return batch.list("reviewer", did)[0]

        for role, action in (("reviewer", "approve"), ("signer", "sign")):
            batch.gate(role, bid, action, current()["binding"], background=False)
            print("3 x 7", action, flush=True)
        fixture = dict(
            dataset=cat["dataset"],
            aliases=cat["aliases"],
            vaccines=cat["vaccines"],
            outcomes=available,
            batch=current(),
        )
        assert len(fixture["batch"]["rows"]) == 21
        assert all(r["stage"] in ("BLOCKED", "SIGNED") for r in fixture["batch"]["rows"])
        signed = {
            (j["protocol"]["vaccine"]["id"], j["protocol"]["outcome"]["id"]): j
            for j in s.history(did)
            if j["stage"] == "SIGNED"
        }
        assert len(signed) == 5
        for idx, vid, oid, suffix, params in cases:
            if suffix == "all" and idx == 0:
                j = signed.pop((vid, oid))
            else:
                j = s.propose("analyst", SYNTHETIC[idx], vid, oid, params)
                for role, field in (("reviewer", "protocol_sha256"), ("signer", "result_sha256")):
                    j = s.decide(role, j["id"], j["stage"], True, j[field])
            if not s.verify("analyst", j["id"])["verified"] or j["summary"]["redacted"]:
                raise ValueError("合成案例复算未通过")
            j["files"] = {"combined": s.report("analyst", j["id"])}
            j["overview"] = vaccine_row(j)
            j["file_id"] = "_".join((vid, oid, suffix))
            assert all("模拟数据" in r and "合成数据演练" in r for r in j["files"].values())
            assert j["protocol"]["mode"] == "demo" and j["protocol"]["dataset"]["id"] in SYNTHETIC
            print(vid, oid, j["summary"]["primary_effect"], flush=True)
            records.append(j)
        assert s.integrity()["intact"]
    assert not signed
    publish(records, fixture)


def publish(records, fixture):
    methods = []
    for j in json.loads((ROOT / "validation/methods.json").read_text("utf8"))["verified"]:
        row = j["overview"]
        row["file"] = (ROOT / "examples/methods" / (j["key"] + "_report.html")).read_text("utf8")
        methods.append(row)
    template = (ROOT / "vpass/server/static/index.html").read_text("utf8")
    assert template.count("const DEMO = null;") == 1
    bundle = json.dumps(records, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace(
        "<", r"\u003c"
    )
    template = template.replace('href="/lab"', 'href="lab.html"')
    template = template.replace(
        "const METHOD_ROWS = [];",
        "const METHOD_ROWS = "
        + json.dumps(methods, ensure_ascii=False, allow_nan=False).replace("<", r"\u003c")
        + ";",
    )
    template = template.replace(
        "const FIXTURE = null;",
        "const FIXTURE = "
        + json.dumps(fixture, ensure_ascii=False, allow_nan=False).replace("<", r"\u003c")
        + ";",
    )
    (ROOT / "validation/batch.json").write_text(
        json.dumps(fixture, ensure_ascii=False, indent=2), encoding="utf8"
    )
    page = template.replace("const DEMO = null;", "const DEMO = " + bundle + ";")
    page = page.replace(
        "<head>",
        """<head><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">""",
        1,
    )
    for fn in (
        "index.html",
        "docs/index.html",
        "dashboard.html",
        "docs/dashboard.html",
        "batch.html",
        "docs/batch.html",
    ):
        (ROOT / fn).write_bytes(page.encode())
    dest = ROOT / "examples"
    dest.mkdir(exist_ok=True)
    for r in records:
        for key, text in r["files"].items():
            (dest / (r["file_id"] + ".html")).write_bytes(text.encode())
    manifest = {
        p.relative_to(ROOT / "docs").as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (ROOT / "docs").rglob("*")
        if p.is_file() and p.suffix in (".json", ".html")
    }
    (ROOT / "validation/public.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")
    evidence = dict(
        synthetic=True,
        environment=environment(),
        html_sha256=hashlib.sha256(page.encode()).hexdigest(),
        verified=[{k: j[k] for k in ("id", "protocol_sha256", "result_sha256", "summary")} for j in records],
    )
    (ROOT / "validation").mkdir(exist_ok=True)
    (ROOT / "validation/demo.json").write_text(
        json.dumps(evidence, indent=2, ensure_ascii=False), encoding="utf8"
    )


if __name__ == "__main__":
    build()
