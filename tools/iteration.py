"""Offline synthetic reproducibility probes. No study data is retained."""

import sys, tempfile, json, hashlib, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vpass.workflow.service import StudyService, SYNTHETIC, environment
from vpass.stats.reproducible_engine import run_reproducible_stratified_analysis as run


def simulate(name):
    dest = ROOT / "validation" / "rounds" / (name + ".json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise ValueError("Use a new round name")
    t = time.perf_counter()
    res = dict(synthetic=True, environment=environment(), round=name, cases=[])
    with tempfile.TemporaryDirectory(dir=ROOT) as td:
        s = StudyService(td)
        for ds, v, o in [
            (0, "VAX_FLU", "OUT_MACE"),
            (0, "VAX_ROTA", "OUT_INTUSS"),
            (1, "VAX_HPV", "OUT_CELLULITIS"),
        ]:
            d = SYNTHETIC[ds]
            job = s.propose("analyst", d, v, o)
            job = s.decide("reviewer", job["id"], job["stage"], True, job["protocol_sha256"])
            with s.txn() as db:
                x = s.read(db, job["id"])["run"]
            rep = x["reproducibility"]
            html = ""
            if not job["summary"]["redacted"]:
                job = s.decide("signer", job["id"], job["stage"], True, job["result_sha256"])
                html = s.report("analyst", job["id"])
            result = s.verify("analyst", job["id"])
            assert result["verified"]
            record = {
                "vaccine": v,
                "result": job["result_sha256"],
                "verified": True,
                "status": job["stage"],
                "summary": job["summary"],
                "flow": rep["attrition_steps"],
                "stats": rep["intermediate_statistics"],
                "report_bytes": len(html.encode()),
                "report_sha256": hashlib.sha256(html.encode()).hexdigest(),
                "has_method_reference": "教材" in html,
                "has_ps_diagnostic": "有效样本量" in html,
                "has_case_window": "条件二项" in html,
                "has_flow": "纳排" in html,
            }
            res["cases"].append(record)
            print(v, job["stage"], x["primary_effect"], x["primary_ci"], len(html), flush=True)
        res["audit_events"] = s.integrity()["events"]
    res["elapsed_s"] = round(time.perf_counter() - t, 2)
    dest.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    simulate(sys.argv[1])
