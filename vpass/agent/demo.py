"""Only fabricated tables. These fixtures never read the user's source archives."""

import io
import pandas as pd
import numpy as np
from .plan import ROUTES


def sample(design, fmt="csv"):
    if design not in ROUTES:
        raise ValueError("不支持的演练")
    r = np.random.default_rng(6617)
    n = 480
    ids = np.arange(n)
    x = ids % 2
    age = r.integers(40, 76, n)
    data = dict(id=ids, x=x, y=r.binomial(1, 0.26 + 0.09 * x + 0.003 * (age - 55)), age=age)
    unit = ""
    if design == "rate":
        off = r.uniform(0.3, 4, n).round(2)
        data.update(offset=off, y=r.poisson(off * (0.25 + 0.05 * x)))
        unit = "人年"
    if design == "survival":
        t = r.exponential(350 / (1 + 0.22 * x)).astype(int) + 1
        c = r.integers(90, 500, n)
        data.update(time=np.minimum(t, c), y=(t <= c).astype(int))
        unit = "天"
    if design == "continuous":
        data.update(y=(101 + age * 0.47 + 2 * x + r.normal(size=n) * 10).round(2))
        unit = "mmHg"
    if design in ("paired", "paired_binary", "panel"):
        waves = 4 if design == "panel" else 2
        w = np.tile(np.arange(waves), n)
        data = {k: np.repeat(v, waves) for k, v in data.items()}
        data.update(
            wave=w,
            y=(
                np.repeat(r.normal(105, 8, n), waves) + 0.75 * w * data["x"] + r.normal(size=len(w)) * 4
            ).round(2),
        )
        unit = "分/年" if design == "panel" else "分"
        if design.startswith("paired"):
            data.pop("x")
        if design == "paired_binary":
            data["y"] = r.binomial(1, 0.3 + 0.11 * w)
            unit = ""
    df = pd.DataFrame(data)
    if fmt in ("csv", "tsv"):
        buf = df.to_csv(index=False, sep="\t" if fmt == "tsv" else ",", lineterminator="\n").encode()
    elif fmt == "jsonl":
        buf = df.to_json(orient="records", lines=True).encode()
    else:
        f = io.BytesIO()
        if fmt == "parquet":
            df.to_parquet(f, index=False)
        elif fmt == "dta":
            df.to_stata(f, write_index=False)
        elif fmt == "xlsx":
            df.to_excel(f, index=False, engine="openpyxl")
        else:
            raise ValueError("演示格式无效")
        buf = f.getvalue()
    spec = dict(
        design=design,
        source="local",
        mapping={k: k for k in ROUTES[design][1].split()},
        adjust=[],
        unit=unit,
        sampling="independent",
        independent=True,
        complete_followup=True,
        confirmed=True,
    )
    return buf, spec
