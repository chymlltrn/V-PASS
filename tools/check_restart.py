"""Verify that a new process reconstructs the signed result with a clean interpreter."""

from pathlib import Path
import json, os, subprocess, sys, tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vpass.workflow.service import StudyService, init_auth, environment
from tests.test_v2_workflow import synthetic

with tempfile.TemporaryDirectory(dir=ROOT) as td:
    base = Path(td)
    secrets = init_auth(base)
    s = StudyService(td, "research")
    did = s.ingest("analyst", "people.csv", synthetic().to_csv(index=False).encode())["dataset_id"]
    j = s.propose("analyst", did, "VAX_FLU", "OUT_MACE")
    for role, key in (("reviewer", "protocol_sha256"), ("signer", "result_sha256")):
        j = s.decide(role, j["id"], j["stage"], True, j[key])
    env = {**os.environ, "VPASS_TOKEN": secrets["reviewer"], "PYTHONHASHSEED": "2077"}
    res = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "vpass.cli",
            "verify",
            "--mode",
            "research",
            "--data-dir",
            str(base),
            "--id",
            j["id"],
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        encoding="utf8",
        timeout=90,
    )
    if res.returncode:
        raise RuntimeError("CLI verification failed. " + res.stderr[-400:])
    record = json.loads(res.stdout)
    assert record["verified"] and record["result_sha256"] == j["result_sha256"]
    print("Restart and replay verified")
    record.update(synthetic=True, environment=environment())
    (ROOT / "validation/restart.json").write_text(json.dumps(record, indent=2), encoding="utf8")
