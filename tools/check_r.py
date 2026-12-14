"""Compare seven prespecified quantities computed separately in R and Python."""

import csv, hashlib, json, math, os, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
import pandas as pd
from vpass.longitudinal.engine import estimate
from vpass.longitudinal.sample import sample
from vpass.stats.tte_suite import _weighted_breslow_cox_ph
from vpass.workflow.service import environment


def compare(rscript, seed):
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        path = Path(tmp)
        fits = {}
        for name in ("sequential", "sccs"):
            data = sample(name, seed)
            (path / (name + ".csv")).write_bytes(data)
            fits[name] = estimate(data, name)
        rng = np.random.default_rng(seed)
        n = 400
        t = rng.integers(1, 30, n)
        y = rng.binomial(1, 0.4, n)
        z = rng.binomial(1, 0.5, n)
        w = rng.uniform(0.35, 2, n)
        pd.DataFrame(dict(t=t, y=y, z=z, w=w)).to_csv(path / "cox.csv", index=False)
        f = _weighted_breslow_cox_ph(t, y, z, w)
        tr = fits["sequential"]
        sc = fits["sccs"]
        py = dict(
            control=tr["control_risk"],
            treated=tr["treated_risk"],
            rr=tr["effect"],
            ri=sc["effect"],
            sccs_se=sc["se_log"],
            log_hr=f["log_rr"],
            cox_se=f["se_log_rr"],
        )
        script = ROOT / "tools/replicate.R"
        shutil.copyfile(script, path / "replicate.R")
        subprocess.run(
            [rscript, "--vanilla", "replicate.R"],
            cwd=path,
            check=True,
            timeout=180,
            env={**os.environ, "LANG": "C", "LC_ALL": "C"},
        )
        with (path / "results.csv").open() as fp:
            r = {x["key"]: float(x["value"]) for x in csv.DictReader(fp)}
        if r.keys() != py.keys():
            raise ValueError("Incomplete external estimates")
        grid = {k: dict(python=float(v), R=r[k], error=abs(float(v) - r[k])) for k, v in py.items()}
        if any(not math.isclose(r[k], v, rel_tol=1e-6, abs_tol=1e-8) for k, v in py.items()):
            raise ValueError(grid)
        return dict(seed=seed, versions=(path / "versions.txt").read_text().splitlines(), estimates=grid)


if __name__ == "__main__":
    exe = os.environ.get("VPASS_RSCRIPT") or shutil.which("Rscript")
    if not exe:
        raise SystemExit("Set VPASS_RSCRIPT to the Rscript executable")
    checks = [compare(exe, seed) for seed in [9342, 615]]
    record = dict(
        synthetic=True,
        environment=environment(),
        rel_tol=1e-6,
        abs_tol=1e-8,
        script_sha256=hashlib.sha256((ROOT / "tools/replicate.R").read_bytes()).hexdigest(),
        checks=checks,
    )
    print(
        "14 independent comparisons passed. Max absolute error",
        max(r["error"] for c in checks for r in c["estimates"].values()),
    )
    if "--save" in sys.argv:
        (ROOT / "validation/r_crosscheck.json").write_text(
            json.dumps(record, indent=2) + "\n", encoding="utf8", newline="\n"
        )
