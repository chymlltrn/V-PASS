"""Local sparse event staging. One shared, explicitly reviewed baseline date.

Both files must be approved local Parquet extracts with pseudonymous keys.
No imputation or implicit unit conversion. Output remains sensitive.
"""

import hashlib, json, re, sqlite3, uuid
from contextlib import closing
from datetime import date
from pathlib import Path
import numpy as np
import pandas as pd
import pyarrow.dataset as ds
from vpass.data_engine.schema_mapper import FIELD_ALIASES


def fingerprint(p):
    with p.open("rb") as fp:
        h = hashlib.sha256()
        for b in iter(lambda: fp.read(1048576), b""):
            h.update(b)
        return h.hexdigest()


def stage_baseline(dictionary, people, events, plan, output):
    paths = [Path(f).resolve(strict=True) for f in (dictionary, people, events)]
    if not all(f.is_file() for f in paths):
        raise ValueError("需要三个本地文件")
    dictionary, people, events = paths
    out = Path(output)
    meta = out.with_suffix(out.suffix + ".manifest.json")
    if out.exists() or meta.exists() or out.suffix.lower() != ".parquet":
        raise ValueError("需要新的 Parquet 输出文件")
    if set(plan) != {"anchor", "lookback_days", "fields"}:
        raise ValueError("基线方案字段不完整或多余")
    anchor = pd.Timestamp(date.fromisoformat(plan["anchor"]))
    days = plan["lookback_days"]
    requested = plan["fields"]
    if (
        type(days) != int
        or not 1 <= days <= 3650
        or not isinstance(requested, list)
        or not 1 <= len(requested) <= 64
    ):
        raise ValueError("请指定 1 至 64 项变量和明确的回溯期")
    signatures = [fingerprint(p) for p in paths]
    people_df = pd.read_parquet(people)
    cols = {"pid", "exposure_date", "obs_start", "obs_end"}
    if (
        people_df.empty
        or cols - set(people_df)
        or people_df.pid.isna().any()
        or people_df.pid.duplicated().any()
    ):
        raise ValueError("需提供带观察期及接种日期的单人单行队列表")

    def dates(x):
        return pd.to_datetime(x, format="%Y-%m-%d", errors="raise").dt.normalize()

    exp = dates(people_df.exposure_date.dropna())
    start, end = dates(people_df.obs_start), dates(people_df.obs_end)
    lower = anchor - pd.Timedelta(days=days)
    if (
        not exp.notna().any()
        or exp.min() < anchor
        or start.isna().any()
        or end.isna().any()
        or start.max() > lower
        or end.min() < anchor + pd.Timedelta(days=7)
    ):
        raise ValueError("当前实现要求完整共同基线，所有接种须在基线日或以后，且至少覆盖之后七日")
    taken = {c.lower() for c in people_df} | {
        n.lower() for t in FIELD_ALIASES.values() for names in t.values() for n in names
    }
    chosen = {}
    with closing(sqlite3.connect(dictionary.as_uri() + "?mode=ro", uri=True)) as db:
        for spec in requested:
            if set(spec) != {"field_id", "unit", "source", "as"}:
                raise ValueError("需确认字段、来源、单位和新列名")
            key = spec["field_id"]
            name = spec["as"]
            if not re.fullmatch("[a-z][a-z0-9_]{0,39}", name) or key in chosen or name in taken:
                raise ValueError("字段重复、冲突或列名不规范")
            row = db.execute("SELECT unit,source,timing,role FROM fields WHERE field_id=?", (key,)).fetchone()
            if (
                not row
                or not row[0]
                or row[:2] != (spec["unit"], spec["source"])
                or row[2] not in ("baseline", "基线")
                or row[3] not in ("covariate", "协变量")
            ):
                raise ValueError("字段目录未确认该基线协变量及其单位、来源")
            chosen[key] = spec
            taken.add(name)
    src = ds.dataset(str(events), format="parquet")
    eventcols = ["pid", "field_id", "event_date", "value", "unit", "source"]
    if set(eventcols) - set(src.schema.names):
        raise ValueError("事件表缺少必需列")
    people_index = pd.Index(people_df.pid)
    winners = {key: pd.DataFrame() for key in chosen}
    for batch in src.to_batches(
        columns=eventcols, filter=ds.field("field_id").isin(list(chosen)), batch_size=65536
    ):
        if not batch.num_rows:
            continue
        df = batch.to_pandas()
        if df[["pid", "event_date", "unit", "source"]].isna().any().any():
            raise ValueError("候选事件关键信息缺失")
        df["event_date"] = dates(df.event_date)
        if df.event_date.isna().any():
            raise ValueError("候选事件日期不明")
        df = df.loc[df.pid.isin(people_index) & df.event_date.ge(lower) & df.event_date.lt(anchor)].copy()
        for key, part in df.groupby("field_id", observed=True):
            cfg = chosen[key]
            if not part.unit.eq(cfg["unit"]).all() or not part.source.eq(cfg["source"]).all():
                raise ValueError("检测到不同单位或不同来源，不允许自动合并")
            part = part[["pid", "event_date", "value"]].copy()
            part["value"] = pd.to_numeric(part.value, errors="raise")
            if part.value.isna().any() or not np.isfinite(part.value).all():
                raise ValueError("存在非数值测量")
            merged = pd.concat([winners[key], part], ignore_index=True)
            latest = merged[
                merged.event_date.eq(merged.groupby("pid").event_date.transform("max"))
            ].drop_duplicates()
            if latest.pid.duplicated().any():
                raise ValueError("同日多项测量冲突，需预先指定聚合规则")
            winners[key] = latest
    for key, spec in chosen.items():
        table = winners[key]
        if table.empty:
            raise ValueError("指定窗口中未找到候选变量，未生成输出")
        people_df[spec["as"]] = people_df.pid.map(table.set_index("pid").value)
    if [fingerprint(p) for p in paths] != signatures:
        raise ValueError("处理期间输入数据发生改变")
    created = False
    try:
        with out.open("xb") as fp:
            created = True
            people_df.to_parquet(fp, index=False)
        record = {
            "plan": plan,
            "rule": "latest in [anchor-lookback, anchor)",
            "sha256": dict(zip(("dictionary", "people", "events"), signatures)),
            "output_sha256": fingerprint(out),
        }
        with meta.open("x", encoding="utf8") as fp:
            json.dump(record, fp, ensure_ascii=False, indent=2)
    except Exception:
        if created:
            out.unlink(missing_ok=True)
        raise
    return record
