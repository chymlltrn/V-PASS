"""Synthetic narrow cohort, field dictionary and linked sparse events. No database or person data retained."""

from pathlib import Path
import gc, time, tempfile, sys, json, math
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vpass.data_engine.connector import PluggableDatasetManager
from vpass.stats.reproducible_engine import (
    KNOWN_VACCINE_GROUPS,
    KNOWN_DISEASE_OUTCOMES,
    run_reproducible_stratified_analysis as analyze,
)
from vpass.stats.schema_profiler import profile_database_variables
from vpass.data_engine.directory import build_dictionary, search
from vpass.workflow.service import environment

v, o = KNOWN_VACCINE_GROUPS[0], KNOWN_DISEASE_OUTCOMES[0]


def large(p, linked=False):
    import psutil

    rng = np.random.default_rng(20261212)
    n = 150000
    tr = rng.random(n) < 0.32
    event = rng.random(n) < 0.04
    frame = pd.DataFrame(
        dict(
            pid=np.arange(n),
            sex=rng.integers(1, 3, n),
            birth_date=np.char.add(rng.integers(1938, 1960, n).astype(str), "-01-01"),
            hypertension=rng.binomial(1, 0.38, n),
            diabetes=rng.binomial(1, 0.12, n),
            smoke=rng.binomial(1, 0.21, n),
            family_tumor=rng.binomial(1, 0.09, n),
            bmi=rng.normal(24, 3, n).round(3),
            vaccine_code=np.where(tr, "210801", "OTHER"),
            exposure_date="2025-01-01",
            icd10_code=np.where(event, "I21", ""),
            condition_date=np.where(event, "2025-04-12", ""),
            obs_start="2023-01-01",
            obs_end="2026-10-01",
        )
    )

    if linked:
        from vpass.data_engine.baseline import stage_baseline
        import pyarrow.parquet as pq
        import pyarrow as pa

        people, events, out = [p / (x + ".parquet") for x in ("people", "events", "narrow")]
        frame.to_parquet(people, index=False)
        target = rng.integers(90, 161, n)

        def sample(code, when, values, source="体检"):
            return pa.table(
                dict(
                    pid=np.arange(n),
                    field_id=code,
                    event_date=[when] * n,
                    value=np.asarray(values, dtype=np.int64),
                    unit=["mmHg"] * n,
                    source=[source] * n,
                )
            )

        codes = ["f149999"] * n
        base = sample(codes, "2024-12-20", target)
        with pq.ParquetWriter(events, base.schema) as w:
            w.write_table(
                sample(["f" + str(i % 149999) for i in range(n)], "2024-12-30", target + 100, "表A")
            )
            w.write_table(base)
            w.write_table(sample(codes, "2024-05-01", target - 10))
            w.write_table(sample(codes, "2025-01-02", target + 50))
        tic = time.perf_counter()
        (hit,) = search(p / "dictionary.sqlite", "体检 SBP")
        plan = dict(
            anchor="2025-01-01",
            lookback_days=365,
            fields=[{"field_id": hit["field_id"], "unit": "mmHg", "source": "体检", "as": "sbp"}],
        )
        stage_baseline(p / "dictionary.sqlite", people, events, plan, out)
        elapsed = round(time.perf_counter() - tic, 2)
        frame = pd.read_parquet(out)
        assert np.array_equal(frame.sbp.to_numpy(), target)
    b = frame.to_csv(index=False).encode()
    cols = len(frame.columns)
    del frame
    mgr = PluggableDatasetManager(p)
    t = time.perf_counter()
    bundle = mgr.import_custom_dataset_bytes("synthetic", "narrow.csv", b)
    db = mgr.get_active_db_path()
    after_import = time.perf_counter()
    catalog = profile_database_variables(db)
    t1 = time.perf_counter()
    filters = dict(
        design="COHORT_TTE",
        adjustment_covariates=[
            "derived.age_years",
            "person.gender_source_value",
            "person.baseline_hypertension",
            "person.baseline_diabetes",
            "person.smoke_flag",
            "person.family_tumor_history",
            "ext.bmi",
        ],
    )
    if linked:
        filters["adjustment_covariates"].append("ext.sbp")
    x = analyze(db, "synthetic", "synthetic", v, o, filters)
    t2 = time.perf_counter()
    stats = x["reproducibility"]["intermediate_statistics"]
    ref = [int(tr.sum()), int((~tr).sum()), int((event & tr).sum()), int((event & ~tr).sum())]
    observed = [
        stats[k] for k in ("n_exposed", "n_unexposed", "events_exposed_masked", "events_unexposed_masked")
    ]
    mem = psutil.Process().memory_info()
    gc.collect()
    t3 = time.perf_counter()
    second = analyze(db, "synthetic", "synthetic", v, o, filters)
    t4 = time.perf_counter()
    repeated = {
        k: x[k] == second[k]
        for k in (
            "primary_effect",
            "primary_ci",
            "primary_p",
            "estimators",
            "covariate_balance",
            "clinical_translation",
        )
    }
    repeated["signature"] = (
        x["reproducibility"]["result_signature_sha256"]
        == second["reproducibility"]["result_signature_sha256"]
    )

    # 所有暴露、事件时间相同且无提前失访，按源数组独立合计人时，复算粗发生率比。
    def incidence(arm):
        events = int((event & arm).sum())
        days = events * 101 + (int(arm.sum()) - events) * 365
        return events / (days / 365.25)

    check_irr = incidence(tr) / incidence(~tr)
    assert stats["adjusted_covariates_count"] == (8 if linked else 7)
    extra = (
        {
            "event_rows": 4 * n,
            "distinct_field_ids": n,
            "selected_id": hit["field_id"],
            "correct_baselines": n,
            "stage_s": elapsed,
        }
        if linked
        else {}
    )
    return dict(
        **extra,
        rows=n,
        columns=cols,
        catalog=catalog["total_discovered_variables"],
        input_csv_bytes=len(b),
        import_s=round(after_import - t, 2),
        profile_s=round(t1 - after_import, 2),
        single_analysis_s=round(t2 - t1, 2),
        process_peak_MiB=round(mem.peak_wset / 2**20, 1) if hasattr(mem, "peak_wset") else None,
        design=x["design_code"],
        adjusted=stats["adjusted_covariates_count"],
        expected=ref,
        actual=observed,
        agree=ref == observed,
        independent_crude_irr=check_irr,
        irr_abs_difference=abs(check_irr - x["estimators"][0]["estimate"]),
        engine_crude_irr=x["estimators"][0]["estimate"],
        repeat_s=round(t4 - t3, 2),
        repeat_agreement=repeated,
    )


def dictionary(p):
    path = p / "dictionary.sqlite"

    def meta():
        for i in range(149999):
            yield dict(field_id=f"f{i}", label=f"测试字段{i}", source="表A")
        yield dict(
            field_id="f149999",
            label="收缩压",
            aliases="SBP",
            unit="mmHg",
            source="体检",
            timing="基线",
            role="covariate",
        )

    t = time.perf_counter()
    n = build_dictionary(path, meta())
    t1 = time.perf_counter()
    queries = ["收缩压", "SBP", "体检 收缩压", "无此字段"]
    hits = [[x["field_id"] for x in search(path, q)] for q in queries]
    assert n == 150000 and hits == [["f149999"]] * 3 + [[]]
    return dict(
        rows=n,
        build_s=round(t1 - t, 3),
        four_queries_ms=round((time.perf_counter() - t1) * 1000, 2),
        hits=dict(zip(queries, hits)),
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=".") as td:
        p = Path(td).resolve()
        r = large(p)
        print(r, flush=True)
        assert (
            r["agree"]
            and math.isclose(r["independent_crude_irr"], r["engine_crude_irr"], rel_tol=1e-12)
            and all(r["repeat_agreement"].values())
        )
        result = dict(synthetic=True, environment=environment(), cohort=r, independent_metadata=dictionary(p))
        linked = large(p, True)
        assert (
            linked["agree"]
            and math.isclose(linked["independent_crude_irr"], linked["engine_crude_irr"], rel_tol=1e-12)
            and all(linked["repeat_agreement"].values())
        )
        result["linked_sparse"] = linked
        print(linked, flush=True)
    out = Path("validation/scale.json")
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf8")
    print(result["independent_metadata"])
